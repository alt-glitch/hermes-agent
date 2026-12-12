"""The Nous free tier: an anonymous Nous account a first install chats with, no account and no key.

`claim` is "Free, start now" in `hermes setup`: adopt the identity the shared store already holds, else mint one
(`POST /api/anonymous/create` -> an `anon_` credential, shown once) and store it as `providers.nous` with
`auth_method: anonymous` and the welcome-trial stamp, then copy it to the shared store, in that order, so a mint is
never lost. `exchange` turns the credential into a short inference JWT (`POST /api/anonymous/token`); there is no
refresh token. Every refusal is a `Refused` with `main`'s words (`anon_auth.ANON_FAILURE_COPY`): users read "the
Nous service", never guest or anonymous. The service's protocol and words are `main`'s (`hermes_cli/anon_auth.py`).
"""

import dataclasses
import json
import math
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

from hermes.core.endpoint import Endpoint
from hermes.core.units import EpochSeconds, Seconds, seconds
from hermes.model.credentials.login import nous
from hermes.model.credentials.login.flow import Console, Tls, device_instructions, poll_device, reply_json, retry_after
from hermes.model.credentials.oauth import Places, Post, TokenReply, TokenRequest, jwt_claims
from hermes.model.credentials.store import AuthStore

METHOD = "anonymous"
CLIENT_ID = "nas-anonymous"
TIER = "anonymous"
MODEL = "nous/welcome"
CLAIM_FLAG = "welcome_claim"
SECRET_HEADER, SECRET_ENV = "x-anonymous-api-secret", "HERMES_ANON_API_SECRET"
PREVIEW_ENV = "HERMES_PREVIEW_FULL_CONNECTORS"
MINT_TIMEOUT = seconds(5.0)
LABEL = "Nous · free tier"

GATE_CLOSED, GATE_PAUSED, RATE_LIMITED = "anon_gate_closed", "anon_gate_paused", "anon_rate_limited"
POW_REQUIRED, ACCOUNT_LOCKED, CREDENTIAL_DEAD = "anon_pow_required", "anon_account_locked", "anon_credential_dead"
UNREACHABLE, SERVER_ERROR = "anon_unreachable", "anon_server_error"
CHALLENGE_REQUIRED, SIGNIN_REQUIRED = "anon_challenge_required", "anon_signin_required"
TERMINAL = frozenset({GATE_CLOSED, POW_REQUIRED, ACCOUNT_LOCKED, SIGNIN_REQUIRED})
_FREE = "Signing in is free."
COPY: Mapping[str, str] = {
    GATE_CLOSED: f"This version can't be used without a Nous account. {_FREE}",
    GATE_PAUSED: f"Using Hermes without signing in is paused for a moment. {_FREE}",
    RATE_LIMITED: "Lots of people are getting started right now. Try again in {wait}. "
                  "Signing in is free and skips the wait.",
    POW_REQUIRED: "The Nous server asked for a proof of work, but that isn't implemented in your "
                  "Agent yet. Sign in with a Nous account to continue.",
    CHALLENGE_REQUIRED: "Finish the quick check in your browser, then try again.",
    SIGNIN_REQUIRED: "Free guest access isn't available here. Sign in with a Nous account to continue.",
    ACCOUNT_LOCKED: f"This session can't continue without signing in. {_FREE}",
    CREDENTIAL_DEAD: "Your session ended. A new one starts on its own.",
    UNREACHABLE: "The Nous service couldn't be reached. Check your internet connection and try again.",
    SERVER_ERROR: "The Nous service had a hiccup. Try again in a moment.",
}
# (status, the service's `error`) -> code; `None` matches any error for that status, an exact pair wins.
_REFUSALS: Mapping[tuple[int, str | None], str] = {
    (404, "unknown_token"): CREDENTIAL_DEAD, (404, None): GATE_CLOSED,
    (401, "invalid_shared_secret"): GATE_CLOSED, (401, None): CREDENTIAL_DEAD,
    (403, "account_locked"): ACCOUNT_LOCKED, (403, "anonymous_accounts_disabled"): GATE_PAUSED,
    (403, "circuit_open"): GATE_PAUSED, (428, None): POW_REQUIRED, (429, None): RATE_LIMITED,
    (503, "temporarily_disabled"): GATE_PAUSED,
}
# The token exchange's own verdicts, over the table (a browser check; a refusal without an account).
_EXCHANGE_REFUSALS: Mapping[tuple[int, str | None], str] = {
    (428, "challenge_required"): CHALLENGE_REQUIRED, (428, "pow_"): POW_REQUIRED, (428, None): SIGNIN_REQUIRED,
    (403, "signin_required"): SIGNIN_REQUIRED, (403, "access_denied"): SIGNIN_REQUIRED,
}


