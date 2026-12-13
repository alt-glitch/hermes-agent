"""One connection to one MCP server, driven by its own supervisor thread.

The supervisor is the only code that opens a session (`client.connect`), so a connection makes at most
one connect attempt at a time by construction. Every state change goes through `Lifecycle.fire`.
Callers never connect; they `ensure()` (which wakes the supervisor and waits a bounded time) and then
`request()`. A request in flight when the transport dies fails with `Closed(in_flight=True)` and is not
re-sent here: `calls` decides, from what the tool is known to do, whether a retry is safe.
"""

import enum
import errno
import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

<<<<<<< HEAD
from hermes.core.paths import expand_user
from hermes.core.profiles.ownership import ProfileOwner
=======
from hermes.core.platform import Search, which
>>>>>>> rw-tools
from hermes.model import Cancel
from hermes.tools.mcp.client.attempt import (
    Closed,
    Discovered,
    MissingCommand,
    Opener,
    Plan,
    Refused,
    RpcError,
    falls_back_to_sse,
    missing,
    sdk,
)
from hermes.tools.mcp.client.environment import stdio_env
from hermes.tools.mcp.client.lifecycle import Event, Lifecycle, Park, State
from hermes.tools.mcp.client.runtime import Runtime
from hermes.tools.mcp.client.tokens import Tokens
from hermes.tools.mcp.config import ServerConfig
from hermes.tools.mcp.config import Transport as Kind

if TYPE_CHECKING:
    from hermes.tools.mcp.client.session import Live
    from hermes.tools.registry.types import ToolContext

logger = logging.getLogger(__name__)

MAX_PAGES = 50
<<<<<<< HEAD
_STABLE_SECONDS = 180  # one full default keepalive interval, including idle stdio children
_MIN_READ_TIMEOUT = 300.0
_FALLBACK_TO_SSE = frozenset({400, 405, 406, 411})
=======
>>>>>>> rw-tools

__all__ = ["Connection", "Discovered", "Hooks", "MissingCommand", "describe"]


def _declined(_conn: Connection, _params: Mapping[str, Any]) -> Mapping[str, Any]:
    return {"action": "decline"}


def _refused(_conn: Connection, _params: Mapping[str, Any]) -> Mapping[str, Any]:
    raise RpcError(-1, "Sampling is not available in this session")


class Chore(enum.Enum):
    """Work a live connection's supervisor does between waits (no thread of its own)."""

    RELIST = "relist"                    # the server said its tool list changed
    PING = "ping"                        # an idle HTTP session is due a keepalive


@dataclass(frozen=True, slots=True)
class Hooks:
    """What a connection asks of its owner."""

    elicit: Callable[[Connection, Mapping[str, Any]], Mapping[str, Any]] = _declined
    sample: Callable[[Connection, Mapping[str, Any]], Mapping[str, Any]] = _refused
    changed: Callable[[Connection], None] = lambda _c: None        # the tool list changed
    connected: Callable[[Connection], None] = lambda _c: None      # a session went live
    auth: Callable[[ServerConfig], Tokens | None] = lambda _s: None   # the token files of an attempt


class Connection:
    def __init__(self, config: ServerConfig, *, environ: Mapping[str, str], cwd: str, stderr_log: Path | None,
<<<<<<< HEAD
                 hooks: Hooks, sampling: bool = False, transports: Transports | None = None,
                 owner: ProfileOwner | None = None) -> None:
        home = environ.get("HERMES_HOME")
        self._owner = owner or (ProfileOwner.bind(Path(home)) if home else None)
=======
                 hooks: Hooks, sampling: bool = False, transports: Opener | None = None,
                 runtime: Runtime | None = None) -> None:
>>>>>>> rw-tools
        self.config, self.environ, self.cwd, self.stderr_log = config, environ, cwd, stderr_log
        self.hooks, self.sampling, self._transports = hooks, sampling, transports
        self._runtime, self._own_runtime = runtime or Runtime(f"mcp-{config.name}"), runtime is None
        self.life = Lifecycle()
        self.error = ""                      # why the last attempt failed, for status and refusals
        self.discovered: Discovered | None = None
        self.generation = 0                  # bumped whenever the tool list changes
        self.callers: list[ToolContext] = []
        self._cond = threading.Condition()
<<<<<<< HEAD
        self._session: Session | None = None
=======
        self._session: Live | None = None
        self._opening = False                # an attempt is connecting (close() waits for it to finish)
        self._attempting: Live | None = None # ... and its session, once it runs (close() stops it)
