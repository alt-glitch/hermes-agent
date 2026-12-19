"""Signing in, as functions every client calls: the terminal (`hermes auth add`, `hermes model`,
`hermes setup`), the RPC server behind the desktop and the TUI, and a plugin's own sign-in.

One flow per provider (`login/<provider>.py`) talks to a `Console`. `sign_in` runs it on the caller's
console and stores what it returns; `begin` runs it on a thread behind a console of its own and hands
back an `Attempt`, a value the caller polls (`progress`), answers (`answer`) and cancels (`cancel`)
from any thread, so a server never blocks on a user. `progress()` is one of the `Progress` variants, a
tagged union matched exhaustively: `Working`, `AwaitingBrowser` (open a page; its redirect may land on a
local callback), `AwaitingAnswer` (paste a code back, answer yes or no), `Polling` (type a device code at
a page), and the ends `Done`, `Denied`, `Expired`, `Failed`, `Cancelled`; `MOVES` is the transition
table over their `kind`s. Each carries `lines`, every line the terminal would have printed, in `main`'s words.

A login is stored the way `main` stores it, in one locked write each (`AuthStore.transact`): the
provider's own `providers.<id>` login where `main` keeps one (Nous, MiniMax, Qwen), and a pool row per
account (`manual:<flow>`), so a second account never replaces the first.
"""
import contextlib
import dataclasses
import enum
import secrets
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, assert_never
from urllib.parse import parse_qs, urlsplit

from hermes.core.units import EpochSeconds, Seconds, epoch_seconds, seconds
from hermes.model.credentials.login import flow as _flow
from hermes.model.credentials.login.codex import ssh_hint
from hermes.model.credentials.login.flow import (
    Console,
    DeviceCode,
    LoginFailed,
    Loopback,
    OpenPage,
    Redirect,
    Tls,
    Visit,
    callback_page,
    device_instructions,
    transport,
)
from hermes.model.credentials.oauth import NotSent, Places, Post, jwt_claims, label_from_token
from hermes.model.credentials.seed import STATUS_KEYS, Sources, disk_row, load, ordered
from hermes.model.credentials.store import AuthStore, PoolRow, RowId, epoch, pool_rows

if TYPE_CHECKING:
    from hermes.model.credentials.login.handoff import Outcome


class State(enum.StrEnum):
    """Where an attempt is; each value is the `kind` of one `Progress` variant."""

    WORKING = "working"                    # talking to the provider: nothing for the person to do
    AWAITING_BROWSER = "awaiting_browser"  # open a page (its redirect may land on a local callback)
    AWAITING_ANSWER = "awaiting_answer"    # answer a question: a code pasted back, a yes or no
    POLLING = "polling"                    # type a device code at a page while Hermes polls
    DONE = "done"
    DENIED = "denied"                      # the person (or the provider for them) said no
    EXPIRED = "expired"                    # the code or the wait ran out before the person finished
    FAILED = "failed"
    CANCELLED = "cancelled"                # the one who started the attempt cancelled it


TERMINAL = frozenset({State.DONE, State.DENIED, State.EXPIRED, State.FAILED, State.CANCELLED})
MOVES: Mapping[State, frozenset[State]] = {
    **{s: frozenset(State) - {State.WORKING} | {State.WORKING} for s in State if s not in TERMINAL},
    **{s: frozenset() for s in TERMINAL},
}
# Failure codes that mean the user ran out of time, or said no, rather than that something broke.
EXPIRED_CODES = frozenset({"expired_token", "device_code_timeout", "codex_browser_callback_timeout",
                           "openrouter_callback_timeout", "timeout", "code_expired"})
DENIED_CODES = frozenset({"access_denied", "authorization_denied", "openrouter_auth_denied",
                          "codex_browser_auth_denied"})
NO_WAIT = seconds(0.0)


_SYSTEM_TRUST = Tls()


class SharedLogin(enum.StrEnum):
    """Nous only: what to do with a login another profile saved (`<root>/shared/nous_auth.json`)."""

    ASK = "ask"
    TAKE = "take"
    SKIP = "skip"


@dataclass(frozen=True, slots=True)
class SignInOptions:
    """What the user chose (`main`'s `hermes auth add` flags). `open_browser`: the flow may open the browser
    itself (a client that shows the page on its own screen passes False). `browser`: Codex's browser flow
    instead of its device code. `timeout`: how long a request may take (None: the flow's own). The Nous
    Portal's overrides (`portal_url`, `inference_url`, `client_id`, `scope`) are "" for its defaults."""

    label: str = ""        # "" = named from the token
    open_browser: bool = True
    browser: bool = False
    timeout: Seconds | None = None
    portal_url: str = ""
    inference_url: str = ""
    client_id: str = ""
    scope: str = ""
    tls: Tls = _SYSTEM_TRUST
    import_shared: SharedLogin = SharedLogin.ASK
    activate_if_unset: bool = True


