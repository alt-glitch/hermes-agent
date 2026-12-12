"""One server process: its services (bound to one profile home), its handlers, its dispatcher.

Everything is built once in `start` and passed down; nothing is reached for. The epoch is new
for each process, so a client's cursor from a previous process gets a `reset`.
"""

import importlib
import os
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib import metadata
from typing import TYPE_CHECKING, Any

from hermes.core.background import Process, ProcId
from hermes.core.delegation import Delegation
from hermes.rpc import events as ev
from hermes.rpc import methods
from hermes.rpc.handlers.records import session_of
from hermes.rpc.live.streams import Observer, Streams
from hermes.rpc.server import Call, Connection, Dispatcher, Fail, Handlers
from hermes.rpc.types import Epoch, MessageId, NoticeId, Session, SessionId, SessionInfo

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.rpc.handlers.attachments import Attachments
    from hermes.rpc.handlers.groups import GroupHost
    from hermes.rpc.handlers.messaging import MessagingHost
    from hermes.rpc.live.sessions import Ended, Engine, Host, Job, Live
    from hermes.rpc.methods import NewSession
    from hermes.store.catalog import Catalog
    from hermes.store.db import Database


@dataclass
class Services:
    home: Home
    epoch: Epoch
    streams: Streams
    state: Database
    catalog: Catalog
    live: Live
    engine: _Engine
    attachments: Attachments
    version: str
    started: float = field(default_factory=time.time)
    groups: GroupHost | None = None
    messaging: MessagingHost | None = None


# Verbs a client calls before anything else (open, list, read a session): they import nothing
# beyond the store, so they never wait for `Modules`.
LIGHT = frozenset({"hello", "ping", "session.follow", "session.unfollow", "sessions.list", "sessions.query",
                   "sessions.get", "sessions.artifacts", "sessions.read_artifact", "bots.get", "bots.open",
                   "sessions.messages", "sessions.search", "turn.interrupt", "turn.unqueue", "turn.respond"})