>>>>>>> rw-tools
        self._sse = config.transport is Kind.SSE
        self._woken = False
        self._in_flight = 0
        self._live_since = 0.0
        self._last_used = time.monotonic()
        self._thread: threading.Thread | None = None   # the supervisor: every connect, ping, re-list and close
        self._chores: set[Chore] = set()     # work the supervisor does next, outside the lock
        self._retired: Live | None = None    # a recycled session the supervisor closes next

    # --- what callers see ----------------------------------------------------------------------

    @property
    def state(self) -> State:
        return self.life.state

    @property
    def name(self) -> str:
        return self.config.name

    def start(self) -> None:
        """Begin connecting (no wait). Idempotent."""
        with self._cond:
            if self._thread is None and self.life.state is not State.CLOSED:
                self._thread = threading.Thread(target=self._supervise, daemon=True, name=f"mcp-{self.name}")
                self._thread.start()
            self._wake_locked()

    def wake(self) -> None:
        """Ask for a connection now: start a lazy or recycled one, skip a backoff, probe a parked one
        (unless only new credentials or config could revive it)."""
        self.start()

    def ensure(self, wait: float, cancel: Cancel | None = None) -> bool:
        """Live within *wait* seconds? Wakes the supervisor first."""
        self.wake()
        deadline = time.monotonic() + wait
        with self._cond:
            while self.life.state is not State.LIVE:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or self.life.state is State.CLOSED or (cancel is not None and cancel.is_set):
                    return False
                if self.life.state is State.PARKED and self.life.park is not Park.TRANSIENT:
                    return False
                self._cond.wait(min(remaining, 0.25))
            return True

    def settled(self, wait: float) -> None:
        """Wait up to *wait* seconds for the first attempt to finish, either way."""
        deadline = time.monotonic() + wait
        with self._cond:
            while self.life.state in (State.IDLE, State.CONNECTING) and self._thread is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                self._cond.wait(min(remaining, 0.25))

    def _check_owner(self) -> None:
        if self._owner:
            self._owner.check()

    def request(self, method: str, params: Mapping[str, Any] | None, *, timeout: float,
                cancel: Cancel | None = None, caller: ToolContext | None = None) -> Any:
        with self._cond:
            session = self._session
            if session is None or self.life.state is not State.LIVE:
                raise Closed(f"MCP server '{self.name}' is not connected")
            self._in_flight += 1
            if caller is not None:
                self.callers.append(caller)
        progress = None if caller is None else (lambda text: caller.progress(f"{self.name}: {text}"))
        try:
<<<<<<< HEAD
            self._check_owner()
            result = session.request(method, params, timeout=timeout, cancel=cancel)
            self._check_owner()
            with self._cond:
                if self._session is session:
                    self.life.rapid_drops = 0
            return result
        except Closed:
            # A writer can see EPIPE before the reader sees EOF. Retire this exact
            # session before the caller decides whether a retry is safe.
            if self.config.transport is Kind.STDIO:
                session.close()
            raise
=======
            return session.request(method, params, timeout=timeout, cancel=cancel, progress=progress)