@dataclass(frozen=True, slots=True)
class SignedIn:
    """What a finished sign-in stored: the pool row it added (or mirrors), shown as *label*."""

    provider: str
    label: str
    row_id: RowId | None
    source: str
    transfer: Outcome | None = None


@dataclass(frozen=True, slots=True)
class Failure:
    """Why a sign-in ended without a login: `message` is what the terminal prints."""

    code: str
    message: str
    relogin: bool = False


# What a client sees: one class per state, each with what that state needs. `lines` is every line the
# terminal would have printed so far, in `main`'s words.


@dataclass(frozen=True, slots=True)
class Working:
    lines: tuple[str, ...] = ()
    kind: Literal[State.WORKING] = State.WORKING


@dataclass(frozen=True, slots=True)
class AwaitingBrowser:
    """Open *url*. *callback*: the local address the browser lands on when approved ("" when the page
    instead shows something to paste back: an `AwaitingAnswer` follows)."""

    url: str
    callback: str
    expires_at: EpochSeconds | None = None
    lines: tuple[str, ...] = ()
    kind: Literal[State.AWAITING_BROWSER] = State.AWAITING_BROWSER


@dataclass(frozen=True, slots=True)
class AwaitingAnswer:
    """Answer *question* with `SignInAttempt.answer` (*secret*: mask what is typed); *url*: the page the
    answer comes from, when there is one."""

    question: str
    secret: bool
    url: str = ""
    lines: tuple[str, ...] = ()
    kind: Literal[State.AWAITING_ANSWER] = State.AWAITING_ANSWER


@dataclass(frozen=True, slots=True)
class Polling:
    """Open *url* and type *user_code* there; Hermes polls until it is approved or *expires_at*."""

    url: str
    user_code: str
    expires_at: EpochSeconds | None = None
    lines: tuple[str, ...] = ()
    kind: Literal[State.POLLING] = State.POLLING


@dataclass(frozen=True, slots=True)
class Done:
    signed_in: SignedIn
    lines: tuple[str, ...] = ()
    kind: Literal[State.DONE] = State.DONE


@dataclass(frozen=True, slots=True)
class Denied:
    failure: Failure
    lines: tuple[str, ...] = ()
    kind: Literal[State.DENIED] = State.DENIED


@dataclass(frozen=True, slots=True)
class Expired:
    failure: Failure
    lines: tuple[str, ...] = ()
    kind: Literal[State.EXPIRED] = State.EXPIRED


@dataclass(frozen=True, slots=True)
class Failed:
    failure: Failure
    lines: tuple[str, ...] = ()
    kind: Literal[State.FAILED] = State.FAILED


@dataclass(frozen=True, slots=True)
class Cancelled:
    failure: Failure
    lines: tuple[str, ...] = ()
    kind: Literal[State.CANCELLED] = State.CANCELLED


type Progress = Working | AwaitingBrowser | AwaitingAnswer | Polling | Done | Denied | Expired | Failed | Cancelled
type Ended = Done | Denied | Expired | Failed | Cancelled


def ended(failure: Failure) -> Denied | Expired | Failed | Cancelled:
    """The end a failure means."""
    if failure.code == "cancelled":
        return Cancelled(failure)
    if failure.code in DENIED_CODES:
        return Denied(failure)
    return Expired(failure) if failure.code in EXPIRED_CODES else Failed(failure)


class Unfinished(Exception):
    """The flow ended without credentials and has already said why (Anthropic's paste was empty or
    did not carry the state); the message is the terminal's last line."""


class NotSaved(OSError):
    """The write went through but the file does not hold the row after it."""


@dataclass(frozen=True, slots=True)
class Context:
    """One sign-in's world: where it stores, what it reads, whom it talks to, and how it reaches the network."""

    provider: str
    store: AuthStore
    sources: Sources
    console: Console
    options: SignInOptions
    post: Callable[[bool | str], Post] = transport

    def check_cancelled(self) -> None:
        """A network reply may arrive after the user closed the prompt. Discard that reply
        before beginning a save. Once started, finish all writes for the login together."""
        if self.console.stop is not None and self.console.stop.is_set():
            raise _flow.Cancelled()

    @property
    def places(self) -> Places:
        home = self.sources.home or self.store.path.parent
        return Places(home, self.sources.user_home or home, dict(self.sources.environ))


# Storing ----------------------------------------------------------------------------------------


