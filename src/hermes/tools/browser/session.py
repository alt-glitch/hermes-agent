"""One conversation's browsers: its sessions (one per cache key), the harness daemons it drove, its CDP
supervisor and its live `/browser connect` endpoint. It lives on `ConversationState` and ends with it.

A session is created in `main`'s precedence: the CDP override, else the hybrid `::local` sidecar (a
private URL under a cloud provider), else the cloud provider (a failing provider falls back to a local
browser and says so), else the local engine (Chromium, or `lightpanda serve`). A session idle for
`browser.inactivity_timeout`, or left from an earlier turn (unless `browser.headed`), is closed.
"""

import enum
import logging
import threading
import uuid
from collections.abc import Callable, Generator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from hermes.tools.browser import cloud as _cloud
from hermes.tools.browser import harness, persistent, real_profile
from hermes.tools.browser.local import LaunchError, LocalBrowser, launch_chromium, launch_lightpanda
from hermes.tools.browser.settings import Settings, read
from hermes.tools.browser.supervisor import Supervisor
from hermes.tools.net import Http
from hermes.tools.registry.types import ConversationState, ToolContext

logger = logging.getLogger(__name__)

LOCAL_SUFFIX = "::local"
REAL_PROFILE_SUFFIX = "::real-profile"   # browser_exec's `local=true` under a cloud provider
_KEY = "browser"
PROVIDER_CLASS = {"browser-use": "BrowserUseBrowserProvider", "browserbase": "BrowserbaseBrowserProvider",
                  "firecrawl": "FirecrawlBrowserProvider"}


class Kind(enum.Enum):
    OVERRIDE = "cdp"
    CHROMIUM = "local"
    LIGHTPANDA = "lightpanda"
    CLOUD = "cloud"


@dataclass
class Session:
    key: str
    kind: Kind
    cdp_url: str
    turn: int
    local: LocalBrowser | persistent.ProfileUse | None = None          # owned by this session (None: shared or remote)
    cloud: tuple[_cloud.CloudSession, _cloud.Release] | None = None
    environ: Mapping[str, str] = field(default_factory=dict)   # what the release request may use
    fallback_reason: str | None = None
    real_profile_note: str | None = None   # the consented profile could not load: this is a fresh browser
    shared_profile: bool = False           # the home's real-profile browser: other conversations use it too

    def stop(self) -> None:
        if self.local is not None:
            self.local.stop()
        if self.cloud is not None:
            _cloud.release(Http(self.environ), self.cloud[1], self.cloud[0])

    def dead(self, shared: persistent.ProfileUse | None) -> bool:
        if self.local is not None:
            return not self.local.alive()
        return self.kind is Kind.CHROMIUM and (shared is None or not shared.alive() or shared.cdp_url != self.cdp_url)


def resolve_cdp(url: str, ctx: ToolContext) -> str:
    """A concrete `ws://.../devtools/browser/...` endpoint for *url* (an HTTP discovery root or a bare
    `ws://host:port` is resolved through `/json/version`); the raw value when discovery fails."""
    raw = url.strip()
    lowered = raw.lower()
    if not raw or "/devtools/browser/" in lowered:
        return raw
    root = raw
    if lowered.startswith(("ws://", "wss://")):
        rest = raw.split("://", 1)[1]
        if "/" in rest.rstrip("/") or not rest.rstrip("/").rsplit(":", 1)[-1].isdigit():
            return raw
        root = ("http://" if lowered.startswith("ws://") else "https://") + rest
    version = root if root.lower().endswith("/json/version") else root.rstrip("/") + "/json/version"
    try:
        found = Http(ctx.environ, cancel=ctx.cancel, timeout=10.0).get(version).json().get("webSocketDebuggerUrl")
    except (OSError, ValueError, AttributeError) as exc:
        logger.warning("Failed to resolve CDP endpoint: %s", type(exc).__name__)
        return raw
    return str(found).strip() if found else raw


