"""OAuth logins: read a grant, and refresh it so its refresh token reaches the provider at most once.

A grant lives in exactly one place: the provider's own login (`providers.<id>` in `auth.json`), or a
pool row that holds its own pair (an extra account added with `hermes auth add`). `device_code` rows
mirror the provider's login; they are rewritten in the same atomic write as the login and never read
as a source of tokens.

`refresh` is the only writer of a pair (formal/oauth_refresh, OAuthRefreshNew.tla). Under the store's
lock it re-reads the grant, writes an intent record naming the refresh token it is about to spend,
POSTs, then commits the new pair and clears the intent in one write. A lock holder that finds an
intent naming the token on file knows its writer died between the POST and the commit: the server
may have rotated, the new pair is lost, so it records "sign in again" and never POSTs that token a
second time (OAUTH-SINGLE-USE-REFRESH).

Providers plug in as a `RefreshSpec`: where the pair is kept, how expiry is read, the token endpoint
and client id, and one function that reads the endpoint's reply.
"""
from __future__ import annotations

import base64
import binascii
import enum
import json
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any, NoReturn
from urllib.parse import urlencode

from hermes.model.credentials.store import (
    LOCK_TIMEOUT,
    AuthSnapshot,
    AuthStore,
    RowStatus,
    epoch,
    fingerprint,
    iso_now,
    pool_rows,
)

INTENT = "refresh_intent"
AUTH_ERROR = "last_auth_error"


@dataclass(frozen=True, slots=True)
class GrantRef:
    """Which grant: the provider's own login (`row_id` None) or a pool row holding its own pair."""

    provider: str
    row_id: str | None = None


class GrantState(enum.StrEnum):
    LIVE = "live"
    DUE = "due"                    # the access token expires within the skew (or is gone): refresh first
    INTERRUPTED = "interrupted"    # an intent names the stored refresh token: a refresh is running or died
    SIGN_IN_AGAIN = "sign_in_again"
    ABSENT = "absent"


@dataclass(frozen=True, slots=True)
class Grant:
    ref: GrantRef
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float | None
    intent: str = ""               # the fingerprint of the refresh token a refresh is spending
    sign_in_again: bool = False

    def state(self, now: float, skew: float) -> GrantState:
        if self.sign_in_again:
            return GrantState.SIGN_IN_AGAIN
        if self.refresh_token and self.intent == fingerprint(self.refresh_token):
            return GrantState.INTERRUPTED
        if not self.access_token and not self.refresh_token:
            return GrantState.ABSENT
        expiring = self.expires_at is not None and self.expires_at <= now + skew
        if self.access_token and not expiring:
            return GrantState.LIVE
        return GrantState.DUE if self.refresh_token else GrantState.SIGN_IN_AGAIN


# The token endpoint ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TokenRequest:
    url: str
    headers: tuple[tuple[str, str], ...]
    body: bytes = field(repr=False)
    timeout: float


@dataclass(frozen=True, slots=True)
class TokenReply:
    status: int
    body: bytes = field(repr=False)
    headers: Mapping[str, str] = field(default_factory=dict)


Post = Callable[[TokenRequest], TokenReply]


class NotSent(OSError):
    """Raised by a `Post` when the request provably never left the machine (refused, no DNS)."""


@dataclass(frozen=True, slots=True)
class Tokens:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False)   # stored beside the pair


@dataclass(frozen=True, slots=True)
class Refused:
    code: str
    message: str
    terminal: bool                 # the grant is dead: sign in again
    retry_after: float | None = None


class RefreshError(Exception):
    def __init__(self, ref: GrantRef, code: str, message: str) -> None:
        super().__init__(message)
        self.ref, self.code = ref, code


class SignInRequired(RefreshError):
    """The store now says "sign in again" for this grant (or never held one)."""


class RefreshUnavailable(RefreshError):
    """The endpoint refused for now (rate limit, outage); the stored pair is unspent and kept."""

    def __init__(self, ref: GrantRef, code: str, message: str, retry_after: float | None = None) -> None:
        super().__init__(ref, code, message)
        self.retry_after = retry_after