def add_row(store: AuthStore, provider: str, fields: Mapping[str, object], *, account: str = "") -> tuple[PoolRow, int]:
    """Append a self-contained row to *provider*'s pool, after every row there; returns it and the
    pool's size. *account*: the field naming the account signed in to; the pool's rows with the same value
    are removed in the same write (a new sign-in to an account replaces its row). A row the file does not
    hold after the write raises `NotSaved`."""
    row_id = secrets.token_hex(3)
    same = fields.get(account) if account else None

    def change(document: dict[str, Any]) -> None:
        rows = pool_rows(document, provider)
        if same not in (None, ""):
            rows[:] = [r for r in rows if not (isinstance(r, dict) and r.get(account) == same)]
        rows.sort(key=lambda r: r.get("priority", 0) if isinstance(r, dict) else 0)
        priority = max((r.get("priority", 0) for r in rows if isinstance(r, dict)), default=-1) + 1
        row = {"id": row_id, **{k: v for k, v in fields.items() if k != "id"}, "priority": priority}
        row.setdefault("access_token", "")
        for key in STATUS_KEYS:
            row.setdefault(key, None)
        row.setdefault("request_count", 0)
        rows.append(disk_row(provider, ordered({k: v for k, v in row.items() if v is not None or k in STATUS_KEYS})))

    store.transact(change)
    held = store.read().rows(provider)
    added = next((r for r in held if r.id == row_id), None)
    if added is None:
        raise NotSaved(f"The {provider} credential was not saved: {store.path} does not contain it after the write, "
                       "so nothing was added. Check that the file is writable, then run the command again.")
    return added, len(held)


def set_login(store: AuthStore, provider: str, state: Mapping[str, object], *, active: bool = True) -> None:
    def change(document: dict[str, Any]) -> None:
        document.setdefault("providers", {})[provider] = dict(state)
        if active:
            document["active_provider"] = provider

    store.transact(change)


def _activate_if_unset(store: AuthStore, provider: str) -> None:
    def change(document: dict[str, Any]) -> None:
        if not str(document.get("active_provider") or "").strip():
            document["active_provider"] = provider

    store.transact(change)


def _store_row(ctx: Context, before: list[PoolRow], token: str, fields: Mapping[str, object]) -> SignedIn:
    provider = ctx.provider
    label = ctx.options.label.strip() or label_from_token(token, f"{provider}-oauth-{len(before) + 1}")
    added, size = add_row(ctx.store, provider, {"label": label, "access_token": token, **fields})
    if ctx.options.activate_if_unset and provider in ("openai-codex", "xai-oauth") and not before:
        _activate_if_unset(ctx.store, provider)
    shown = str(added.raw.get("label"))
    ctx.console.say(f'Added {provider} OAuth credential #{size}: "{shown}"')
    if provider == "openai-codex" and (warning := _same_account(token, before)):
        ctx.console.warn(warning)
    return SignedIn(provider, shown, added.id, added.source)


def _same_account(token: str, earlier: list[PoolRow]) -> str:
    def principal(access: str) -> tuple[str, str] | None:
        claims = jwt_claims(access)
        info = claims.get("https://api.openai.com/auth")
        info = info if isinstance(info, Mapping) else {}
        account = str(info.get("chatgpt_account_id") or "").strip()
        member = str(info.get("chatgpt_user_id") or claims.get("sub") or "").strip()
        return (account, member) if account and member else None

    mine = principal(token)
    for position, row in enumerate(earlier, start=1):
        if mine is not None and principal(row.secret.reveal()) == mine:
            return (f"warning: this login is the same OpenAI account as openai-codex credential #{position} "
                    f'("{row.raw.get("label")}"). Both logins share one token family, so OpenAI will revoke the older '
                    "one and you gain no extra quota. Log into a different account instead, or keep just one "
                    f"(`hermes auth remove openai-codex {position}`).")
    return ""


# The flows, each ending in a stored login ----------------------------------------------------------


def _codex(ctx: Context, before: list[PoolRow]) -> SignedIn:
    from hermes.model.credentials.login import codex

    section = ctx.sources.config.get("auth")
    flow = str(section.get("codex_login_flow", "device_code")) if isinstance(section, Mapping) else "device_code"
    creds = codex.sign_in(ctx.console, ctx.post(True), browser=ctx.options.browser, configured_flow=flow,
                          open_browser=ctx.options.open_browser, timeout=ctx.options.timeout)
    ctx.check_cancelled()
    source = "manual:loopback_pkce" if creds["source"] == "loopback_pkce" else "manual:device_code"
    return _store_row(ctx, before, creds["tokens"]["access_token"], {
        "auth_type": "oauth", "source": source, "refresh_token": creds["tokens"].get("refresh_token"),
        "base_url": creds.get("base_url"), "last_refresh": creds.get("last_refresh")})


