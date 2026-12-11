"""The two credentials of a Teams bot: the bearer token Teams signs each webhook with, and the token the
bot gets from Azure AD to write to the Bot Framework connector.

Inbound (`Verifier`): an activity's `Authorization: Bearer <jwt>` is RS256, signed by a key from the Bot
Framework's key set (`iss` `https://api.botframework.com`, and its `serviceurl` claim must name the
activity's `serviceUrl`) or, for Agent 365, from the sending tenant's Azure AD key set (`iss` that
tenant's v2 or v1 issuer, requested by the Agent 365 platform app). The audience is the bot's app id
in any of its three spellings; clocks may differ by five minutes. A key id the cached set lacks
fetches the set again, at most three times in ten seconds; past that the webhook answers 503 with a
wait, so a flood of forged key ids cannot make us hammer Microsoft.

Outbound (`Tokens`): client credentials against the bot's tenant for the Bot Framework scope, cached
until five minutes before it expires. Azure AD refusing the app is `Rejected` (fix the config).
PyJWT (with `cryptography`) is the `teams` extra; this module is imported only when Teams is configured.
"""
from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import jwt

from hermes.core.secret import Secret
from hermes.gateway.platforms._web import Web

BOT_ISSUER = "https://api.botframework.com"
BOT_SCOPE = "https://api.botframework.com/.default"
AGENT_365_APP = "5a807f24-c9de-44ee-a3a7-329e88a00ffc"
LEEWAY = 300
_TENANT = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_V1_ISSUER = "https://sts.windows.net/"
_FETCHES, _WINDOW = 3, 10.0


class Unauthorized(Exception):
    """The webhook's bearer token is missing, malformed, forged, expired or for someone else."""


class Busy(Exception):
    """The signing keys cannot be fetched again yet; the caller should answer 503 with this wait."""

    def __init__(self, seconds: int) -> None:
        super().__init__(f"signing-key refresh budget spent; retry in {seconds}s")
        self.seconds = seconds


class Rejected(Exception):
    """Azure AD refused the app's credentials: retrying will not help."""


@dataclass(frozen=True, slots=True)
class Endpoints:
    """Where Microsoft's services live (the block's `botframework_url` / `login_url` move them to a
    stand-in)."""

    botframework: str = "https://login.botframework.com"
    login: str = "https://login.microsoftonline.com"