>>>>>>> rw-tools
        finally:
            with self._cond:
                self._in_flight -= 1
                self._last_used = time.monotonic()
                if caller is not None and caller in self.callers:
                    self.callers.remove(caller)
                self._cond.notify_all()

    def close(self) -> None:
        """Closed when it returns: the live session and any attempt in progress are shut, so a rebuilt
        connection never runs beside this one (one server process per server)."""
        with self._cond:
            if self.life.state is State.CLOSED:
                return
            self.life.fire(Event.CLOSE)
            session, self._session = self._session, None
            attempting = self._attempting if self._opening else None
            self._cond.notify_all()
        for open_ in (session, attempting):
            if open_ is not None:
                open_.close()
        if self._opening:            # an attempt is connecting: it closes its session once it has one
            deadline = time.monotonic() + max(1.0, self.config.connect_timeout) * 2 + 8.0
            with self._cond:
                while self._opening and time.monotonic() < deadline:
                    self._cond.wait(max(0.0, deadline - time.monotonic()))
        if self._own_runtime:
            self._runtime.close()

    def reconnect(self) -> None:
        """Drop the live session (a stale HTTP session, fresh credentials); the supervisor rebuilds it."""
        with self._cond:
            session = self._session
        if session is not None:
            session.close()

    # --- the supervisor ------------------------------------------------------------------------

    def _wake_locked(self) -> None:
        self._woken = True
        self._cond.notify_all()

    def _supervise(self) -> None:
        while True:
            with self._cond:
                chores, self._chores = self._chores, set()
                retired, self._retired = self._retired, None
                if not chores and retired is None and not self._step_locked():
                    return
            if chores or retired is not None:
                self._do(chores, retired)          # outside the lock: these talk to the server
            elif self.life.state is State.CONNECTING:
                self._attempt()

    def _step_locked(self) -> bool:
        """One move of the state machine while nothing else is due; False once closed."""
        state = self.life.state
        if state is State.CLOSED:
            return False
        if state in (State.IDLE, State.RECYCLED):
            if not self._woken:
                self._cond.wait()
                return True
            self.life.fire(Event.START)
        elif state is State.DEGRADED:
            if not self._sleep_locked(self.life.backoff()):
                return True
            self.life.fire(Event.RETRY)
        elif state is State.PARKED:
            if not self._sleep_locked(self.life.probe_after()):
                return True
            self.life.fire(Event.WAKE)
        elif state is State.LIVE:
            self._watch_locked()
            return True
        self._woken = False
        self._cond.notify_all()
        return True

    def _do(self, chores: set[Chore], retired: Live | None) -> None:
        if retired is not None:
            retired.close()
        if Chore.PING in chores:
            self._ping()
        if Chore.RELIST in chores:
            self._relist()

    def _sleep_locked(self, seconds: float | None) -> bool:
        """Wait out a backoff or probe interval; a wake ends it early. False when the state moved."""
        state, deadline = self.life.state, None if seconds is None else time.monotonic() + seconds
        while not self._woken:
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                break
            self._cond.wait(remaining)
            if self.life.state is not state:
                return False
        if self._woken and self.life.state is State.PARKED and self.life.park is not Park.TRANSIENT:
            self._woken = False      # only new credentials or config revive it: the owner rebuilds
            return False
        return self.life.state is state

    def _watch_locked(self) -> None:
        """While live: recycle an idle or aged stdio child; ping an idle HTTP session."""
        cfg, now = self.config, time.monotonic()
        limits = []
        if cfg.idle_timeout:
            limits.append(self._last_used + cfg.idle_timeout)
        if cfg.max_lifetime:
            limits.append(self._live_since + cfg.max_lifetime)
        if cfg.keepalive:
            limits.append(self._last_used + cfg.keepalive)
        due = min(limits) if limits else None
        if due is not None and due > now:
            self._cond.wait(due - now)
            return
        if due is None:
            self._cond.wait()
            return
        recycle = (cfg.idle_timeout and now >= self._last_used + cfg.idle_timeout) or (
            cfg.max_lifetime and now >= self._live_since + cfg.max_lifetime)
        if recycle and cfg.transport is Kind.STDIO:
            if self._in_flight:
                self._cond.wait(0.5)
                return
            self._recycle_locked()
            return
        self._last_used = now
        self._chores.add(Chore.PING)

    def _recycle_locked(self) -> None:
        session, self._session = self._session, None
        self.life.fire(Event.RECYCLE)
        self._woken = False
        self._cond.notify_all()
        self._retired = session

    def _ping(self) -> None:
        try:
            self.request("ping", None, timeout=10.0)
        except RpcError:
            pass                                          # it answered: alive
        except Exception as exc:
            logger.info("MCP server '%s': keepalive failed (%s); reconnecting", self.name, exc)
            self.reconnect()

    def _on_closed(self, session: Live, error: BaseException) -> None:
        with self._cond:
            if self._session is not session or self.life.state is not State.LIVE:
                return
            self._session = None
            self.error = str(error)
            if time.monotonic() - self._live_since >= _STABLE_SECONDS:
                self.life.rapid_drops = 0
            self.life.dropped()
            self._woken = self.life.state is State.DEGRADED
            self._cond.notify_all()
        logger.info("MCP server '%s': connection lost (%s)", self.name, error)

    def _attempt(self) -> None:
        with self._cond:
            self._opening = True
        try:
            live = self._open()
        finally:
            with self._cond:
                self._opening, self._attempting = False, None
                self._cond.notify_all()
        if live:
            self.hooks.connected(self)
            self.hooks.changed(self)

    def _open(self) -> bool:
        """One attempt: True when its session went live; a failed or superseded one is closed here."""
        try:
            session = self._connect()
        except Exception as exc:
            self._failed(exc)
            return False
        with self._cond:
<<<<<<< HEAD
            # The reader can deliver the last discovery reply and EOF together.
            # Publish only a live session. After publication _on_closed owns the drop.
            error = session.closed
            publish = self.life.state is State.CONNECTING and error is None
            if not publish:
                self._session = None
            else:
                self.discovered = discovered