def _anthropic(ctx: Context, before: list[PoolRow]) -> SignedIn:
    from hermes.model.credentials.login import anthropic

    creds = anthropic.sign_in(ctx.console, ctx.post(True))
    ctx.check_cancelled()
    if not creds:
        raise Unfinished("Anthropic OAuth login did not return credentials.")
    return _store_row(ctx, before, creds["access_token"], {
        "auth_type": "oauth", "source": "manual:hermes_pkce", "refresh_token": creds.get("refresh_token"),
        "expires_at_ms": creds.get("expires_at_ms"), "base_url": anthropic.BASE_URL})


def _xai(ctx: Context, before: list[PoolRow]) -> SignedIn:
    from hermes.model.credentials.login import xai

    creds = xai.sign_in(ctx.console, ctx.post(True), timeout=ctx.options.timeout or seconds(20.0),
                        open_browser=ctx.options.open_browser, base_url=xai.BASE_URL)
    ctx.check_cancelled()
    return _store_row(ctx, before, creds["tokens"]["access_token"], {
        "auth_type": "oauth", "source": "manual:device_code", "refresh_token": creds["tokens"].get("refresh_token"),
        "base_url": creds.get("base_url") or xai.BASE_URL, "last_refresh": creds.get("last_refresh")})


def _qwen(ctx: Context, before: list[PoolRow]) -> SignedIn:
    from hermes.model.credentials.login import qwen

    creds = qwen.adopt(ctx.sources.user_home or ctx.places.home, ctx.sources.environ)
    ctx.check_cancelled()
    set_login(ctx.store, "qwen-oauth", {"base_url": creds["base_url"]} if creds.get("base_url") else {})
    return _store_row(ctx, before, creds["api_key"], {"auth_type": "oauth", "source": "manual:qwen_cli",
                                                      "base_url": creds.get("base_url")})


def _minimax(ctx: Context, before: list[PoolRow]) -> SignedIn:
    from hermes.model.credentials.login import minimax

    login, note = minimax.sign_in(ctx.console, ctx.post(True), open_browser=ctx.options.open_browser,
                                  timeout=ctx.options.timeout or seconds(15.0))
    ctx.check_cancelled()
    set_login(ctx.store, "minimax-oauth", login)
    ctx.console.say("✓ MiniMax OAuth login successful.")
    if note:
        ctx.console.say(f"Note from MiniMax: {note}")
    return _store_row(ctx, before, login["access_token"], {
        "auth_type": "oauth", "source": "manual:minimax_oauth", "refresh_token": login.get("refresh_token"),
        "base_url": login.get("inference_base_url")})


def _openrouter(ctx: Context, before: list[PoolRow]) -> SignedIn:
    from hermes.model.credentials.login import openrouter

    key = openrouter.sign_in(ctx.console, ctx.post(True), open_browser=ctx.options.open_browser,
                             timeout=ctx.options.timeout or seconds(300.0))
    ctx.check_cancelled()
    return _store_row(ctx, before, key, {"auth_type": "api_key", "source": "manual:openrouter_pkce",
                                         "base_url": openrouter.BASE_URL})


def _nous(ctx: Context, before: list[PoolRow]) -> SignedIn:
    from hermes.model.credentials.login import nous

    held = ctx.store.read().provider_state("nous") or {}
    signed_in = bool(held.get("access_token")) and held.get("auth_method") != "anonymous"
    shared = nous.read_shared(ctx.places)
    timeout = ctx.options.timeout or seconds(15.0)
    if (not signed_in and shared and shared.get("auth_method") != "anonymous"
            and not grant_expiring(shared, ctx.console.now()) and ctx.options.import_shared is not SharedLogin.SKIP):
        state = _offer_shared(ctx, shared, timeout)
        if state is not None:
            return _save_nous(ctx, state, "Imported")
    options = ctx.options
    state = nous.sign_in(ctx.console, ctx.post(options.tls.verify), portal_url=options.portal_url,
                         inference=options.inference_url, client_id=options.client_id, scope=options.scope,
                         open_browser=options.open_browser, timeout=timeout, tls=options.tls)
    return _save_nous(ctx, state, "Saved")


def grant_expiring(state: Mapping[str, object], now: EpochSeconds) -> bool:
    """The Nous grant behind a login ends within three days (its refresh horizon, else 30 days after approval)."""
    deadline = epoch(state.get("refresh_expires_at"))
    approved = epoch(state.get("grant_obtained_at"))
    deadline = deadline if deadline is not None else (approved + 30 * 86400 if approved is not None else None)
    return deadline is not None and deadline - now <= 3 * 86400