def _form_request(spec: RefreshSpec, refresh_token: str, user_agent: str, timeout: float) -> TokenRequest:
    fields = {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": spec.client_id}
    if spec.form:
        body, kind = urlencode(fields).encode(), "application/x-www-form-urlencoded"
    else:
        body, kind = json.dumps(fields).encode(), "application/json"
    headers = (("Content-Type", kind), ("Accept", "application/json"), ("User-Agent", user_agent))
    return TokenRequest(spec.token_url, headers, body, timeout)


@dataclass(frozen=True, slots=True)
class RefreshSpec:
    """One provider's refresh, as data plus the function that reads its reply. `tokens_key`: the
    login keeps its pair under `providers.<id>.<tokens_key>` (else flat on the login). `expiry`:
    `jwt` (the access token's `exp`), `expires_at` (ISO text) or `expires_at_ms`."""

    provider: str
    token_url: str
    client_id: str
    read: Callable[[RefreshSpec, TokenReply], Tokens | Refused]
    tokens_key: str | None = None
    expiry: str = "jwt"
    skew: float = 120.0
    form: bool = True
    request: Callable[[RefreshSpec, str, str, float], TokenRequest] = _form_request


def jwt_expiry(token: str) -> float | None:
    """The `exp` claim, read locally; the signature is the server's business, not ours."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (ValueError, binascii.Error):
        return None
    exp = claims.get("exp") if isinstance(claims, dict) else None
    return float(exp) if isinstance(exp, int | float) and not isinstance(exp, bool) else None


def _oauth_error(body: Any) -> tuple[str, str]:
    """`{"error": {"code"|"type", "message"}}` (OpenAI) or `{"error": "...", "error_description"}` (RFC 6749)."""
    if not isinstance(body, dict):
        return "", ""
    error = body.get("error")
    if isinstance(error, dict):
        code = error.get("code") or error.get("type")
        return (code.strip() if isinstance(code, str) else ""), str(error.get("message") or "").strip()
    if isinstance(error, str):
        return error.strip(), str(body.get("error_description") or body.get("message") or "").strip()
    return "", ""


def _json(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return None


def read_codex(spec: RefreshSpec, reply: TokenReply) -> Tokens | Refused:
    """auth.openai.com: 200 with a new access token and, when it rotates, a new refresh token."""
    if reply.status == 429:
        retry = reply.headers.get("Retry-After") or reply.headers.get("retry-after")
        return Refused("codex_rate_limited", "Codex token refresh is rate limited.", False,
                       float(retry) if retry and retry.strip().isdigit() else None)
    body = _json(reply.body)
    if reply.status != 200:
        code, message = _oauth_error(body)
        dead = code in ("invalid_grant", "invalid_token", "invalid_request", "refresh_token_reused") \
            or reply.status in (401, 403)
        return Refused(code or "codex_refresh_failed",
                       message or f"Codex token refresh failed with status {reply.status}.", dead)
    if not isinstance(body, dict):
        # A 200 that is not JSON is a proxy's page, not the token endpoint's answer: keep the pair.
        return Refused("codex_refresh_invalid_json", "Codex token refresh returned invalid JSON.", False)
    access, rotated = body.get("access_token"), body.get("refresh_token")
    if not isinstance(access, str) or not access.strip():
        return Refused("codex_refresh_missing_access_token",
                       "Codex token refresh response was missing access_token.", True)
    return Tokens(access.strip(), rotated.strip() if isinstance(rotated, str) and rotated.strip() else "")


CODEX = RefreshSpec(provider="openai-codex", token_url="https://auth.openai.com/oauth/token",
                    client_id="app_EMoamEEZ73f0CkXaXp7hrann", read=read_codex, tokens_key="tokens")
SPECS: Mapping[str, RefreshSpec] = MappingProxyType({CODEX.provider: CODEX})


# Where a grant lives --------------------------------------------------------------------------


def _home(document: Mapping[str, Any], ref: GrantRef) -> Any:
    """The mapping that owns the grant: the login, or the pool row."""
    if ref.row_id is None:
        providers = document.get("providers")
        return providers.get(ref.provider) if isinstance(providers, Mapping) else None
    pool = document.get("credential_pool")
    rows = pool.get(ref.provider) if isinstance(pool, Mapping) else None
    return next((r for r in rows or () if isinstance(r, Mapping) and r.get("id") == ref.row_id), None)


def _pair(home: Any, ref: GrantRef, spec: RefreshSpec) -> Any:
    if ref.row_id is None and spec.tokens_key:
        return home.get(spec.tokens_key)
    return home


def _text(mapping: Any, key: str) -> str:
    value = mapping.get(key) if isinstance(mapping, Mapping) else None
    return value.strip() if isinstance(value, str) else ""


def read_grant(document: Mapping[str, Any], ref: GrantRef, spec: RefreshSpec) -> Grant | None:
    home = _home(document, ref)
    if not isinstance(home, Mapping):
        return None
    pair = _pair(home, ref, spec)
    access, refresh_token = _text(pair, "access_token"), _text(pair, "refresh_token")
    if spec.expiry == "jwt":
        expires = jwt_expiry(access) if access else None
    else:
        expires = epoch(pair.get(spec.expiry)) if isinstance(pair, Mapping) else None
    intent = home.get(INTENT)
    marker = home.get(AUTH_ERROR)
    dead = (ref.row_id is not None and home.get("last_status") == RowStatus.DEAD) or (
        isinstance(marker, Mapping) and bool(marker.get("relogin_required")) and not refresh_token)
    return Grant(ref, access, refresh_token, expires, _text(intent, "refresh_token"), dead)


def grant(snapshot: AuthSnapshot, ref: GrantRef) -> Grant | None:
    spec = SPECS.get(ref.provider)
    return read_grant(snapshot.data, ref, spec) if spec else None


def _z(now: float) -> str:
    return datetime.fromtimestamp(now, UTC).isoformat().replace("+00:00", "Z")


def _write_intent(document: dict[str, Any], ref: GrantRef, refresh_token: str, now: float) -> None:
    _home(document, ref)[INTENT] = {"refresh_token": fingerprint(refresh_token), "pid": os.getpid(),
                                    "at": iso_now(now)}


def _mirrors(document: dict[str, Any], ref: GrantRef, old_access: str) -> list[dict[str, Any]]:
    """`device_code` rows, and `manual:device_code` rows holding the login's own token (a legacy
    alias): they carry the login's pair for `main`'s readers."""
    if ref.row_id is not None:
        return []
    return [r for r in pool_rows(document, ref.provider) if isinstance(r, dict) and (
        r.get("source") == "device_code"
        or (r.get("source") == "manual:device_code" and old_access and r.get("access_token") == old_access))]


def _commit(document: dict[str, Any], ref: GrantRef, spec: RefreshSpec, tokens: Tokens, now: float) -> None:
    home = _home(document, ref)
    pair = _pair(home, ref, spec)
    if not isinstance(pair, dict) and spec.tokens_key:
        pair = home[spec.tokens_key] = {}
    old_access, old_refresh = _text(pair, "access_token"), _text(pair, "refresh_token")
    pair.update(tokens.extra, access_token=tokens.access_token, refresh_token=tokens.refresh_token or old_refresh)
    home["last_refresh"] = _z(now)
    home.pop(INTENT, None)
    home.pop(AUTH_ERROR, None)
    for row in _mirrors(document, ref, old_access):
        row.update(dict.fromkeys(("last_status", "last_status_at", "last_error_code", "last_error_reason",
                                  "last_error_message", "last_error_reset_at")),
                   access_token=tokens.access_token, refresh_token=pair["refresh_token"], last_refresh=_z(now))


def _sign_in_again(document: dict[str, Any], ref: GrantRef, spec: RefreshSpec, code: str, message: str,
                   now: float) -> None:
    """Drop the spent pair everywhere it is written and say so in `main`'s words."""
    home = _home(document, ref)
    pair = _pair(home, ref, spec)
    old_access = _text(pair, "access_token")
    if isinstance(pair, dict):
        pair.pop("access_token", None)
        pair.pop("refresh_token", None)
    if ref.row_id is None:
        home[AUTH_ERROR] = {"provider": ref.provider, "code": code, "message": message,
                            "reason": "refresh_failure", "relogin_required": True, "at": iso_now(now)}
    for row in _mirrors(document, ref, old_access) if ref.row_id is None else [home]:
        row.pop("refresh_token", None)
        row.update(access_token="", last_status=str(RowStatus.DEAD), last_status_at=now, last_error_code=401,
                   last_error_reason=code, last_error_message=message)
    home.pop(INTENT, None)


