"""Nous Portal: the device-code sign-in, its refresh, and the copy of the login other profiles share.

The Portal's access token is the inference credential itself (a JWT with `inference:invoke`), so
there is no separate key to mint: the login's `agent_key` fields name the same token and its
deadline. A refresh sends the refresh token in the `x-nous-refresh-token` header and, for an install
login that lacks it, asks for `cloud_agents:manage` too (a Portal that will not widen the scope says
`invalid_scope` without spending the token, and the refresh is sent again without it).

The shared store (`<root>/shared/nous_auth.json`, or `HERMES_SHARED_AUTH_DIR`) is `main`'s copy of
the login for other profiles to import; it is written at sign-in and after each refresh so a profile
that imports it never holds a spent refresh token, and removed when the login dies or is logged out.
"""

import json
import os
import stat
import time
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlsplit

from hermes.core.config.env import EnvFile
from hermes.core.endpoint import Endpoint
from hermes.core.fs import write_secret
from hermes.core.home import account_home
from hermes.core.paths import expand_user
from hermes.core.profiles.ownership import marker
from hermes.core.secret import Secret
from hermes.core.units import EpochSeconds, Seconds, UnitError, epoch_seconds, seconds
from hermes.model.credentials.login.flow import (
    DEVICE_GRANT,
    Console,
    DevicePoll,
    LoginFailed,
    Tls,
    device_instructions,
    form,
    poll_device,
    reply_json,
    retry_after,
    status_text,
)
from hermes.model.credentials.oauth import (
    Places,
    Post,
    RefreshSpec,
    Refused,
    TokenReply,
    TokenRequest,
    Tokens,
    jwt_claims,
    read_file,
)
from hermes.model.credentials.store import AuthStore, epoch

PORTAL = "https://portal.nousresearch.com"
INFERENCE = "https://inference-api.nousresearch.com/v1"
WELCOME = "https://welcome-api.nousresearch.com/v1"
CLIENT_ID = "hermes-cli"
INVOKE, CLOUD = "inference:invoke", "cloud_agents:manage"
BILLING = "billing:manage"  # Remote Spending: buy credits, change the plan (main NOUS_BILLING_MANAGE_SCOPE)
INFERENCE_HOSTS = frozenset({"inference-api.nousresearch.com", "welcome-api.nousresearch.com"})
SKEW = 120
DEAD_CODES = frozenset({"invalid_grant", "invalid_token", "refresh_token_reused"})
SPENT = (
    "expires_at",
    "expires_in",
    "obtained_at",
    "agent_key",
    "agent_key_id",
    "agent_key_expires_at",
    "agent_key_expires_in",
    "agent_key_reused",
    "agent_key_obtained_at",
)
SHARED_KEYS = (
    "grant_obtained_at",
    "refresh_expires_at",
    "auth_method",
    "account_tier",
    "anon_token",
    "user_id",
    "org_id",
    "connectors_token",
    "welcome_claim",
)
REUSED = (
    "Nous Portal detected refresh-token reuse and revoked this session.\n"
    "This usually means an external process (monitoring script, custom self-heal hook, or another Hermes "
    "install sharing ~/.hermes/auth.json) called POST /api/oauth/token with Hermes's refresh token without "
    "persisting the rotated token back.\n"
    "Nous refresh tokens are single-use — only Hermes may call the refresh endpoint. For health checks, use "
    "`hermes auth status` instead.\nRe-authenticate with: hermes auth add nous"
)


def iso(at: EpochSeconds) -> str:
    return datetime.fromtimestamp(at, UTC).isoformat()


def later(now: EpochSeconds, wait: float) -> EpochSeconds:
    """*now* plus *wait* seconds (a lifetime the server reported)."""
    return epoch_seconds(now + wait)