def _offer_shared(ctx: Context, shared: Mapping[str, object], timeout: Seconds) -> dict[str, Any] | None:
    from hermes.model.credentials.login import nous

    console = ctx.console
    if ctx.options.import_shared is SharedLogin.ASK:
        console.say("")
        console.say(f"Found existing Nous OAuth credentials at {nous.shared_path(ctx.places)}")
        try:
            answer = console.ask("Import these credentials? [Y/n]: ").strip()
        except EOFError, KeyboardInterrupt:
            answer = None
        if answer is not None and answer.lower() not in ("", "y", "yes"):
            return None
    console.say("Rehydrating Nous session from shared credentials...")
    try:
        state = {**shared, "tls": Tls().block()}
        return nous.settle({**state, "access_token": ""}, ctx.post(True), timeout, console.now())
    except (LoginFailed, OSError, ValueError) as error:
        if isinstance(error, LoginFailed) and error.relogin:
            nous.forget_shared(ctx.places)
        console.say("Could not refresh shared credentials — falling back to device-code login.")
        return None


def _save_nous(ctx: Context, state: Mapping[str, object], verb: str) -> SignedIn:
    ctx.check_cancelled()
    done = store_nous(ctx.store, ctx.sources, state, ctx.console.now(), label=ctx.options.label.strip())
    ctx.console.say(f'{verb} nous OAuth {"device-code " if verb == "Saved" else ""}credentials: "{done.label}"')
    return done


def store_nous(store: AuthStore, sources: Sources, state: Mapping[str, object], now: EpochSeconds, *,
               label: str = "") -> SignedIn:
    """A Nous login saved as `main` saves one (`persist_nous_credentials`): the provider's login made active, the
    shared copy other profiles import, and its pool row (`device_code`)."""
    from hermes.model.credentials.login import nous

    saved = {**state, **({"label": label} if label else {})}
    set_login(store, "nous", saved)
    home = sources.home or store.path.parent
    nous.write_shared(saved, Places(home, sources.user_home or home, dict(sources.environ)), now)
    row = next((r for r in load(store, "nous", sources) if r.source == "device_code"), None)
    shown = str(row.raw.get("label")) if row else label_from_token(str(state.get("access_token") or ""), "nous-oauth-1")
    return SignedIn("nous", shown, row.id if row else None, "device_code")


FLOWS: Mapping[str, Callable[[Context, list[PoolRow]], SignedIn]] = {
    "nous": _nous, "openai-codex": _codex, "anthropic": _anthropic, "xai-oauth": _xai, "qwen-oauth": _qwen,
    "minimax-oauth": _minimax, "openrouter": _openrouter,
}


# A plugin provider's own sign-in ------------------------------------------------------------------


SIGN_IN_TIMEOUT = seconds(600.0)  # `main`'s plugin PKCE login (DEFAULT_OAUTH_TIMEOUT_SECONDS)


class SignInUI:
    """The console a plugin's `sign_in(ui)` is handed (`hermes_plugin.provider.SignIn`): straight-line calls
    that a terminal answers at once and an `Attempt` turns into `Progress` for a remote client. Every call
    may raise `Cancelled` (the attempt was cancelled)."""

    def __init__(self, console: Console, *, open_browser: bool = True) -> None:
        self._console = console
        self._open_browser = open_browser

    def show(self, text: str) -> None:
        self._console.say(text)

    def open(self, url: str, code: str = "", expires_in: Seconds | None = None) -> None:
        """The person must open *url*, and type the device *code* there when one is given."""
        if code:
            device_instructions(self._console, url, code, open_browser=self._open_browser and not self._console.remote,
                                swallow=True, expires_in=expires_in)
            return
        self._console.show(OpenPage(url))
        self._console.say(f"Open this address to sign in: {url}")
        if self._open_browser and not self._console.remote:
            with contextlib.suppress(Exception):
                self._console.open_url(url)

    def ask(self, question: str, *, secret: bool = False) -> str:
        return (self._console.secret if secret else self._console.ask)(question)

    def redirect(self, authorize: Callable[[str], str], *, callback: str = "/callback", port: int = 0,
                 timeout: Seconds = SIGN_IN_TIMEOUT, label: str = "") -> dict[str, str]:
        """A browser sign-in that comes back to a loopback listener (RFC 8252), as `main`'s plugin PKCE login
        (hermes_cli/auth_oauth_pkce_plugin.py `login`): where a browser here cannot open (SSH, no display), the
        person pastes the address the browser ended on, or presses Enter once a tunnel delivered it."""
        console = self._console
        server = Loopback("127.0.0.1", port, callback, callback_page(label or "Hermes"))
        uri = f"http://127.0.0.1:{server.port}{callback}"
        try:
            url = authorize(uri)
        except BaseException:
            server.server.server_close()
            raise
        wait = seconds(max(5.0, timeout))
        console.say(f"\nOpen this URL to authorize Hermes{f' with {label}' if label else ''}:\n  {url}\n")
        console.say(f"Waiting for callback on {uri} (timeout {int(wait)}s, Ctrl+C to cancel)...")
        console.show(Redirect(url, uri, wait))
        if console.remote or (self._open_browser and not console.graphical):
            ssh_hint(console, uri)
            console.say(PASTE_HINT.format(uri=uri))
            pasted = console.ask("Callback URL (or Enter once the browser says you are signed in): ")
            if pasted.strip():
                server.server.server_close()
                return _callback(pasted)
            wait = seconds(10.0)
        elif self._open_browser:
            with contextlib.suppress(Exception):
                if not console.open_url(url):
                    console.say("Could not open the browser automatically; use the URL above.")
        result = server.wait(wait, console.stop)
        if result is None:
            raise TimeoutError(f"no sign-in came back to {uri} in {int(wait)} s")
        return {key: value for key, value in result.items() if value is not None}

    def wait(self, delay: Seconds) -> None:
        self._console.sleep(delay)

    def now(self) -> EpochSeconds:
        return self._console.now()


