"""One server process: its services (bound to one profile home), its handlers, its dispatcher.

Everything is built once in `start` and passed down; nothing is reached for. The epoch is new
for each process, so a client's cursor from a previous process gets a `reset`.
"""

import os
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from importlib import metadata
from typing import TYPE_CHECKING

from hermes.agent import failures
from hermes.agent.census import recorder
from hermes.agent.transcript import FAILED_TURN
from hermes.core.background import OutputChunk, Process, ProcId
from hermes.core.delegation import Delegation
from hermes.core.estop import Estop, paused_reply
from hermes.core.metrics import DISCARD, Recorder
from hermes.core.offered import Offered
from hermes.core.profiles.ownership import ProfileOwner
from hermes.core.program import Program
from hermes.core.units import Seconds, seconds
from hermes.rpc import events as ev
from hermes.rpc import methods
from hermes.rpc.device import DeviceRoutes
from hermes.rpc.device import check as device_check
from hermes.rpc.handlers import config_files
from hermes.rpc.handlers.records import session_of, session_ref
from hermes.rpc.live.streams import Observer, Streams
from hermes.rpc.presence import MAX_REPORTED, MAX_SESSION_ID, Clients
from hermes.rpc.server import Call, Connection, Dispatcher, Fail, Handlers
from hermes.rpc.types import Epoch, LiveState, MessageId, NoticeId, RequestId, Session, SessionId, SessionInfo
from hermes.store.kanban import Reconciled
from hermes.store.state_indexes import SETTLE, IndexBuild, IndexProgress, Phase

if TYPE_CHECKING:
    from hermes_plugin.hooks import Client

    from hermes.agent import CompactionReport
    from hermes.agent import Session as Conversation
    from hermes.agent.compaction.partial import Preview
    from hermes.agent.notices import Notice
    from hermes.core.home import Home
    from hermes.model import Cancel
    from hermes.model.local.service import LocalModels
    from hermes.rpc.handlers.attachments import Attachments
    from hermes.rpc.handlers.bots import BotHost
    from hermes.rpc.handlers.groups import GroupHost, RoomLinkHost
    from hermes.rpc.handlers.messaging import MessagingHost
    from hermes.rpc.handlers.pet_studio import Studio
    from hermes.rpc.live.engine import AgentEngine
    from hermes.rpc.live.sessions import Ended, Engine, Host, Job, Live
    from hermes.rpc.methods import NewSession
    from hermes.store.catalog import Catalog
    from hermes.store.db import Database
    from hermes.store.metrics import Metrics
    from hermes.tools import ConversationState
    from hermes.tools.bots.message import BotDoor
    from hermes.tools.browser.vault.sources import Sessions
    from hermes.tools.desktop.screen import Display
    from hermes.tools.mcp import Hub
    from hermes.tools.mcp.signins import SignIns
    from hermes.tools.toolsets import Selection


@dataclass
class Services:
    home: Home
    profile_owner: ProfileOwner
    epoch: Epoch
    streams: Streams
    state: Database
    catalog: Catalog
    live: Live
    engine: _Engine
    attachments: Attachments
    version: str
    metrics: Metrics
    indexes: IndexBuild
    """This server builds the store's own indexes on a file an older Hermes wrote, beside its work."""
    started: float = field(default_factory=time.time)
    groups: GroupHost | None = None
    room_link: RoomLinkHost | None = None
    bots: BotHost | None = None
    messaging: MessagingHost | None = None
    pet_studio: Studio | None = None
    screen: Display | None = None
    screen_lock: threading.Lock = field(default_factory=threading.Lock)
    local_models: LocalModels | None = None
    local_models_lock: threading.Lock = field(default_factory=threading.Lock)
    kanban: Reconciled = field(default_factory=Reconciled)
    """The kanban boards this server has opened up to date: a poll or a view of one checks its schema once."""
    devices: DeviceRoutes = field(default_factory=lambda: DeviceRoutes(""))  # routes to the users' computers
    clients: Clients = field(default_factory=Clients)   # the open client connections, for presence (`turn.end`)
    # Password managers unlocked in this process (handlers/vault.py); created on first use.
    vault_sessions: Sessions | None = None
    vault_sessions_lock: threading.Lock = field(default_factory=threading.Lock)
    # MCP browser sign-ins started in this process (handlers/mcp.py); created on first use.
    mcp_signins: SignIns | None = None
    mcp_signins_lock: threading.Lock = field(default_factory=threading.Lock)
    # The skill commands this server last offered, per surface and folder: what `/reload skills` compares with.
    skills_offered: Offered = field(default_factory=Offered)