class Verifier:
    def __init__(self, web: Web, app_id: str, endpoints: Endpoints, *, clock: Callable[[], float] = time.monotonic,
                 ) -> None:
        self.web = web
        self.app_id = app_id
        self.endpoints = endpoints
        self.audiences = [app_id, f"api://{app_id}", f"api://botid-{app_id}"]
        self.clock = clock
        self._keys: dict[str, dict[str, Any]] = {}     # key-set URL -> kid -> PyJWK
        self._fetches: deque[float] = deque()

    async def verify(self, authorization: str, service_url: str | None) -> Mapping[str, Any]:
        """The verified claims of *authorization* (`Bearer <jwt>`), or `Unauthorized` / `Busy`."""
        if not authorization.startswith("Bearer "):
            raise Unauthorized("missing or malformed Authorization header")
        token = authorization.removeprefix("Bearer ")
        try:
            header = jwt.get_unverified_header(token)
            unverified = jwt.decode(token, algorithms=["RS256"], options={"verify_signature": False})
        except jwt.PyJWTError as error:
            raise Unauthorized(f"unreadable token: {error}") from None
        kid = header.get("kid")
        if header.get("alg") != "RS256" or not isinstance(kid, str) or not kid:
            raise Unauthorized("unexpected token algorithm or key id")
        issuer = unverified.get("iss")
        tenant = unverified.get("tid")
        if issuer == BOT_ISSUER:
            keys_url, issuers = f"{self.endpoints.botframework}/v1/.well-known/keys", [BOT_ISSUER]
        elif isinstance(tenant, str) and _TENANT.fullmatch(tenant) and issuer in (
                entra := [f"{self.endpoints.login}/{tenant}/v2.0", f"{_V1_ISSUER}{tenant}/"]):
            keys_url, issuers = f"{self.endpoints.login}/{tenant}/discovery/v2.0/keys", entra
        else:
            raise Unauthorized("unexpected token issuer or tenant")
        key = await self._key(keys_url, kid)
        try:
            claims: dict[str, Any] = jwt.decode(
                token, key.key, algorithms=["RS256"], audience=self.audiences, issuer=issuers, leeway=LEEWAY,
                options={"verify_signature": True, "verify_aud": True, "verify_iss": True, "verify_exp": True,
                         "verify_iat": True})
        except jwt.PyJWTError as error:
            raise Unauthorized(str(error)) from None
        if issuer == BOT_ISSUER:
            claimed = str(claims.get("serviceurl") or "")
            if service_url and claimed.rstrip("/") != service_url.rstrip("/"):
                raise Unauthorized("the token's serviceurl does not match the activity")
        else:
            caller = claims["azp"] if "azp" in claims else claims.get("appid")
            if not isinstance(caller, str) or caller.lower() != AGENT_365_APP:
                raise Unauthorized("the Entra token was not requested by the Agent 365 platform")
        return claims

    async def _key(self, url: str, kid: str) -> Any:
        known = self._keys.get(url, {})
        if kid in known:
            return known[kid]
        wait = self._spend()
        if wait:
            raise Busy(wait)
        reply = await self.web.request("GET", url, timeout=15.0)
        body = reply.json() if reply.ok else None
        if not isinstance(body, dict):
            raise Unauthorized(f"signing keys unavailable (HTTP {reply.status})")
        found: dict[str, Any] = {}
        for entry in body.get("keys") or ():
            if isinstance(entry, dict) and entry.get("kty") == "RSA" and isinstance(entry.get("kid"), str):
                try:
                    found[entry["kid"]] = jwt.PyJWK(entry, algorithm="RS256")
                except jwt.PyJWTError:
                    continue
        self._keys[url] = found
        if len(self._keys) > 100:
            self._keys.pop(next(iter(self._keys)))
        if kid not in found:
            raise Unauthorized("unknown signing key")
        return found[kid]

    def _spend(self) -> int:
        now = self.clock()
        while self._fetches and now - self._fetches[0] >= _WINDOW:
            self._fetches.popleft()
        if len(self._fetches) >= _FETCHES:
            return max(1, int(_WINDOW - (now - self._fetches[0]) + 0.999))
        self._fetches.append(now)
        return 0


class Tokens:
    """The bot's connector token, fetched once and shared until five minutes before it expires."""

    def __init__(self, web: Web, endpoints: Endpoints, tenant: str, client_id: str, secret: Secret, *,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.web = web
        self.url = f"{endpoints.login}/{tenant}/oauth2/v2.0/token"
        self.client_id, self.secret = client_id, secret
        self.clock = clock
        self._cached: tuple[str, float] | None = None
        self._lock: asyncio.Lock | None = None

    def forget(self) -> None:
        self._cached = None

    async def get(self) -> str:
        """The token; `Rejected` when Azure AD refuses the app, `NotSent`/`Lost`/`OSError` otherwise."""
        self._lock = self._lock or asyncio.Lock()
        async with self._lock:
            if self._cached and self._cached[1] > self.clock() + 300:
                return self._cached[0]
            started = self.clock()
            form = {"grant_type": "client_credentials", "client_id": self.client_id,
                    "client_secret": self.secret.reveal(), "scope": BOT_SCOPE}
            reply = await self.web.request("POST", self.url, form=form, timeout=15.0)
            body = reply.json() if isinstance(reply.json(), dict) else {}
            if reply.status in (400, 401, 403):
                raise Rejected(str(body.get("error_description") or body.get("error") or reply.text[:300])
                               .splitlines()[0])
            token = body.get("access_token")
            if not reply.ok or not isinstance(token, str) or not token:
                raise OSError(f"token request failed: HTTP {reply.status}")
            try:
                lifetime = float(body.get("expires_in") or 3600)
            except (TypeError, ValueError):
                lifetime = 3600.0
            self._cached = (token, started + lifetime)
            return token