PASTE_HINT = ("If you cannot forward the loopback port (for example on a remote VM or container),\n"
              "complete sign-in in your local browser; after the browser shows a connection-refused\n"
              "page for {uri}?code=...&state=..., copy the full URL from the address bar\nand paste it here:\n")
"""`main`'s words (auth_oauth_pkce_plugin `_print_manual_paste_hint`)."""


def _callback(pasted: str) -> dict[str, str]:
    """The query of a pasted callback address (`main`'s `parse_oauth_callback_url`): ValueError for text that
    carries neither `code` nor `error`."""
    cleaned = pasted.strip().strip("\"'<>")
    params = parse_qs(urlsplit(cleaned).query)
    if not any(params.get(k) for k in ("code", "error")):
        raise ValueError("Callback URL must include ?code=...&state=... (or an ?error=... from the provider).")
    return {key: params[key][0] for key in ("code", "state", "error", "error_description") if params.get(key)}


Flow = Callable[["Context", list[PoolRow]], SignedIn]


def plugin_flow(function: Callable[[SignInUI], Mapping[str, object]], *, account: str = "") -> Flow:
    """A plugin's sign-in as a flow `sign_in`/`begin` run. *function* runs the plugin's `sign_in(ui)` and
    returns the pool row its credential is stored as (`access_token` the secret, `label`, `auth_type`,
    `source`, ...: `hermes.plugins` words it), appended to the plugin provider's pool like every login;
    *account*: the row field naming the account, whose earlier rows the new one replaces."""

    def flow(ctx: Context, before: list[PoolRow]) -> SignedIn:
        fields = dict(function(SignInUI(ctx.console, open_browser=ctx.options.open_browser)))
        token = str(fields.pop("access_token", "") or "")
        if not token:
            raise Unfinished(f"The {ctx.provider} sign-in returned no credential.")
        if any(row.secret.reveal() == token for row in before):
            raise Unfinished(f"That credential is already in this profile's {ctx.provider} pool "
                             f"(`hermes auth list {ctx.provider}`).")
        named = str(fields.pop("label", "") or "")
        label = ctx.options.label.strip() or named or ctx.provider
        ctx.check_cancelled()
        added, size = add_row(ctx.store, ctx.provider, {"label": label, "access_token": token, **fields},
                              account=account)
        shown = str(added.raw.get("label"))
        ctx.console.say(f'Added {ctx.provider} credential #{size}: "{shown}"')
        return SignedIn(ctx.provider, shown, added.id, added.source)

    return flow


def sign_in(provider: str, store: AuthStore, sources: Sources, console: Console,
            options: SignInOptions = SignInOptions(), *, post: Callable[[bool | str], Post] = transport,
            flow: Flow | None = None) -> SignedIn:
    """Run *provider*'s sign-in on *console* and store it. Raises `LoginFailed`, `Cancelled`, `KeyError` (no
    sign-in for that provider), or the flow's own `OSError`/`ValueError` (`failure_of` words any of them).
    *flow*: a plugin provider's (`plugin_flow`), else the built-in table's."""
    flow = flow or FLOWS[provider]
    before = list(load(store, provider, sources))
    return flow(Context(provider, store, sources, console, options, post), before)


# Words -------------------------------------------------------------------------------------------