# Opening and reading a conversation never waits for agent initialization or a skills sync.
LIGHT = frozenset({"hello", "ping", "session.follow", "session.unfollow", "sessions.list", "sessions.query",
                   "sessions.get", "session.context_breakdown", "sessions.artifacts",
                   "sessions.read_artifact", "sessions.download_artifact", "attachments.preview",
                   "bots.get", "bots.open", "bots.deliveries",
                   "bots.activity", "display.status", "display.start", "display.stop", "display.frame",
                   "display.detach", "display.input", "display.paste", "display.lease.acquire", "display.lease.release",
                   "sessions.messages", "sessions.search", "turn.interrupt", "turn.unqueue", "turn.respond",
                   "turn.lock_answer"})


class Modules:
    """The first use of the agent stack, by one thread while the others wait: its packages
    imported, then the bundled skills synced into the home (as `main` does when it starts).

    CPython takes a lock per module while importing it; two threads importing overlapping module
    graphs in different orders deadlock (seen: `skills.list` and `tools.list` on a fresh server,
    `_DeadlockError` in `hermes.tools.registry`). The skills sync is not safe to run twice at once
    in one home (two copies of a new skill collide). Every verb outside `LIGHT`, and every turn,
    calls `load` before it runs, so both happen once, whole, before anything uses them."""

    def __init__(self, home: Home) -> None:
        self.home = home
        self._lock = threading.Lock()
        self._factory: type[AgentEngine] | None = None

    def before(self, method: str) -> None:
        if method not in LIGHT:
            self.load()

    def load(self) -> type[AgentEngine]:
        if self._factory is not None:
            return self._factory
        with self._lock:
            if self._factory is None:
                # Import the engine and its dependencies under one lock, including for recovered turns.
                from hermes.rpc.live.engine import AgentEngine

                self._sync_skills()
                self._factory = AgentEngine
            return self._factory

    def _sync_skills(self) -> None:
        from hermes.core.config.store import ConfigStore
        from hermes.tools import sync_bundled_skills

        environ = config_files.environ(self.home)
        sync_bundled_skills(self.home, config=ConfigStore(self.home.path).load(lookup=environ.get), environ=environ)


@dataclass
class App:
    services: Services
    dispatcher: Dispatcher[Services]

    def close(self) -> None:
        self.services.indexes.close()
        live = self.services.live
        live.close()
        live.join(timeout=10)
        self.dispatcher.shutdown()
        if self.services.pet_studio:
            self.services.pet_studio.close()
        with self.services.local_models_lock:
            if self.services.local_models is not None:
                self.services.local_models.close()
        with self.services.screen_lock:
            if self.services.screen:
                self.services.screen.close()
        self.services.engine.close()
        self.services.state.close()
        self.services.metrics.close()


