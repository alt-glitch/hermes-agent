"""Google OAuth 2.0 for the Chat bot and for the users who let it upload files as them.

The bot (`Grant`, `Tokens`): a service account key (a file path or inline JSON) signs a one-hour RS256
assertion that Google's token endpoint trades for an access token; with no key configured, Application
Default Credentials as `google.auth.default()` found them: gcloud's well-known `authorized_user` file
(`$CLOUDSDK_CONFIG`, else `~/.config/gcloud`), else the metadata server of the Google Cloud machine
(`$GCE_METADATA_HOST`). Tokens are cached until five minutes before they expire. RS256 signing needs
`cryptography` (the `google-chat` extra), imported only when a key is used.

The users (`UserTokens`): Chat's `media.upload` refuses service accounts, so `main` stored each user's
refresh token under the profile home after they ran `/setup-files`: `google_chat_user_tokens/<email>.json`,
and before that one shared `google_chat_user_token.json`. These are google-auth `authorized_user` files;
an expired token is refreshed at the file's `token_uri` and written back owner-only, as `main` did.
"""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import json
import logging
import re
import time
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.fs import Corrupt, read_json, write_secret
from hermes.gateway.adapter import Fatal
from hermes.gateway.platforms.http_client import Lost, NotSent, Web

log = logging.getLogger("hermes.gateway.platforms.google_chat")

BOT_SCOPES = ("https://www.googleapis.com/auth/chat.bot", "https://www.googleapis.com/auth/pubsub")
TOKEN_URI = "https://oauth2.googleapis.com/token"
METADATA = "metadata.google.internal"
EXTRA = "Google Chat needs the 'google-chat' extra to sign with a service account key: " \
        "hermes pm install --extra google-chat"
_JWT_BEARER = "urn:ietf:params:oauth:grant-type:jwt-bearer"
_REFRESH_EARLY = 225.0   # google-auth's refresh threshold (3 min 45 s): a token this close to expiry is stale
_EMAIL_FILE = re.compile(r"[^a-z0-9._@-]+")


class Rejected(Exception):
    """Google's token endpoint refused the credential (revoked key, deleted account, bad signature)."""


class Unusable(Exception):
    """No credential can be built from the configuration; the message says what to fix."""


@dataclass(frozen=True, slots=True)
class ServiceAccount:
    email: str
    key: str = ""
    key_id: str = ""
    token_uri: str = TOKEN_URI


@dataclass(frozen=True, slots=True)
class UserGrant:
    client_id: str
    client_secret: str
    refresh_token: str
    token_uri: str = TOKEN_URI


@dataclass(frozen=True, slots=True)
class Metadata:
    host: str = METADATA


type Grant = ServiceAccount | UserGrant | Metadata


def grant_from(value: str | None, env: Callable[[str], str | None]) -> tuple[Grant, str]:
    """The bot's credential from a service account path or inline JSON, else Application Default
    Credentials; with where it came from, for the log."""
    if value:
        if value.lstrip().startswith("{"):
            try:
                info = json.loads(value)
            except ValueError as error:
                raise Unusable(f"Inline SA JSON is not valid JSON: {error}") from None
            return parse_grant(info), "inline service account JSON"
        found = read_json(value) if Path(value).is_file() else None
        if found is None:
            raise Unusable("Service Account JSON file not found at configured path.")
        if isinstance(found, Corrupt):
            raise Unusable(f"Service Account JSON file is not valid JSON: {found.reason}")
        return parse_grant(found), "service account file"
    config = env("CLOUDSDK_CONFIG") or str(Path(env("HOME") or env("USERPROFILE") or "~") / ".config" / "gcloud")
    well_known = Path(config) / "application_default_credentials.json"
    found = read_json(well_known) if well_known.is_file() else None
    if isinstance(found, dict):
        return parse_grant(found), "Application Default Credentials (gcloud)"
    return Metadata(env("GCE_METADATA_HOST") or METADATA), "Application Default Credentials (metadata server)"