class Refused(Exception):
    """The free tier could not be set up or used: `code` is one of the codes above, the message `main`'s words."""

    def __init__(self, code: str, retry_after: Seconds | None = None, message: str = "") -> None:
        super().__init__(message or words(code, retry_after))
        self.code, self.retry_after = code, retry_after

    @property
    def retryable(self) -> bool:
        return self.code not in TERMINAL


def friendly_wait(wait: float) -> str:
    """A spoken duration: "a few seconds", "about a minute", "about 5 minutes", "about an hour"."""
    s = max(0.0, wait)
    if s <= 15:
        return "a few seconds"
    if s < 90:
        return "about a minute"
    if s < 3600:
        return f"about {round(s / 60)} minutes"
    hours = round(s / 3600)
    return "about an hour" if hours <= 1 else f"about {hours} hours"


def words(code: str, retry_after: Seconds | None = None) -> str:
    return (COPY.get(code) or COPY[SERVER_ERROR]).format(wait=friendly_wait(retry_after or 60.0))


@dataclass(frozen=True, slots=True)
class Client:
    """Who asks, as the service sorts honest clients (`main`'s `anon_challenge.client_info`): never proof."""

    version: str
    surface: str = "cli"   # "desktop" for the desktop's backend, "gateway" for the messaging gateway's
    machine: str = "unknown"

    @classmethod
    def installed(cls, surface: str) -> Client:
        from importlib.metadata import PackageNotFoundError, version

        try:
            release = version("hermes-agent")
        except PackageNotFoundError:
            release = "dev"
        return cls(release, surface if surface in {"cli", "desktop"} else "gateway")

    def agent(self) -> str:
        return f"hermes-agent/{self.version} ({self.surface}; {sys.platform}; {self.machine})"

    def info(self) -> dict[str, object]:
        return {"name": "hermes-agent", "version": self.version, "surface": self.surface, "platform": sys.platform,
                "capabilities": ["browser-v1"]}


def is_guest(state: Mapping[str, object] | None) -> bool:
    return state is not None and state.get("auth_method") == METHOD


def guest_allowed(config: Mapping[str, object]) -> bool:
    """`nous.guest` (default true) has not switched the free tier off."""
    section = config.get("nous")
    return not isinstance(section, Mapping) or bool(section.get("guest", True))


def free_inference_active(state: Mapping[str, object] | None, config: Mapping[str, object]) -> bool:
    """The free tier carries inference: a guest that claimed the welcome trial, guests still allowed."""
    return is_guest(state) and state is not None and state.get(CLAIM_FLAG) is True and guest_allowed(config)


# The wire ---------------------------------------------------------------------------------------