def start(home: Home, *, engine: Engine | None = None, observer: Observer | None = None,
          platform_of: Callable[[str], str | None] | None = None, recover: bool = True,
          environ: Mapping[str, str] | None = None, bot_door: Callable[[SessionId], BotDoor] | None = None,
          first_contact: Callable[[SessionId], str | None] | None = None,
          hold_behind_lost: bool | None = None, index_settle: Seconds = SETTLE) -> App:
    """Build the server for *home*. *engine* replaces the agent (tests); *observer* is told every
    event typed, from before the first recovered turn starts, and *platform_of* names the platform
    a session's source runs as (an in-process host: the messaging gateway). *recover* False: the
    host calls `services.live.recover()` itself, after resending the inputs it kept (the gateway's
    ledger) in the order they arrived: a resend of an input queued here adopts it in that order, so
    a session's inputs run in arrival order whichever of the two stores kept them. *first_contact* (an in-process
    host) gives the one-shot note for a conversation's first message, or None (`AgentEngine.first_contact`).
    *hold_behind_lost*: hold what a person queued behind a turn a dead process lost (`Live.hold_behind_lost`; None:
    only without *platform_of*). *index_settle*: how long the server serves before it builds the store's missing
    indexes (`state_indexes.SETTLE`)."""
    from hermes.agent import checkpoints
    from hermes.rpc.handlers import local_models, table
    from hermes.rpc.handlers.attachments import Attachments
    from hermes.rpc.live import goal_loop
    from hermes.rpc.live.busy import SessionLeases
    from hermes.rpc.live.sessions import Live
    from hermes.store import profile_moves
    from hermes.store.admissions import Admissions
    from hermes.store.catalog import Catalog
    from hermes.store.records import MessageRecord
    from hermes.store.sessions import SessionStore, open_state

    epoch = Epoch(uuid.uuid4().hex[:16])
    state = open_state(home.path)
    profile_owner = ProfileOwner.bind(home.path)
    profile_moves.recover(home, state, partial(checkpoints.move_profile, environ=config_files.environ()))
    catalog, modules = Catalog(state), Modules(home)
    # `live` is bound below, before any stream is made (the first `session.follow` or `turn.send`).
    streams = Streams(epoch, observer=observer, seed=lambda key: LiveState(
        session=key, turn=None, last_message=newest_message(catalog, key), lost=live.lost_inputs(key)))
    def notice(key: SessionId, text: str) -> None:
        streams.emit(key, ev.Notice(id=NoticeId(uuid.uuid4().hex), level="info", text=text))

    def background(key: SessionId, value: Process | OutputChunk | Delegation | Program) -> None:
        match value:
            case Process():
                streams.emit(key, ev.ProcessChanged(process=value))
            case OutputChunk():
                streams.emit(key, ev.ProcessOutput(chunk=value))
            case Delegation():
                streams.emit(key, ev.DelegationChanged(delegation=value))
            case Program():
                streams.emit(key, ev.ProgramChanged(program=value))

    metrics = recorder(home, config_files.environ(home))
    def completion(key: SessionId) -> None:   # `live` is bound below, before any session opens
        live.completion(key)

    # also answers `session.info` beside a stand-in
    devices = DeviceRoutes(home.profile.name)
    agent = _Engine(home, catalog, modules, platform_of, notice, background, metrics, environ, completion, devices)
    agent.bot_door, agent.first_contact = bot_door, first_contact
    clients = Clients()
    agent.present = clients.present
    attachments = Attachments(home)

    def describe(key: SessionId) -> Session | None:
        row = catalog.get(key)
        return session_of(row) if row is not None else None

    live = Live(streams, Admissions(state), engine or agent, epoch=int(epoch[:8], 16), attachments=attachments.resolve,
                leases=SessionLeases(home.path), describe=describe)
    indexes = IndexBuild(state.path, busy=lambda: bool(live.working()), report=partial(_indexing, streams),
                         settle=index_settle)
    services = Services(home=home, profile_owner=profile_owner, epoch=epoch, streams=streams,
                        state=state, catalog=catalog, live=live,
                        engine=agent, attachments=attachments, version=_version(), metrics=metrics, indexes=indexes,
                        devices=devices, clients=clients)
    live.after_answered = goal_loop.after_turn(services, notice)
    estop = Estop.of(home)
    live.paused = lambda: paused_reply(estop)

    def held(key: SessionId, _request: RequestId, text: str) -> None:   # a queued prompt `hermes pause` held
        streams.emit(key, ev.Notice(id=NoticeId(uuid.uuid4().hex), level="warning", text=text))

    live.held = held

    def close_lost(key: SessionId) -> None:   # the hedged copy: what the lost turn did is unknown
        boundary = MessageRecord(role="assistant", content=failures.closed("", partial=True), timestamp=time.time(),
                                 display_kind=FAILED_TURN)
        SessionStore(state).close_lost_turn(key, boundary)

    live.close_lost = close_lost
    # Finish loading the handlers before recovered turns start using them on worker threads.
    handlers: Handlers[Services] = table()
    _connection_verbs(handlers)
    # What a person queued behind their lost turn waits for them (harness 34); by default only where no in-process
    # messaging host speaks for the chats, unless it says it tells them (*hold_behind_lost*, the gateway does).
    live.hold_behind_lost = platform_of is None if hold_behind_lost is None else hold_behind_lost
    live.orphans()
    if recover:
        live.recover()
    local_models.autostart(services)
    indexes.start()
    dispatcher = Dispatcher(handlers, services, lambda connection, params: _hello(services, connection, params),
                            services.streams, before=lambda method: modules.before(method.name))
    return App(services, dispatcher)


def _indexing(streams: Streams, progress: IndexProgress) -> None:
    """What a person is told about the store's index build, on the server's own stream: when it starts, when it
    ends, and if it fails (the rest goes to the log)."""
    match progress.phase:
        case Phase.STARTED:
            text, level = ("Hermes is indexing this profile's chat history once, so the session list and long chats "
                           "open fast. Chats work meanwhile; lists may be slower until it is done."), "info"
        case Phase.DONE:
            text, level = f"Chat history index done in {progress.elapsed:.0f} s.", "info"
        case Phase.FAILED:
            text, level = (f"Hermes could not index this profile's chat history ({progress.detail}). Everything "
                           "works; the session list and long chats open more slowly."), "warning"
        case Phase.BUILDING | Phase.PAUSED:
            return
    streams.emit(None, ev.Notice(id=NoticeId(uuid.uuid4().hex), level=level, text=text))