def scopes(raw: object) -> set[str]:
    if isinstance(raw, str):
        return {p for p in raw.replace(",", " ").split() if p.strip()}
    if isinstance(raw, list | tuple | set | frozenset):
        return set().union(*(scopes(item) for item in raw if isinstance(item, str))) if raw else set()
    return set()


def cloud_machine(environ: Mapping[str, str]) -> bool:
    """A Hermes Cloud machine never asks for the Cloud scope (it would hold its teammates' machines)."""
    hosted = (environ.get("HERMES_HOSTING") or "").strip().lower() == "nous_cloud"
    client = (environ.get("HERMES_DASHBOARD_OAUTH_CLIENT_ID") or "").strip()
    return hosted or (client.startswith("agent:") and bool(client[6:].strip()))


def install_scope(base: Any, environ: Mapping[str, str]) -> str:
    parts = base.split() if isinstance(base, str) and base.strip() else [INVOKE]
    parts = [p for p in parts if p != CLOUD] + ([] if cloud_machine(environ) else [CLOUD])
    return " ".join(dict.fromkeys(parts))


def refresh_scope(granted: Any, environ: Mapping[str, str]) -> str | None:
    if cloud_machine(environ) or CLOUD in scopes(granted):
        return None
    return install_scope(granted, environ)


def jwt_deadline(token: str, obtained_at: Any) -> EpochSeconds | None:
    """When the token stops working on this machine's clock: arrival plus issued lifetime when known."""
    claims = jwt_claims(token)
    exp, iat = claims.get("exp"), claims.get("iat")
    if not isinstance(exp, int | float):
        return None
    received = epoch(obtained_at) if isinstance(obtained_at, str) else None
    try:
        if isinstance(iat, int | float) and received is not None and exp > iat:
            return epoch_seconds(received + (float(exp) - float(iat)))
        return epoch_seconds(float(exp))
    except UnitError:
        return None  # a deadline past 2103 (or before 1970) is not one this clock can name


def invoke_deadline(state: Mapping[str, Any]) -> float:
    """When the login's access token stops being a usable inference JWT; 0 when it is not one now (not
    a JWT, or without `inference:invoke`): `main` refreshes such a login before sending it, and a login
    with nothing to refresh it with is signed out (`_nous_invoke_jwt_status`)."""
    token = str(state.get("access_token") or "")
    claims = jwt_claims(token)
    if not claims or INVOKE not in scopes(state.get("scope")) | scopes(claims.get("scope")) | scopes(claims.get("scp")):
        return 0.0
    deadline = jwt_deadline(token, state.get("obtained_at"))
    return deadline if deadline is not None else (epoch(state.get("expires_at")) or 0.0)


def invoke_problem(token: str, state: Mapping[str, object], now: EpochSeconds) -> str | None:
    """None when *token* is a usable inference JWT for two more minutes, else why not."""
    claims = jwt_claims(token)
    if not claims:
        return "access_token_not_jwt"
    if INVOKE not in scopes(state.get("scope")) | scopes(claims.get("scope")) | scopes(claims.get("scp")):
        return "missing_inference_invoke_scope"
    deadline = jwt_deadline(token, state.get("obtained_at"))
    if deadline is not None:
        return "invoke_jwt_expiring" if deadline <= now + SKEW else None
    expires = epoch(state.get("expires_at"))
    return "invoke_jwt_expiry_unknown_or_expiring" if expires is None or expires <= now + SKEW else None


