"""`Session`: one conversation, opened new or resumed from `state.db`, run one turn at a time.

Opening pins what the model is sent for the whole conversation: the route, the tool surface and
the system prompt. A resumed session takes its prompt and tools[] from the store byte for byte,
so its first request extends the last one it sent before. Every row is stored as it is appended
(`Transcript` calls the sink before anything acts on the row). When the conversation nears the
model's window, older rows are compacted in place (`compaction`), the one event that re-pins.

Threads: `run_turn` blocks the calling thread; `interrupt` may be called from any other thread
and stops the running turn at once (the model stream is cut, a running command is killed, an open
question is cancelled). Questions tools put to the user go to the `ask` callable given at open.
"""

import enum
import itertools
import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, assert_never

from hermes.agent import compacting, context_usage, failures, notice_delivery, turn_hooks
from hermes.agent import images as _images
from hermes.agent import setup as _open
from hermes.agent.checkpoints.policy import CheckpointPolicy, Snapshots
from hermes.agent.compacting import Compaction
from hermes.agent.compaction.partial import Preview
from hermes.agent.compaction.partial import preview as partial_preview
from hermes.agent.compaction.policy import request_tokens, rough_rows
from hermes.agent.context_usage import ContextBreakdown, Reading
from hermes.agent.conversation import rows as stored_rows
from hermes.agent.conversation import wire
from hermes.agent.conversation.parts import Message, PluginContext, Recalled, Upload, UserMessage
from hermes.agent.delegation import fork, review
from hermes.agent.delegation.spec import ChildSpec
from hermes.agent.events import (
    CompactionReport,
    CompletionReady,
    EndReason,
    Event,
    EventSink,
    MemoryUnavailable,
    RowStored,
    TurnEnded,
    TurnResult,
    UsageReported,
)
from hermes.agent.memory import MemoryProvider, fence_reply, shown, watching
from hermes.agent.metering import Attribution, Meter
from hermes.agent.notices import (
    Intent,
    Kind,
    Notice,
    coalesce,
    notice_ref,
)
from hermes.agent.plugin_hooks import Fired
from hermes.agent.prompt import personality
from hermes.agent.prompt import stored as prompt_stored
from hermes.agent.prompt.environment import toolchain_line
from hermes.agent.prompt.facts import wants_toolchain
from hermes.agent.questions import TURN_ENDED, Ask, Asking, Channel, Showing
from hermes.agent.redirect import Live
from hermes.agent.review.background import BackgroundReview
from hermes.agent.review.notices import ReviewSaved
from hermes.agent.titles import Source
from hermes.agent.transcript import FAILED_TURN, RowMeta, Transcript
from hermes.agent.turn import PendingSteer, Turn, run_turn
from hermes.core import ids, units
from hermes.core.background import Process
from hermes.core.clock import Instant
from hermes.core.config.store import ConfigStore
from hermes.core.config.views import AuxiliaryReviewSection
from hermes.core.delegation import ChildAction
from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.core.json import JsonObject
from hermes.core.metrics import DISCARD, Recorder
from hermes.core.proc import Lease, acquire
from hermes.core.profiles.ownership import ProfileOwner, require_local
from hermes.model import Cancel, Cancelled, ChatRequest, Reason, Route
from hermes.model.cancel import Stop, StopIssuer
from hermes.store import (
    ChatColumns,
    MessageRecord,
    SessionRecord,
    SessionStore,
    StoredSession,
    lineage,
    open_state,
    prompt_refresh,
    stable_prompt,
)
from hermes.store.delegations import DelegationLedger
from hermes.store.holders import turn_path
from hermes.tools import Budget, ConversationState, Provisioner, ToolSurface, restore_todos
from hermes.tools import packages as tool_packages
from hermes.tools.device.descriptor import agent_host_summary
from hermes.tools.device.prompt import block as device_block
from hermes.tools.device.schema import offered
from hermes.tools.exec import Notice as ProcessEvent
from hermes.tools.exec import PolicyError, process_values
from hermes.tools.exec import completions as process_events
from hermes.tools.exec import policy as terminal_policy
from hermes.tools.exec.environment import reattach
from hermes.tools.questions.waits import HumanWaits

if TYPE_CHECKING:  # the store loads when checkpoints are on or asked about (off by default)
    from hermes_plugin.hooks import Client

    from hermes.agent.checkpoints.store import Checkpoint, CheckpointDiff, CheckpointStore, Rollback
    from hermes.agent.delegation.calls import Delegations
    from hermes.agent.review.curation import CuratorTask
    from hermes.tools.bots.message import BotDoor
    from hermes.tools.device.route import DeviceRoute
    from hermes.tools.mcp import Hub, Reloaded
    from hermes.tools.registry.types import Desktop, ToolContext

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Rewound:
    """What `Session.rewind` took back: how many user turns, the oldest one's text (for the
    composer, or to send again), how many rows left the conversation, and that message's uid."""

    turns: int
    text: str
    rows: int
    uid: str


class Refined(enum.Enum):
    """What `Session.refine` did."""

    STARTED = "started"            # the review runs in the background
    EMPTY = "empty"                # nothing to review yet: the conversation has no message
    UNAVAILABLE = "unavailable"    # this conversation does not review (one-shot, delegated child), or one still runs


class SessionNotFound(LookupError):
    """No session with that id in this home's `state.db`."""


class SessionBusy(notice_delivery.NotStarted):
    """A turn is already running on this session."""


@dataclass(frozen=True, slots=True)
class SessionOptions:
    """How to open a conversation, beyond the home, the environment and the directory. None or
    empty means "not given": the profile's config decides.

    The CLI parses its flags into this once: `toolsets` and `skills` already split on commas,
    `ignore_user_config` and `ignore_rules` already fold in `--safe-mode` and
    `HERMES_IGNORE_USER_CONFIG=1`."""

    source: str = "cli"                # `sessions.source`: cli, tui, oneshot, telegram, ...
    platform: str = "cli"              # the surface the prompt and the toolsets are built for
    oneshot: bool = False              # nobody can answer a question or see a later result
    stream_deltas: bool = False        # a one-shot caller consumes live events (e.g. JSON lines)
    model: str | None = None
    provider: str | None = None
    base_url: str | None = None        # `--base-url`: this launch's endpoint (stored as the billing URL, as main)
    api_key: str | None = None         # `--api-key`: this launch only, never stored
    reasoning: str | None = None
    max_turns: int | None = None       # None inherits agent.max_turns, <= 0 disables the limit
    toolsets: tuple[str, ...] | None = None
    skills: tuple[str, ...] = ()
    usage_file: str | None = None
    yolo: bool = False
    accept_hooks: bool = False
    pass_session_id: bool = False
    checkpoints: bool = False
    ignore_user_config: bool = False
    ignore_rules: bool = False
    # the project's context files (AGENTS.md, CLAUDE.md, .cursorrules, ...) and the hints of the directories its
    # tools reach; False keeps them out while SOUL.md stays (`main`'s cron without a workdir, #9441)
    project_files: bool = True
    # a host takes background delegation results between turns (`Session.completions`); False
    # joins children inside the call (cron, workers). One-shot sessions always join.
    detached_results: bool = True
    child: ChildSpec | None = None     # this conversation is a delegated child
    # The host's context for each request, sent ahead of the personality and never stored: a
    # messaging gateway's session-context block and channel prompt, rendered and pinned by it
    # (`main`'s ephemeral system prompt). `Session.set_context` replaces it between turns.
    context: str = ""
    user_id: str | None = None         # `sessions.user_id` when a new conversation is first stored
    chat: ChatColumns | None = None    # the chat a gateway conversation belongs to (`sessions` columns)
    # `sessions.cwd` is stamped with *cwd* (tools run there either way). False: the row has none, as `main`
    # leaves a `/new` conversation's (e504e030e3: a bare `--continue` skips it, scoped to a directory).
    record_cwd: bool = True
    project: str | None = None         # desktop filing is independent of the tools' directory
    bot_door: BotDoor | None = None    # Bot Mode: the gateway's door into its profiles' Bot Chats (message_agent)
    cron: tuple[str, str] | None = None   # scheduler job and execution id, present only on an agent run
    # A directly supplied provider belongs to this conversation. A child may open
    # its own plugin instance when compression requires a checkpoint.
    memory: MemoryProvider | None = None
    # After enough turns a fork of the conversation saves what is worth keeping to memory and skills
    # (`Session.on_review`). False for a host nobody watches (cron: `main`'s skip_background_review);
    # a one-shot or a child never reviews.
    background_review: bool = True
    curator: CuratorTask | None = None  # standalone skill review, outside user history
    # `main`'s session hygiene before each turn (`Compaction.hygiene`): a turn its gateway runtime admits (a
    # chat, the API server, `-z` and `chat -q`) first compacts a history at 85% of the window, however rough
    # the figure. The terminal UI and the desktop run the agent's own gate alone, as `main`'s do.
    hygiene: bool = False
    # Where the conversation's shared metrics go (`hermes.store.metrics.Metrics`); who dispatched it
    # (None: read from `source`). A delegated child inherits both, as delegated.
    metrics: Recorder = DISCARD
    attribution: Attribution | None = None