class _Engine:
    """The agent adapter, constructed on the first turn or session inspection."""

    def __init__(self, home: Home, catalog: Catalog, modules: Modules,
                 platform_of: Callable[[str], str | None] | None = None,
                 notice: Callable[[SessionId, str], None] | None = None,
                 background: Callable[[SessionId, Process | OutputChunk | Delegation | Program], None] | None = None,
                 metrics: Recorder = DISCARD, environ: Mapping[str, str] | None = None,
                 completions: Callable[[SessionId], None] = lambda _key: None,
                 devices: DeviceRoutes | None = None) -> None:
        self.home, self.catalog, self.modules, self.platform_of = home, catalog, modules, platform_of
        self.completions, self.devices = completions, devices
        self.environ = environ   # the host's for this profile (a gateway's served profile); None: the process's
        self.notice, self.background, self.metrics = notice, background, metrics
        self._engine: AgentEngine | None = None
        self.bot_door: Callable[[SessionId], BotDoor] | None = None
        """Bot Mode's door per conversation (`start(bot_door=)`), handed to the engine when it loads."""
        self.first_contact: Callable[[SessionId], str | None] | None = None   # `start(first_contact=)`, likewise
        self.present: Callable[[], tuple[Client, ...]] | None = None   # the open client connections, likewise
        self._lock = threading.Lock()

    def run(self, job: Job, host: Host) -> Ended:
        return self._loaded().run(job, host)

    def info(self, key: SessionId, create: NewSession | None) -> SessionInfo:
        return self._loaded().info(key, create)

    def compact(self, key: SessionId, cancel: Cancel, focus: str | None = None,
                keep: int | None = None) -> CompactionReport:
        return self._loaded().compact(key, cancel, focus, keep)

    def compaction_preview(self, key: SessionId, keep: int | None, *, spoken: bool) -> Preview:
        return self._loaded().compaction_preview(key, keep, spoken=spoken)

    def rewind(self, key: SessionId, through: MessageId) -> str | None:
        return self._loaded().rewind(key, through)

    def model_switched(self, key: SessionId, old: str, new: str, provider: str) -> None:
        self._loaded().model_switched(key, old, new, provider)

    def note_next(self, key: SessionId, note: Notice) -> None:
        self._loaded().note_next(key, note)

    def use[T](self, key: SessionId, act: Callable[[Conversation], T]) -> T:
        return self._loaded().use(key, act)

    def peek(self, key: SessionId) -> Conversation | None:
        return self._engine.peek(key) if self._engine else None

    def ended(self, key: SessionId, reason: str) -> None:
        """The conversation ended (`reset`, `deleted`, `expired`): its plugins hear `session.end`."""
        self._loaded().ended(key, reason)

    def end(self, key: SessionId, reason: str) -> bool:
        return self._loaded().end(key, reason)

    def queued_skill(self, key: SessionId, command: str) -> str | None:
        return self._engine.queued_skill(key, command) if self._engine else None

    def active_tools(self, key: SessionId) -> ConversationState | None:
        return self._engine.active_tools(key) if self._engine else None

    def selected_toolsets(self, key: SessionId) -> Selection | None:
        return self._engine.selected_toolsets(key) if self._engine else None

    def mcp_hubs(self) -> tuple[Hub, ...]:
        return self._engine.mcp_hubs() if self._engine else ()

    def processes(self, key: SessionId) -> tuple[Process, ...]:
        return self._loaded().processes(key)

    def open_keys(self) -> tuple[SessionId, ...]:
        return self._engine.open_keys() if self._engine else ()

    def stop_process(self, key: SessionId, process: ProcId) -> Process | None:
        return None if self._engine is None else self._engine.stop_process(key, process)

    def follow_process(self, key: SessionId, process: ProcId, after: int) -> OutputChunk | None:
        return None if self._engine is None else self._engine.follow_process(key, process, after)

    def delegations(self, key: SessionId) -> tuple[Delegation, ...]:
        return self._loaded().delegations(key)

    def control_child(self, params: methods.ControlChild) -> bool:
        return self._engine is not None and self._engine.control_child(params)

    def _loaded(self) -> AgentEngine:
        factory = self.modules.load()
        with self._lock:
            if self._engine is None:
                self._engine = (
                    factory(home=self.home, catalog=self.catalog, notice=self.notice, metrics=self.metrics,
                            background=self.background, completions=self.completions) if self.environ is None else
                    factory(home=self.home, catalog=self.catalog, notice=self.notice, metrics=self.metrics,
                            background=self.background, completions=self.completions, environ=self.environ))
                if self.platform_of is not None:
                    self._engine.platform_of = self.platform_of
                if self.devices is not None:
                    self._engine.devices = self.devices
                if self.bot_door is not None:
                    self._engine.bot_door = self.bot_door
                if self.first_contact is not None:
                    self._engine.first_contact = self.first_contact
                if self.present is not None:
                    self._engine.present = self.present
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
    services.clients.joined(connection)
    return methods.Hello(protocol=methods.PROTOCOL, epoch=services.epoch, server_version=services.version,
                         profile=services.home.profile.name, home=str(services.home.path), pid=os.getpid())