def with_agent_key(state: dict[str, Any], now: EpochSeconds) -> dict[str, Any]:
    """Name the access token as the inference key, with its deadline."""
    access = state.get("access_token")
    if not isinstance(access, str) or not access.strip():
        return state
    reuse = state.get("agent_key") == access and isinstance(state.get("agent_key_obtained_at"), str)
    obtained = state.get("agent_key_obtained_at") if reuse else (state.get("obtained_at") or iso(now))
    deadline = jwt_deadline(access, state.get("obtained_at"))
    expires_at = (
        iso(deadline)
        if deadline is not None
        else (state.get("expires_at") if isinstance(state.get("expires_at"), str) else None)
    )
    until = epoch(expires_at)
    left = max(0, int(until - now)) if until is not None else _ttl(state.get("expires_in"))
    if expires_at:
        state.update(expires_at=expires_at, expires_in=left)
    state.update(
        agent_key=access,
        agent_key_id=None,
        agent_key_expires_at=expires_at,
        agent_key_expires_in=left,
        agent_key_reused=False,
        agent_key_obtained_at=obtained,
    )
    return state


def _ttl(value: Any) -> int:
    try:
        return max(0, int(value))
    except TypeError, ValueError:
        return 0


def inference_url(raw: object, environ: Mapping[str, str]) -> str | None:
    """A Portal-named inference URL, only if https and a Nous host (or the host the user set)."""
    cleaned = raw.strip() if isinstance(raw, str) else ""
    parsed = urlparse(cleaned) if cleaned else None
    if parsed is None or parsed.scheme != "https":
        return None
    override = (environ.get("NOUS_INFERENCE_BASE_URL") or "").strip()
    allowed = parsed.hostname in INFERENCE_HOSTS or bool(
        parsed.hostname and override and urlparse(override).hostname == parsed.hostname
    )
    return cleaned.rstrip("/") if allowed else None


def refresh_horizon(payload: Mapping[str, Any], now: EpochSeconds) -> str | None:
    reported = payload.get("refresh_token_expires_in")
    if reported is None or isinstance(reported, bool):
        return None
    ttl = _ttl(reported)
    return iso(later(now, ttl)) if 0 < ttl <= 10 * 366 * 86400 else None


# Refresh --------------------------------------------------------------------------------------


def portal_of(home: Mapping[str, Any], environ: Mapping[str, str]) -> str:
    override = (environ.get("HERMES_PORTAL_BASE_URL") or environ.get("NOUS_PORTAL_BASE_URL") or "").strip()
    if override:
        return override.rstrip("/")
    stored = str(home.get("portal_base_url") or "").strip().rstrip("/")
    parsed = urlparse(stored)
    local = parsed.hostname in ("localhost", "127.0.0.1")
    ok = parsed.hostname in ("portal.nousresearch.com", "localhost", "127.0.0.1") and (
        parsed.scheme == "https" or (parsed.scheme == "http" and local)
    )
    return stored if ok else PORTAL