_DEFAULTS = SessionOptions()
_NO_BOUNDARY = frozenset({Reason.context_overflow, Reason.payload_too_large, Reason.long_context_tier,
                          Reason.content_policy_blocked})


# The turns Hermes starts for a notification, as `main`'s `turn_origin()` names them.
_ORIGINS = {Kind.DELEGATION: "delegation_result", Kind.PROCESS: "process_notification",
            Kind.WATCH: "process_notification", Kind.HEARTBEAT: "process_notification"}


@dataclass(frozen=True, slots=True)
class Attendance:
    """Who sent a turn and who sits at a client, as the server that took the turn knows them (`main`'s
    `turn_client()` / `active_clients()`): *client* is the sending connection's kind ("" when Hermes started the
    turn itself); *present* reads every client connected now (None: this host cannot say). The RPC engine gives
    one to each turn it runs, for plugin `turn.end`; a turn without one tells plugins this host cannot say."""

    client: str
    present: Callable[[], tuple[Client, ...] | None]
    origin: str = ""   # set by `deliver`: the notification Hermes started the turn for (`main`'s turn_origin)


class Session:
    """Use `Session.open` or `Session.resume`; close it (or use it as a context manager)."""

    def __init__(self, setup: _open.Setup, session_id: ids.SessionId, cwd: Path, surface: ToolSurface,
                 transcript: Transcript, ask: Ask | None, compaction: Compaction) -> None:
        self.id = session_id
        self._route = setup.route
        self.surface = surface
        self.transcript = transcript
        self._setup = setup
        self._cwd = cwd
        self._tools = _open.tool_context(setup, session_id, cwd)
        self._limits = _open.limits(setup.config, setup.options)
        self._caller = _open.caller(setup, self._limits)
        self._images = _images.Images(setup, lambda: self._caller.route)
        transcript.rewire = self._images.request
        self._system_prefix: str | None = None   # the pinned prompt's stable tier (a resumed prompt has none)
        self._compaction = compaction
        self._lock = threading.Lock()
        self._mcp_reloaded = False   # `reload_mcp` reconnected the servers: the next turn rebuilds the tools
        self._cancel: Cancel | None = None
        self.last_stop: Stop | None = None   # what stopped the last turn (None: it was not stopped)
        self._live: Live | None = None
        self._context, self._personality = setup.options.context, ""
        self._device = ""   # the "User's computer" block for the device a Desktop declared (`run_turn(device=)`)
        self._emit: EventSink = _ignore
        self._inbox = _Inbox()
        self._turns = 0
        self._scheduled = False   # a scheduled job's session: it runs no message (`resume`)
        self._finished = False  # plugin `session.end` told, once per Session object
        self._users_before = sum(1 for row in transcript.messages if row.get("role") == "user")   # `main`'s count
        self._typed: str | None = None   # the last message as typed (a resumed session reads it back unfenced)
        self._readings: list[Reading | None] = [None, None]   # the last turn's first and newest provider counts
        self._ask = ask
        self._channel: Channel | None = None   # a delegated child's: how it reaches the parent's person
        self._showing: Showing | None = None   # the running turn, where a background child's question shows
        self._question_ids = itertools.count(1)
        self._waits = HumanWaits.for_config(setup.config)
        self._listener: Callable[[CompletionReady], None] | None = None
        self._fired = Fired.of(setup.plugins, session_id)
        child = setup.options.child
        self._built: Delegations | None = None   # `_delegations`: built at the first delegation call or result
        self._sink: _open.Sink | None = None     # stores the transcript; holds the tools[] pin until the row exists
        self._building = threading.Lock()
        self._tools = replace(self._tools, delegate=lambda args, ctx: self._delegations.handle(args, ctx))
        self._waiting: list[Notice] = []   # process events offered and not yet delivered
        self._snapshots = None if child or setup.options.curator else Snapshots.of(
            setup.home, setup.environ, CheckpointPolicy.from_config(setup.config, flag=setup.options.checkpoints))
        if self._snapshots is not None:
            self._tools = replace(self._tools, mutations=self._snapshots)
        if child is None and DelegationLedger(setup.store.db).running():
            self._delegations.recover()
        self._review = BackgroundReview(
            setup.config, active=not (setup.options.oneshot or child or setup.options.curator
                                     or not setup.options.background_review),
            prior_turns=sum(1 for m in transcript.users if m.user_typed),
            window=compaction.policy.context_length,
            caller=lambda: _open.caller(setup, self._limits))
        self._memory = setup.memory
        self._notices = (MemoryUnavailable(setup.options.memory.name, setup.memory_notice),) \
            if setup.memory_notice and setup.options.memory is not None else ()
        if self._memory is not None:
            self._memory.initialize(session_id, cwd=cwd, model=setup.route.model)
        options = setup.options
        self._meter = Meter(options.metrics, options.attribution or Attribution.of(options.source,
                                                                                   oneshot=options.oneshot),
                            lambda: self.surface, lambda: self._caller.route,
                            lambda: self._compaction.policy.context_length or 0)

    @classmethod
    def open(cls, home: Home, *, environ: Mapping[str, str], cwd: Path, options: SessionOptions = _DEFAULTS,
             packages: Provisioner | None = None, session_id: str | None = None, ask: Ask | None = None) -> Session:
        """A new conversation in *cwd*. Nothing is stored until its first message. *packages*
        answers for optional packages (None: this install's extras, installed on first use as the profile allows). *session_id* lets
        a client that minted the id keep it (default `YYYYmmdd_HHMMSS_xxxxxx`). *ask* receives the
        questions tools put to the user (None: nobody can answer)."""
        started = time.time()
        with ExitStack() as opening:
            cwd = cwd.resolve()
            setup = _open.setup(home, environ, options, packages or tool_packages.for_home(home.path, environ), cwd=cwd)
            opening.callback(setup.store.db.close)
            if setup.memory is not None:
                opening.callback(setup.memory.discard)
            sid = ids.session_id(session_id) if session_id else ids.new_session_id(datetime.fromtimestamp(started))
            setup = _open.with_mcp(setup, cwd, opening)
            pinned = _open.pin(setup, sid, cwd, started)
            record = SessionRecord(
                id=sid, source=options.source, model=setup.route.model, started_at=started,
                cwd=str(cwd) if options.record_cwd else None, project=options.project,
                profile_name=home.profile.name, user_id=options.user_id, system_prompt=pinned.prompt,
                tool_surface=pinned.tools_document, billing_provider=setup.route.session_provider,
                billing_base_url=setup.route.endpoint.url,
                reasoning=options.reasoning,
                model_config={**(options.child.model_config if options.child else (
                    {"_preloaded_skills": setup.skills.text} if setup.skills.text else {})),
                    **(stable_prompt(pinned.prompt, len(pinned.prefix)) if pinned.prefix else {})},
                parent_session_id=options.child.parent_id if options.child and not options.child.foreign else None,
                chat=options.chat,
                cron=options.cron)
            transcript = Transcript(pinned.prompt)
            compaction = Compaction(setup, sid, cwd, started, transcript, compacting.policy(setup))
            session = cls(setup, sid, cwd, pinned.surface, transcript, ask, compaction)
            session._system_prefix = pinned.prefix
            session._personality = _overlay(setup, options.child)
            session._compose()
            setup.store.track_usage(sid, ())
            session._sink = _open.Sink(setup.store, record, created=False, stored=session._stored,
                                       rescue=home.path / "sessions")
            session.transcript.attach(session._sink)
            opening.pop_all()
        return session

    @classmethod
    def resume(cls, home: Home, session_id: str, *, environ: Mapping[str, str], cwd: Path | None = None,
               options: SessionOptions = _DEFAULTS, packages: Provisioner | None = None,
               ask: Ask | None = None, adopt: Callable[[SessionRecord], None] | None = None,
               reopen: bool = True, reprompt: bool = False) -> Session:
        """The stored conversation *session_id*, its prompt and tools[] as pinned. *cwd* None means
        the directory it was started in (or the process's, when that one is gone). For a one-time
        change of surface, *adopt* commits a fresh launch snapshot over the existing history.
        Inspection alone (`reopen=False`) preserves the session's end mark. A session whose messages are missing
        from the file is refused (`hermes.store.HistoryMissing`, its message plain words) unless only inspected.
        *reprompt*: the conversation moved to another model, so its prompt and tools[] are rebuilt for the route it
        runs on now and stored as its pins (`main` drops its cached prompt at a switch); the history is kept."""
        if options.curator:
            raise ValueError("A curator review cannot resume a chat.")
        require_local(home)
        try:
            sid = ids.session_id(session_id)
        except ids.InvalidId:
            raise SessionNotFound(session_id) from None
        with ExitStack() as opening:
            owner = ProfileOwner.bind(home.mkdir())
            require_local(owner)
            store = SessionStore(open_state(home.path))
            opening.callback(store.db.close)
            require_local(owner)
            stored = store.load(sid)
            if stored is None:
                raise SessionNotFound(sid)
            if reopen:  # a turn may follow: never on a history with rows missing (`HistoryMissing`)
                stored.require_history()
            if adopt is not None:
                stored = replace(stored, model=None, provider=None, usage_anchor=None)
            setup = _open.setup(home, environ, options, packages or tool_packages.for_home(home.path, environ),
                                resume=_open.Resume(store, stored, owner))
            if setup.memory is not None:
                opening.callback(setup.memory.discard)
            if cwd is None:
                cwd = Path(stored.cwd) if stored.cwd and Path(stored.cwd).is_dir() else Path.cwd()
            setup = _open.with_mcp(setup, cwd.resolve(), opening)
            prefix = None
            if reprompt and adopt is None:
                # The rebuilt prompt also satisfies an operator's pending refresh (read before the build), so the
                # next plain resume does not rebuild it once more (`hermes sessions refresh-prompts`).
                epoch = setup.store.db.read(lambda conn: prompt_refresh.requested(conn, sid))
                pinned = _open.pin(setup, sid, cwd.resolve(), stored.started_at or time.time(), time.time())
                surface, prefix = pinned.surface, pinned.prefix
                stored = replace(stored, system_prompt=pinned.prompt, tool_surface=pinned.tools_document)
                store.repin(sid, pinned.prompt, pinned.tools_document, len(prefix or ""))
                if epoch:
                    prompt_refresh.repin(setup.store.db, sid, pinned.prompt, epoch, len(prefix or ""))
            elif adopt is None:
                fresh = _open.surface(setup, sid)
                surface = fresh.pinned(stored.tool_surface) if stored.tool_surface else fresh
                stored = _refreshed(setup, stored, cwd.resolve(), surface)
                if 0 < stored.stable_prompt_chars < len(stored.system_prompt):
                    prefix = stored.system_prompt[:stored.stable_prompt_chars]
            else:
                pinned = _open.pin(setup, sid, cwd.resolve(), time.time())
                surface = pinned.surface
                stored = replace(stored, source=options.source, model=setup.route.model,
                                 system_prompt=pinned.prompt, tool_surface=pinned.tools_document)
            record = SessionRecord(id=sid, source=stored.source, model=stored.model or setup.route.model,
                                   started_at=0.0, cwd=str(cwd), profile_name=home.profile.name, user_id=None,
                                   system_prompt=stored.system_prompt, tool_surface=stored.tool_surface,
                                   billing_provider=setup.route.session_provider,
                                   billing_base_url=setup.route.endpoint.url)
            sent, anchor = stored.replay()
            rows = [_open.wire(m) for m in sent]
            typed = [stored_rows.decode(m) for m in sent]
            transcript = Transcript.restore(stored.system_prompt, rows, uids=[m.uid for m in sent], typed=typed)
            # A provider count is only valid for the rows actually sent.
            unchanged = transcript.messages == tuple(rows)
            if not unchanged:
                anchor = None
            compaction = Compaction.load(setup, sid, cwd.resolve(), stored.started_at or time.time(), transcript,
                                         rows, sent, anchor)
            session = cls(setup, sid, cwd.resolve(), surface, transcript, ask, compaction)
            # A scheduled job's run is read-only to a person until its Inbox item is continued (`adopt`
            # makes it an interactive session): `main`'s `gateway/session_cron.refuses_input`.
            session._scheduled = adopt is None and stored.source == "cron"
            reopen = reopen and not session._scheduled   # nothing runs in it: its end mark stays
            session._system_prefix = prefix
            if anchor is not None:
                session._readings[0] = Reading(anchor.prompt + anchor.completion, anchor.rows,
                                               transcript.uids[anchor.rows - 1])
            session._personality = _overlay(setup, options.child)
            session._compose()
            if adopt is not None:
                adopt(record)
            elif reopen:
                setup.store.reopen(sid, bind=record if setup.route.provider == "custom" else None)
            restore_todos(transcript.messages, session._tools.state)
            if reopen or adopt is not None:
                session.reattach_processes()
            if unchanged:
                setup.store.track_usage(sid, sent)
            session._sink = _open.Sink(setup.store, record, created=True, stored=session._stored,
                                       rescue=home.path / "sessions")
            transcript.attach(session._sink)
            opening.pop_all()  # The live session now owns the database and MCP connections.
        return session

    def run_turn(self, text: str | Notice | UserMessage, on_event: EventSink | None = None, *,
                 uid: str | None = None, images: Sequence[Path] = (), ahead: Sequence[Notice] = (),
                 behind: Sequence[Notice] = (),
                 cancel: Cancel | None = None, instructions: str = "", desktop: Desktop | None = None,
                 device: DeviceRoute | None = None, unattended: bool = False,
                 attendance: Attendance | None = None) -> TurnResult:
        """Send a message and run until the model answers, fails or is interrupted. Raises
        `SessionBusy` when another thread's turn is still running. *text*: the person's words (a
        `str`), a `Notice` (what `deliver` runs), or a `UserMessage` of typed parts (a surface's
        `Relayed` note, a child's brief with pictures); the row's label follows from its parts.
        *uid* is the user row's message uid (minted when None). *images* are local files the user
        attached: sent as pictures or described, as `main` does on this session's platform
        (`ImagesAttached`, `ImageNoted` say which). *ahead*: notices that ride in front of the
        message (a cron run's, shown and stored with it; a turn's guidance, `Kind.GUIDANCE`, on the
        model's copy only, never in the system prompt, so the cached prefix holds). *behind*: notes that ride on the
        model's copy after the words (the first-contact note, `Kind.FIRST_CONTACT`). A caller that
        owns the work before the turn begins can supply its stop signal, including a stop already
        requested. *device*: the user's own
        computer a Desktop declared for this conversation (its tools gain `device`, the request names it).
        *unattended*: nobody can answer a question during this turn (an HTTP request/response client), so
        its tools ask no one and the approval policy's unattended rules decide at once. *attendance*: who sent the
        turn and who sits at a client, for plugin `turn.end` (the RPC engine's; None: this host cannot say)."""
        require_local(self._setup.owner)
        if self._scheduled:
            strings = Strings.for_profile(self._setup.home.path, self._setup.config.data, self._setup.environ)
            said = strings("gateway.errors.cron_session_read_only")
            refused = TurnResult(EndReason.REFUSED, error=said, notice=said)
            # `main` stores the refusal as the failed-turn row a client shows on reopening, with
            # the descriptor a viewer renders a "new chat" offer from (`CRON_SESSION_READ_ONLY_SURFACE`).
            surface: JsonObject = {"layer": "gateway", "code": "cron_session_read_only", "retryable": False}
            metadata: JsonObject = {"error": said, "error_surface": surface}
            self.transcript.record_only({"role": "assistant", "content": said},
                                        RowMeta(display_kind=FAILED_TURN, metadata=metadata))
            (on_event or _ignore)(TurnEnded(refused, None))
            return refused
        base = text if isinstance(text, UserMessage) else \
            UserMessage.notice(text) if isinstance(text, Notice) else UserMessage.typed(text)
        if ahead or behind:
            base = UserMessage((*ahead, *base.parts, *behind))
        typed = wire.stored(base).content
        if not self._lock.acquire(blocking=False):
            raise SessionBusy(self.id)
        try:
            lease = self._lease()
        except SessionBusy:
            self._lock.release()
            raise
        self._rebuild_if_asked()
        self._use_device(device)
        on_event, self._notices = shown(on_event or _ignore, self._notices), ()
        on_event = self._snapshots.watching(on_event) if self._snapshots else on_event
        on_event = self._review.turn_started(self.surface.names, self._reading(on_event))
        on_event = self._meter.turn(on_event, typed=not isinstance(text, Notice))
        emit = self._emit = _serialized(on_event)
        try:
            cancel = self._cancel = cancel if cancel is not None else Cancel()
            live = self._live = Live(cancel)
            asking = (None if unattended
                      else replace(self._channel, cancel=cancel) if self._channel is not None
                      else Asking(self._ask, cancel, emit, self._question_ids, self.id, self._waits, self._fired)
                      if self._ask is not None else None)
            if isinstance(asking, Asking):
                self._showing = Showing(asking, Cancel())
            self._turns += 1
            if self._setup.options.hygiene:
                try:
                    self.surface = self._compaction.hygiene(self.surface, emit, cancel)
                except Cancelled:
                    pass   # a Stop during the summary: the turn below keeps the message and ends interrupted
            turn = Turn(caller=self._caller, surface=self.surface, transcript=self.transcript,
                        tools=watching(self._memory, replace(self._tools, cancel=cancel, turn=self._turns,
                                                            desktop=desktop, user_device=device,
                                                            yield_asked=live.take_yield)),
                        environ=self._setup.environ,
                        limits=self._limits, emit=emit, cancel=cancel,
                        compactor=self._compaction.for_turn(emit, cancel, self.surface)
                        if self._compaction.policy.enabled else None,
                        inbox=self._inbox.open(), asking=asking, session_id=self.id,
                        system_prefix=self._system_prefix, instructions=instructions, live=live,
                        verify_mutations=self._display_flag("file_mutation_verifier", "HERMES_FILE_MUTATION_VERIFIER"),
                        hooks=self._fired, displayed=self._displayed, pictures=self._images,
                        hints=_open.context_files(self._setup.options))
            if (restored := self._caller.begin_turn()) is not None:
                turn.notice(restored)
            start = len(self.transcript.messages)
            prepared = turn_hooks.prepare(turn, typed, uid)
            if isinstance(prepared, TurnResult):
                result = prepared
            else:
                message = self._images.message(base, images, emit, cancel) if images else base
                message = self._recalled(message, typed)
                if prepared:
                    message = message.plus(PluginContext(prepared))
                turn.tools = replace(turn.tools, pictures=self._images.tool_pictures(),
                                     turn_images=tuple(i.named for i in message.images if i.hinted),
                                     budget=Budget.for_window(self._compaction.policy.context_length))
                result = run_turn(turn, message, uid)
            turn_hooks.finish(turn, result)
            if self._display_flag("turn_completion_explainer", "HERMES_TURN_COMPLETION_EXPLAINER"):
                explained = failures.explained(result.text, result.exit_reason, self._caller.route.model)
                result = replace(result, text=explained)
            self._close_failed(result, start)
            context = context_usage.occupancy(self._readings, self.transcript.messages, self.transcript.uids,
                                              self._compaction.policy.context_length)
            self.surface = turn.surface
            self._route = self._caller.route
            self._review.turn_ended(result.reason in (EndReason.ANSWER, EndReason.BUDGET)
                                    and not result.withheld and bool(result.text),
                                    self.transcript.wire(), surface=self.surface, tools=self._tools,
                                    request=lambda rows, tools: ChatRequest(rows, tools, session_id=self.id,
                                                                            system_prefix=self._system_prefix))
        finally:
            if (showing := self._showing) is not None:
                self._showing = None
                showing.ended.set(TURN_ENDED)   # a background child's question shown in this turn closes with it
            result_steers = self._inbox.close()
            returned = tuple(text for text, _uid in live.returned) if (live := self._live) else ()
            self.last_stop = self._cancel.stop if self._cancel is not None else None
            self._cancel = self._live = None
            self._emit = _ignore
            self.transcript.bound(0)   # hygiene's cut holds for one turn: the next decides again
            if lease is not None:
                lease.release()
            self._lock.release()
        result = replace(result, unsent_steers=(*returned, *result_steers))
        if self._memory is not None and result.reason is EndReason.ANSWER and not result.withheld:
            self._memory.turn_answered(typed, result.text)
        result = replace(result, text=fence_reply(result.text))
        emit(TurnEnded(result, context))
        self._hook_turn(typed, result, attendance)
        return result

    def _recalled(self, message: UserMessage, text: str) -> UserMessage:
        """The external memory provider and plugin `turn.start` hooks hear the turn start; what they
        add (the recall fenced, then the plugins' context, as `main`'s `compose_multimodal_context_part`)
        rides on what the model is sent for this message, never on what is stored or shown."""
        recalled, context = self._recall(text), self._hook_context(text)
        return message.plus(*([Recalled(recalled)] if recalled else []),
                            *([PluginContext(context)] if context else []))

    def _recall(self, text: str) -> str:
        previous, self._typed = self._typed, text
        if self._memory is None:
            return ""
        if previous is None:
            previous = next((wire.stored(m).content for m in reversed(self.transcript.users)), "")
        return self._memory.turn_started(self._users_before + self._turns, text, model=self._caller.route.model,
                                         previous=previous)

    def _rebuild_if_asked(self) -> None:
        """A command saved a backend with `apply_now` for this session (`plugin.backends.select`), or `/reload mcp`
        reconnected its servers: its tools are rebuilt from the profile's config as it is now, once, at this turn's
        start (one prompt-cache break, `main`'s apply_requested_tool_rebuild, 552f735368, and refresh_agent_mcp_tools);
        never a subagent's. The system prompt and the toolset selection are kept."""
        setup = self._setup
        if setup.options.child is not None:
            return
        asked = setup.plugins is not None and setup.plugins.take_rebuild(self.id)
        reloaded, self._mcp_reloaded = self._mcp_reloaded, False
        if not (asked or reloaded):
            return
        config = ConfigStore(setup.home.path).load(lookup=setup.environ.get, keep_good=True)
        surface = _open.surface(replace(setup, config=config), self.id)
        if surface.tools == self.surface.tools and surface.delegation_backend == self.surface.delegation_backend:
            return
        self.surface = surface
        if self._sink is not None:
            self._sink.repin(_open.tools_document(surface))

    def reload_mcp(self) -> Reloaded | None:
        """`/reload mcp`: the conversation's MCP servers connect again from config.yaml as saved now (servers added
        there since it opened too), and its tools are rebuilt from them at the next turn's start, as `main`'s reload
        refreshes each cached agent (gateway/run_turn.py `_execute_mcp_reload`). Raises `SessionBusy` while a turn
        runs; None when neither config.yaml nor a plugin names an MCP server. The caller tells the model
        (`notices.mcp_reconciled`)."""
        require_local(self._setup.owner)
        if not self._lock.acquire(blocking=False):
            raise SessionBusy(self.id)
        try:
            setup = self._setup
            config = ConfigStore(setup.home.path).load(lookup=setup.environ.get, keep_good=True)
            hub = setup.mcp
            if hub is None:
                hub = _open.mcp_hub(replace(setup, config=config), self.cwd)
                if hub is None:
                    return None
                self._setup = replace(setup, mcp=hub)   # closed with the conversation (`close`)
            reloaded = hub.reload(config)
            self._mcp_reloaded = True
            return reloaded
        finally:
            self._lock.release()

    def _use_device(self, route: DeviceRoute | None) -> None:
        """The user's computer this turn may act on: its tools offer `device` and the request carries the "User's
        computer" block (`main` rebuilds its agent for a new device: one prompt-cache break, here too). A route that
        went away keeps neither; a withdrawn one keeps both (its calls are refused)."""
        device = route.device if route is not None else None
        host = agent_host_summary(self._terminal_backend())
        surface = offered(self.surface, device, host)
        if surface is not self.surface:
            self.surface = surface
            if self._sink is not None:
                self._sink.repin(_open.tools_document(surface))
        block = device_block(device, host) if device is not None else ""
        if block != self._device:
            self._device = block
            self._compose()

    def _terminal_backend(self) -> str:
        try:
            return terminal_policy(self._setup.config, self._setup.environ).backend
        except PolicyError:
            return "local"

    def _hook_context(self, text: str) -> str:
        """Plugin `turn.start`: each hook's text, in plugin order (`main`'s `pre_llm_call` context)."""
        plugins = self._setup.plugins
        if plugins is None or not plugins.any_hooks or not plugins.hooks().wants("turn.start"):
            return ""
        from hermes_plugin.hooks import TurnStart

        options = self._setup.options
        event = TurnStart(self.id, self._turns, text, options.platform, options.user_id or "")
        return plugins.hooks().fire("turn.start", event) or ""

    @property
    def _displayed(self) -> bool:
        """Whether a reader watches the stream. A one-shot prints only its answer (`main`'s `-z` has no
        live display, so a dropped stream is asked again whole); a child's deltas are its parent's sign
        of life (`delegation.watch`), so a child streams."""
        options = self._setup.options
        return not options.oneshot or options.stream_deltas or options.child is not None

    def _display_flag(self, key: str, variable: str) -> bool:
        """`display.<key>` (default on); the environment *variable* wins when set, as in `main`."""
        env = self._setup.environ.get(variable)
        if env is not None:
            return env.strip().lower() not in {"0", "false", "no", "off"}
        display = self._setup.config.get("display")
        return bool(display.get(key, True)) if isinstance(display, Mapping) else True

    def _lease(self) -> Lease | None:
        """The one running turn of this conversation across every process on the profile: a
        kernel lease (`<home>/state/turns/`), freed by the kernel if its holder dies. Raises
        `SessionBusy` while another holder runs a turn. A one-shot conversation is new and nobody
        else's, so it takes none."""
        if self._setup.options.oneshot or self._setup.options.curator:
            return None
        path = turn_path(self._setup.home.path, self.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        held = acquire(path, timeout=5.0)
        if not isinstance(held, Lease):
            raise SessionBusy(self.id)
        return held

    def _close_failed(self, result: TurnResult, start: int) -> None:
        """`main`'s failed-turn boundary: a turn that ended without an answer and left its request
        (or a tool result) last gets a notice row (`Transcript.close_failed`): sent to the model with what follows,
        shown by a client as Hermes's, not the model's. Not for an overflow (more rows would only grow what did not
        fit) nor a content-policy refusal."""
        rows = self.transcript.messages
        if result.reason in (EndReason.ANSWER, EndReason.BUDGET) or not rows or rows[-1].get("role") not in (
                "user", "tool"):
            return
        if result.failure is not None and result.failure.reason in _NO_BOUNDARY:
            return
        acted = any(row.get("role") == "tool" or row.get("tool_calls") for row in rows[start:])
        notice = failures.closed("", acted)
        self.transcript.close_failed(notice)

    def _hook_turn(self, text: str, result: TurnResult, attendance: Attendance | None) -> None:
        """Plugin `session.start` (before the first turn's end is reported) and `turn.end` notifications; who is at a
        client is read here, as the turn ends (`main` reads it in the turn's finalizer)."""
        plugins = self._setup.plugins
        if plugins is None or not plugins.any_hooks:
            return
        from hermes_plugin.hooks import SessionStart, TurnEnd

        hooks = plugins.hooks()
        if self._turns == 1:
            hooks.fire("session.start", SessionStart(self.id, self._setup.options.platform, self.route.model,
                                                     str(self.cwd)))
        if not hooks.wants("turn.end"):
            return
        attended = attendance or Attendance("", lambda: None)
        hooks.fire("turn.end", TurnEnd(self.id, self._turns, result.text or "", result.reason.value, attended.client,
                                       attended.present(), attended.origin))

    def compact(self, focus: str | None = None, on_event: EventSink | None = None, *,
                cancel: Cancel | None = None, keep: int | None = None) -> CompactionReport:
        """`/compress`: summarize the older rows now, whatever the automatic gates say. *focus*
        (`/compress <topic>`) is what the summary should keep in full; *keep* (`/compress here [N]`) the
        exchanges kept verbatim after it. Raises `SessionBusy` while a turn runs."""
        require_local(self._setup.owner)
        if not self._lock.acquire(blocking=False):
            raise SessionBusy(self.id)
        lease = None
        try:
            lease = self._lease()
            self._cancel = cancel or Cancel()
            sink = self._meter.watch(_serialized(on_event) if on_event else _ignore)
            report, self.surface = self._compaction.manual(focus, self.surface, sink, self._cancel, keep)
            if report.outcome in ("compacted", "fallback"):
                self._readings = [None, None]
        finally:
            self._cancel = None
            if lease is not None:
                lease.release()
            self._lock.release()
        return report

    def compaction_preview(self, keep: int | None = None, *, spoken: bool = False) -> Preview:
        """`/compress --preview`: what `compact(keep=)` would take now, changing nothing. The request's size
        is the whole request's estimate (the terminal UI's and desktop's figure); *spoken* counts only the
        person's and the model's words, as `main`'s chats preview it: a user row as stored, without what rides
        on the model's copy only (a first-contact note, recalled memory), which `main` keeps in `api_content`."""
        rows = self.transcript.messages
        if spoken:
            said = ({"role": r["role"],
                     "content": wire.stored(m).content if isinstance(m, UserMessage) else r["content"]}
                    for r, m in zip(rows, self.transcript.typed, strict=True))
            rows = tuple(r for r in said if r["role"] in ("user", "assistant") and r["content"])
            return partial_preview(rows, rough_rows(rows, self._compaction.policy.image_cost, held=False), keep)
        tokens = request_tokens(self.transcript.system, rows, self.surface.tools, self._compaction.policy.image_cost)
        return partial_preview(rows, tokens, keep)

    def steer(self, text: str, *, uid: str | None = None, uploads: Sequence[Upload] = (),
              pictures: Sequence[Path] = (), context: str = "") -> bool:
        """Give the running turn *text* (from any thread): it reaches the model right after the next
        tool results, exactly once, or comes back in `TurnResult.unsent_steers`. Steers taken at
        the same point share one row, joined by newlines as `main` joins them; the row is stored
        under the first one's *uid*, and `SteersLanded` names every uid it carries. *uploads* are the
        files sent with it, kept on the row as an idle message keeps them; *pictures* the local files
        among them that are pictures, sent as this session's route takes pictures when it lands;
        *context* what the model's copy carries for the others (`with_context`). False when no turn
        is running, or *text* is blank and nothing is attached (send it as a turn of its own). A
        steer with files that comes back is the caller's to keep: `unsent_steers` holds words."""
        cleaned = text.strip()
        steer = PendingSteer(cleaned, uid, tuple(uploads), tuple(pictures), context)
        return (bool(cleaned) or steer.files) and self._inbox.put(steer)

    def redirect(self, text: str, *, uid: str | None = None) -> bool:
        """`main`'s redirect, from any thread: during a model request only that request is cut, its
        visible text kept, *text* joins the conversation as the user's row (under *uid*) and the
        turn asks again; while tools run it is `steer(text)`. False when no turn runs, *text* is
        blank, the turn is being stopped, or it stands between a reply and its tools (run *text*
        as the next turn instead)."""
        live, cleaned = self._live, text.strip()
        if live is None or not cleaned:
            return False
        return live.redirect(cleaned, uid, lambda words, steer_uid: self.steer(words, uid=steer_uid))

    def set_personality(self, name: str) -> str:
        """Use personality *name* (none/default/neutral: no overlay) from the next request on; returns
        its canonical name. Raises `UnknownPersonality`. Nothing stored changes; saving the choice in
        config (`display.personality`) is the caller's."""
        canonical, self._personality = personality.resolve(name, self._setup.config)
        self._compose()
        return canonical

    def set_context(self, text: str) -> None:
        """Replace the host's context (`SessionOptions.context`) from the next request on."""
        self._context = text
        self._compose()

    def _compose(self) -> None:
        self.transcript.overlay = "\n\n".join(part for part in (self._context.strip(), self._device, self._personality)
                                              if part)

    def _reading(self, on_event: EventSink | None) -> EventSink:
        """Keep the provider's counts `/context` reads: the turn's first reply and its newest."""
        sink, first = on_event or _ignore, [True]

        def watch(event: Event) -> None:
            if isinstance(event, UsageReported):
                rows, uids = self.transcript.messages, self.transcript.uids
                reading = Reading(event.usage.prompt_tokens + event.usage.completion_tokens, len(rows),
                                  uids[-1] if uids else "")
                self._readings = [reading if first[0] else self._readings[0], reading]
                first[0] = False
            sink(event)

        return watch

    def context_breakdown(self, *, expanded: bool = False) -> ContextBreakdown:
        """`/context`: the window's use by category and its occupancy, as `main` estimates them. Renders
        the prompt again (the files it reads may have changed); between turns."""
        compaction, setup = self._compaction, self._setup
        toolchain = toolchain_line(setup.environ) if wants_toolchain(setup.config, setup.environ) else ""
        snapshot = _open.prompt(setup, self.id, self._cwd, compaction.started, self.surface, toolchain,
                                explain_files=True)
        return context_usage.breakdown(snapshot, self.surface, self.transcript.messages, self.transcript.uids,
                                       self._readings, compaction.policy.context_length, self._route.model,
                                       expanded=expanded)

    @property
    def route(self) -> Route:
        """The route the conversation's model calls take (read-only; `/status`, pickers): the
        primary, or the fallback the last turn ended on until the next turn restores the primary."""
        return self._route

    @property
    def cwd(self) -> Path:
        """The directory the conversation works in."""
        return self._cwd

    def skill_context(self) -> ToolContext:
        """The current profile's skill permissions and this conversation's readiness grants."""
        require_local(self._setup.owner)
        return _open.skill_context(self._setup, self.id, self.cwd)

    def reattach_processes(self) -> tuple[Process, ...]:
        """Take over the background processes a dead program (a killed backend, a crashed gateway) left running
        in this conversation, any of its segments: they join its processes, listed and stoppable, and reach their
        one end. Done when the conversation is resumed; a host calls it again when it finds more
        (`hermes.tools.exec.orphaned`). Returns what was taken over."""
        owners = set(self._setup.store.db.read(lambda conn: lineage.conversation(conn, self.id)))
        return reattach(self._tools, owners)

    def ask_through(self, channel: Channel | None) -> None:
        """A delegated child's questions go to *channel*: the asker of the parent's turn a waiting child works for,
        or a background child's `Relay` to whichever parent turn runs when it asks (None: nobody can answer them).
        Each of its turns asks through it bound to that turn's stop, so stopping the child withdraws its open
        question; the question shows where the parent's turn shows its own."""
        self._channel = channel

    def showing(self) -> Showing | None:
        """This conversation's running turn, as the place a background child's question is shown; None between
        turns or when nobody can answer one."""
        return self._showing

    @property
    def tool_state(self) -> ConversationState:
        """What the conversation's tools share (its background processes among it): a host reads processes and
        sets `observe_process` here; the tools own what is in it."""
        return self._tools.state

    @property
    def mcp(self) -> Hub | None:
        """This conversation's MCP servers and their connections (None: the profile has none). Hosts read
        their status; the conversation owns and closes them."""
        return self._setup.mcp

    def title(self, text: str) -> tuple[str, Source] | None:
        """`main`'s title for a conversation whose user wrote *text*: one side call to the
        `title_generation` model (`auxiliary.title_generation`), with its authority (`llm`, or
        `derived` for the greeting placeholder). None when titling is off or the reply is no title.
        Raises `ModelError`/`RouteError`. Safe from any thread; `titles.derive` is the instant
        title, without a model."""
        require_local(self._setup.owner)
        return _open.title(self._setup, text, self.id)

    def interrupt(self, stop: Stop = Stop()) -> bool:
        """Stop the running turn and any background review; False when no turn is running. *stop* says why: a
        person (the default), or what system stopped it (`Stop.by(issuer)`), which the turn's exit reason names."""
        self._review.cancel("session interrupted", wait=0.0)
        cancel = self._cancel
        return cancel.set(stop) if cancel is not None else False

    def undo(self, turns: int = 1) -> tuple[str, int] | None:
        """Take back exactly the newest *turns* user turns (`/undo N`): the oldest removed message
        (for the composer) and how many rows went, or None when there are not that many."""
        if sum(1 for m in self.transcript.users if m.user_typed) < turns:
            return None
        rewound = self.rewind(turns)
        return (rewound.text, rewound.rows) if rewound is not None else None

    def rewind(self, turns: int = 1, *, through: str | None = None) -> Rewound | None:
        """Take turns back (`/retry`, `/undo`, a client editing an earlier message): the newest
        *turns* user turns, or as many as there are; with *through*, the user message stored under
        that uid and everything after it. They leave the conversation and become inactive rows in
        the store (with any notice after them). None when there is nothing to take back. Refused
        (`SessionBusy`) while a turn runs."""
        if turns < 1:
            raise ValueError(f"cannot rewind {turns} turns")
        if not self._lock.acquire(blocking=False):
            raise SessionBusy(self.id)
        try:
            rows, uids = self.transcript.messages, self.transcript.uids
            users = [i for i, m in enumerate(self.transcript.typed) if isinstance(m, UserMessage) and m.user_typed]
            if through is not None:
                start = next((n for n, i in enumerate(users) if uids[i] == through), None)
                taken = users[start:] if start is not None else []
            else:
                taken = users[-turns:]
            if not taken:
                return None
            cut = taken[0]
            self._setup.store.rewind(self.id, uids[cut])
            self.transcript.replace(self.transcript.system, rows[:cut], uids[:cut], self.transcript.typed[:cut])
            self._tools.state.results_left()
            self._typed = None
            return Rewound(len(taken), str(_images.durable(rows[cut].get("content")) or ""), len(rows) - cut, uids[cut])
        finally:
            self._lock.release()

    def end(self, reason: str) -> bool:
        """Record why the conversation ended (`sessions.end_reason`: cli_close, user_exit, ...);
        the first reason wins, and resuming clears it. False when it had ended already or was never
        stored (no message yet), or a scheduled job's session (its run's mark stays, nothing ran to report).
        The surface closing it reports the conversation's shared metrics."""
        if self._scheduled:
            return False
        self._meter.end()
        self.finish("reset" if reason == "new_session" else "closed")
        return self._setup.store.end(self.id, reason, Instant.now().epoch_seconds)

    @property
    def started(self) -> bool:
        """Whether the conversation has a user message (stored before this Session opened it, or a turn since)."""
        return bool(self._users_before or self._turns)

    def finish(self, reason: str) -> None:
        """Tell plugins the conversation ended (`session.end`: `closed`, `reset`, `deleted`, `expired`), once.
        Only a real end calls it (exit, `/new`, delete, shutdown, expiry), never `close()`: a server closes and
        reopens Sessions from memory while their conversations go on (`main`'s `on_session_finalize`)."""
        plugins = self._setup.plugins
        if self._finished or plugins is None or not plugins.any_hooks or not self.started:
            return   # a conversation with no message never started, so it does not end either
        self._finished = True
        from hermes_plugin.hooks import SessionEnd

        plugins.hooks().fire("session.end", SessionEnd(self.id, reason))

    def checkpoints(self, *, everywhere: bool = False) -> list[Checkpoint]:
        """`/rollback`'s list: the snapshots of this conversation's directory, newest first; every
        project's (each with its `workdir`) when *everywhere*. Raises `CheckpointsOff`."""
        store = self._checkpoint_store()
        return store.all_checkpoints() if everywhere else store.checkpoints(self._cwd)

    def checkpoint_diff(self, target: str) -> CheckpointDiff:
        """`/rollback diff <target>`: what changed since that snapshot (*target*: a list number or a
        hash). Raises `CheckpointsOff`, `CheckpointError` (its message is `main`'s error text)."""
        store = self._checkpoint_store()
        return store.diff(self._cwd, self._checkpoint_ref(store, target))

    def rollback(self, target: str, *, file: str | None = None, everything: bool = False,
                 rewind: bool = True) -> Rollback:
        """`/rollback <target> [file] [--all]`: restore this directory (or one *file*) to a snapshot,
        after snapshotting the present tree. A whole-tree restore keeps the files someone else
        changed since the agent wrote them, unless *everything*. When the newest chat turn made or
        followed that snapshot it is taken back too (as `/undo`), so the model does not remember
        edits that are gone; not when *rewind* is False (`main`'s messaging `/rollback` restores
        files only). One *file* is put back even while a turn runs: it touches only the disk (`main`'s
        `rollback.restore`). Raises `CheckpointsOff`, `CheckpointError`, `SessionBusy`."""
        from hermes.agent.checkpoints.store import Rollback

        store = self._checkpoint_store()
        if file is not None:
            return Rollback(store.restore(self._cwd, self._checkpoint_ref(store, target), file=file, safe=False), False)
        if not self._lock.acquire(blocking=False):
            raise SessionBusy(self.id)
        try:
            commit = self._checkpoint_ref(store, target)
            taken = store.taken_at(self._cwd, commit)
            restored = store.restore(self._cwd, commit, file=file, safe=not everything and file is None)
            stamps = self._newest_turn_stamps()
        finally:
            self._lock.release()
        rewind = rewind and stamps is not None and (taken is None or not stamps or max(stamps) >= (
            taken[0] if taken[1] else int(taken[0]) + 1))
        return Rollback(restored, rewind and self.undo(1) is not None)

    def undo_changes(self, turns: int = 1) -> list[str]:
        """`/undo`'s hint, asked just before `undo(turns)`: the files under this directory that changed
        since those turns began, so the user knows `/rollback` can bring them back. Best effort: []
        when checkpoints are off or none was taken in those turns."""
        stored = self._setup.store.load(self.id) if self._snapshots is not None else None
        rows = stored.messages if stored is not None else []
        users = _typed_rows(rows)
        if self._snapshots is None or turns < 1 or len(users) < turns:
            return []
        cut = users[-turns]
        # a message queued while the previous turn ran is stamped before that turn's snapshots
        since = max([rows[cut].timestamp, *(m.timestamp for m in rows[:cut] if not m.summary)])
        return self._snapshots.store.changed_since(self._cwd, since)

    def _checkpoint_store(self) -> CheckpointStore:
        from hermes.agent.checkpoints.store import CheckpointsOff

        if self._snapshots is None:
            raise CheckpointsOff(self.id)
        return self._snapshots.store

    def _checkpoint_ref(self, store: CheckpointStore, target: str) -> str:
        from hermes.agent.checkpoints.store import CheckpointError, resolve_ref

        listed = store.checkpoints(self._cwd)
        if not listed:
            raise CheckpointError(f"No checkpoints found for {self._cwd}")
        return resolve_ref(listed, target)

    def _newest_turn_stamps(self) -> list[float] | None:
        """When each stored row of the newest user turn was written; None when there is no turn."""
        stored = self._setup.store.load(self.id)
        rows = stored.messages if stored is not None else []
        users = _typed_rows(rows)
        return [m.timestamp for m in rows[users[-1]:]
                if not (m.role == "user" and stored_rows.user(m).kind is Kind.COMPACTION)] if users else None

    def notices(self) -> list[Notice]:
        """Between turns: the notifications waiting for this conversation, oldest first within each
        source: background delegation results not yet in it, then background process events
        (consecutive completions joined, as `main` batches them). Claims nothing: run each with
        `deliver`."""
        self._waiting += coalesce(_process_notice(event) for event in process_events(self._tools.state))
        return [*self._delegations.notices(), *self._waiting]

    @property
    def working_in_background(self) -> bool:
        """A background child or process of this conversation still runs: closing it now would stop that work."""
        built = self._built
        if built is not None:
            with built.lock:
                if built.units:
                    return True
        return any(not process.finished for process in process_values(self._tools.state))

    @property
    def results_waiting(self) -> bool:
        """Background delegation results recorded for this conversation and not yet in it (the delegation machinery
        stays unloaded): a host that just opened it runs them as turns of their own. Results past replay (older than
        48 h, or out of claims) are dropped first, as `main` drops them when a process starts."""
        ledger = DelegationLedger(self._setup.store.db)
        ledger.drop_unreplayable(self.id)
        return bool(ledger.pending(self.id))

    def deliver(self, notice: Notice, on_event: EventSink | None = None, *, uid: str | None = None,
                attendance: Attendance | None = None) -> TurnResult | None:
        """Run *notice* as a turn of its own: its row is the envelope, labelled for clients
        (`POLICY[kind].display_kind`). A delegation result is delivered exactly once, also against
        another process on this profile and across a crash: None when it is already in the
        conversation or another live process is delivering it. Raises `SessionBusy` as `run_turn`.
        *attendance* as `run_turn`'s, told which notification Hermes started the turn for."""
        if attendance is not None:
            attendance = replace(attendance, origin=_ORIGINS.get(notice.kind, ""))

        def run(held: Notice) -> TurnResult:
            return self.run_turn(held, on_event, uid=uid, attendance=attendance)
        if notice.kind is not Kind.DELEGATION:
            if notice in self._waiting:   # a process event lives in this process only: handed over once
                self._waiting.remove(notice)
            return run(notice)
        return notice_delivery.deliver(self._delegations.ledger, notice, notice_delivery.Claimant.here(),
                                       in_transcript=self._holds, run=run)

    def _holds(self, notice: Notice) -> bool:
        stored = self._setup.store.load(self.id)
        rows = stored.messages if stored is not None else []
        return notice_delivery.stored(notice, (stored_rows.user(m) for m in rows if m.role == "user"))

    def side_text(self, task: str, system: str, user: str, *, max_tokens: int, timeout: units.Seconds) -> str:
        """One side call on the `auxiliary.<task>` route (`/goal`'s judge: `goal_judge`), outside the
        conversation: nothing is stored; callable while a turn runs. Raises `ModelError`/`RouteError`."""
        return _open.side_text(self._setup, task, system, user, max_tokens=max_tokens, timeout=timeout)

    def side_question(self, question: str) -> str:
        """`/btw`: answer *question* from a fork of this conversation (its next request byte for byte
        plus the side question; tools denied; at most three requests). Nothing is stored or changed;
        callable while a turn runs. Raises `ModelError` when no answer could be had."""
        return fork.side_question(self._route, self.surface, self.transcript.wire(), self._setup.environ, question)

    def refine(self, focus: str = "") -> Refined:
        """`/refine [focus]`: review this conversation for memory (and skills, when it has skill_manage) now, in the
        background, whatever the cadence or `auxiliary.background_review.enabled` say; *focus* is what the person
        wants it to prioritise. What it saves reaches `on_review`. Raises `SessionBusy` while a turn runs."""
        if not self._lock.acquire(blocking=False):
            raise SessionBusy(self.id)
        try:
            if not any(m.get("role") == "user" for m in self.transcript.messages):
                return Refined.EMPTY
            started = self._review.refine(
                focus, self.transcript.wire(), skills="skill_manage" in self.surface.names, surface=self.surface,
                tools=self._tools, request=lambda rows, tools: ChatRequest(rows, tools, session_id=self.id,
                                                                           system_prefix=self._system_prefix))
            return Refined.STARTED if started else Refined.UNAVAILABLE
        finally:
            self._lock.release()

    def review(self, prompt: str = "") -> JsonObject:
        """`/review [focus]`: an independent reviewer, started in the background on what this conversation just
        presented (`main`'s agent/review_engine.start_review): briefed with the newest messages, the skills the
        conversation ran under and *prompt*; its result comes back as a background child's does. The delegation's
        result (`status: dispatched` and its id, or the whole result where nothing runs in the background). Raises
        ValueError when there is nothing to review or the reviewer cannot start."""
        messages = self.transcript.messages
        excerpt = review.snapshot(messages)
        if not excerpt:
            raise ValueError(review.NOTHING)
        goal, context = review.briefing(excerpt, prompt, review.loaded_skills(self._setup.skills.text, messages))
        result = self._delegations.start(goal, context, self.tool_state,
                                         review.pin(self._setup.config.view(AuxiliaryReviewSection)))
        if result.get("error"):
            raise ValueError(str(result["error"]))
        return result

    def on_review(self, listener: Callable[[ReviewSaved], None] | None) -> None:
        """Be told (from the review's thread) what a background review saved; None stops it. Show
        `event.summary(lookup)` (`main`'s "💾 Self-improvement review: ..." line)."""
        self._review.on_saved(listener)

    def on_completion(self, listener: Callable[[CompletionReady], None] | None) -> None:
        """Be told (from a delegation's thread) when a background result is waiting; None stops it."""
        self._listener = listener

    @property
    def _delegations(self) -> Delegations:
        """This conversation's delegations (`delegate_task`, background results), loaded on first use:
        a conversation that never delegates does not pay for the machinery."""
        with self._building:
            if self._built is None:
                from hermes.agent.delegation.calls import Delegations
                from hermes.agent.delegation.child import Family

                setup, child = self._setup, self._setup.options.child
                self._built = Delegations(
                    Family(setup.home, setup.environ, setup.config, setup.route, setup.options, self._cwd, self.id,
                           child.depth if child else 0, setup.packages, self._fired, setup.memory, setup.providers,
                           setup.plugins, lambda: self.surface.delegation_backend, setup.launch_environ,
                           self.showing),
                    setup.store.db, self._completion_ready)
            return self._built

    def control_child(self, delegation: str, subagent: str, action: ChildAction, request: str) -> bool:
        """Stop or steer a worker in this live conversation. Never reopen a stored session."""
        return self._built is not None and self._built.control(delegation, subagent, action, request)

    def _completion_ready(self, delegation_id: str) -> None:
        event = CompletionReady(delegation_id)
        self._emit(event)
        if (listener := self._listener) is not None:
            listener(event)

    def close(self) -> None:
        """Interrupts the running turn and every background delegation (each still records its
        interrupted result), then closes the store. A conversation no surface ended reports its
        shared metrics here."""
        if self._built is not None:
            self._built.closing_now()
        self.interrupt(Stop.by(StopIssuer.SESSION_CLOSED, "the session was closed"))
        self._meter.end()
        self._review.cancel("session ended")
        if self._built is not None:
            self._built.close()
        if self._setup.mcp is not None:
            self._setup.mcp.close()
        self._tools.state.close()   # what tools started to outlive a call (background processes, sandboxes)
        if self._memory is not None:
            self._memory.close(self.transcript.written())
        with self._lock:
            self._caller.close()
            self._setup.store.db.close()

    def __enter__(self) -> Session:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _stored(self, row: Mapping[str, object], message_id: int, uid: str, message: Message | None,
                withheld: bool) -> None:
        self._emit(RowStored(row, message_id, uid, message, withheld))


class _Inbox:
    """Steers for the running turn. Open while a turn runs; `close` returns what was never taken,
    so each steer is delivered once or handed back once (AC9)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: list[PendingSteer] = []
        self._open = False

    def open(self) -> _Inbox:
        with self._lock:
            self._open, self._pending = True, []
        return self

    def put(self, steer: PendingSteer) -> bool:
        with self._lock:
            if self._open:
                self._pending.append(steer)
            return self._open

    def take(self) -> tuple[PendingSteer, ...]:
        with self._lock:
            taken, self._pending = tuple(self._pending), []
            return taken

    def close(self) -> tuple[str, ...]:
        with self._lock:
            self._open = False
            left, self._pending = tuple(steer.words for steer in self._pending), []
            return left


def _refreshed(setup: _open.Setup, stored: StoredSession, cwd: Path, surface: ToolSurface) -> StoredSession:
    """*stored* with its prompt rebuilt from today's sources when replaying it would mislead (`main`'s
    `_restore_or_build_system_prompt`): the row holds no prompt, the prompt names another model, provider, session
    or session than this run's (`prompt.stored`), or an operator asked for a refresh after it was pinned
    (`hermes sessions refresh-prompts`, `main`'s `agent/prompt_refresh.py`). Otherwise the stored bytes are replayed.
    A rebuild keeps the tools[] pin and the history, and stores the new bytes (with the refresh epoch it satisfies,
    read before the build) so later turns replay them. A scheduled job's session is left alone: it runs nothing
    typed into it."""
    if stored.source == "cron":
        return stored
    db, sid = setup.store.db, ids.session_id(stored.id)
    epoch = db.read(lambda conn: prompt_refresh.requested(conn, sid))
    route = setup.route
    why = ("the stored prompt is empty" if not stored.system_prompt.strip() else
           prompt_stored.stale(stored.system_prompt, model=route.model, provider=route.provider,
                               session_id=sid if setup.options.pass_session_id else None))
    if why:
        logger.info("Stored system prompt for session %s no longer fits this run (%s); rebuilding for model=%s "
                    "provider=%s.", sid, why, route.model, route.provider)
    elif not epoch or db.read(lambda conn: prompt_refresh.applied(conn, sid)) >= epoch:
        return stored
    else:
        logger.info("Operator requested a system prompt refresh (epoch %d) for session %s; rebuilding it from "
                    "current SOUL.md, skills and context files (one prefix-cache miss).", epoch, sid)
    toolchain = toolchain_line(setup.environ) if wants_toolchain(setup.config, setup.environ) else ""
    snapshot = _open.prompt(setup, sid, cwd, stored.started_at or time.time(), surface, toolchain, time.time())
    rebuilt, stable = snapshot.text, len(snapshot.tier("stable"))
    prompt_refresh.repin(db, sid, rebuilt, epoch, stable)
    return replace(stored, system_prompt=rebuilt, stable_prompt_chars=stable)


def _process_notice(event: ProcessEvent) -> Notice:
    ref = notice_ref(event.session_id)
    match event.kind:
        case "completion":
            return Notice(Kind.PROCESS, event.text, ref=ref)
        case "watch_match":
            return Notice(Kind.WATCH, event.text, ref=ref)
        case "watch_disabled":
            return Notice(Kind.WATCH, event.text, ref=ref, intent=Intent.INFORM)
        case "heartbeat":
            return Notice(Kind.HEARTBEAT, event.text, ref=ref)
        case _:
            assert_never(event.kind)


def _typed_rows(rows: Sequence[MessageRecord]) -> list[int]:
    """Where the stored user rows a person typed are, not ones the agent wrote in their role (a notice
    in either form: a steer, the wrap-up request at the iteration cap, a continuation, a summary)."""
    return [i for i, m in enumerate(rows) if m.role == "user" and stored_rows.user(m).user_typed]


def _overlay(setup: _open.Setup, child: ChildSpec | None) -> str:
    """A child's requests carry its child block where a personality would ride."""
    return child.overlay if child is not None else personality.overlay(setup.config, setup.environ)


def _ignore(_event: object) -> None:
    pass


def _serialized(sink: EventSink) -> EventSink:
    """One event at a time, whichever thread publishes it."""
    lock = threading.RLock()

    def emit(event: Event) -> None:
        with lock:
            sink(event)

    return emit


def profile_title(home: Home, environ: Mapping[str, str], text: str) -> tuple[str, Source] | None:
    """The title model's title for *text* in profile *home*, outside any session (`hermes sessions retitle-skills`):
    the profile's configured model as the main route, its `title_generation` side route. None when titling is
    off or the reply is not a title; raises `ModelError` and `RouteError`."""
    return _open.profile_title(home, environ, SessionOptions(), text)
