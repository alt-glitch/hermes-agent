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
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field

from hermes.core.units import Seconds
from hermes.tools.browser import cloud as _cloud
from hermes.tools.browser import harness
from hermes.tools.browser.local import LaunchError, LocalBrowser, launch_chromium, launch_lightpanda
from hermes.tools.browser.settings import Settings
from hermes.tools.browser.supervisor import Supervisor
from hermes.tools.net import Http
from hermes.tools.registry.types import ConversationState, ToolContext

logger = logging.getLogger(__name__)

LOCAL_SUFFIX = "::local"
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
    local: LocalBrowser | None = None          # owned by this session (None: shared or remote)
    cloud: tuple[_cloud.CloudSession, _cloud.Release] | None = None
    environ: Mapping[str, str] = field(default_factory=dict)   # what the release request may use
    fallback_reason: str | None = None

    def dead(self, shared: LocalBrowser | None) -> bool:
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


class BrowserState:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.sessions: dict[str, Session] = {}
        self.shared: LocalBrowser | None = None     # the one Chromium of a persistent profile
        self.daemons: set[harness.Daemon] = set()
        self.supervisor: Supervisor | None = None
        self.live_cdp = ""                           # `/browser connect`
        self.sidecar_routes: dict[str, bool] = {}
        self.notes: dict[str, str] = {}
        self.noted: set[str] = set()
        self.secrets: set[str] = set()               # values the vault typed: masked in every output
        self._timer: threading.Timer | None = None
        self._turn: int | None = None
        self._generation = 0
        self._active = 0

    # --- lifecycle --------------------------------------------------------------------------

    def new_turn(self, turn: int, headed: bool) -> None:
        """`main` closes a task's browsers at the end of every turn unless the window is headed."""
        with self.lock:
            stale = self._turn is not None and turn != self._turn and not headed
            self._turn = turn
            keys = [k for k, s in self.sessions.items() if s.turn != turn] if stale else []
        for key in keys:
            self.close_session(key)

    @contextmanager
    def activity(self, timeout: Seconds) -> Generator[None]:
        """Only idle time counts. A late reply cannot rearm a closed browser."""
        with self.lock:
            generation = self._generation
            self._active += 1
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        try:
            yield
        finally:
            with self.lock:
                if generation == self._generation:
                    self._active -= 1
                    if self._active == 0 and (self.sessions or self.daemons):
                        self._timer = threading.Timer(min(timeout, threading.TIMEOUT_MAX / 2), self._reap)
                        self._timer.daemon = True
                        self._timer.start()

    def _reap(self) -> None:
        with self.lock:
            if self._timer is threading.current_thread() and not self._active:
                self.close()

    def close_session(self, key: str) -> None:
        with self.lock:
            session = self.sessions.pop(key, None)
            supervisor = self.supervisor if session and self.supervisor and \
                self.supervisor.url == session.cdp_url else None
            if supervisor is not None:
                self.supervisor = None
            shared_left = any(s.local is None and s.kind is Kind.CHROMIUM for s in self.sessions.values())
            shared = self.shared if not shared_left else None
            if shared is not None:
                self.shared = None
        if supervisor is not None:
            supervisor.stop()
        if session is None:
            return
        for daemon in [d for d in self.daemons if d.name in _names_of(key)]:
            harness.stop_daemon(daemon)
            self.daemons.discard(daemon)
        if session.local is not None:
            session.local.stop()
        if shared is not None and session.kind is Kind.CHROMIUM:
            shared.stop()
        if session.cloud is not None:
            _cloud.release(Http(session.environ), session.cloud[1], session.cloud[0])

    def close(self) -> None:
        with self.lock:
            self._generation += 1
            self._active = 0
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            keys = list(self.sessions)
            supervisor, self.supervisor = self.supervisor, None
            daemons, self.daemons = set(self.daemons), set()
        if supervisor is not None:
            supervisor.stop()
        for daemon in daemons:
            harness.stop_daemon(daemon)
        for key in keys:
            self.close_session(key)
        with self.lock:
            shared, self.shared = self.shared, None
        if shared is not None:
            shared.stop()

    # --- sessions ---------------------------------------------------------------------------

    def session(self, ctx: ToolContext, settings: Settings, key: str) -> Session:
        with self.lock:
            existing = self.sessions.get(key)
            if existing is not None and not existing.dead(self.shared):
                return existing
        if existing is not None:
            logger.info("Replacing dead browser session for %s", key)
            self.close_session(key)
        created = self._create(ctx, settings, key)
        with self.lock:
            self.sessions[key] = created
        return created

    def _create(self, ctx: ToolContext, settings: Settings, key: str) -> Session:
        if settings.cdp_override and not key.endswith(LOCAL_SUFFIX):
            return Session(key, Kind.OVERRIDE, resolve_cdp(settings.cdp_override, ctx), ctx.turn)
        if key.endswith(LOCAL_SUFFIX) or settings.cloud is None:
            return self._create_local(ctx, settings, key)
        cloud = settings.cloud
        try:
            made = _cloud.create(cloud, Http(ctx.environ, cancel=ctx.cancel), ctx.environ, key)
        except Exception as exc:
            name = PROVIDER_CLASS.get(cloud.name, cloud.name)
            logger.warning("Cloud provider %s failed (%s); falling back to local Chromium for %s", name, exc, key)
            try:
                local = self._create_local(ctx, settings, key)
            except LaunchError as local_error:
                raise LaunchError(f"Cloud provider {name} failed ({exc}) and local "
                                  f"fallback also failed ({local_error})") from exc
            local.fallback_reason = str(exc)
            return local
        return Session(key, Kind.CLOUD, resolve_cdp(made[0].cdp_url, ctx), ctx.turn, cloud=made,
                       environ=dict(ctx.environ))

    def _create_local(self, ctx: ToolContext, settings: Settings, key: str) -> Session:
        if settings.engine == "lightpanda":
            name = "lp_" + key.replace(":", "_").replace("@", "_")[:48]
            browser = launch_lightpanda(ctx, name, block_private=not settings.local_backend)
            return Session(key, Kind.LIGHTPANDA, browser.cdp_url, ctx.turn, local=browser)
        if not settings.user_data_dir:
            browser = launch_chromium(ctx, settings, key)
            return Session(key, Kind.CHROMIUM, browser.cdp_url, ctx.turn, local=browser)
        with self.lock:
            shared = self.shared if self.shared is not None and self.shared.alive() else None
        if shared is None:
            shared = launch_chromium(ctx, settings, f"profile:{settings.user_data_dir}")
            with self.lock:
                self.shared = shared
        return Session(key, Kind.CHROMIUM, shared.cdp_url, ctx.turn)

    # --- the supervisor ---------------------------------------------------------------------

    def supervise(self, ctx: ToolContext, url: str, settings: Settings,
                  redact: Callable[[str], str]) -> Supervisor | None:
        """The conversation's supervisor on *url* (restarted when the endpoint changed). A failed attach
        never fails the call."""
        with self.lock:
            current = self.supervisor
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
            self.supervisor = made
        return made


def _names_of(key: str) -> set[str]:
    """The harness daemon names that drive session *key*'s browser."""
    base = key.removesuffix(LOCAL_SUFFIX)
    name = base.removeprefix("bu-named-") if base.startswith("bu-named-") else "default"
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
    state = of(conversation)
    state.close()
    with state.lock:
        state.live_cdp = url.strip()


def disconnect(conversation: ConversationState) -> None:
    """`/browser disconnect`: back to the configured backend."""
    connect(conversation, "")


def live_endpoint(conversation: ConversationState) -> str:
    """The `/browser connect` endpoint in effect ("" when none)."""
    return of(conversation).live_cdp