class BrowserConnection:
    """All processes owned by one connection. A reconnect swaps the entire set
    before shutting down the old one, even if a launch is still in flight."""

    def __init__(self, endpoint: str) -> None:
        self.endpoint = endpoint
        self.user_data_dir = ""
        self.namespace = uuid.uuid4().hex
        self.lock = threading.Lock()
        self._startup = threading.Lock()
        self.closed = False
        self.sessions: dict[str, Session] = {}
        self.shared: persistent.ProfileUse | None = None
        self.daemons: set[harness.Daemon] = set()
        self.supervisor: Supervisor | None = None
        self.sidecar_routes: dict[str, bool] = {}
        # browser_exec routes whose `local=true` real profile could not load: they stay on the fresh local
        # browser they fell back to instead of swapping browsers mid-task once the profile frees up.
        self.real_profile_fell_back: set[str] = set()

    def _remove_dead(self, session: Session) -> None:
        with self.lock:
            if self.sessions.pop(session.key, None) is None:
                return
            supervisor = self.supervisor if self.supervisor and self.supervisor.url == session.cdp_url else None
            if supervisor is not None:
                self.supervisor = None
            daemons = {d for d in self.daemons if d.name in _names_of(session.key)}
            self.daemons.difference_update(daemons)
            shared = None
            if self.shared is not None and not self.shared.alive():
                shared, self.shared = self.shared, None
        if supervisor is not None:
            supervisor.stop()
        for daemon in daemons:
            harness.stop_daemon(daemon)
        session.stop()
        if shared is not None:
            shared.stop()

    def close(self) -> None:
        with self.lock:
            self.closed = True
            sessions, self.sessions = self.sessions, {}
            supervisor, self.supervisor = self.supervisor, None
            daemons, self.daemons = self.daemons, set()
            shared, self.shared = self.shared, None
        if supervisor is not None:
            supervisor.stop()
        for daemon in daemons:
            harness.stop_daemon(daemon)
        for session in sessions.values():
            session.stop()
        if shared is not None:
            shared.stop()

    def _check(self, ctx: ToolContext) -> None:
        ctx.check_profile()
        if self.closed or ctx.cancel.is_set:
            raise LaunchError("Browser connection closed or interrupted.")

    def session(self, ctx: ToolContext, settings: Settings, key: str) -> Session:
        # Serialize duplicate starts without making close wait for a remote service.
        with self._startup:
            self._check(ctx)
            with self.lock:
                if self.shared is not None and self.shared.alive():
                    self.shared.verify(settings.user_data_dir)
                existing = self.sessions.get(key)
                if existing is not None and not existing.dead(self.shared):
                    return existing
            if existing is not None:
                self._remove_dead(existing)
            with ExitStack() as cleanup:
                created = self._create(ctx, settings, key)
                cleanup.callback(created.stop)
                if created.kind is Kind.CLOUD:
                    self._check(ctx)
                    created.cdp_url = resolve_cdp(created.cdp_url, ctx)
                self._check(ctx)
                with self.lock:
                    if self.closed or ctx.cancel.is_set:
                        raise LaunchError("Browser connection closed or interrupted.")
                    # The home's real-profile browser stays on its session (its lease is released with it);
                    # a `browser.user_data_dir` browser is the connection's one shared browser.
                    if isinstance(created.local, persistent.ProfileUse) and not created.shared_profile:
                        created.local.verify(settings.user_data_dir)
                        # Transfer the new process to the connection only on publication.
                        self.shared, created.local = created.local, None
                    self.sessions[key] = created
                cleanup.pop_all()
                return created

    def _create(self, ctx: ToolContext, settings: Settings, key: str) -> Session:
        self._check(ctx)
        if key.endswith(REAL_PROFILE_SUFFIX):
            return self._create_real_profile(ctx, settings, key)
        if settings.cdp_override and not key.endswith(LOCAL_SUFFIX):
            return Session(key, Kind.OVERRIDE, resolve_cdp(settings.cdp_override, ctx), ctx.turn)
        if key.endswith(LOCAL_SUFFIX) or settings.cloud is None:
            return self._create_local(ctx, settings, key)
        cloud = settings.cloud
        try:
            made = _cloud.create(cloud, Http(ctx.environ, cancel=ctx.cancel), ctx.environ, key)
        except Exception as exc:
            self._check(ctx)
            name = PROVIDER_CLASS.get(cloud.name, cloud.name)
            logger.warning("Cloud provider %s failed (%s); falling back to local Chromium for %s", name, exc, key)
            try:
                local = self._create_local(ctx, settings, key)
            except LaunchError as local_error:
                raise LaunchError(f"Cloud provider {name} failed ({exc}) and local "
                                  f"fallback also failed ({local_error})") from exc
            local.fallback_reason = str(exc)
            return local
        return Session(key, Kind.CLOUD, made[0].cdp_url, ctx.turn, cloud=made, environ=dict(ctx.environ))

    def _create_local(self, ctx: ToolContext, settings: Settings, key: str) -> Session:
        """The one place the real profile or a fresh browser is decided. A consented profile that cannot
        load gives a fresh browser carrying the reason, so the first result tells the model it is signed out.
        The private-URL sidecar never loads the profile: the user's cookies must not reach a host the model
        chose."""
        self._check(ctx)
        note = None
        if not settings.real_profile:
            real_profile.revoke(Path(ctx.home.path))
        elif not key.endswith(LOCAL_SUFFIX):
            try:
                return self._create_real_profile(ctx, settings, key)
            except LaunchError as exc:
                logger.warning("real-profile unavailable for %s, using a fresh browser: %s", key, exc)
                note = real_profile.fallback_note(str(exc))
        made = self._create_fresh(ctx, settings, key)
        made.real_profile_note = note
        return made

    def _create_real_profile(self, ctx: ToolContext, settings: Settings, key: str) -> Session:
        """The profile's real-profile browser (one per home, shared by its conversations); LaunchError says why
        it cannot serve."""
        with real_profile.home_lock(Path(ctx.home.path)):
            launch, error = real_profile.plan(ctx, settings, settings.real_profile_pin,
                                              settings.real_profile_autoclose)
            if launch is None:
                raise LaunchError(error or "")
            lease = persistent.acquire(ctx, launch.settings, persistent.Hooks(launch.prepare, launch.verify))
        logger.info("Created real-profile local session for %s (%s)", key, launch.browser)
        return Session(key, Kind.CHROMIUM, lease.cdp_url, ctx.turn, local=lease, shared_profile=True)

    def _create_fresh(self, ctx: ToolContext, settings: Settings, key: str) -> Session:
        if settings.engine == "lightpanda":
            name = "lp_" + key.replace(":", "_").replace("@", "_")[:48]
            browser = launch_lightpanda(ctx, name, block_private=not settings.local_backend)
            return Session(key, Kind.LIGHTPANDA, browser.cdp_url, ctx.turn, local=browser)
        if settings.user_data_dir:
            with self.lock:
                if self.shared is not None and self.shared.alive():
                    return Session(key, Kind.CHROMIUM, self.shared.cdp_url, ctx.turn)
            lease = persistent.acquire(ctx, settings)
            return Session(key, Kind.CHROMIUM, lease.cdp_url, ctx.turn, local=lease)
        browser = launch_chromium(ctx, settings, key)
        return Session(key, Kind.CHROMIUM, browser.cdp_url, ctx.turn, local=browser)

    # --- the supervisor ---------------------------------------------------------------------

    def supervise(self, ctx: ToolContext, url: str, settings: Settings,
                  redact: Callable[[str], str]) -> Supervisor | None:
        """The conversation's supervisor on *url* (restarted when the endpoint changed). A failed attach
        never fails the call."""
        with self._startup:
            with self.lock:
                if self.closed:
                    return None
                current = self.supervisor
            return self._attach(ctx, url, settings, redact, current)

    def _attach(self, ctx: ToolContext, url: str, settings: Settings, redact: Callable[[str], str],
                current: Supervisor | None) -> Supervisor | None:
        if current is not None and current.url == url and current.alive():
            return current
        if current is not None:
            current.stop()
        try:
            made = Supervisor(url, ctx.environ, settings.dialog_policy, settings.dialog_timeout, redact)
        except Exception as exc:
            logger.debug("CDP supervisor attach failed (non-fatal): %s", exc)
            made = None
        with self.lock:
            if not self.closed:
                self.supervisor = made
                return made
        if made is not None:
            made.stop()
        return None