def parse_grant(info: object) -> Grant:
    if not isinstance(info, dict):
        raise Unusable("Service Account JSON must be an object")
    kind = info.get("type")
    if kind == "authorized_user":
        fields = [str(info.get(k) or "") for k in ("client_id", "client_secret", "refresh_token")]
        if not all(fields):
            raise Unusable("The authorized_user credentials lack client_id, client_secret or refresh_token")
        return UserGrant(*fields, token_uri=str(info.get("token_uri") or TOKEN_URI))
    if kind not in (None, "service_account") or not info.get("client_email") or not info.get("private_key"):
        raise Unusable("Service Account JSON must hold client_email and private_key (type service_account)")
    return ServiceAccount(str(info["client_email"]), str(info["private_key"]), str(info.get("private_key_id") or ""),
                          str(info.get("token_uri") or TOKEN_URI))


class Tokens:
    """The bot's access token, fetched once and shared until five minutes before it expires."""

    def __init__(self, web: Web, grant: Grant, *, scopes: tuple[str, ...] = BOT_SCOPES,
                 clock: Callable[[], float] = time.time) -> None:
        self.web = web
        self.grant = grant
        self.scopes = scopes
        self.clock = clock
        self._cached: tuple[str, float] | None = None
        self._lock: asyncio.Lock | None = None

    def forget(self) -> None:
        self._cached = None

    async def get(self) -> str:
        """The token; `Rejected`, `Unusable`, `Fatal` (no `cryptography`), or `NotSent`/`Lost`/`OSError`."""
        self._lock = self._lock or asyncio.Lock()
        async with self._lock:
            if self._cached and self._cached[1] > self.clock() + 300:
                return self._cached[0]
            started = self.clock()
            token, lifetime = await self._fetch()
            self._cached = (token, started + lifetime)
            return token

    async def _fetch(self) -> tuple[str, float]:
        grant = self.grant
        if isinstance(grant, Metadata):
            url = (f"http://{grant.host}/computeMetadata/v1/instance/service-accounts/default/token?"
                   + urllib.parse.urlencode({"scopes": ",".join(self.scopes)}))
            try:
                reply = await self.web.request("GET", url, headers={"Metadata-Flavor": "Google"}, timeout=5.0)
            except (NotSent, Lost) as error:
                raise Unusable("No Service Account credentials configured and Application Default Credentials are "
                               "unavailable. Set GOOGLE_CHAT_SERVICE_ACCOUNT_JSON or run ``gcloud auth "
                               f"application-default login``. ADC error: {error}") from None
            return _answer(reply.status, reply.json(), reply.text)
        if isinstance(grant, UserGrant):
            form = {"grant_type": "refresh_token", "client_id": grant.client_id,
                    "client_secret": grant.client_secret, "refresh_token": grant.refresh_token}
        else:
            form = {"grant_type": _JWT_BEARER, "assertion": assertion(grant, self.scopes, self.clock())}
        reply = await self.web.request("POST", grant.token_uri, form=form, timeout=15.0)
        return _answer(reply.status, reply.json(), reply.text)


def _answer(status: int, body: object, text: str) -> tuple[str, float]:
    found: Mapping[str, Any] = body if isinstance(body, dict) else {}
    if status in (400, 401, 403):
        raise Rejected(str(found.get("error_description") or found.get("error") or text[:300]).splitlines()[0])
    token = found.get("access_token")
    if not 200 <= status < 300 or not isinstance(token, str) or not token:
        raise OSError(f"token request failed: HTTP {status}")
    try:
        return token, float(found.get("expires_in") or 3600)
    except (TypeError, ValueError):
        return token, 3600.0


