"""OAuth logins: read a grant, and refresh it so its refresh token reaches the provider at most once.

A grant lives in exactly one place: the provider's own login (`providers.<id>` in `auth.json`), a
pool row that holds its own pair (an account added with `hermes auth add`), or a file a pool row
stands for (Claude Code's `~/.claude/.credentials.json`, the Qwen CLI's `~/.qwen/oauth_creds.json`,
Hermes' own `.anthropic_oauth.json`). Mirror rows (`device_code`, MiniMax's `oauth`) carry the login's
pair for `main`'s readers; they are rewritten in the same atomic write as the login and never read
as a source of tokens.

`refresh` is the only writer of a pair (formal/oauth_refresh, OAuthRefreshNew.tla). Under the store's
lock (and a file grant's own lock, the one `main` takes) it re-reads the grant, writes an intent
record naming the refresh token it is about to spend, POSTs, then commits the new pair and clears the
intent. A lock holder that finds an intent naming the token on file knows its writer died between
the POST and the commit: the server may have rotated, the new pair is lost, so it records "sign in
again" and never POSTs that token a second time (OAUTH-SINGLE-USE-REFRESH). A file grant's pair is
written to its file before the intent is cleared, so a crash between the two leaves a pair the
intent does not name.

Providers plug in as a `RefreshSpec` (`hermes.model.credentials.specs`): where the pair is kept, how
expiry is read, the requests to send, and one function that reads the endpoint's reply.
"""

import base64
import binascii
import dataclasses
import enum
import json
import os
import sys
import time
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn
from urllib.parse import urlencode, urlsplit

from hermes.core.fs import MISSING, Corrupt, FileLock, read_json, write_secret
from hermes.core.units import EpochSeconds, Seconds, epoch_seconds, seconds
from hermes.model.credentials.store import (
    LOCK_TIMEOUT,
    AuthSnapshot,
    AuthStore,
    RowId,
    RowStatus,
    epoch,
    fingerprint,
    iso_now,
    pool_rows,
)

if TYPE_CHECKING:
    from http.client import HTTPMessage
    from ssl import SSLContext
    from typing import IO

    from hermes.model.credentials.keychain import Keychain

INTENT = "refresh_intent"
AUTH_ERROR = "last_auth_error"


@dataclass(frozen=True, slots=True)
class GrantRef:
    """Which grant: the provider's own login (`row_id` None) or a pool row holding (or standing for) a pair."""

    provider: str
    row_id: RowId | None = None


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
    headers: tuple[tuple[str, str], ...] = field(repr=False)
    body: bytes = field(repr=False)
    timeout: Seconds
    method: str = "POST"
    same_origin_redirects: bool = False


@dataclass(frozen=True, slots=True)
class TokenReply:
    status: int
    body: bytes = field(repr=False)
    headers: Mapping[str, str] = field(default_factory=dict)

    def header(self, name: str) -> str:
        wanted = name.lower()
        return next((v for k, v in self.headers.items() if k.lower() == wanted), "")

    def json(self) -> Any:
        try:
            return json.loads(self.body)
        except ValueError:
            return None


Post = Callable[[TokenRequest], TokenReply]


class NotSent(OSError):
    """Raised by a `Post` when the request provably never left the machine (refused, no DNS)."""


@dataclass(frozen=True, slots=True)
class Tokens:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    extra: Mapping[str, object] = field(default_factory=dict, repr=False)   # stored beside the pair


@dataclass(frozen=True, slots=True)
class Refused:
    code: str
    message: str
    terminal: bool                 # the grant is dead: sign in again
    retry_after: float | None = None
    try_next: bool = False         # the token was provably not taken: send the spec's next request