class BrowserState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.connection = BrowserConnection("")
        self.notes: dict[str, str] = {}
        self.noted: set[str] = set()
        self.secrets: set[str] = set()  # values the vault typed: masked in every output
        self._timer: threading.Timer | None = None
        self._turn: int | None = None
        self._active = 0

    @property
    def live_cdp(self) -> str:
        return self.connection.endpoint

    @property
    def sessions(self) -> dict[str, Session]:
        return self.connection.sessions

    @property
    def supervisor(self) -> Supervisor | None:
        return self.connection.supervisor

    @contextmanager
    def activity(self, ctx: ToolContext) -> Generator[tuple[BrowserConnection, Settings]]:
        """Only idle time counts. A late reply cannot rearm a closed connection."""
        with self.lock:
            settings = read(ctx, self.live_cdp)
            stale = self._turn is not None and ctx.turn != self._turn and not settings.headed
            self._turn = ctx.turn
            changed = self.connection.user_data_dir != settings.user_data_dir
            previous = self._replace() if stale or changed else None
            run = self.connection
            run.user_data_dir = settings.user_data_dir
            self._active += 1
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        try:
            if previous is not None:
                previous.close()
            yield run, settings
        finally:
            with self.lock:
                if run is self.connection:
                    self._active -= 1
                    if self._active == 0 and (run.sessions or run.daemons or run.shared or run.supervisor):
                        delay = min(settings.inactivity_timeout, threading.TIMEOUT_MAX / 2)
                        self._timer = threading.Timer(delay, self._reap)
                        self._timer.daemon = True
                        self._timer.start()

    def _reap(self) -> None:
        with self.lock:
            if self._timer is not threading.current_thread() or self._active:
                return
            previous = self._replace()
        previous.close()

    def _replace(self, endpoint: str | None = None) -> BrowserConnection:
        previous = self.connection
        with previous.lock:
            previous.closed = True
        self.connection = BrowserConnection(previous.endpoint if endpoint is None else endpoint)
        self._active = 0
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        return previous

    def close(self, endpoint: str | None = None) -> None:
        with self.lock:
            previous = self._replace(endpoint)
        previous.close()