=======
            if self.life.state is not State.CONNECTING:  # closed while connecting
                stale = True
            elif (died := session.closed) is not None:
                # Died between its last answer and now: its own notice found no live session to drop, so it
                # is a failed attempt. Going live here left a LIVE state with a dead session until the hooks
                # returned, and a call in that window failed twice (`_refs/tmp/tools4/mcprace/`).
                stale = False
            else:
                self._session, self.discovered = session, session.discovered
>>>>>>> rw-tools
                self.life.fire(Event.CONNECTED)
                self.error, self.generation = "", self.generation + 1
                self._live_since = self._last_used = time.monotonic()
                self._cond.notify_all()
<<<<<<< HEAD
        if not publish:
            session.close()
            if error is not None:
                self._failed(error)
            return
        self.hooks.connected(self)
        self.hooks.changed(self)
=======
                died = stale = None
        if stale is not None:
            session.close()
            if not stale:
                self._failed(died or Closed("the server went away"))
            return False
        return True
>>>>>>> rw-tools

    def _failed(self, exc: BaseException) -> None:
        detail = describe(exc)
        auth = isinstance(exc, Refused) and exc.status in (401, 403)
        permanent = isinstance(exc, (MissingCommand, ValueError)) or (
            isinstance(exc, OSError) and getattr(exc, "errno", None) == errno.ENOENT)
        with self._cond:
            if self.life.state is not State.CONNECTING:
                return
            self.error = detail
            event = self.life.failure(permanent=permanent, auth=auth)
            self.life.fire(event)
            self._cond.notify_all()
        (logger.warning if event is Event.GIVE_UP else logger.info)(
            "MCP server '%s': connect failed (%s)%s", self.name, detail,
            f"; parked ({self.life.park})" if event is Event.GIVE_UP else "; will retry")

    # --- one attempt ----------------------------------------------------------------------------

    def _connect(self) -> Live:
        cfg = self.config
        if cfg.unresolved:
            refs = ", ".join(f"${{{r}}}" for r in cfg.unresolved)
            raise ValueError(f"MCP server '{self.name}': {refs} in url/headers is not set in this profile's "
                             ".env or secret source")
        try:
            return self._handshake(self._plan(cfg))
        except Refused as exc:
            if cfg.transport is Kind.HTTP and not self._sse and falls_back_to_sse(exc) and not self.life.ever_live:
                logger.info("MCP server '%s': Streamable HTTP refused (%s); trying the SSE transport", self.name, exc)
                self._sse = True
                return self._handshake(self._plan(cfg))
            raise

<<<<<<< HEAD
    def _transport_for(self, cfg: ServerConfig) -> Transport:
        self._check_owner()
        if self._transports is not None:
            return self._transports(cfg)
        if cfg.transport is Kind.STDIO:
            from hermes.core.platform import Search, which
            from hermes.tools.mcp.client.environment import stdio_env

            env = stdio_env(self.environ, cfg.env)
            command = cfg.command or ""
            cwd = cfg.cwd or self.cwd
            resolved = which(command, Search.for_child(env), cwd=cwd)
            if resolved is None:
                raise MissingCommand(errno.ENOENT, f"missing executable '{command}' (not found on PATH)")
            return Stdio([resolved, *cfg.args], cwd=cwd, env=env, stderr_log=self.stderr_log, label=self.name)
        # Take only this connection's additional CA roots. The endpoint's own bundle has priority.
        roots = self.environ.get("SSL_CERT_FILE", "").strip()
        verify = expand_user(cfg.ssl_verify, self.environ) if isinstance(cfg.ssl_verify, str) else cfg.ssl_verify
        options = HttpOptions(url=cfg.url or "", headers=cfg.headers, connect_timeout=min(cfg.connect_timeout, 60.0),
                              read_timeout=max(_MIN_READ_TIMEOUT, cfg.timeout), ssl_verify=verify,
                              extra_roots=expand_user(roots, self.environ),
                              client_cert=cfg.client_cert, bearer=lambda: self.hooks.bearer(cfg))
        return LegacySse(options) if self._sse else StreamableHttp(options)

    def _handshake(self, transport: Transport) -> tuple[Session, Discovered]:
        def closed(error: BaseException) -> None:
            self._on_closed(session, error)

        session = Session(transport, on_request=lambda m, p: self.hooks.server_request(self, m, p),
                          on_notify=self._notified, on_closed=closed)
        timeout = self.config.connect_timeout
        try:
            # Own the attempt from startup so a reload can cancel even a stalled
            # initialize. Only LIVE connections admit ordinary calls.
            with self._cond:
                if self.life.state is not State.CONNECTING:
                    raise Closed("the connection was closed during startup")
                self._session = session
            self._check_owner()
            session.start()
            capabilities: dict[str, Any] = {}
            if self.config.elicitation:
                capabilities["elicitation"] = {}
            if self.sampling and self.config.sampling.enabled:
                capabilities["sampling"] = {}
            self._check_owner()
            result = session.request("initialize", {
                "protocolVersion": PROTOCOL, "capabilities": capabilities,
                "clientInfo": {"name": "hermes-agent", "version": _version()}}, timeout=timeout) or {}
            if isinstance(transport, StreamableHttp):
                transport.protocol = str(result.get("protocolVersion") or PROTOCOL)
            self._check_owner()
            session.notify("notifications/initialized")
            caps = section(result, "capabilities")
            tools = self._list(session, "tools/list", "tools", timeout) if "tools" in caps or not caps else []
        except BaseException:
            session.close()
            with self._cond:
                if self._session is session:
                    self._session = None
            raise
        return session, Discovered(tuple(tools), caps, str(result.get("instructions") or ""),
                                   section(result, "serverInfo"))

    def _list(self, session: Session, method: str, key: str, timeout: float) -> list[Mapping[str, Any]]:
        items: list[Mapping[str, Any]] = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            self._check_owner()
            page = session.request(method, {"cursor": cursor} if cursor else None, timeout=timeout) or {}
            items += [t for t in page.get(key) or () if isinstance(t, Mapping) and t.get("name" if key != "resources"
                                                                                            else "uri")]
            cursor = page.get("nextCursor")
            if not cursor:
                break
        return items