# The stamps a terminal leaving a conversation for good writes, by the row's source: `main`'s Ink UI (`tui`,
# ui-tui useSessionLifecycle) and `main`'s chat at this terminal (`cli`, hermes_cli cli_session_mixin /new,
# cli_commands_mixin /resume, cli_tui_runtime_mixin exit), which is how the terminal UI files its own; a `chat -q`
# conversation (`oneshot`) continued at the terminal is stamped as main's chat stamps whatever it was on.
_CHAT_STAMPS = frozenset({"new_session", "resumed_other", "cli_close"})
_LEAVING: dict[str, frozenset[str]] = {"tui": frozenset({"tui_close", "tui_shutdown"}), "cli": _CHAT_STAMPS,
                                       "oneshot": _CHAT_STAMPS}


def _connection_verbs(handlers: Handlers[Services]) -> None:
    @handlers.add(methods.PING)
    def ping(call: Call[Services], params: methods.Empty) -> methods.Ok:
        return methods.Ok()

    @handlers.add(methods.DEVICE_DECLARE)
    def declare_device(call: Call[Services], params: methods.DeviceDeclare) -> methods.Ok:
        connection = call.connection
        if not connection.authenticated_socket or connection.client != "desktop":
            raise Fail("unsupported", "Only the Hermes Desktop app on an authenticated connection declares a device.")
        if params.device is not None:
            device_check(params.device)
        call.services.devices.declare(connection, params.device)
        return methods.Ok()

    @handlers.add(methods.CLIENT_ACTIVITY)
    def activity(call: Call[Services], params: methods.ClientActivity) -> methods.Ok:
        """`main`'s session_presence.report: a refused report changes nothing."""
        if len(params.sessions) > MAX_REPORTED or any(not 0 < len(s) <= MAX_SESSION_ID for s in params.sessions):
            raise Fail("invalid_params", f"sessions must be a list of at most {MAX_REPORTED} session ids of at most "
                       f"{MAX_SESSION_ID} characters", path="$.sessions")
        if params.idle_seconds < 0:
            raise Fail("invalid_params", "idle_seconds must be a number >= 0", path="$.idle_seconds")
        presence = call.connection.presence
        if params.away:
            presence.away()
        else:
            presence.reported(len(params.sessions), seconds(params.idle_seconds), params.basis, params.can_alert)
        return methods.Ok()

    @handlers.add(methods.SESSION_FOLLOW)
    def follow(call: Call[Services], params: methods.Follow) -> methods.Following:
        streams = call.services.streams
        head = streams.follow(params.session, call.connection, params.epoch, params.after)
        return methods.Following(epoch=streams.epoch, head=head)

    @handlers.add(methods.SESSION_UNFOLLOW)
    def unfollow(call: Call[Services], params: methods.Unfollow) -> methods.Ok:
        services = call.services
        services.streams.unfollow(params.session, call.connection)
        if params.session is not None and params.end_reason is not None:
            row = services.catalog.get(params.session)
            key = session_ref(row.id) if row is not None else params.session
            # `main` ends the view's session once no other viewer remains (ui-tui useSessionLifecycle, tui_gateway
            # session.detach); only a terminal UI conversation, never a chat or a desktop one. A `cli` conversation
            # left before and opened again is stamped again: `main`'s prompt reopens one /resume opens
            # (cli_commands_mixin `reopen_session`), so leaving it writes the new stamp; here the row stays ended
            # while it is on screen (opening is a read, main's TUI 4e6efa0eaa) until a message or this leave reopens
            # it (the engine resumes it to end it). `main`'s Ink UI keeps its first stamp, and any other mark
            # (compression, an expiry) is never replaced.
            leaving = _LEAVING.get(row.source, frozenset()) if row is not None else frozenset()
            again = leaving if row is not None and row.source == "cli" else frozenset()
            if (row is not None and params.end_reason in leaving
                    and (not row.ended or services.catalog.end_mark(row.tip) in again)
                    and not services.streams.followed(params.session) and not services.streams.followed(key)
                    and services.live.idle(key)):
                services.engine.end(key, params.end_reason)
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