def _names_of(key: str) -> set[str]:
    """The harness daemon names that drive session *key*'s browser."""
    base = key.removesuffix(LOCAL_SUFFIX).removesuffix(REAL_PROFILE_SUFFIX)
    name = base.removeprefix("bu-named-") if base.startswith("bu-named-") else "default"
    if key.endswith(REAL_PROFILE_SUFFIX):
        return {f"_rp_{name}"[:64]}
    return {f"_local_{name}"[:64]} if key.endswith(LOCAL_SUFFIX) else {name}


def of(conversation: ConversationState) -> BrowserState:
    """The conversation's browser state, created on first use and closed with the conversation."""
    lock = conversation.extra.setdefault(_KEY + ".lock", threading.Lock())
    with lock:
        found = conversation.extra.get(_KEY)
        if isinstance(found, BrowserState):
            return found
        made = BrowserState()
        conversation.extra[_KEY] = made
        conversation.on_close(made.close)
        return made


def connect(conversation: ConversationState, url: str) -> None:
    """`/browser connect`: every later browser call of *conversation* drives the browser at *url* (a
    `ws://.../devtools/browser/...` endpoint or an HTTP discovery root). The browsers and harness daemons
    bound to the previous endpoint are closed: a daemon keeps the endpoint it started with."""
    of(conversation).close(url.strip())


def disconnect(conversation: ConversationState) -> None:
    """`/browser disconnect`: back to the configured backend."""
    connect(conversation, "")


def live_endpoint(conversation: ConversationState) -> str:
    """The `/browser connect` endpoint in effect ("" when none)."""
    return of(conversation).live_cdp