def owner_env(path: Path) -> EnvFile:
    """Read only the owner's own regular settings file, before borrowing a login."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return EnvFile.parse(b"")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Cannot verify the default profile's login settings.")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        if not os.path.samestat(info, os.fstat(source.fileno())):
            raise ValueError("The default profile's login settings changed. Try again.")
        settings = EnvFile.parse(source.read())
        current = path.lstat()
        if (not os.path.samestat(info, current) or current.st_nlink != 1 or current.st_size != info.st_size
                or current.st_mtime_ns != info.st_mtime_ns or current.st_ctime_ns != info.st_ctime_ns):
            raise ValueError("The default profile's login settings changed. Try again.")
        return settings


def _issuer(home: Mapping[str, object]) -> str:
    """Only a stored issuer can name a non-default Portal for a borrowed grant."""
    raw = home.get("portal_base_url") or PORTAL
    if not isinstance(raw, str):
        raise ValueError("Invalid Nous issuer.")
    endpoint = Endpoint.parse(raw)
    parts = urlsplit(raw)
    local = endpoint.scheme == "http" and endpoint.host in ("127.0.0.1", "localhost", "::1")
    if (parts.username is not None or parts.path.rstrip("/") or parts.query or parts.fragment
            or not endpoint.port or (endpoint.scheme != "https" and not local)):
        raise ValueError("Invalid Nous issuer.")
    return endpoint.url


def _for_owner(spec: RefreshSpec, root: Path, places: Places) -> tuple[RefreshSpec, Places]:
    """The owner's own environment decides its places; the caller's *places* do not carry over."""
    if marker(root):
        raise ValueError("The login owner runs elsewhere.")
    env = owner_env(root / ".env")
    local = env.local_values()
    if "HERMES_SHARED_AUTH_DIR" in env.raw.keys() - local.keys():
        raise ValueError("Cannot verify the shared login directory.")
    owner = Places(root, account_home(local), local)
    if not shared_path(owner).is_absolute():
        raise ValueError("The shared login directory is relative to the caller.")
    inference = spec.read is read_reply   # ACCESS_SPEC's renewal stays one for the owner too
    reader = partial(read_reply, owner=local, inference=inference)
    return replace(spec, build=partial(refresh_requests, owner=local), read=reader), owner


def refresh_requests(
    spec: RefreshSpec, home: Mapping[str, Any], refresh_token: str, user_agent: str, timeout: Seconds, post: Post,
    *, owner: Mapping[str, str] | None = None,
) -> tuple[TokenRequest, ...]:
    environ = dict(os.environ) if owner is None else owner
    origin = portal_of(home, environ) if owner is None else _issuer(home)
    url = f"{origin}/api/oauth/token"
    base = {"grant_type": "refresh_token", "client_id": str(home.get("client_id") or CLIENT_ID)}
    header = {"x-nous-refresh-token": refresh_token}
    scope = refresh_scope(home.get("scope"), environ)
    plain = form(url, base, timeout, headers=header)
    return (form(url, {**base, "scope": scope}, timeout, headers=header), plain) if scope else (plain,)


def read_reply(spec: RefreshSpec, reply: TokenReply, *, owner: Mapping[str, str] | None = None,
               inference: bool = True) -> Tokens | Refused:
    body = reply_json(reply)
    if reply.status == 400 and isinstance(body, dict) and body.get("error") == "invalid_scope":
        return Refused("invalid_scope", "The Portal would not widen the scope.", False, try_next=True)
    if reply.status == 200:
        if not isinstance(body, dict) or "access_token" not in body:
            return Refused("invalid_token", "Refresh response missing access_token", True)
        return Tokens(
            str(body["access_token"]),
            str(body.get("refresh_token") or ""),
            refreshed_fields(body, epoch_seconds(time.time()), dict(os.environ) if owner is None else owner,
                             inference=inference),
        )
    if 500 <= reply.status <= 599:
        return Refused(
            "temporarily_unavailable", f"Nous Portal is temporarily unavailable (HTTP {reply.status}).", False
        )
    mitigated = reply.header("x-vercel-mitigated") if reply.status in (403, 429) else ""
    if mitigated:
        return Refused(
            "upstream_blocked",
            f"Nous Portal's edge firewall challenged the token refresh (HTTP "
            f"{reply.status}, x-vercel-mitigated={mitigated}). Credentials kept; try again shortly.",
            False,
            retry_after(reply),
        )
    if reply.status == 429:
        return Refused(
            "model_rate_limited",
            "Nous Portal rate-limited the token refresh (HTTP 429). Credentials kept; try again shortly.",
            False,
            retry_after(reply),
        )
    payload = body if isinstance(body, dict) else {}
    code = payload.get("error")
    code = code if isinstance(code, str) else None  # a non-OAuth error body names no grant verdict
    code = "invalid_grant" if code is None and reply.status in (401, 403) else code
    description = str(payload.get("error_description") or "Refresh token exchange failed")
    if code == "refresh_token_reused" or "reuse" in description.lower():
        # `main` keeps the Portal's own code (an `invalid_grant` that says "reused" stays one).
        return Refused(code or "refresh_token_reused", REUSED, True)
    return Refused(str(code or "refresh_failed"), description, code in DEAD_CODES)


def refreshed_fields(payload: Mapping[str, Any], now: EpochSeconds, environ: Mapping[str, str], *,
                     inference: bool = True) -> dict[str, Any]:
    """What a refresh writes beside the pair, in `main`'s shape. *inference* False: a renewal for the account
    (`main`'s `resolve_nous_access_token`: Portal reads, billing, managed tools), which names no inference key
    and keeps the lifetime the Portal stated; the inference refresh names the new token the agent key."""
    ttl = _ttl(payload.get("expires_in"))
    fields: dict[str, Any] = {
        "token_type": payload.get("token_type") or "Bearer",
        "inference_base_url": inference_url(payload.get("inference_base_url"), environ) or INFERENCE,
        "obtained_at": iso(now),
        "expires_in": ttl,
        "expires_at": iso(later(now, ttl)),
    }
    if payload.get("scope"):
        fields["scope"] = payload["scope"]
    if horizon := refresh_horizon(payload, now):
        fields["refresh_expires_at"] = horizon
    if not inference:
        return fields
    state = with_agent_key({**fields, "access_token": str(payload["access_token"])}, now)
    state.pop("access_token")
    return state


# Sign-in --------------------------------------------------------------------------------------


def _device_code(
    console: Console, post: Post, portal: str, client_id: str, scope: str, timeout: Seconds
) -> dict[str, Any]:
    url = f"{portal}/api/oauth/device/code"
    reply = post(form(url, {"client_id": client_id, **({"scope": scope} if scope else {})}, timeout))
    if reply.status >= 400:
        raise StatusError(status_text(reply, url))
    data = reply_json(reply)
    data = data if isinstance(data, dict) else {}
    fields = ("device_code", "user_code", "verification_uri", "verification_uri_complete", "expires_in", "interval")
    missing = [f for f in fields if f not in data]
    if missing:
        raise ValueError(f"Device code response missing fields: {', '.join(missing)}")
    return data


class StatusError(OSError):
    """The Portal answered with an HTTP error status where a body was expected."""


class SignInCopy(Exception):
    """A refusal whose text is already what the user reads (the Portal said no, the code ran out);
    `code` is the Portal's (`access_denied`, `expired_token`, ...)."""

    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = code


class CodeExpired(TimeoutError):
    """The device code ran out before the user approved it."""


COPY = {
    "expired_token": "The sign-in code expired before it was approved in the browser. Run `{retry}` to get a new code.",
    "access_denied": "Sign-in was declined in the browser. Run `{retry}` to try again, or `hermes model` to pick a "
    "different provider.",
    "invalid_grant": "The sign-in code was not accepted by the server. Run `{retry}` to get a new code.",
    "invalid_client": "The server did not recognize this copy of Hermes. Run `hermes update`, then `{retry}` again.",
}


def refusal(code: str, description: str, retry: str = "hermes portal") -> SignInCopy:
    lead = COPY.get(code, "").format(retry=retry) or (
        f"Sign-in did not complete: {description or 'the server rejected the request'}. Run `{retry}` to try again."
    )
    details = f"{code}: {description}" if code else description
    return SignInCopy(f"{lead}\n  Details: {details}" if details else lead, code)


def _expired_text(portal: str) -> str:
    return (
        "Timed out waiting for device authorization.\n"
        "  Portal sign-in is required before the device code can be approved.\n"
        "  If the browser showed a CAPTCHA / 'You did not pass CAPTCHA' error,\n"
        "  finish signing in at the Portal in a normal browser tab, then retry:\n"
        "    hermes portal\n"
        f"  Portal login: {portal}/login"
    )


def sign_in(
    console: Console,
    post: Post,
    *,
    portal_url: str,
    inference: str,
    client_id: str,
    scope: str,
    open_browser: bool,
    timeout: Seconds,
    tls: Tls,
) -> dict[str, Any]:
    """Run the device flow and return the login's state (`providers.nous`) without storing it. Each of
    *portal_url*, *inference*, *client_id* and *scope* is "" for the default."""
    env = console.environ
    portal = (portal_url or env.get("HERMES_PORTAL_BASE_URL") or env.get("NOUS_PORTAL_BASE_URL") or PORTAL).rstrip("/")
    requested = (inference or env.get("NOUS_INFERENCE_BASE_URL") or INFERENCE).rstrip("/")
    client_id = client_id or CLIENT_ID
    scope = scope or install_scope(INVOKE, env)
    console.say("Starting Hermes login via Nous Portal...")
    console.say(f"Portal: {portal}")
    if tls.insecure:
        console.say("TLS verification: disabled (--insecure)")
    elif tls.ca_bundle:
        console.say(f"TLS verification: custom CA bundle ({tls.ca_bundle})")
    data = _device_code(console, post, portal, client_id, scope, timeout)
    device_instructions(
        console,
        str(data["verification_uri_complete"]),
        str(data["user_code"]),
        open_browser=open_browser and not console.remote,
        dash="—",
        expires_in=seconds(float(data.get("expires_in") or 0)) or None,
    )
    console.say("Waiting for approval (polling every 1s)...")
    token = poll_device(console, post, _poll(portal, client_id, str(data["device_code"]), data, timeout))
    now = console.now()
    ttl = _ttl(token.get("expires_in", 0))
    resolved = inference_url(_base(token.get("inference_base_url")), env) or requested
    if resolved != requested:
        console.say(f"Using portal-provided inference URL: {resolved}")
    state: dict[str, Any] = {
        "portal_base_url": portal,
        "inference_base_url": resolved,
        "client_id": client_id,
        "scope": token.get("scope") or scope,
        "token_type": token.get("token_type", "Bearer"),
        "access_token": token["access_token"],
        "refresh_token": token.get("refresh_token"),
        "obtained_at": iso(now),
        "expires_at": iso(later(now, ttl)),
        "expires_in": ttl,
        "tls": tls.block(),
        "grant_obtained_at": iso(now),
        "refresh_expires_at": refresh_horizon(token, now),
    }
    return settle(state, post, timeout, now)


def _base(value: Any) -> str | None:
    cleaned = value.strip().rstrip("/") if isinstance(value, str) else ""
    return cleaned or None


def _poll(portal: str, client_id: str, device_code: str, data: Mapping[str, Any], timeout: Seconds) -> DevicePoll:
    def success(payload: dict[str, Any]) -> None:
        if "access_token" not in payload:
            raise ValueError("Token response did not include access_token")

    url = f"{portal}/api/oauth/token"
    return DevicePoll(
        request=lambda: form(
            url, {"grant_type": DEVICE_GRANT, "client_id": client_id, "device_code": device_code}, timeout
        ),
        expires_in=seconds(int(data["expires_in"])),
        interval=seconds(max(1, min(int(data["interval"]), 1))),
        success=success,
        error=lambda _reply, payload: refusal(
            str(payload.get("error", "") or ""), str(payload.get("error_description") or "Unknown authentication error")
        ),
        non_json=lambda reply: StatusError(status_text(reply, url)),
        timeout=lambda: CodeExpired(_expired_text(portal)),
    )


def settle(src: Mapping[str, Any], post: Post, timeout: Seconds, now: EpochSeconds) -> dict[str, Any]:
    """The state with its defaults filled and its inference key named; refreshed first only when the
    access token is not a usable inference JWT."""
    held_tls = src.get("tls")
    tls: Mapping[str, Any] = held_tls if isinstance(held_tls, Mapping) else {}
    state: dict[str, Any] = {
        "access_token": src.get("access_token", ""),
        "refresh_token": src.get("refresh_token", ""),
        "client_id": src.get("client_id") or CLIENT_ID,
        "portal_base_url": str(src.get("portal_base_url") or PORTAL).rstrip("/"),
        "inference_base_url": str(src.get("inference_base_url") or INFERENCE).rstrip("/"),
        "token_type": src.get("token_type") or "Bearer",
        "scope": src.get("scope") or INVOKE,
        "obtained_at": src.get("obtained_at"),
        "expires_at": src.get("expires_at"),
        "grant_obtained_at": src.get("grant_obtained_at"),
        "refresh_expires_at": src.get("refresh_expires_at"),
        "agent_key": src.get("agent_key"),
        "agent_key_expires_at": src.get("agent_key_expires_at"),
        "tls": {"insecure": bool(tls.get("insecure")), "ca_bundle": tls.get("ca_bundle")},
    }
    problem = invoke_problem(str(state["access_token"]), state, now)
    if problem is not None:
        if not state["refresh_token"]:
            raise unusable(problem, no_refresh=True)
        state = _refresh_now(state, post, timeout, now)
        problem = invoke_problem(str(state["access_token"]), state, now)
        if problem is not None:
            raise unusable(problem)
    return with_agent_key(state, now)


def unusable(reason: str, *, no_refresh: bool = False) -> LoginFailed:
    detail = " and no refresh token is available" if no_refresh else ""
    return LoginFailed(
        f"Nous Portal access token is not a usable inference JWT ({reason}){detail}. Re-authenticate with: "
        "hermes auth add nous",
        provider="nous",
        code="nous_auth_missing_refresh_token" if no_refresh else reason,
        relogin=True,
    )


def _refresh_now(state: dict[str, Any], post: Post, timeout: Seconds, now: EpochSeconds) -> dict[str, Any]:
    from hermes.model.credentials.specs import SPECS

    for request in refresh_requests(SPECS["nous"], state, str(state["refresh_token"]), "hermes-cli", timeout, post):
        outcome = read_reply(SPECS["nous"], post(request))
        if isinstance(outcome, Refused) and outcome.try_next:
            continue
        if isinstance(outcome, Refused):
            raise LoginFailed(outcome.message, provider="nous", code=outcome.code, relogin=outcome.terminal)
        return {
            **state,
            **outcome.extra,
            "access_token": outcome.access_token,
            "refresh_token": outcome.refresh_token or state["refresh_token"],
        }
    raise LoginFailed("Refresh token exchange failed", provider="nous", code="refresh_failed")


# The shared copy ------------------------------------------------------------------------------


def shared_path(places: Places) -> Path:
    override = (places.environ.get("HERMES_SHARED_AUTH_DIR") or "").strip()
    account = {"HOME": str(places.user_home), "USERPROFILE": str(places.user_home)}
    folder = Path(expand_user(override, account)) if override else shared_root(places) / "shared"
    return folder / "nous_auth.json"


def shared_root(places: Places) -> Path:
    """The Hermes root above a profile home (`<root>/profiles/<name>`), else the home itself."""
    home = places.home
    return home.parent.parent if home.parent.name == "profiles" else home


def shared_shape(state: Mapping[str, Any]) -> dict[str, Any]:
    guest = state.get("auth_method") == "anonymous"
    return {
        "access_token": state.get("access_token"),
        "refresh_token": state.get("refresh_token"),
        "token_type": state.get("token_type") or "Bearer",
        "scope": state.get("scope") or INVOKE,
        "client_id": state.get("client_id") or CLIENT_ID,
        "portal_base_url": state.get("portal_base_url") or PORTAL,
        "inference_base_url": state.get("inference_base_url")
        or (WELCOME if guest else INFERENCE),
        "obtained_at": state.get("obtained_at"),
        "expires_at": state.get("expires_at"),
        **{k: state[k] for k in SHARED_KEYS if state.get(k) not in (None, "")},
    }


def write_shared(state: Mapping[str, Any], places: Places, now: EpochSeconds) -> None:
    """Best effort, as in `main`: the profile's own store stays the source of truth. Nothing is shared without
    refresh material: an account's pair, or a free tier's `anon_` credential (its whole identity)."""
    if not (state.get("access_token") and state.get("refresh_token")) and not state.get("anon_token"):
        return
    document = {"_schema": 1, **shared_shape(state), "updated_at": iso(now)}
    try:
        path = shared_path(places)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_secret(path, json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False))
    except OSError:
        return