class RefreshError(Exception):
    """*detail*: the provider's or this build's own words for the failure, without the advice
    *message* may add (what `main`'s callers print inside their own sentence)."""

    def __init__(self, ref: GrantRef, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.ref, self.code, self.detail = ref, code, detail or message


class SignInRequired(RefreshError):
    """The store now says "sign in again" for this grant (or never held one)."""


class RefreshUnavailable(RefreshError):
    """The endpoint refused for now (rate limit, outage); the stored pair is unspent and kept."""

    def __init__(self, ref: GrantRef, code: str, message: str, retry_after: float | None = None) -> None:
        super().__init__(ref, code, message)
        self.retry_after = retry_after


def form_request(spec: RefreshSpec, refresh_token: str, user_agent: str, timeout: Seconds) -> TokenRequest:
    fields = {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": spec.client_id}
    if spec.form:
        body, kind = urlencode(fields).encode(), "application/x-www-form-urlencoded"
    else:
        body, kind = json.dumps(fields).encode(), "application/json"
    headers = (("Content-Type", kind), ("Accept", "application/json"), ("User-Agent", user_agent))
    return TokenRequest(spec.token_url, headers, body, timeout)


@dataclass(frozen=True, slots=True)
class Places:
    """Where file grants live: the profile home, the account home, and the environment that may move them."""

    home: Path
    user_home: Path
    environ: Mapping[str, str] = field(default_factory=dict)
    keychain: Keychain | None = None   # on macOS, where other programs keep logins


@dataclass(frozen=True, slots=True)
class OtherCopy:
    """Where a file's login may also live (the macOS Keychain): `load` reads the document in place of the
    file, `guard` says why a refresh must not spend this refresh token (its other copy cannot be updated),
    `mirror` writes the rotated pair to that copy after the file."""

    load: Callable[[Places], dict[str, Any] | None]
    guard: Callable[[Places, str], str]
    mirror: Callable[[Places, Tokens, str, float], None]


@dataclass(frozen=True, slots=True)
class FileSite:
    """A grant kept in a file a pool row stands for. `read` gives (access, refresh, expires epoch) from
    the file's document; `write` puts new tokens into it in place; `owned`: the row also holds the pair."""

    locate: Callable[[Places], Path | None]
    read: Callable[[Mapping[str, object]], tuple[str, str, float | None]]
    write: Callable[[dict[str, Any], Tokens, float], None]
    owned: bool = False
    indent: int = 2
    sort_keys: bool = False
    other: OtherCopy | None = None


Build = Callable[["RefreshSpec", Mapping[str, object], str, str, Seconds, Post], tuple[TokenRequest, ...]]


def one_request(spec: RefreshSpec, home: Mapping[str, object], refresh_token: str, user_agent: str, timeout: Seconds,
                post: Post) -> tuple[TokenRequest, ...]:
    """The usual refresh: one request as `spec.request` writes it."""
    return (spec.request(spec, refresh_token, user_agent, timeout),)


def fixed_skew(spec: RefreshSpec, access_token: str) -> float:
    """Refresh this many seconds before the token's deadline, whatever the token."""
    return spec.skew


def nothing_after(event: str, home: Mapping[str, object], places: Places, now: EpochSeconds) -> None:
    """A refresh with nothing to do once its pair is written or dies."""


def nothing_to_settle(login: dict[str, Any], environ: Mapping[str, str]) -> None:
    """A login a refresh writes as it finds it."""


def owner_places(spec: RefreshSpec, root: Path, places: Places) -> tuple[RefreshSpec, Places]:
    """A borrowed grant refreshed as it is, its file grants under the owner's home *root*."""
    return spec, dataclasses.replace(places, home=root)


@dataclass(frozen=True, slots=True)
class RefreshSpec:
    """One provider's refresh, as data plus the function that reads its reply. `tokens_key`: the
    login keeps its pair under `providers.<id>.<tokens_key>` (else flat on the login). `expiry`:
    `jwt` (the access token's `exp`), or the field holding it (`expires_at` text, `expires_at_ms`).
    `build`: the requests to send in order (from the grant's home), when one form request will not
    do. `mirror`: the source of the rows that copy the login. `files`: row sources whose grant is a file."""

    provider: str
    token_url: str
    client_id: str
    read: Callable[[RefreshSpec, TokenReply], Tokens | Refused]
    tokens_key: str = ""
    expiry: str = "jwt"
    skew: float = 120.0
    form: bool = True
    request: Callable[[RefreshSpec, str, str, Seconds], TokenRequest] = form_request
    build: Build = one_request
    mirror: str = "device_code"
    files: Mapping[str, FileSite] = field(default_factory=dict)
    skew_for: Callable[[RefreshSpec, str], float] = fixed_skew
    spent: tuple[str, ...] = ()        # fields beside the pair that die with it
    expires: Callable[[Mapping[str, object]], float | None] | None = None   # when `expiry` is a rule, not a field
    # What a refresh writes on the provider's own login whatever its outcome (`main` normalizes the login before
    # it refreshes, so a refused refresh leaves the normalized login behind too).
    settle: Callable[[dict[str, Any], Mapping[str, str]], None] = nothing_to_settle
    mirror_keys: tuple[str, ...] = ()  # fields beside the pair the mirror rows carry too
    after: Callable[[str, Mapping[str, object], Places, EpochSeconds], None] = nothing_after   # "commit" | "dead"
    # A plugin's own refresh (no token endpoint of ours): called with the grant's record in place of the
    # POST, under the same lock and intent record; it must not raise (a refusal is a `Refused`).
    exchange: Callable[[Mapping[str, object]], Tokens | Refused] | None = None
    # Bind provider-specific routing and storage to the owner (its home, the caller's places) before refreshing a
    # borrowed grant.
    for_owner: Callable[[RefreshSpec, Path, Places], tuple[RefreshSpec, Places]] = owner_places

    def requests(self, home: Mapping[str, object], refresh_token: str, user_agent: str, timeout: Seconds,
                 post: Post) -> tuple[TokenRequest, ...]:
        return self.build(self, home, refresh_token, user_agent, timeout, post)

    def margin(self, access_token: str) -> float:
        return self.skew_for(self, access_token)


def jwt_claims(token: str) -> dict[str, Any]:
    """The payload of a JWT, read locally; the signature is the server's business, not ours."""
    parts = token.split(".") if isinstance(token, str) else []
    if len(parts) != 3:
        return {}
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (ValueError, binascii.Error):
        return {}
    return claims if isinstance(claims, dict) else {}


def jwt_expiry(token: str) -> float | None:
    exp = jwt_claims(token).get("exp")
    return float(exp) if isinstance(exp, int | float) and not isinstance(exp, bool) else None


def label_from_token(token: str, fallback: str) -> str:
    """The account a token names (`email`, `preferred_username`, `upn`), else *fallback*."""
    claims = jwt_claims(token)
    found = (claims.get(k) for k in ("email", "preferred_username", "upn"))
    return next((v.strip() for v in found if isinstance(v, str) and v.strip()), fallback)


def oauth_error(body: Any) -> tuple[str, str]:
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


def z_time(now: float) -> str:
    """`main`'s `last_refresh` stamp: UTC ISO-8601 with a `Z`."""
    return datetime.fromtimestamp(now, UTC).isoformat().replace("+00:00", "Z")


# Where a grant lives --------------------------------------------------------------------------


def _home(document: Mapping[str, object], ref: GrantRef) -> Any:
    """The mapping that owns the grant's record: the login, or the pool row."""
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


def site_of(spec: RefreshSpec, home: Any, ref: GrantRef) -> FileSite | None:
    if ref.row_id is None or not isinstance(home, Mapping):
        return None
    return spec.files.get(_text(home, "source"))


def read_file(path: Path | None) -> dict[str, Any] | None:
    value = read_json(path) if path else MISSING
    return value if value is not MISSING and not isinstance(value, Corrupt) and isinstance(value, dict) else None


def read_grant(document: Mapping[str, object], ref: GrantRef, spec: RefreshSpec, places: Places | None = None
               ) -> Grant | None:
    home = _home(document, ref)
    if not isinstance(home, Mapping):
        return None
    site = site_of(spec, home, ref)
    if site is not None:
        path = site.locate(places) if places else None
        data = site.other.load(places) if site.other and places else read_file(path)
        access, refresh_token, expires = site.read(data) if data is not None else ("", "", None)
    else:
        pair = _pair(home, ref, spec)
        access, refresh_token = _text(pair, "access_token"), _text(pair, "refresh_token")
        if spec.expires is not None and isinstance(pair, Mapping):
            expires = spec.expires(pair)
        elif spec.expiry == "jwt":
            expires = jwt_expiry(access) if access else None
        else:
            expires = epoch(pair.get(spec.expiry)) if isinstance(pair, Mapping) else None
    marker = home.get(AUTH_ERROR)
    dead = (ref.row_id is not None and home.get("last_status") == RowStatus.DEAD) or (
        isinstance(marker, Mapping) and bool(marker.get("relogin_required")) and not refresh_token)
    return Grant(ref, access, refresh_token, expires, _text(home.get(INTENT), "refresh_token"), dead)


def specs() -> Mapping[str, RefreshSpec]:
    from hermes.model.credentials.specs import SPECS

    return SPECS


def grant(snapshot: AuthSnapshot, ref: GrantRef, places: Places | None = None) -> Grant | None:
    spec = specs().get(ref.provider)
    return read_grant(snapshot.data, ref, spec, places) if spec else None


def _write_intent(document: dict[str, Any], ref: GrantRef, refresh_token: str, now: float) -> None:
    _home(document, ref)[INTENT] = {"refresh_token": fingerprint(refresh_token), "pid": os.getpid(),
                                    "at": iso_now(now)}


def _mirrors(document: dict[str, Any], ref: GrantRef, spec: RefreshSpec, old_access: str) -> list[dict[str, Any]]:
    """Mirror rows, and `manual:<mirror>` rows holding the login's own token (a legacy alias): they
    carry the login's pair for `main`'s readers."""
    pool = document.get("credential_pool")
    rows = pool.get(ref.provider) if isinstance(pool, dict) else None
    if ref.row_id is not None or not isinstance(rows, list):
        return []   # read only: a store without the provider's pool keeps none (`main` writes no empty list)
    return [r for r in rows if isinstance(r, dict) and (
        r.get("source") == spec.mirror
        or (r.get("source") == f"manual:{spec.mirror}" and old_access and r.get("access_token") == old_access))]


STATUS_FIELDS = ("last_status", "last_status_at", "last_error_code", "last_error_reason", "last_error_message",
                 "last_error_reset_at")


def _commit(document: dict[str, Any], ref: GrantRef, spec: RefreshSpec, tokens: Tokens, now: float,
            environ: Mapping[str, str]) -> None:
    home = _home(document, ref)
    site = site_of(spec, home, ref)
    if site is not None:
        # The file already holds the new pair; the row records the outcome (and the pair when it owns one).
        if site.owned:
            home.update(access_token=tokens.access_token, **({"refresh_token": tokens.refresh_token}
                                                             if tokens.refresh_token else {}))
        home.update(dict.fromkeys(STATUS_FIELDS), last_status="ok")
        home.pop(INTENT, None)
        return
    pair = _pair(home, ref, spec)
    if not isinstance(pair, dict) and spec.tokens_key:
        pair = home[spec.tokens_key] = {}
    old_access, old_refresh = _text(pair, "access_token"), _text(pair, "refresh_token")
    # A Codex or xAI pool row takes only the new pair (`main`'s `_post_tokens_refresh`); the login's
    # `tokens` block takes the reply's other fields too.
    extra = {} if spec.tokens_key and ref.row_id is not None else tokens.extra
    pair.update(extra, access_token=tokens.access_token, refresh_token=tokens.refresh_token or old_refresh)
    if ref.row_id is None:
        spec.settle(pair, environ)
    if ref.row_id is not None:
        home.update(dict.fromkeys(STATUS_FIELDS), last_status="ok")
    if spec.tokens_key or ref.row_id is not None:
        home["last_refresh"] = z_time(now)
    home.pop(INTENT, None)
    home.pop(AUTH_ERROR, None)
    for row in _mirrors(document, ref, spec, old_access):
        carried = {k: v for k, v in pair.items() if k in spec.mirror_keys and k not in tokens.extra}
        carried |= {k: v for k, v in tokens.extra.items() if k in row or k in spec.mirror_keys}
        row.update(dict.fromkeys(STATUS_FIELDS), **carried,
                   access_token=tokens.access_token, refresh_token=pair["refresh_token"])
        if spec.tokens_key:
            row["last_refresh"] = z_time(now)


def _quarantine_rejected_pair(document: dict[str, Any], spec: RefreshSpec, rejected: Grant) -> bool:
    """A pooled Codex or xAI login can alias the singleton. Only the rejected grant can
    clear that login, never an unrelated manual account or a newer rotation."""
    def matches(pair: object) -> bool:
        refresh_token = _text(pair, "refresh_token")
        if refresh_token:
            return refresh_token == rejected.refresh_token
        return bool(rejected.access_token) and _text(pair, "access_token") == rejected.access_token

    login = _home(document, GrantRef(spec.provider))
    if not isinstance(login, dict) or not matches(login.get(spec.tokens_key)):
        return False
    rows = pool_rows(document, spec.provider)
    rows[:] = [row for row in rows if not (_text(row, "source") == spec.mirror and matches(row))]
    return True


def _sign_in_again(document: dict[str, Any], ref: GrantRef, spec: RefreshSpec, code: str, message: str,
                   now: float, reason: str, environ: Mapping[str, str], rejected: Grant | None) -> None:
    """Drop the spent pair everywhere it is written and say so in `main`'s words. A file another
    program owns is left as it is: only the row leaves rotation."""
    home = _home(document, ref)
    home.pop(INTENT, None)
    if ref.row_id is not None:
        # An added login keeps its spent pair, as `main` keeps it: dead, it is never sent or POSTed again.
        home.update(last_status=str(RowStatus.DEAD), last_status_at=now, last_error_code=None,
                    last_error_reason=code, last_error_message=message)
    if rejected is not None:
        if not _quarantine_rejected_pair(document, spec, rejected):
            return
        ref = GrantRef(ref.provider)
        home = _home(document, ref)
    elif ref.row_id is not None:
        return
    pair = _pair(home, ref, spec)
    old_access = _text(pair, "access_token")
    if isinstance(pair, dict):
        for name in ("access_token", "refresh_token", *spec.spent):
            pair.pop(name, None)
    if reason == POOL_REFRESH_FAILURE:
        # `main`'s pool clears the dead login as it finds it and saves it as the active provider's
        # (`_clear_terminal_nous_state` / `_clear_terminal_tokens_state` -> `_save_provider_state`).
        document["active_provider"] = ref.provider
    else:
        spec.settle(home, environ)
    home[AUTH_ERROR] = {"provider": ref.provider, "code": code, "message": message,
                        "reason": reason, "relogin_required": True, "at": iso_now(now)}
    if rejected is not None:
        return
    for row in _mirrors(document, ref, spec, old_access):
        row.pop("refresh_token", None)
        row["access_token"] = ""
        row.update(last_status=str(RowStatus.DEAD), last_status_at=now, last_error_code=401,
                   last_error_reason=code, last_error_message=message)


# The one writer -------------------------------------------------------------------------------


def urllib_post(request: TokenRequest, *, context: SSLContext | None = None) -> TokenReply:
    """Send a credential request only to its chosen origin.

    MiniMax allows redirects. Even then a refused second connection cannot prove the first
    request was never sent. In particular, a refresh token may already have been spent.
    """
    import socket
    from urllib.error import HTTPError, URLError
    from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

    # A forward proxy can rewrite Request.host. Compare to the endpoint the caller selected.
    origin = urlsplit(request.url)

    class Redirects(HTTPRedirectHandler):
        followed = False

        def redirect_request(self, req: Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage,
                             newurl: str) -> Request | None:
            target = urlsplit(newurl)
            if not request.same_origin_redirects or (target.scheme, target.netloc) != (origin.scheme, origin.netloc):
                return None
            self.followed = True
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    redirects = Redirects()
    opener = build_opener(redirects, HTTPSHandler(context=context))
    body = request.body if request.method != "GET" else None
    outgoing = Request(request.url, data=body, method=request.method)
    for key, value in request.headers:
        outgoing.add_unredirected_header(key, value)
    try:
        with opener.open(outgoing, timeout=request.timeout) as reply:
            return TokenReply(reply.status, reply.read(1 << 20), dict(reply.headers))
    except HTTPError as error:
        with error:
            return TokenReply(error.code, error.read(1 << 20), dict(error.headers or {}))
    except URLError as error:
        if not redirects.followed and isinstance(error.reason, ConnectionRefusedError | socket.gaierror):
            raise NotSent(str(error.reason)) from error
        raise


def default_places(store: AuthStore) -> Places:
    return Places(store.path.parent, Path(os.environ.get("HOME") or Path.home()), dict(os.environ), system_keychain())


def system_keychain() -> Keychain | None:
    """The login Keychain on macOS (through `security`), else None."""
    if sys.platform != "darwin":
        return None
    from hermes.model.credentials.keychain import Keychain

    return Keychain()


def _lock_path(path: Path) -> Path:
    # `main` locks a file through `<real path>` with its suffix swapped for `.lock`.
    real = Path(os.path.realpath(path))
    return real.with_suffix(".lock")


REFRESH_TIMEOUT = seconds(20.0)
# `last_auth_error.reason` of a refusal met on the credential pool's path (a turn's recovery, `hermes auth refresh`).
POOL_REFRESH_FAILURE = "credential_pool_refresh_failure"


def refresh(store: AuthStore, ref: GrantRef, post: Post = urllib_post, *, force: bool = False,
            failed_access_token: str = "", clock: Callable[[], float] = time.time, timeout: Seconds = REFRESH_TIMEOUT,
            user_agent: str = "hermes-cli", places: Places | None = None, spec: RefreshSpec | None = None,
            reason: str = "runtime_refresh_failure") -> Grant:
    """A live grant for *ref*: the stored one when it is fresh (or a peer already replaced the
    *failed_access_token* a request was refused with), else a refreshed one. Raises
    `SignInRequired` or `RefreshUnavailable`. Waits for a peer's refresh rather than racing it.
    *places*: where file grants live (default: this store's home and the account's). *spec*: a
    plugin provider's (the built-in table's otherwise). *reason*: what a refused refresh records in
    `last_auth_error.reason`, as `main` names the path (`credential_pool_refresh_failure` during a turn's
    recovery, `runtime_refresh_failure` elsewhere)."""
    spec = spec or specs().get(ref.provider)
    if spec is None:
        raise SignInRequired(ref, "unsupported", f"{ref.provider} sign-ins are not refreshed by this build")
    places = places or default_places(store)
    with ExitStack() as held_locks:
        held_locks.enter_context(store.lock(seconds(timeout + LOCK_TIMEOUT)))
        holder = store.holder(ref.provider, ref.row_id)
        if holder is not store:
            # A grant a profile borrows is refreshed in the root's store, under the root's lock (held
            # now, after the profile's), so the rotated pair lands where every profile reads it.
            try:
                spec, places = spec.for_owner(spec, holder.path.parent, places)
            except (OSError, ValueError) as error:
                message = "Cannot verify the login owner's settings."
                raise RefreshUnavailable(ref, "refresh_blocked", message) from error
            return refresh(holder, ref, post, force=force, failed_access_token=failed_access_token, clock=clock,
                           timeout=timeout, user_agent=user_agent, places=places, spec=spec, reason=reason)
        site = store.transact(lambda document: site_of(spec, _home(document, ref), ref))
        path = site.locate(places) if site else None
        if path is not None:
            # A login only the Keychain holds has no folder yet; the refresh writes the file there anyway.
            path.parent.mkdir(parents=True, exist_ok=True)
            held_locks.enter_context(FileLock(_lock_path(path), timeout=timeout + LOCK_TIMEOUT))
        return _refresh_locked(store, ref, spec, post, force, failed_access_token, clock, timeout, user_agent,
                               places, site, path, reason)


def _refresh_locked(store: AuthStore, ref: GrantRef, spec: RefreshSpec, post: Post, force: bool, failed: str,
                    clock: Callable[[], float], timeout: Seconds, user_agent: str, places: Places,
                    site: FileSite | None, path: Path | None, reason: str) -> Grant:
    held = store.transact(lambda document: read_grant(document, ref, spec, places))
    home = store.transact(lambda document: dict(_home(document, ref) or {}))
    now = clock()
    state = held.state(now, spec.margin(held.access_token)) if held else GrantState.ABSENT
    if held is None or state in (GrantState.ABSENT, GrantState.SIGN_IN_AGAIN):
        raise SignInRequired(ref, "relogin_required", f"Sign in to {ref.provider} again.")
    if state is GrantState.INTERRUPTED:
        _declare(store, ref, spec, "refresh_interrupted",
                 "A token refresh was interrupted before its result was saved.", now, reason=reason)
    if state is GrantState.LIVE and held.access_token != failed and (failed or not force):
        return held  # fresh, or a peer replaced the token the request was refused with
    try:
        requests = () if spec.exchange else spec.requests(home, held.refresh_token, user_agent, timeout, post)
    except (OSError, ValueError) as error:
        raise RefreshUnavailable(ref, "unreachable", f"The token endpoint could not be found: {error}") from error
    if site is not None and site.other is not None and (why := site.other.guard(places, held.refresh_token)):
        raise RefreshUnavailable(ref, "refresh_blocked", why)
    store.transact(lambda document: _write_intent(document, ref, held.refresh_token, now), now=now)
    outcome = spec.exchange(home) if spec.exchange else _send(store, ref, spec, post, requests, now, reason)
    now = clock()
    if isinstance(outcome, Tokens):
        if site is not None and path is not None:
            _write_file(site, path, outcome, now)
            if site.other is not None:
                site.other.mirror(places, outcome, held.refresh_token, now)
        store.transact(lambda document: _commit(document, ref, spec, outcome, now, places.environ), now=now)
        committed = store.transact(lambda document: read_grant(document, ref, spec, places))
        assert committed is not None
        if ref.row_id is None:
            spec.after("commit", store.transact(lambda document: dict(_home(document, ref) or {})), places,
                       epoch_seconds(now))
        return committed
    if outcome.terminal:
        rejected = held if spec.tokens_key and reason == POOL_REFRESH_FAILURE else None
        _declare(store, ref, spec, outcome.code, outcome.message, now, places=places, reason=reason, rejected=rejected)
    store.transact(lambda document: _home(document, ref).pop(INTENT, None), now=now)
    raise RefreshUnavailable(ref, outcome.code, outcome.message, outcome.retry_after)


def _send(store: AuthStore, ref: GrantRef, spec: RefreshSpec, post: Post, requests: tuple[TokenRequest, ...],
          now: float, reason: str) -> Tokens | Refused:
    """POST the requests in order until one is answered for good (`try_next` moves on)."""
    outcome: Tokens | Refused = Refused("refresh_failed", "No token request was sent.", False)
    for index, request in enumerate(requests):
        try:
            reply = post(request)
        except NotSent as error:
            if index + 1 < len(requests):
                continue
            store.transact(lambda document: _home(document, ref).pop(INTENT, None), now=now)
            raise RefreshUnavailable(ref, "unreachable", f"{request.url} is unreachable: {error}") from error
        except Exception as error:
            if index + 1 < len(requests):
                continue  # `main` tries the next endpoint on any failure but a refusal (Anthropic's two)
            # The request may have reached the server: its token is possibly spent.
            _declare(store, ref, spec, "refresh_unconfirmed", f"The token refresh did not finish: {error}", now, error,
                     reason=reason)
        outcome = spec.read(spec, reply)
        if not (isinstance(outcome, Refused) and outcome.try_next and index + 1 < len(requests)):
            return outcome
    return outcome


def _write_file(site: FileSite, path: Path, tokens: Tokens, now: float) -> None:
    data = read_file(path) or {}
    site.write(data, tokens, now)
    text = json.dumps(data, indent=site.indent, ensure_ascii=False, sort_keys=site.sort_keys)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_secret(path, text)


def _declare(store: AuthStore, ref: GrantRef, spec: RefreshSpec, code: str, message: str, now: float,
             cause: BaseException | None = None, *, places: Places | None = None, reason: str,
             rejected: Grant | None = None) -> NoReturn:
    environ = (places or default_places(store)).environ
    store.transact(lambda document: _sign_in_again(document, ref, spec, code, message, now, reason, environ, rejected),
                   now=now)
    if ref.row_id is None:
        spec.after("dead", {}, places or default_places(store), epoch_seconds(now))
    raise SignInRequired(ref, code, f"{message} Sign in to {ref.provider} again.", message) from cause