=======
    def _plan(self, cfg: ServerConfig) -> Plan:
        elicit = (lambda params: self.hooks.elicit(self, params)) if cfg.elicitation else None
        sample = (lambda params: self.hooks.sample(self, params)) if self.sampling and cfg.sampling.enabled else None
        common: dict[str, Any] = {"elicit": elicit, "sample": sample, "stderr_log": self.stderr_log,
                                  "changed": self._list_changed, "ended": self._on_closed}
        if cfg.transport is not Kind.STDIO:
            return Plan(cfg, env=self.environ, sse=self._sse, auth=self.hooks.auth(cfg), **common)

        env = stdio_env(self.environ, cfg.env)
        cwd = cfg.cwd or self.cwd
        if self._transports is not None:
            return Plan(cfg, env=env, cwd=cwd, **common)

        command = cfg.command or ""
        resolved = which(command, Search.for_child(env), cwd=cwd)
        if resolved is None:
            raise missing(command)
        return Plan(cfg, argv=(resolved, *cfg.args), env=env, cwd=cwd, **common)

    def _handshake(self, plan: Plan) -> Live:
        wait = max(1.0, self.config.connect_timeout) * 2
        return sdk().connect(plan, self._runtime, self._transports, wait=wait, started=self._started)

    def _started(self, live: Live) -> None:
        with self._cond:
            self._attempting = live

    def _list_changed(self) -> None:
        with self._cond:
            self._chores.add(Chore.RELIST)
            self._cond.notify_all()
>>>>>>> rw-tools

    def list_all(self, method: str, key: str, *, timeout: float, caller: ToolContext | None = None,
                 cancel: Cancel | None = None) -> list[Mapping[str, Any]]:
        items: list[Mapping[str, Any]] = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            page = self.request(method, {"cursor": cursor} if cursor else None, timeout=timeout, cancel=cancel,
                                caller=caller) or {}
            items += [t for t in page.get(key) or () if isinstance(t, Mapping)]
            following = page.get("nextCursor")
            if not following or following == cursor:
                break
            cursor = following
        return items

    def _relist(self) -> None:
        try:
            tools = self.list_all("tools/list", "tools", timeout=self.config.connect_timeout)
        except Exception as exc:
            logger.info("MCP server '%s': re-listing tools failed: %s", self.name, exc)
            return
        with self._cond:
            if self.discovered is None:
                return
            self.discovered = Discovered(tuple(t for t in tools if t.get("name")), self.discovered.capabilities,
                                         self.discovered.instructions, self.discovered.server_info)
            self.generation += 1
        self.hooks.changed(self)


def describe(exc: BaseException) -> str:
    """The cause of a failure in one line."""
    if isinstance(exc, MissingCommand):
        return str(exc.strerror)
    text = str(exc).strip() or type(exc).__name__
    return text if isinstance(exc, (Closed, Refused, RpcError, ValueError)) else f"{type(exc).__name__}: {text}"