def read_shared(places: Places) -> dict[str, Any] | None:
    data = read_file(shared_path(places))
    if data is None:
        return None
    tokens = bool(data.get("anon_token")) or bool(data.get("access_token") and data.get("refresh_token"))
    return data if tokens else None


def forget_shared(places: Places) -> None:
    try:
        shared_path(places).unlink(missing_ok=True)
    except OSError:
        return


def settle_login(login: dict[str, Any], environ: Mapping[str, str]) -> None:
    """The login as `main` normalizes it before every refresh, kept whatever the refresh's outcome: its `tls`
    block, and its inference URL checked as a network-provided one (https and a Nous host, or the host
    `NOUS_INFERENCE_BASE_URL` names), else reset to the default (the free tier's welcome host for a guest)."""
    held = login.get("tls")
    tls: Mapping[str, Any] = held if isinstance(held, Mapping) else {}
    login["tls"] = {"insecure": bool(tls.get("insecure")), "ca_bundle": tls.get("ca_bundle")}
    guest = login.get("auth_method") == "anonymous"
    login["inference_base_url"] = inference_url(login.get("inference_base_url"), environ) or (
        WELCOME if guest else INFERENCE)


def prepare_inference(store: AuthStore, selected: Secret, environ: Mapping[str, str], now: EpochSeconds) -> None:
    """Validate a paid login at use time, before its pool mirror is seeded.

    Only the owner can settle the persisted inference URL. A caller's environment override
    is a runtime destination and never replaces the saved URL.
    """
    def settle_active(document: dict[str, object]) -> None:
        providers = document.get("providers")
        login = providers.get("nous") if isinstance(providers, dict) else None
        if not isinstance(login, dict) or login.get("auth_method") == "anonymous":
            return
        token = login.get("access_token")
        if not isinstance(token, str) or Secret(token) != selected or invoke_problem(token, login, now):
            return
        updated = with_agent_key(dict(login), now)
        settle_login(updated, environ)
        updated.setdefault("client_id", CLIENT_ID)
        updated.setdefault("portal_base_url", PORTAL)
        # A ticking lifetime alone is not a new login and must not invalidate read caches.
        if any(login.get(k) != v for k, v in updated.items() if k not in ("expires_in", "agent_key_expires_in")):
            login.update(updated)

    with store.lock():
        if store.holder("nous") is store:
            store.transact(settle_active, now=now)


def after(event: str, home: Mapping[str, Any], places: Places, now: EpochSeconds) -> None:
    if event == "commit":
        write_shared(home, places, now)
    elif event == "dead":
        forget_shared(places)


SPEC = RefreshSpec(
    provider="nous",
    token_url=f"{PORTAL}/api/oauth/token",
    client_id=CLIENT_ID,
    read=read_reply,
    build=refresh_requests,
    spent=SPENT,
    settle=settle_login,
    mirror_keys=("expires_at", "token_type", "scope", "inference_base_url", "agent_key", "agent_key_expires_at",
                 "obtained_at", "expires_in", "agent_key_id", "agent_key_expires_in", "agent_key_reused",
                 "agent_key_obtained_at"),
    expires=lambda pair: invoke_deadline(pair),
    after=after,
    for_owner=_for_owner,
)
# The account's renewal (`main`'s `resolve_nous_access_token`): due by the login's own `expires_at`, whatever its
# inference entitlement, and naming no inference key.
ACCESS_SPEC = replace(SPEC, read=partial(read_reply, inference=False), expires=None, expiry="expires_at")