class Modules:
    """The first use of the agent stack, by one thread while the others wait: its packages
    imported, then the bundled skills synced into the home (as `main` does when it starts).

    CPython takes a lock per module while importing it; two threads importing overlapping module
    graphs in different orders deadlock (seen: `skills.list` and `tools.list` on a fresh server,
    `_DeadlockError` in `hermes.tools.registry`). The skills sync is not safe to run twice at once
    in one home (two copies of a new skill collide). Every verb outside `LIGHT`, and every turn,
    calls `load` before it runs, so both happen once, whole, before anything uses them."""

    NAMES = ("hermes.core.config.store", "hermes.tools", "hermes.tools.knowledge.skills", "hermes.tools.registry",
             "hermes.model", "hermes.agent", "hermes.slash", "hermes.rpc.live.engine")

    def __init__(self, home: Home) -> None:
        self.home = home
        self._lock = threading.Lock()
        self._loaded = False

    def load(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if not self._loaded:
                for name in self.NAMES:
                    importlib.import_module(name)
                self._sync_skills()
                self._loaded = True

    def _sync_skills(self) -> None:
        from hermes.core.config.store import ConfigStore
        from hermes.rpc.handlers import config_files
        from hermes.tools import sync_bundled_skills

        environ = config_files.environ(self.home)
        sync_bundled_skills(self.home, config=ConfigStore(self.home.path).load(lookup=environ.get), environ=environ)


@dataclass
class App:
    services: Services
    dispatcher: Dispatcher[Services]

    def close(self) -> None:
        live = self.services.live
        live.close()
        live.join(timeout=10)
        self.dispatcher.shutdown()
        self.services.engine.close()
        self.services.state.close()


def start(home: Home, *, engine: Engine | None = None, observer: Observer | None = None,
          platform_of: Callable[[str], str | None] | None = None, recover: bool = True) -> App:
    """Build the server for *home*. *engine* replaces the agent (tests); *observer* is told every
    event typed, from before the first recovered turn starts, and *platform_of* names the platform
    a session's source runs as (an in-process host: the messaging gateway). *recover* False: the
    host calls `services.live.recover()` itself, after resending the inputs it kept (the gateway's
    ledger) in the order they arrived: a resend of an input queued here adopts it in that order, so
    a session's inputs run in arrival order whichever of the two stores kept them."""
    from hermes.rpc.handlers import table
    from hermes.rpc.handlers.attachments import Attachments
    from hermes.rpc.live.busy import SessionLeases
    from hermes.rpc.live.sessions import Live
    from hermes.store.admissions import Admissions
    from hermes.store.catalog import Catalog
    from hermes.store.sessions import open_state

    epoch = Epoch(uuid.uuid4().hex[:16])
    state = open_state(home.path)
    catalog, modules = Catalog(state), Modules(home)
    streams = Streams(epoch, observer=observer, seed=lambda key: newest_message(catalog, key))
    def notice(key: SessionId, text: str) -> None:
        streams.emit(key, ev.Notice(id=NoticeId(uuid.uuid4().hex), level="info", text=text))

    def background(key: SessionId, value: Process | Delegation) -> None:
        match value:
            case Process():
                streams.emit(key, ev.ProcessChanged(process=value))
            case Delegation():
                streams.emit(key, ev.DelegationChanged(delegation=value))

    # also answers `session.info` beside a stand-in
    agent = _Engine(home, catalog, modules, platform_of, notice, background)
    attachments = Attachments(home)

    def describe(key: SessionId) -> Session | None:
        row = catalog.get(key)
        return session_of(row) if row is not None else None

    live = Live(streams, Admissions(state), engine or agent, epoch=int(epoch[:8], 16), attachments=attachments.resolve,
                leases=SessionLeases(home.path), describe=describe)
    services = Services(home=home, epoch=epoch, streams=streams, state=state, catalog=catalog, live=live,
                        engine=agent, attachments=attachments, version=_version())
    live.orphans()
    if recover:
        live.recover()
    handlers: Handlers[Services] = table()
    _connection_verbs(handlers)
    dispatcher = Dispatcher(handlers, services, lambda connection, params: _hello(services, connection, params),
                            services.streams, before=lambda method: None if method.name in LIGHT else modules.load())
    return App(services, dispatcher)


class _Engine:
    """The agent adapter, imported on the first turn: `hermes.agent` costs ~65 ms to import, which a
    client that only lists sessions should not wait for before `hello`."""

    def __init__(self, home: Home, catalog: Catalog, modules: Modules,
                 platform_of: Callable[[str], str | None] | None = None,
                 notice: Callable[[SessionId, str], None] | None = None,
                 background: Callable[[SessionId, Process | Delegation], None] | None = None) -> None:
        self.home, self.catalog, self.modules, self.platform_of = home, catalog, modules, platform_of
        self.notice, self.background = notice, background
        self._engine: Any = None
        self._lock = threading.Lock()

    def run(self, job: Job, host: Host) -> Ended:
        return self._loaded().run(job, host)

    def info(self, key: SessionId, create: NewSession | None) -> SessionInfo:
        return self._loaded().info(key, create)

    def rewind(self, key: SessionId, through: MessageId) -> str | None:
        return self._loaded().rewind(key, through)

    def processes(self, key: SessionId) -> tuple[Process, ...]:
        return self._loaded().processes(key)

    def stop_process(self, key: SessionId, process: ProcId) -> Process | None:
        return None if self._engine is None else self._engine.stop_process(key, process)

    def delegations(self, key: SessionId) -> tuple[Delegation, ...]:
        return self._loaded().delegations(key)

    def control_child(self, params: methods.ControlChild) -> bool:
        return self._engine is not None and self._engine.control_child(params)

    def _loaded(self) -> Any:
        self.modules.load()
        with self._lock:
            if self._engine is None:
                from hermes.rpc.live.engine import AgentEngine

                self._engine = AgentEngine(home=self.home, catalog=self.catalog, notice=self.notice,
                                           background=self.background)
                if self.platform_of is not None:
                    self._engine.platform_of = self.platform_of
            return self._engine

    def close(self) -> None:
        if self._engine is not None:
            self._engine.close()


def _hello(services: Services, connection: Connection, params: methods.HelloParams) -> methods.Hello:
    if params.protocol != methods.PROTOCOL:
        raise Fail("protocol", f"this server speaks protocol {methods.PROTOCOL}, the client {params.protocol}",
                   server=methods.PROTOCOL)
    connection.client, connection.ready = params.client, True
    connection.advertise(params.desktop)
    return methods.Hello(protocol=methods.PROTOCOL, epoch=services.epoch, server_version=services.version,
                         profile=services.home.profile.name, home=str(services.home.path), pid=os.getpid())


def _connection_verbs(handlers: Handlers[Services]) -> None:
    @handlers.add(methods.PING)
    def ping(call: Call[Services], params: methods.Empty) -> methods.Ok:
        return methods.Ok()

    @handlers.add(methods.SESSION_FOLLOW)
    def follow(call: Call[Services], params: methods.Follow) -> methods.Following:
        streams = call.services.streams
        head = streams.follow(params.session, call.connection, params.epoch, params.after)
        return methods.Following(epoch=streams.epoch, head=head)

    @handlers.add(methods.SESSION_UNFOLLOW)
    def unfollow(call: Call[Services], params: methods.Unfollow) -> methods.Ok:
        call.services.streams.unfollow(params.session, call.connection)
        return methods.Ok()


def newest_message(catalog: Catalog, key: SessionId) -> MessageId | None:
    """The newest message `sessions.messages` shows for *key* (None: no such session, or empty)."""
    try:
        rows, _more = catalog.messages(key, before=None, limit=1)
    except KeyError:
        return None
    return MessageId(rows[-1].uid) if rows else None


def _version() -> str:
    try:
        return metadata.version("hermes-agent")
    except metadata.PackageNotFoundError:
        return "0.0.0"