def _headers(client: Client, environ: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    secret = (environ.get(SECRET_ENV) or "").strip()
    return (("content-type", "application/json"), ("user-agent", client.agent()),
            *(((SECRET_HEADER, secret),) if secret else ()))


def _post(post: Post, url: str, body: Mapping[str, object], client: Client, environ: Mapping[str, str],
          timeout: Seconds) -> TokenReply:
    try:
        return post(TokenRequest(url, _headers(client, environ), json.dumps(body).encode(), timeout))
    except OSError as error:  # refused, no route, timed out, TLS: the service was not reached
        raise Refused(UNREACHABLE) from error


def _verdict(reply: TokenReply, overrides: Mapping[tuple[int, str | None], str] = MappingProxyType({})
             ) -> dict[str, object]:
    """The body of an answer the service gave, or the `Refused` its status and `error` mean."""
    body = reply_json(reply)
    payload: dict[str, object] = body if isinstance(body, dict) else {}
    if reply.status in (200, 201):
        return payload
    error = str(payload.get("error") or "")
    error = "pow_" if error.startswith("pow_") else error
    code = (overrides.get((reply.status, error)) or overrides.get((reply.status, None))
            or _REFUSALS.get((reply.status, error)) or _REFUSALS.get((reply.status, None))
            or (POW_REQUIRED if error == "pow_" else SERVER_ERROR))
    wait = retry_after(reply)
    message = str(payload.get("message") or "") if code == SIGNIN_REQUIRED else ""
    raise Refused(code, None if wait is None else seconds(wait), message)


def portal(state: Mapping[str, object], environ: Mapping[str, str]) -> str:
    """Only send a guest credential to a Portal origin, with HTTP confined to loopback."""
    origin = nous.portal_of(state, environ)
    parsed = urlsplit(origin)
    local = parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1", "localhost"}
    if (parsed.username is not None or not parsed.hostname or parsed.path.rstrip("/") or parsed.query or parsed.fragment
            or (parsed.scheme != "https" and not local)):
        raise ValueError("The Nous Portal origin is invalid.")
    if is_guest(state):
        # The profile holding a borrowed claim can set its own Portal variables.
        # It cannot use them to move an existing claim between account services.
        issued = state.get("portal_base_url") or nous.PORTAL
        if not isinstance(issued, str) or Endpoint.parse(issued).origin != Endpoint.parse(origin).origin:
            raise ValueError("The Nous Portal origin changed.")
    return origin


def mint_body(environ: Mapping[str, str]) -> dict[str, object]:
    raw = (environ.get(PREVIEW_ENV) or "").strip()
    return {"preview_full_connectors": raw in ("1", "true")} if raw in ("1", "true", "0", "false") else {}


def mint(post: Post, portal: str, client: Client, environ: Mapping[str, str],
         timeout: Seconds = MINT_TIMEOUT) -> dict[str, object]:
    """`POST /api/anonymous/create` -> `{user_id, org_id, token, idle_ttl_days}`; the token is shown once."""
    reply = _post(post, f"{portal.rstrip('/')}/api/anonymous/create", mint_body(environ), client, environ, timeout)
    payload = _verdict(reply)
    token = payload.get("token")
    if not isinstance(token, str) or not token.startswith("anon_"):
        raise Refused(SERVER_ERROR)
    return payload


def exchange(post: Post, portal: str, anon_token: str, client: Client, environ: Mapping[str, str], *,
             purpose: str = "inference", timeout: Seconds = MINT_TIMEOUT) -> dict[str, object]:
    """`POST /api/anonymous/token {token, client, purpose}` -> `{access_token, expires_in, inference_base_url}`."""
    body = {"token": anon_token, "client": client.info(), "purpose": purpose}
    payload = _verdict(_post(post, f"{portal.rstrip('/')}/api/anonymous/token", body, client, environ, timeout),
                       _EXCHANGE_REFUSALS)
    if not isinstance(payload.get("access_token"), str) or not payload["access_token"]:
        raise Refused(SERVER_ERROR)
    return payload


def apply_exchange(state: dict[str, object], exchanged: Mapping[str, object], environ: Mapping[str, str],
                   now: EpochSeconds) -> None:
    """A fresh exchange written into a guest's state: its token, expiry and route (the welcome host, never the
    paid one), as `main`'s `apply_exchange_to_state` writes them; a connectors-only token goes beside it."""
    token = str(exchanged["access_token"])
    claims = jwt_claims(token)
    deadline = nous.jwt_deadline(token, nous.iso(now))
    ttl = nous._ttl(exchanged.get("expires_in")) or 900
    expires_at = deadline if deadline is not None else nous.later(now, ttl)
    scopes = nous.scopes(claims.get("scope")) | nous.scopes(claims.get("scp"))
    if scopes and nous.INVOKE not in scopes:
        state["connectors_token"] = {"access_token": token, "expires_at": nous.iso(expires_at)}
        return
    scope = claims.get("scope") or claims.get("scp") or state.get("scope")
    state.update(access_token=token, token_type="Bearer",
                 scope=" ".join(map(str, scope)) if isinstance(scope, list | tuple) else scope,
                 obtained_at=nous.iso(now), expires_at=nous.iso(expires_at),
                 expires_in=max(0, math.floor(expires_at - now)), account_tier=str(claims.get("account_tier") or TIER))
    state["inference_base_url"] = nous.inference_url(exchanged.get("inference_base_url"), environ) or nous.WELCOME
    for key in ("user_id", "org_id"):
        if exchanged.get(key):
            state[key] = exchanged[key]
    state.pop("refresh_token", None)


# Claiming ---------------------------------------------------------------------------------------


def claim(store: AuthStore, places: Places, post: Post, client: Client, *, now: EpochSeconds,
          welcome_claim: bool = True, timeout: Seconds = MINT_TIMEOUT) -> dict[str, object]:
    """This profile's Nous identity, minting a guest only when neither the profile nor the shared store holds
    one (`main`'s `_reconcile_and_provision`). A shared identity that is not the profile's is adopted (a guest
    never replaces the profile's account). Raises `Refused`."""
    environ = places.environ
    held = store.read().provider_state("nous")
    profile = dict(held) if held is not None else None
    shared = nous.read_shared(places)
    kept = profile is not None and not is_guest(profile) and is_guest(shared)
    if shared and not kept and _identity(shared) != _identity(profile):
        state = {k: v for k, v in shared.items() if k != "renewal"}  # `main` keeps the copy's own stamps
        _store(store, state, active=not is_guest(state))
        return state
    if profile is not None:
        if not shared:
            nous.write_shared(profile, places, now)
        return profile
    origin = portal({}, environ)
    minted = mint(post, origin, client, environ, timeout)
    state: dict[str, object] = {
        "auth_method": METHOD, "account_tier": TIER, "anon_token": minted["token"], "client_id": CLIENT_ID,
        "portal_base_url": origin, "user_id": minted.get("user_id"), "org_id": minted.get("org_id"),
        "idle_ttl_days": minted.get("idle_ttl_days"), CLAIM_FLAG: welcome_claim,
    }
    _store(store, state, active=False)
    nous.write_shared(state, places, now)
    return state


def _identity(state: Mapping[str, object] | None) -> object:
    """Which identity a state is: a guest's `anon_` credential, an account's refresh token."""
    if state is None:
        return None
    return state.get("anon_token") if is_guest(state) else state.get("refresh_token")


def _store(store: AuthStore, state: Mapping[str, object], *, active: bool) -> None:
    def change(document: dict[str, Any]) -> None:
        document.setdefault("providers", {})["nous"] = dict(state)
        if active:
            document["active_provider"] = "nous"

    store.transact(change)


# Leaving the free tier: `hermes auth upgrade` -----------------------------------------------------

UPGRADE_START = "Sign in with a Nous account to unlock more models and tools."
ALREADY_SIGNED_IN = "Already signed in."
DO_NOT_SHARE = "Do not share this code."
WAITING = "Waiting for sign-in..."
TIMED_OUT = "That sign-in link has expired. Start again whenever you're ready."
NOT_COMPLETED = "Sign-in didn't finish. Try again whenever you're ready."
CANCELLED = "\nSign-in cancelled."
UPGRADED_METHOD = "oauth_device_code"


def signed_in_account(state: Mapping[str, object] | None, now: EpochSeconds) -> bool:
    """A named Nous account still signed in (`main`'s `holds_signed_in_account`): not a guest, not quarantined
    after a refused grant, and its grant not inside the expiry warning."""
    from hermes.model.credentials.signin import grant_expiring

    if not state or is_guest(state):
        return False
    error = state.get("last_auth_error")
    quarantined = (isinstance(error, Mapping) and bool(error.get("relogin_required"))
                   and not (state.get("access_token") or state.get("refresh_token")))
    return not quarantined and not grant_expiring(state, now)


@dataclass(frozen=True, slots=True)
class Upgraded:
    """The account the free tier (or nothing) became: its login state, and the email its token names."""

    state: dict[str, object]
    email: str


def upgrade(console: Console, post: Post, *, timeout: Seconds, open_browser: bool,
            previous: Mapping[str, object] | None = None) -> Upgraded:
    """The Nous device sign-in as `hermes auth upgrade` runs it (`main`'s `run_sign_in`): its own words, the
    device's own poll interval, the account's state settled as a login, not stored. Raises `nous.SignInCopy`,
    `nous.CodeExpired`, `LoginFailed`, `OSError`."""
    env = console.environ
    origin = portal(previous or {}, env)
    scope = nous.install_scope(nous.INVOKE, env)
    try:
        data = nous._device_code(console, post, origin, nous.CLIENT_ID, scope, timeout)
    finally:
        console.say(UPGRADE_START)  # `main` says it with the code, or before the failure to get one
    expires_in, interval = int(data["expires_in"]), int(data.get("interval") or 5)
    device_instructions(console, str(data["verification_uri_complete"]), str(data["user_code"]),
                             open_browser=open_browser, swallow=True, expires_in=seconds(max(1, expires_in)))
    console.say(f"  {DO_NOT_SHARE}")
    console.say(WAITING)
    poll = nous._poll(origin, nous.CLIENT_ID, str(data["device_code"]), data, timeout)
    token = poll_device(console, post, dataclasses.replace(poll, interval=seconds(max(1, interval))))
    now = console.now()
    ttl = nous._ttl(token.get("expires_in", 0))
    state: dict[str, object] = {
        "portal_base_url": origin, "client_id": nous.CLIENT_ID,
        "inference_base_url": nous.inference_url(nous._base(token.get("inference_base_url")), env) or nous.INFERENCE,
        "scope": token.get("scope") or scope, "token_type": token.get("token_type", "Bearer"),
        "access_token": token["access_token"], "refresh_token": token.get("refresh_token"),
        "obtained_at": nous.iso(now), "expires_at": nous.iso(nous.later(now, ttl)), "expires_in": ttl,
        "grant_obtained_at": nous.iso(now), "refresh_expires_at": nous.refresh_horizon(token, now),
        "tls": Tls().block(),
    }
    settled = {**nous.settle(state, post, timeout, now), "auth_method": UPGRADED_METHOD}
    email = str(jwt_claims(str(settled.get("access_token") or "")).get("email") or "").strip()
    return Upgraded(settled, email)