def failure_of(error: BaseException, provider: str, home_name: str = "", *, in_profile: bool = False,
               retry: str = "hermes auth add nous") -> Failure:
    """`main`'s words for a sign-in that ended in *error*, as the terminal prints them. *retry*: the command
    the Nous words tell the person to run again (`hermes portal` from setup and `hermes model --portal`)."""
    if isinstance(error, _flow.Cancelled | KeyboardInterrupt):
        return Failure("cancelled", "Login cancelled.")
    if isinstance(error, LoginFailed):
        return Failure(error.code, f"Login failed: {_login_failed_text(error, home_name, in_profile)}", error.relogin)
    if provider == "nous":
        from hermes.model.credentials.login import nous

        code = getattr(error, "code", "") or ("code_expired" if isinstance(error, nous.CodeExpired) else "")
        return Failure(code or type(error).__name__, "\n".join(_nous_failure_lines(error, retry)))
    if isinstance(error, NotSaved | Unfinished):
        return Failure("not_saved" if isinstance(error, NotSaved) else "unfinished", str(error))
    return Failure(type(error).__name__, str(error) or type(error).__name__)


def _login_failed_text(error: LoginFailed, home_name: str, in_profile: bool) -> str:
    text = str(error)
    if error.code in ("codex_rate_limited", "model_rate_limited") and not error.relogin:
        return text
    if error.relogin:
        selector = f"-p {home_name} " if in_profile else ""
        return f"{text} Run `hermes {selector}model` to re-authenticate."
    if error.provider != "nous" and error.code == "subscription_required":
        return "No active paid subscription found. Please purchase/activate a subscription, then retry."
    if error.provider != "nous" and error.code == "insufficient_credits":
        return "Subscription credits are exhausted. Top up/renew credits, then retry."
    if error.code == "temporarily_unavailable":
        return f"{text} Please retry in a few seconds."
    return text


def _nous_failure_lines(error: BaseException, retry: str) -> list[str]:
    from hermes.model.credentials.login import nous

    if isinstance(error, nous.SignInCopy):
        return str(error).splitlines()
    network = (isinstance(error, NotSent | ConnectionError)
               or (isinstance(error, TimeoutError) and not isinstance(error, nous.CodeExpired))
               or type(error).__name__ == "Unreachable")
    lead = (f"Could not sign in: Hermes could not reach portal.nousresearch.com. Check your internet connection or "
            f"proxy, then run `{retry}` again." if network else
            f"Could not sign in. Run `{retry}` to try again, or `hermes model` to pick a different provider.")
    return [lead, f"  Details: {str(error).strip() or type(error).__name__}"]


# An attempt another thread drives ----------------------------------------------------------------


def _shown(visit: Visit, now: EpochSeconds) -> AwaitingBrowser | Polling:
    """The state a page to visit puts the attempt in."""
    def until(expires_in: Seconds | None) -> EpochSeconds | None:
        return epoch_seconds(now + expires_in) if expires_in else None

    match visit:
        case DeviceCode(url=url, user_code=code, expires_in=expires_in):
            return Polling(url, code, until(expires_in))
        case Redirect(url=url, callback=callback, expires_in=expires_in):
            return AwaitingBrowser(url, callback, until(expires_in))
        case OpenPage(url=url):
            return AwaitingBrowser(url, "")
        case _:
            assert_never(visit)


def _url_of(phase: Progress) -> str:
    match phase:
        case AwaitingBrowser(url=url) | Polling(url=url) | AwaitingAnswer(url=url):
            return url
        case Working() | Done() | Denied() | Expired() | Failed() | Cancelled():
            return ""
        case _:
            assert_never(phase)


class Attempt:
    """One sign-in running on its own thread. Every method may be called from any thread."""

    def __init__(self, ctx: Context, before: list[PoolRow], flow: Flow) -> None:
        self.provider = ctx.provider
        self._flow = flow
        self._changed = threading.Condition()
        self._stop = threading.Event()
        self._answer: list[str] = []
        self._answered = threading.Event()
        self._phase: Progress = Working()
        self._lines: list[str] = []
        self._version = 0
        console = dataclasses.replace(ctx.console, say=self._say, warn=self._say, ask=self._ask, secret=self._secret,
                                      show=self._show, sleep=self._sleep, stop=self._stop)
        self._ctx = dataclasses.replace(ctx, console=console)
        self._thread = threading.Thread(target=self._run, args=(before,), name=f"sign-in:{ctx.provider}", daemon=True)
        self._thread.start()

    def progress(self, wait: Seconds = NO_WAIT) -> Progress:
        """The attempt now; with *wait*, the first change within that many seconds (or now)."""
        with self._changed:
            seen = self._version
            if wait > 0 and self._phase.kind not in TERMINAL:
                self._changed.wait_for(lambda: self._version != seen, timeout=wait)
            return dataclasses.replace(self._phase, lines=tuple(self._lines))

    def answer(self, text: str) -> None:
        """What the user typed for an `AwaitingAnswer` (a pasted code)."""
        with self._changed:
            self._answer.append(text)
        self._answered.set()

    def cancel(self) -> None:
        self._stop.set()
        self._answered.set()

    def wait(self, timeout: Seconds | None = None) -> Progress:
        self._thread.join(timeout)
        return self.progress()

    def _move(self, phase: Progress) -> None:
        with self._changed:
            if phase.kind is not self._phase.kind and phase.kind not in MOVES[self._phase.kind]:
                return
            self._phase = phase
            self._version += 1
            self._changed.notify_all()

    def _say(self, line: str) -> None:
        with self._changed:
            self._lines.append(line)
            self._version += 1
            self._changed.notify_all()

    def _show(self, visit: Visit) -> None:
        self._move(_shown(visit, self._ctx.console.now()))

    def _ask(self, question: str, *, secret: bool = False) -> str:
        before = self._phase
        self._move(AwaitingAnswer(question, secret, _url_of(before)))
        self._say(question)
        while not self._answered.wait(0.2):
            pass
        if self._stop.is_set():
            raise _flow.Cancelled()
        with self._changed:
            self._answered.clear()
            text = self._answer.pop(0) if self._answer else ""
        self._move(Working())
        return text

    def _secret(self, question: str) -> str:
        return self._ask(question, secret=True)

    def _sleep(self, delay: Seconds) -> None:
        if self._stop.wait(max(0.0, delay)):
            raise _flow.Cancelled()

    def _run(self, before: list[PoolRow]) -> None:
        ctx = self._ctx
        try:
            done = self._flow(ctx, before)
        except BaseException as error:
            home = ctx.places.home
            self._move(ended(failure_of(error, ctx.provider, home.name, in_profile=home.parent.name == "profiles")))
            return
        self._move(Done(done))