# The one writer -------------------------------------------------------------------------------


def urllib_post(request: TokenRequest) -> TokenReply:
    """The standard library's HTTP client; a refused connection or an unknown host is `NotSent`."""
    import socket
    import urllib.error
    import urllib.request

    outgoing = urllib.request.Request(request.url, data=request.body, headers=dict(request.headers), method="POST")
    try:
        with urllib.request.urlopen(outgoing, timeout=request.timeout) as reply:
            return TokenReply(reply.status, reply.read(1 << 20), dict(reply.headers))
    except urllib.error.HTTPError as error:
        return TokenReply(error.code, error.read(1 << 20), dict(error.headers or {}))
    except urllib.error.URLError as error:
        if isinstance(error.reason, ConnectionRefusedError | socket.gaierror):
            raise NotSent(str(error.reason)) from error
        raise


def refresh(store: AuthStore, ref: GrantRef, post: Post = urllib_post, *, force: bool = False,
            failed_access_token: str = "", clock: Callable[[], float] = time.time, timeout: float = 20.0,
            user_agent: str = "hermes-cli") -> Grant:
    """A live grant for *ref*: the stored one when it is fresh (or a peer already replaced the
    *failed_access_token* a request was refused with), else a refreshed one. Raises
    `SignInRequired` or `RefreshUnavailable`. Waits for a peer's refresh rather than racing it."""
    spec = SPECS.get(ref.provider)
    if spec is None:
        raise SignInRequired(ref, "unsupported", f"{ref.provider} sign-ins are not refreshed by this build")
    with store.lock(timeout + LOCK_TIMEOUT):
        held = store.transact(lambda document: read_grant(document, ref, spec))
        now = clock()
        state = held.state(now, spec.skew) if held else GrantState.ABSENT
        if held is None or state in (GrantState.ABSENT, GrantState.SIGN_IN_AGAIN):
            raise SignInRequired(ref, "relogin_required", f"Sign in to {ref.provider} again.")
        if state is GrantState.INTERRUPTED:
            _declare(store, ref, spec, "refresh_interrupted",
                            "A token refresh was interrupted before its result was saved.", now)
        if state is GrantState.LIVE and not force and held.access_token != failed_access_token:
            return held  # fresh, or a peer replaced the token the request was refused with
        store.transact(lambda document: _write_intent(document, ref, held.refresh_token, now), now=now)
        try:
            reply = post(spec.request(spec, held.refresh_token, user_agent, timeout))
        except NotSent as error:
            store.transact(lambda document: _home(document, ref).pop(INTENT, None), now=now)
            raise RefreshUnavailable(ref, "unreachable", f"{spec.token_url} is unreachable: {error}") from error
        except Exception as error:
            # The request may have reached the server: its token is possibly spent.
            _declare(store, ref, spec, "refresh_unconfirmed", f"The token refresh did not finish: {error}",
                            now, error)
        outcome = spec.read(spec, reply)
        now = clock()
        if isinstance(outcome, Tokens):
            store.transact(lambda document: _commit(document, ref, spec, outcome, now), now=now)
            committed = store.transact(lambda document: read_grant(document, ref, spec))
            assert committed is not None
            return committed
        if outcome.terminal:
            _declare(store, ref, spec, outcome.code, outcome.message, now)
        store.transact(lambda document: _home(document, ref).pop(INTENT, None), now=now)
        raise RefreshUnavailable(ref, outcome.code, outcome.message, outcome.retry_after)


def _declare(store: AuthStore, ref: GrantRef, spec: RefreshSpec, code: str, message: str, now: float,
             cause: BaseException | None = None) -> NoReturn:
    store.transact(lambda document: _sign_in_again(document, ref, spec, code, message, now), now=now)
    raise SignInRequired(ref, code, f"{message} Sign in to {ref.provider} again.") from cause