def assertion(account: ServiceAccount, scopes: tuple[str, ...], now: float) -> str:
    """The RS256-signed JWT a service account trades for a token (RFC 7523)."""
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
    except ModuleNotFoundError:
        raise Fatal(EXTRA) from None
    try:
        key = serialization.load_pem_private_key(account.key.encode(), password=None)
    except (ValueError, TypeError) as error:
        raise Unusable(f"Service Account private_key is not a usable PEM key: {error}") from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise Unusable("Service Account private_key is not an RSA key")
    header = {"alg": "RS256", "typ": "JWT"} | ({"kid": account.key_id} if account.key_id else {})
    issued = int(now)
    claims = {"iss": account.email, "scope": " ".join(scopes), "aud": account.token_uri, "iat": issued,
              "exp": issued + 3600}
    signing = f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(claims).encode())}"
    return f"{signing}.{_b64(key.sign(signing.encode(), padding.PKCS1v15(), hashes.SHA256()))}"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


# --- the users' tokens ---------------------------------------------------------------------------


def token_file(home: Path, email: str | None) -> Path:
    """Where `main` kept *email*'s token (lowercased, unsafe characters as `_`), or the shared one."""
    if not email:
        return home / "google_chat_user_token.json"
    return home / "google_chat_user_tokens" / f"{_EMAIL_FILE.sub('_', email.strip().lower()) or '_unknown_'}.json"


class UserTokens:
    """Access tokens of users who authorized uploads, read from their files and refreshed there."""

    def __init__(self, web: Web, home: Path, *, clock: Callable[[], float] = time.time) -> None:
        self.web = web
        self.home = home
        self.clock = clock
        self._cached: dict[str, tuple[str, float | None]] = {}

    def forget(self, email: str | None) -> None:
        self._cached.pop(email or "", None)

    async def get(self, email: str | None) -> tuple[str, str | None] | None:
        """A usable token of *email*, else of the shared legacy file: (token, whose), or None."""
        for who in ([email] if email else []) + [None]:
            token = await self._one(who)
            if token is not None:
                return token, who
        return None

    async def _one(self, email: str | None) -> str | None:
        cached = self._cached.get(email or "")
        if cached is not None and (cached[1] is None or cached[1] - _REFRESH_EARLY > self.clock()):
            return cached[0]
        path = token_file(self.home, email)
        info = read_json(path) if path.is_file() else None
        if not isinstance(info, dict):
            if isinstance(info, Corrupt):
                log.warning("google_chat: the user token at %s is corrupt", path)
            return None
        expiry = _expiry(info.get("expiry"))
        token = info.get("token")
        if isinstance(token, str) and token and (expiry is None or expiry - _REFRESH_EARLY > self.clock()):
            self._cached[email or ""] = (token, expiry)
            return token
        return await self._refresh(path, info, email)

    async def _refresh(self, path: Path, info: dict[str, Any], email: str | None) -> str | None:
        try:
            grant = parse_grant({**info, "type": "authorized_user"})
            started = self.clock()
            token, lifetime = await Tokens(self.web, grant, clock=self.clock)._fetch()
        except (Rejected, Unusable, NotSent, Lost, OSError) as error:
            log.warning("google_chat: refreshing the user token at %s failed (the user should re-run /setup-files):"
                        " %s", path, error)
            return None
        expiry = started + lifetime
        info = {**info, "token": token, "type": info.get("type") or "authorized_user",
                "expiry": dt.datetime.fromtimestamp(expiry, dt.UTC).replace(tzinfo=None).isoformat() + "Z"}
        try:
            await asyncio.to_thread(write_secret, path, json.dumps(info, indent=2, ensure_ascii=False))
        except OSError as error:
            log.debug("google_chat: could not write the refreshed token to %s: %s", path, error)
        self._cached[email or ""] = (token, expiry)
        return token


def _expiry(value: object) -> float | None:
    """google-auth's `expiry` (naive UTC, `Z`-suffixed) as epoch seconds."""
    if not isinstance(value, str) or not value:
        return None
    try:
        stamp = dt.datetime.strptime(value.rstrip("Z").split(".")[0], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None
    return stamp.replace(tzinfo=dt.UTC).timestamp()