def begin(provider: str, store: AuthStore, sources: Sources, options: SignInOptions = SignInOptions(), *,
          post: Callable[[bool | str], Post] = transport, console: Console | None = None,
          flow: Flow | None = None) -> Attempt:
    """Start *provider*'s sign-in on its own thread. *console*: the clock, browser opener and environment
    the flow sees (its output and questions always go through the attempt). Raises `KeyError` when the
    provider has no sign-in."""
    chosen = flow or FLOWS[provider]
    before = list(load(store, provider, sources))
    base = console or Console(environ=dict(sources.environ))
    return Attempt(Context(provider, store, sources, base, options, post), before, chosen)


def begin_desktop_nous(store: AuthStore, sources: Sources, console: Console, *, upgrade: bool,
                       post: Callable[[], Post]) -> Attempt:
    """Pin the initial login before launching the browser. Never seed a pool while awaiting consent."""
    from hermes.model.credentials.login import free_tier, handoff, nous

    prior = store.read()
    options = SignInOptions(open_browser=False, import_shared=SharedLogin.SKIP)

    def flow(ctx: Context, _before: list[PoolRow]) -> SignedIn:
        site, terminal = ctx.places, ctx.console
        previous = handoff.guest(prior, site)
        if upgrade != (previous is not None):
            raise ValueError("The free-tier login changed. Check this profile and sign in again.")
        ctx.check_cancelled()
        send, timeout = post(), seconds(15)
        if previous is not None:
            state = free_tier.upgrade(terminal, send, timeout=timeout, open_browser=False, previous=previous).state
        else:
            state = nous.sign_in(terminal, send, portal_url=options.portal_url, inference=options.inference_url,
                                 client_id=options.client_id, scope=options.scope, open_browser=False,
                                 timeout=timeout, tls=options.tls)
        with store.lock():
            ctx.check_cancelled()
            now = terminal.now()
            done = handoff.save(store, site, prior, state, now, lambda: store_nous(store, sources, state, now))
        if previous is None:
            return done
        try:
            outcome = handoff.transfer_guest(store, site, previous, send, terminal.now)
        except (OSError, ValueError):
            # The account is already saved. Keep the private retry record.
            outcome = handoff.Outcome("retrying")
        return dataclasses.replace(done, transfer=outcome)

    return Attempt(Context("nous", store, sources, console, options), [], flow)


def providers() -> frozenset[str]:
    """The providers with a sign-in flow."""
    return frozenset(FLOWS)


__all__ = [
    "DENIED_CODES",
    "EXPIRED_CODES",
    "MOVES",
    "TERMINAL",
    "Attempt",
    "AwaitingAnswer",
    "AwaitingBrowser",
    "Cancelled",
    "Context",
    "Denied",
    "Done",
    "Ended",
    "Expired",
    "Failed",
    "Failure",
    "Flow",
    "NotSaved",
    "Polling",
    "Progress",
    "SharedLogin",
    "SignInOptions",
    "SignInUI",
    "SignedIn",
    "State",
    "Tls",
    "Unfinished",
    "Working",
    "add_row",
    "begin",
    "begin_desktop_nous",
    "ended",
    "failure_of",
    "grant_expiring",
    "plugin_flow",
    "providers",
    "set_login",
    "sign_in",
    "store_nous",
]
