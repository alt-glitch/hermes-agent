"""The method table: the one source for the wire between Hermes and its graphical clients.

Each row is a `Method`: a name, a params type, a result type, the events it may cause, and a
lane. Handlers are typed against the row (`server.Handlers.add`), the codec parses params into
the row's frozen type before a handler runs, and `packages/wire` (TypeScript types and a typed
client) is generated from this module, so a handler, the contract and a client cannot drift.

Conventions:
- A method that changes state takes a client-minted `request: RequestId`. The server stores it
  with the session; the same id again returns the first answer without acting twice.
- Lists page by cursor (`before`), never by offset.
- Every result is an object, so a field can be added without breaking a caller.
- Errors are JSON-RPC errors whose `data.kind` is one of `ErrorKind`.
"""

import enum
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from hermes.core.background import OutputChunk, Process, ProcId
from hermes.core.delegation import ChildAction, Delegation
from hermes.rpc import billing_types as bl
from hermes.rpc import bot_types as bt
from hermes.rpc import connector_types as cn
from hermes.rpc import cron_types as ct
from hermes.rpc import display_types as dt
from hermes.rpc import events as ev
from hermes.rpc import group_types as gt
from hermes.rpc import kanban_types as kt
from hermes.rpc import local_model_types as lm
from hermes.rpc import mcp_types as mt
from hermes.rpc import messaging as msg
from hermes.rpc import plugin_types as pt
from hermes.rpc import skill_types as st
from hermes.rpc import starmap_types as sm
from hermes.rpc import terminal_types as tt
from hermes.rpc import voice_types as vt
from hermes.rpc.artifacts import ArtifactChunk, ArtifactFile, ArtifactPage, DownloadArtifact, ReadArtifact, WidgetOrigin
from hermes.rpc.foreign import ForeignImport, ForeignPage, ForeignPreview, ForeignRef, ListForeign
from hermes.rpc.links import LinkPreview, LinkRef
from hermes.rpc.transport.codec import Json
from hermes.rpc.types import (
    AgentSection,
    Answer,
    Attachment,
    AttachmentId,
    BusyMode,
    ClarifyValue,
    Command,
    ConfigField,
    ConversationHit,
    CronJob,
    CronJobId,
    Cursor,
    Epoch,
    KanbanTask,
    Message,
    MessageId,
    ModelChoice,
    PlatformStatus,
    Profile,
    PromptId,
    ProviderEntry,
    RequestId,
    SearchHit,
    SearchRole,
    SecretEntry,
    Session,
    SessionId,
    SessionInfo,
    Skill,
    Toolset,
    TurnId,
)
from hermes.store.catalog import ProjectMove
from hermes.store.kanban import TaskComment
from hermes.store.kanban_workflow import TaskFields
from hermes.store.projects import Project
from hermes.store.queries import BotActivity, Span
from hermes.store.queries import SessionQuery as StoreQuery
from hermes.store.rooms import (
    Group,
    GroupAttachment,
    GroupEvent,
    GroupMember,
    GroupPause,
    GroupSettings,
    GroupVersion,
    RoomId,
)
from hermes.store.session_dump import SessionMatch
from hermes.tools.device.descriptor import UserDevice

PROTOCOL = 1
"""Bumped when a change is not additive. `hello` refuses a client that speaks another number."""

type ErrorKind = Literal[
    "parse_error",        # the frame is not JSON
    "invalid_request",    # not a JSON-RPC 2.0 request
    "method_not_found",
    "invalid_params",     # params do not match the method's type; `data.path` names the field
    "internal",
    "not_found",          # the session, message, prompt, profile ... does not exist
    "conflict",           # a stale revision, a request id reused with other content, a taken name
    "busy",               # the store or session is locked by another writer; retry
    "unsupported",        # this server cannot do it (feature absent, not configured)
    "protocol",           # `hello` was not called first, or with another protocol number
]

ERROR_CODES: Mapping[str, int] = {
    "parse_error": -32700, "invalid_request": -32600, "method_not_found": -32601, "invalid_params": -32602,
    "internal": -32603, "not_found": -32004, "conflict": -32009, "busy": -32010, "unsupported": -32011,
    "protocol": -32012,
}


class Lane(enum.Enum):
    """How the server schedules a handler. Declared on the row, so no list is kept by hand."""

    READ = "read"          # reads only; runs concurrently with anything
    WRITE = "write"        # changes stored state; runs on a worker thread
    CONTROL = "control"    # must not wait behind other work (interrupt, respond, follow)
    PLUGIN = "plugin"      # a plugin's own code: its own small pool, so a slow plugin holds no client's write


@dataclass(frozen=True, slots=True)
class Method[P, R]:
    name: str
    params: type[P]
    result: type[R]
    doc: str
    lane: Lane = Lane.READ
    emits: tuple[type, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Empty:
    pass


@dataclass(frozen=True, slots=True, kw_only=True)
class Ok:
    ok: bool = True


# Connection.


@dataclass(frozen=True, slots=True, kw_only=True)
class HelloParams:
    protocol: int
    client: str
    """"tui", "desktop", "web", "acp", ..."""
    version: str = ""
    desktop: tuple[Literal["preview.open", "preview.close", "preview.read", "terminal.read", "terminal.close",
                           "pane.reveal", "tip.show", "tour", "device.authorize", "device.exec", "device.cancel",
                           "device.release"], ...] = ()
    """The Desktop requests this renderer answers on the socket that sent the turn (the `device.*` ones on the
    socket that declared the user's computer, `device.declare`)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Hello:
    protocol: int
    epoch: Epoch
    server_version: str
    profile: str
    home: str
    pid: int


HELLO = Method("hello", HelloParams, Hello, "Must be the first call on a connection.", Lane.CONTROL)


@dataclass(frozen=True, slots=True, kw_only=True)
class DeviceOff:
    """The Desktop's "Execution on this computer" is Off: only the install id, never the computer's facts. A
    conversation that had the device keeps it withdrawn (its calls are refused); one that had none never gets it."""

    device_id: str
    mode: Literal["off"]


@dataclass(frozen=True, slots=True, kw_only=True)
class DeviceDeclare:
    device: UserDevice | DeviceOff | None = None
    """The computer this Desktop runs on, which this backend on another machine may act on (`main`'s
    UserDeviceDescriptor); None or `DeviceOff` withdraws it."""


DEVICE_DECLARE = Method(
    "device.declare", DeviceDeclare, Ok,
    "The user's own computer this Desktop connection can act on (`device=\"user\"`), sent after `hello` and again "
    "on every change; only an authenticated Desktop socket may declare one. Its `device.*` requests come to this "
    "socket alone.", Lane.CONTROL)
PING = Method("ping", Empty, Ok, "Liveness check; answered without touching any state.", Lane.CONTROL)


@dataclass(frozen=True, slots=True, kw_only=True)
class ClientActivity:
    """How long ago the person last touched this client (`main`'s `client.activity`): a notification plugin keeps a
    phone quiet while someone sits at a computer. The report replaces this connection's last one."""

    sessions: tuple[SessionId, ...]
    """The conversations this client shows (at most 16 ids of at most 256 characters). Empty withdraws the report,
    unless `can_alert` is true (a client active on a view with no chat)."""
    idle_seconds: float
    """Seconds since the person's last input, 0 or more."""
    basis: Literal["system", "page"]
    """`system`: the device's idle clock; `page`: input inside the Hermes window."""
    can_alert: bool | None = None
    """Whether this client can get the person's attention itself; left out means it can."""
    away: bool = False
    """The screen locked or the machine is suspending: nobody is at this client (clears it)."""


CLIENT_ACTIVITY = Method(
    "client.activity", ClientActivity, Ok,
    "Report how long ago the person last touched this client and which conversations it shows (`main`'s "
    "presence report, read by notification plugins).", Lane.CONTROL)


# Stored sessions.


@dataclass(frozen=True, slots=True, kw_only=True)
class RosterRead:
    """An optional peer on this machine. Reading a sidebar must not start the peer's gateway."""
    profile: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionQuery(StoreQuery):
    profile: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ListSessions(RosterRead):
    limit: int = 50
    before: Cursor | None = None
    archived: bool = False
    """List archived sessions instead of live ones."""
    sources: tuple[str, ...] = ()
    """Only these sources; empty means all except subagent and cron children."""
    title: str | None = None
    """Only sessions whose title contains this text (case-insensitive)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionPage:
    sessions: tuple[Session, ...]
    """Pinned first, then most recently active first."""
    next: Cursor | None
    """Pass as `before` for the next page; None at the end."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ConversationPage:
    rows: tuple[ConversationHit, ...]
    """In the query's order: freshest, newest started, or best match first."""
    next: Cursor | None
    """Pass as the query's `after` (with everything else unchanged) for the next page; None at the end."""
    used: Literal["words", "substring", "none"]
    """How the text was matched: as words (the last a prefix), as a substring (no word matched), or not at all."""
    took_ms: float
    """What the query cost the server, for a surface that shows it."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchSessions:
    query: str
    limit: int = 20
    roles: tuple[SearchRole, ...] = ("user", "assistant")


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchResult:
    hits: tuple[SearchHit, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class ReadCatalog:
    surface: Literal["tui"]
    """Which client's words: `tui` reads `locales/<lang>.tui.yaml` (`main`'s TUI pack)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Catalog:
    lang: str
    """The profile's language (`HERMES_LANGUAGE`, else `display.language`, else `en`)."""
    messages: Mapping[str, str]
    """Key to text; a key it lacks (every key in English) is the client's own English."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SkinLook:
    """The skin `display.skin` names, as a terminal lays it over its palette (`main`'s `skin.changed` payload)."""

    name: str
    colors: Mapping[str, str]
    light_colors: Mapping[str, str]
    """Preferred over `colors` on a light terminal."""
    dark_colors: Mapping[str, str]
    """Preferred over `colors` on a dark terminal."""
    branding: Mapping[str, str]
    tool_prefix: str
    banner_logo: str
    """Rich markup."""
    banner_hero: str


@dataclass(frozen=True, slots=True, kw_only=True)
class VoiceRecord:
    action: Literal["start", "stop", "peek"] = "start"
    """`start` records on this machine's microphone until silence (or `stop`) and answers with what was said;
    it first silences a spoken reply still playing (`voice.play`: the person cuts in). `stop` ends the take
    that runs, which then answers. `peek` answers at once with the running take's phase and the words heard so
    far (`TakeLive`), for the client to draw while it waits."""
    barge: bool = False
    """A take that listens while the agent works and while its reply is read (`voice.barge_in`): it records only
    once the person starts talking (`TakeLive` phase `listening` until then), and that onset silences the reply.
    `stop` before the onset ends it with nothing heard (`stopped`)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Heard:
    kind: Literal["heard"] = "heard"
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Silent:
    """The take ended with no speech in it."""

    kind: Literal["silent"] = "silent"


@dataclass(frozen=True, slots=True, kw_only=True)
class TakeBusy:
    """Another take runs (one microphone)."""

    kind: Literal["busy"] = "busy"


@dataclass(frozen=True, slots=True, kw_only=True)
class TakeStopped:
    """The answer to `stop`: the running take ends and answers its own call."""

    kind: Literal["stopped"] = "stopped"
    running: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class TakeFailed:
    kind: Literal["failed"] = "failed"
    reason: str
    """Why, in words a person can act on (no transcription provider, no microphone, audio dropped)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class StopPhrase:
    """The person said exactly one of `voice.stop_phrases` (case and surrounding punctuation ignored): the voice
    chat ends; the words are not a message."""

    kind: Literal["stop_phrase"] = "stop_phrase"
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class TakeLive:
    """The answer to `peek`: what the take that runs is doing (`idle` when none runs) and, with a streaming
    transcription provider, the words heard so far."""

    kind: Literal["live"] = "live"
    phase: Literal["idle", "listening", "recording", "transcribing"]
    partial: str = ""


type TakeOutcome = Heard | Silent | TakeBusy | TakeStopped | TakeFailed | StopPhrase | TakeLive


@dataclass(frozen=True, slots=True, kw_only=True)
class Take:
    outcome: TakeOutcome


@dataclass(frozen=True, slots=True, kw_only=True)
class Play:
    action: Literal["start", "stop"] = "start"
    """`start` reads *text* aloud on this machine's speakers with the profile's voice (`tts`) and answers when it
    has been said (or stopped); `stop` silences the reply that plays."""
    text: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class Played:
    outcome: Literal["played", "stopped", "busy", "failed"]
    """`played`: all of it was said (or there was nothing speakable); `stopped`: silenced by `stop` or by a take
    starting; `busy`: a take holds the microphone and speakers; `failed`: see *reason*."""
    reason: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class ShellExec:
    command: str
    """As typed after `!`: shell grammar (pipes, redirects) is the feature."""
    cwd: str
    """Where it runs: the terminal's working directory."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ShellRan:
    kind: Literal["ran"] = "ran"
    stdout: str
    """Its last 4,000 characters, secrets masked."""
    stderr: str
    """Its last 2,000 characters, secrets masked."""
    code: int


@dataclass(frozen=True, slots=True, kw_only=True)
class ShellRefused:
    kind: Literal["refused"] = "refused"
    reason: str
    """The dangerous-command rule it matched (`main`'s description); the agent can run it with approval."""
    hardline: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class ShellTimedOut:
    kind: Literal["timed_out"] = "timed_out"
    seconds: int


type ShellOutcome = ShellRan | ShellRefused | ShellTimedOut


@dataclass(frozen=True, slots=True, kw_only=True)
class ShellResult:
    outcome: ShellOutcome


@dataclass(frozen=True, slots=True, kw_only=True)
class Battery:
    """This machine's battery for the terminal's status line (`main`'s `system.battery`)."""

    available: bool
    """False: no battery, or it could not be read."""
    percent: int | None = None
    plugged: bool | None = None
    """None when the platform cannot tell."""
    category: Literal["good", "warn", "bad", "critical", "dim"] = "dim"
    """The read-out's colour: a full or charging battery is good, 50% warn, 20% bad, 10% critical; dim unknown."""


@dataclass(frozen=True, slots=True, kw_only=True)
class FindInSession:
    session: SessionId
    text: str
    """Words (the last one a prefix); three characters or more also match inside words."""
    roles: tuple[SearchRole, ...] = ("user", "assistant")
    limit: int = 100


@dataclass(frozen=True, slots=True, kw_only=True)
class FoundMessage:
    message: MessageId
    """Open the transcript here."""
    role: SearchRole
    snippet: str
    """One line around the match."""
    ranges: tuple[Span, ...]
    """The matched characters of `snippet` as [start, end) offsets: draw these highlighted."""
    at: float


@dataclass(frozen=True, slots=True, kw_only=True)
class FoundMessages:
    hits: tuple[FoundMessage, ...]
    """Newest first."""
    more: bool
    """More messages matched than `limit`."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionRef:
    session: SessionId


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextCost:
    id: str
    tokens: int


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionContext:
    """Occupancy and local category estimates, never the prompt, file contents or tool schemas."""

    model: str
    categories: tuple[ContextCost, ...]
    estimated_total: int
    context_used: int
    context_max: int
    """Zero when the session's capacity is unknown. The token total is still meaningful."""
    source: Literal["provider_usage", "provider_usage_plus_estimate", "local_estimate"]


@dataclass(frozen=True, slots=True, kw_only=True)
class PruneSessions:
    """Profile-local maintenance. The fingerprint binds the write to the previewed rows."""
    reviewed: str
    filters: SessionMatch
    include_archived: bool = False
    include_pinned: bool = False
    never_active_before: float | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class PruneAdvice:
    offer: str | None = None
    lines: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class PruneDecision:
    offer: str
    action: Literal["on", "off", "later"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Pruned:
    deleted: int
    routing_deleted: int
    skipped: int


@dataclass(frozen=True, slots=True, kw_only=True)
class Compress:
    session: SessionId
    through: MessageId | None
    """The last visible message the user saw when confirming this operation."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Compressed:
    outcome: Literal["compacted", "fallback", "nothing", "aborted", "grew"]
    tokens_before: int
    tokens_after: int
    rows_before: int
    rows_after: int


@dataclass(frozen=True, slots=True, kw_only=True)
class ProcessList:
    processes: tuple[Process, ...]
    """Live background processes and retained results for this conversation, oldest first."""


@dataclass(frozen=True, slots=True, kw_only=True)
class DelegationList:
    delegations: tuple[Delegation, ...]
    """Live and recorded delegations for this conversation, oldest first."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ControlChild:
    session: SessionId
    delegation: str
    subagent: str
    request: RequestId
    action: ChildAction


@dataclass(frozen=True, slots=True, kw_only=True)
class ChildReceipt:
    accepted: bool
    """The live child accepted the request. Its final outcome follows on the session stream."""


@dataclass(frozen=True, slots=True, kw_only=True)
class StopProcess:
    session: SessionId
    process: ProcId


@dataclass(frozen=True, slots=True, kw_only=True)
class FollowProcess:
    session: SessionId
    process: ProcId
    after: int = 0
    """The offset (characters printed) to read from: 0 for all that is held, a chunk's `next` to catch up."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ReadMessages:
    session: SessionId
    before: MessageId | None = None
    """Messages strictly older than this one; None reads the newest page."""
    limit: int = 200


@dataclass(frozen=True, slots=True, kw_only=True)
class ReadArtifacts(ReadMessages):
    profile: str | None = None
    """Read a peer's stored deliveries without opening another gateway."""


@dataclass(frozen=True, slots=True, kw_only=True)
class MessagePage:
    messages: tuple[Message, ...]
    """Oldest first."""
    more: bool
    """Older messages exist; pass `messages[0].id` as `before`."""


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdateSession:
    session: SessionId
    cwd: str | None = None
    """Move an idle conversation to an existing absolute directory."""
    cwd_source: str | None = None
    """When a gateway picker supplied the path, verify the directory and chat again before moving."""
    title: str | None = None
    pinned: bool | None = None
    archived: bool | None = None
    unread: bool | None = None
    """True marks the conversation unread. False marks it read through its latest activity."""
    seen_through: MessageId | None = None
    """With unread=false, acknowledge only if this is still the newest visible message."""
    project: ProjectMove | str | None = None
    """Move by id, empty detaches. A guarded move can also restore automatic folder membership."""
    model: ModelChoice | None = None
    """Switch this session's model from its next turn."""
    reasoning: str | None = None
    """An effort level for this model and provider, or "inherit" to follow the profile again."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Deleted:
    deleted: bool
    """False when the session did not exist (deleting twice is not an error)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class BranchSession:
    session: SessionId
    request: RequestId
    new_session: SessionId
    """The id the branch gets, minted by the client (`newSessionId()`)."""
    through: MessageId | None = None
    """Copy messages up to and including this one; None copies them all."""
    title: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ExportSession:
    session: SessionId
    format: Literal["markdown", "json"] = "markdown"


@dataclass(frozen=True, slots=True, kw_only=True)
class Export:
    filename: str
    mime: str
    content: str


@dataclass(frozen=True, slots=True, kw_only=True)
class RollbackCheckpoint:
    hash: str
    timestamp: str
    """ISO 8601, the snapshot's time."""
    message: str
    """Why it was taken (the tool call that was about to change files)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RollbackList:
    enabled: bool
    """Checkpoints are on for this conversation (`checkpoints.enabled`); off, `checkpoints` is empty."""
    checkpoints: tuple[RollbackCheckpoint, ...] = ()
    """The snapshots of the conversation's folder, newest first."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RollbackDiffRequest:
    session: SessionId
    hash: str
    """A checkpoint's hash (a prefix is enough) or its number in `rollback.list` (1 = newest)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RollbackDiff:
    stat: str
    """`git diff --stat` from the snapshot to the folder now."""
    diff: str
    """The diff itself, cut at 4000 characters (main's `rollback.diff`)."""

@dataclass(frozen=True, slots=True, kw_only=True)
class RollbackRestoreRequest:
    session: SessionId
    hash: str
    """A checkpoint's hash (a prefix is enough) or its number in `rollback.list` (1 = newest)."""
    file_path: str = ""
    """One file to put back (relative to the conversation's folder); empty restores the whole folder."""
    all: bool = False
    """A whole-folder restore also puts back files someone else changed since the agent wrote them (`--all`)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RollbackRestored:
    """`main`'s `rollback.restore` answer: a restore that could not be done is `success: false` with `error`."""

    success: bool
    error: str = ""
    restored_to: str = ""
    """The snapshot's first 8 hex digits."""
    reason: str = ""
    """The snapshot's subject (why it was taken)."""
    file: str = ""
    restored_files: tuple[str, ...] = ()
    """What a whole-folder restore put back (empty when it restored everything the snapshot holds)."""
    skipped_user_edits: tuple[str, ...] = ()
    """Kept as they are: changed by someone else since the agent wrote them (no `all`)."""
    skipped_oversize: tuple[str, ...] = ()
    failed_deletes: tuple[str, ...] = ()
    history_removed: int = 0
    """Messages taken back with the newest turn, when it made or followed the snapshot (the model would
    otherwise remember edits that are gone); 0 for one file."""


SESSIONS_PRUNE_ADVICE = Method("sessions.prune_advice", Empty, PruneAdvice,
                               "Check for a low-disk reminder for this profile.")
SESSIONS_PRUNE_DECIDE = Method("sessions.prune_decide", PruneDecision, Ok,
                               "Answer an outstanding low-disk reminder.", Lane.WRITE, (ev.ConfigChanged,))
SESSIONS_LIST = Method("sessions.list", ListSessions, SessionPage, "A page of the session list.")
ROLLBACK_LIST = Method("rollback.list", SessionRef, RollbackList,
                       "The checkpoints of a conversation's folder (`/rollback`), newest first.")
ROLLBACK_DIFF = Method("rollback.diff", RollbackDiffRequest, RollbackDiff,
                       "What changed in the conversation's folder since a checkpoint (`/rollback diff`).")
ROLLBACK_RESTORE = Method("rollback.restore", RollbackRestoreRequest, RollbackRestored,
                          "Put the conversation's folder, or one file, back as a checkpoint holds it. A whole-folder "
                          "restore waits for an idle conversation and takes back the newest turn when it made or "
                          "followed the checkpoint.", Lane.WRITE, (ev.HistoryRewound,))
PROCESSES_LIST = Method("processes.list", SessionRef, ProcessList,
                        "The session's background processes as values (state, output tail, watch).")
PROCESSES_STOP = Method("processes.stop", StopProcess, Process,
                        "Stop a running background process (SIGTERM, then SIGKILL after the grace): it ends"
                        " `Signalled` with `stopped_by: user`. A finished one is returned as it is.",
                        Lane.CONTROL, (ev.ProcessChanged,))
PROCESSES_FOLLOW = Method("processes.follow", FollowProcess, OutputChunk,
                          "What a background process printed from `after` to its last whole line, redacted (the newest"
                          " 200,000 characters are held: older output is a `gap`); live output then arrives as"
                          " `process.output` events on the session's stream.")
DELEGATIONS_LIST = Method("delegations.list", SessionRef, DelegationList,
                           "The session's delegations as trees of typed children (state, activity, result).")
DELEGATIONS_CONTROL = Method("delegations.control", ControlChild, ChildReceipt,
                             "Stop or steer a child in this live delegation. Retries use the same request id.",
                             Lane.CONTROL, (ev.DelegationChanged,))
SESSIONS_QUERY = Method("sessions.query", SessionQuery, ConversationPage,
                        "Conversations by text, filters and sort, a page at a time: the one query behind every"
                        " session list, switcher and search.")
SESSIONS_SEARCH = Method("sessions.search", SearchSessions, SearchResult, "Full-text search over messages.")
VOICE_RECORD = Method("voice.record", VoiceRecord, Take,
                      "The terminal's push-to-talk: one take on this machine's microphone, transcribed.", Lane.WRITE)
VOICE_PLAY = Method("voice.play", Play, Played,
                    "The terminal's spoken replies: text read aloud on this machine's speakers.", Lane.WRITE)
SKIN_GET = Method("skin.get", Empty, SkinLook,
                  "The active skin (the profile's own `skins/<name>.yaml` or a built-in); read again on"
                  " `config.changed`.")
I18N_CATALOG = Method("i18n.catalog", ReadCatalog, Catalog,
                      "A client's words in the profile's language; read again on `config.changed`.")
SYSTEM_BATTERY = Method("system.battery", Empty, Battery,
                        "This machine's battery, for the terminal's status line (`display.battery`).")
SHELL_EXEC = Method("shell.exec", ShellExec, ShellResult,
                    "The terminal's `!command`: run it in a shell on this machine, refused when it is dangerous.",
                    Lane.WRITE)
SESSIONS_FIND = Method("sessions.find", FindInSession, FoundMessages,
                       "The messages of one conversation (every compression segment) a text matches, newest first.")
SESSIONS_GET = Method("sessions.get", SessionRef, Session, "One session's header.")
SESSION_CONTEXT_BREAKDOWN = Method(
    "session.context_breakdown", SessionRef, SessionContext,
    "Read the active transcript's measured or estimated context usage without waking the agent.")
SESSION_PRUNE = Method(
    "session.prune", PruneSessions, Pruned, "Prune reviewed history through the active owner.", Lane.WRITE,
    (ev.SessionsChanged,))
SESSION_COMPRESS = Method(
    "session.compress", Compress, Compressed, "Summarize older context, keeping the readable history.", Lane.WRITE,
    (ev.SessionUpdated, ev.SessionsChanged))
SESSIONS_ARTIFACTS = Method("sessions.artifacts", ReadArtifacts, ArtifactPage,
                            "Files, images and links delivered in a page of the stored conversation.")
SESSIONS_READ_ARTIFACT = Method("sessions.read_artifact", ReadArtifact, ArtifactFile,
                                "Read the file a message delivered on this machine.")
SESSIONS_DOWNLOAD_ARTIFACT = Method("sessions.download_artifact", DownloadArtifact, ArtifactChunk,
                                    "Download part of one delivered file, pinned to its original version.")
LINKS_PREVIEW = Method("links.preview", LinkRef, LinkPreview,
                       "Preview a GitHub pull request or Linear issue with this profile's credentials.")
FOREIGN_LIST = Method("sessions.foreign.list", ListForeign, ForeignPage, "List nearby Claude Code and Codex logs.")
FOREIGN_PREVIEW = Method("sessions.foreign.preview", ForeignRef, ForeignPreview, "Preview a foreign log.")
FOREIGN_IMPORT = Method("sessions.foreign.import", ForeignRef, ForeignImport, "Open or create a local snapshot.",
                        Lane.WRITE, (ev.SessionsChanged,))
SESSIONS_MESSAGES = Method("sessions.messages", ReadMessages, MessagePage, "A page of a session's stored transcript.")
SESSIONS_UPDATE = Method("sessions.update", UpdateSession, Session,
                         "Rename, pin, archive, or switch a session's folder or model. Fields left null are kept.",
                         Lane.WRITE, (ev.SessionUpdated, ev.SessionsChanged))
SESSIONS_DELETE = Method("sessions.delete", SessionRef, Deleted, "Delete a session and its messages.", Lane.WRITE,
                         (ev.SessionsChanged,))
SESSIONS_BRANCH = Method("sessions.branch", BranchSession, Session,
                         "Copy a session's transcript into a new session, to continue it another way.",
                         Lane.WRITE, (ev.SessionsChanged,))
SESSIONS_EXPORT = Method("sessions.export", ExportSession, Export, "A session as a downloadable document.")


@dataclass(frozen=True, slots=True, kw_only=True)
class Projects:
    projects: tuple[Project, ...]
    active_id: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ProjectScope(RosterRead):
    include_archived: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class ProjectCount:
    id: str
    count: int


@dataclass(frozen=True, slots=True, kw_only=True)
class ProjectCounts:
    counts: tuple[ProjectCount, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class ProjectSessions(RosterRead):
    """The project's chats other than those already in the pinned section."""

    id: str
    include_archived: bool = False
    before: Cursor | None = None
    limit: int = 25


@dataclass(frozen=True, slots=True, kw_only=True)
class OpenProject:
    cwd: str
    """The absolute local folder selected by the user."""


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateProject:
    name: str
    folder: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdateProject:
    """Null leaves a field unchanged. An empty icon or color clears that choice."""

    id: str
    expected: Project | None = None
    name: str | None = None
    icon: str | None = None
    color: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AddProjectFolder:
    id: str
    path: str
    expected: Project | None = None
    label: str | None = None
    is_primary: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class ActiveProject:
    id: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class DeleteProject:
    id: str
    expected: Project | None = None
    """When undoing creation, only delete the unchanged project."""


PROJECTS_CREATE = Method("projects.create", CreateProject, Project, "Create a named project.", Lane.WRITE)
PROJECTS_UPDATE = Method("projects.update", UpdateProject, Project, "Edit a project's name or appearance.", Lane.WRITE)
PROJECTS_ADD_FOLDER = Method("projects.add_folder", AddProjectFolder, Project, "Attach a folder to a project.",
                             Lane.WRITE)
PROJECTS_SET_ACTIVE = Method("projects.set_active", ActiveProject, ActiveProject,
                             "Select or clear this profile's active project.", Lane.WRITE)
PROJECTS_DELETE = Method("projects.delete", DeleteProject, Deleted, "Remove a project and its folder links.",
                         Lane.WRITE)
PROJECTS_OPEN = Method("projects.open", OpenProject, Project, "Enter or create the project for a folder.", Lane.WRITE)
PROJECTS_LIST = Method("projects.list", RosterRead, Projects, "This profile's unarchived projects and their folders.")
PROJECTS_COUNTS = Method("projects.counts", ProjectScope, ProjectCounts, "Chat counts without loading previews.")
PROJECTS_SESSIONS = Method("projects.sessions", ProjectSessions, SessionPage, "One project's chats by activity.")


@dataclass(frozen=True, slots=True, kw_only=True)
class Rewind:
    session: SessionId
    through: MessageId
    """A user message: it and everything after it leave the conversation."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Rewound:
    removed: tuple[MessageId, ...]
    """The messages that left, oldest first; empty when `through` was already gone (a repeat)."""
    text: str
    """What `through` said, for the composer (edit, retry)."""
    last_message: MessageId | None


SESSIONS_REWIND = Method("sessions.rewind", Rewind, Rewound,
                         "Take back the end of a conversation from one of its user messages (undo, retry, edit). "
                         "Refused `busy` while a turn runs.", Lane.WRITE,
                         (ev.HistoryRewound, ev.SessionUpdated, ev.SessionsChanged))


# Live sessions: follow, send, interrupt, answer.


@dataclass(frozen=True, slots=True, kw_only=True)
class Follow:
    session: SessionId | None
    """A session, or null for the server stream (list and settings changes)."""
    epoch: Epoch | None = None
    after: int | None = None
    """The last seq this client applied in `epoch`; None for a first follow."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Following:
    epoch: Epoch
    head: int
    """The seq of the last frame sent before this result; frames after it are live."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Unfollow:
    session: SessionId | None
    end_reason: Literal["tui_close", "tui_shutdown", "new_session", "resumed_other", "cli_close"] | None = None
    """The terminal UI leaves this conversation for good: once no other client follows it and nothing runs or waits
    in it, it is ended with this reason (`sessions.end_reason`, `main`'s `session.detach` stamp). The reasons are
    `main`'s for the row's kind: a `tui` conversation (`main`'s Ink UI) takes `tui_close` (/new or a switch) and
    `tui_shutdown` (exit); a `cli` one (`main`'s chat at this terminal, how the terminal UI files its own) takes
    `new_session`, `resumed_other` and `cli_close`. Ignored for any other conversation (a chat, the desktop) or a
    reason of the other kind."""


@dataclass(frozen=True, slots=True, kw_only=True)
class NewSession:
    """How to start the session when `turn.send` names one that does not exist yet. The launch
    options `hermes --tui` hands its UI (`-t`, `-s`, `--yolo`, ...) ride here; None or empty: the
    profile's config decides."""

    source: str = "desktop"
    cwd: str | None = None
    project: str | None = None
    """The selected project in this profile, including projects with no working folder."""
    model: ModelChoice | None = None
    base_url: str | None = None
    """`--base-url`: the endpoint this session talks to instead of the profile's."""
    api_key: str | None = None
    """`--api-key`: the key for this session's requests; held in memory, never stored."""
    title: str | None = None
    reasoning: str | None = None
    toolsets: tuple[str, ...] | None = None
    skills: tuple[str, ...] = ()
    """Skills preloaded into the session's prompt."""
    yolo: bool = False
    """Commands run without approval prompts."""
    checkpoints: bool = False
    pass_session_id: bool = False
    accept_hooks: bool = False
    ignore_rules: bool = False
    ignore_user_config: bool = False
    max_turns: int | None = None
    """Model calls per turn. Null uses agent.max_turns, zero or negative means unlimited."""
    project_files: bool = True
    """False: no project context files (AGENTS.md, .cursorrules, ...) and no subdirectory hints; SOUL.md stays (a
    messaging platform's `gateway.platforms.<platform>.skip_context_files`)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Send:
    session: SessionId
    request: RequestId
    """Also the id of the user message this send stores."""
    text: str
    attachments: tuple[AttachmentId, ...] = ()
    mode: BusyMode = "queue"
    create: NewSession | None = None
    """Create the session with these settings if it does not exist."""
    instructions: str = ""
    """Extra system instructions for this turn alone, including its tool follow-ups (an API client's system message)."""
    guidance: str = ""
    """How to answer this one message (a spoken turn's transcript and answer contract): it rides on the model's copy
    of the message, never in the system prompt, so the cached prefix holds (`main`'s `_prepend_note`)."""
    skill: bool = False
    """Resolve the leading /skill command(s) in the active profile for this turn."""
    notice: bool = False
    """Not the user's words but a notice written into the chat (a routine's result, another
    agent's message); answered like any message, stored as `main`'s `internal_notification` row."""
    widget: WidgetOrigin | None = None
    """An explicitly confirmed widget prompt. Stored as a hidden user turn with visible provenance."""
    context_paths: tuple[str, ...] = ()
    """User-selected @file and @folder values in this prompt. Never expand implicit or relayed text."""
    unattended: bool = False
    """Nobody can answer a question during this turn (a request/response API client): nothing is
    asked, and `approvals.unattended_mode` decides a flagged command at once, as `main`'s API server."""
    hold: bool = False
    """While a Stop holds inputs, this one joins them (a chat's `/queue <prompt>`) instead of running first; with
    nothing held it is sent as usual."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Receipt:
    request: RequestId
    status: Literal["started", "queued", "steered", "redirected", "done", "unknown"]
    """"done": a duplicate of a request whose turn already finished. "unknown": a duplicate of a request whose turn
    was lost with a server that died while it ran; it is never run again here (what it did before is unknown), so a
    person who wants it again sends it as a new request (harness 34; `main` fences such a turn `unknown`)."""
    turn: TurnId | None = None
    duplicate: bool = False
    """This request id was seen before; nothing new was done."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Interrupt:
    session: SessionId
    turn: TurnId | None = None
    """Stop only this turn; None stops whichever is running."""
    hold: bool = False
    """A person's Stop that holds what is queued: nothing queued starts by itself after this turn ends, until
    `turn.resume` (or each is removed); input sent afterwards runs before it. Steers left over are held whatever
    this says: they never start a turn the person did not send (main #159085)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Resume:
    session: SessionId


@dataclass(frozen=True, slots=True, kw_only=True)
class Resumed:
    turn: TurnId | None
    """The turn the released inputs started with, or None when nothing was held (or a turn runs: they wait for it)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Interrupted:
    turn: TurnId | None
    """The turn that was asked to stop, or None when the session was idle."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Unqueue:
    session: SessionId
    request: RequestId


@dataclass(frozen=True, slots=True, kw_only=True)
class Unqueued:
    removed: bool
    """False when the input had already started or was never queued (nor lost)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Respond:
    session: SessionId
    prompt: PromptId
    answer: Answer
    request: RequestId | None = None
    """The client's id for this answer: sent again after its reply was lost (a page refreshed), it is told it was
    taken if it was the answer that closed the prompt."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Responded:
    accepted: bool
    """True when this answer closed the prompt (now, or when the same `request` was sent before); False when the
    prompt had closed another way."""
    closed: Literal["answered", "withdrawn", "expired"] | None = None
    """How the prompt had closed when this answer was not taken: another answer won, it was withdrawn, or nobody
    answered in time. None when accepted, or when the prompt is not known to this server (closed long ago)."""
    reason: ev.WithdrawReason | None = None
    """Why it was withdrawn (`prompt.closed`'s reason)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class LockAnswer:
    session: SessionId
    prompt: PromptId
    question: str
    """The clarify question's id (`q0`, ...)."""
    answer: ClarifyValue


@dataclass(frozen=True, slots=True, kw_only=True)
class Locked:
    accepted: bool
    """False when the prompt was already answered or withdrawn."""
    closed: bool
    """It was the last question without an answer: the prompt closed answered with every lock."""


@dataclass(frozen=True, slots=True, kw_only=True)
class InfoParams:
    session: SessionId
    create: NewSession | None = None
    """For an id not stored yet: how `turn.send` will create it (the same value it will carry)."""


SESSION_INFO = Method(
    "session.info", InfoParams, SessionInfo,
    "What a conversation runs with (model, tools, context window). For an id not stored yet, what a "
    "`turn.send` with this `create` starts: the server opens that conversation now, so the first send "
    "starts at once.", Lane.WRITE)
SESSION_FOLLOW = Method(
    "session.follow", Follow, Following,
    "Receive a stream's events: those after (epoch, after) first, in order, then live ones. When the server "
    "cannot replay from there the first frame is a `reset`.", Lane.CONTROL, (ev.Reset,))
SESSION_UNFOLLOW = Method("session.unfollow", Unfollow, Ok, "Stop receiving a stream's events.", Lane.CONTROL)
TURN_SEND = Method(
    "turn.send", Send, Receipt,
    "Send the user's message. Idle: a turn starts. Busy: `mode` decides (queue, steer into the running turn, "
    "or interrupt it and run next).", Lane.WRITE, ev.TURN_EVENTS)
TURN_INTERRUPT = Method("turn.interrupt", Interrupt, Interrupted, "Stop the running turn; queued inputs stay queued.",
                        Lane.CONTROL, (ev.TurnStopping, ev.TurnFinished, ev.PromptClosed))
TURN_UNQUEUE = Method("turn.unqueue", Unqueue, Unqueued,
                      "Take a queued input back before it runs, or let go of one whose turn a dead process lost "
                      "(`LiveState.lost`: it ends interrupted and never runs).", Lane.CONTROL, (ev.QueueChanged,))
TURN_RESUME = Method("turn.resume", Resume, Resumed, "Run the queue a person's Stop held, oldest first.",
                     Lane.CONTROL, (ev.QueueChanged, ev.TurnStarted))
TURN_RESPOND = Method("turn.respond", Respond, Responded, "Answer an approval, clarify or secret prompt.",
                      Lane.CONTROL, (ev.PromptClosed,))
TURN_LOCK_ANSWER = Method("turn.lock_answer", LockAnswer, Locked,
                          "Answer one question of a clarify prompt; the answer stands however the prompt closes.",
                          Lane.CONTROL, (ev.PromptProgress, ev.PromptClosed))


# Models.


@dataclass(frozen=True, slots=True, kw_only=True)
class RuntimeCheck:
    choice: ModelChoice | None
    """First usable route, including fallbacks. None if the profile still needs a provider."""


SETUP_RUNTIME_CHECK = Method("setup.runtime_check", Empty, RuntimeCheck,
                             "Resolve the configured routes without creating a session or sending a request.")


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelCatalog:
    current: ModelChoice | None
    """The profile's default model."""
    providers: tuple[ProviderEntry, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelCommand:
    args: str
    """The arguments after /model, without the command name."""
    current: ModelChoice | None = None
    """The active route, including a draft's launch options."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelPick:
    """No model was named: open the picker."""

    kind: Literal["pick"] = "pick"
    provider: str | None
    """Filter the picker to this configured provider."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelApply:
    """A model was named (or `--reset` restores the profile default): switch to it."""

    kind: Literal["apply"] = "apply"
    choice: ModelChoice
    reasoning: str | None
    """The effort to set with it; `inherit` follows the profile default; null leaves it."""


type ModelStep = ModelPick | ModelApply


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelPlan:
    step: ModelStep
    persist: bool
    """Apply to the active chat first, then save for new chats if requested."""
    revision: str
    """The config revision used to choose the scope and resolve the provider."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SetDefaultModel:
    choice: ModelChoice
    reasoning: str | None = None
    revision: str | None = None


MODELS_PLAN = Method("models.plan", ModelCommand, ModelPlan, "Resolve a /model choice and scope without writing.")
MODELS_LIST = Method("models.list", Empty, ModelCatalog, "Providers, their models, and the default.")
MODELS_SET_DEFAULT = Method("models.set_default", SetDefaultModel, ModelCatalog,
                            "Make a model the profile's default for new sessions.", Lane.WRITE, (ev.ConfigChanged,))


@dataclass(frozen=True, slots=True, kw_only=True)
class PresetSlot:
    provider: str
    model: str
    reasoning_effort: str = ""
    enabled: bool = True
    original: int | None = None
    """The slot in the original list, so an edit preserves that slot's other settings."""


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdatePreset:
    name: str
    revision: str
    remove: bool = False
    make_default: bool = False
    enabled: bool = True
    aggregator: PresetSlot | None = None
    references: tuple[PresetSlot, ...] = ()


MODELS_PRESET = Method("models.preset", UpdatePreset, Ok, "Edit one named Mixture of Agents preset.",
                      Lane.WRITE, (ev.ConfigChanged,))


@dataclass(frozen=True, slots=True, kw_only=True)
class FallbackEdit:
    original: int | None = None
    """Zero-based index in the stored list. Omit for a new fallback."""
    choice: ModelChoice | None = None
    """A complete replacement. Omit to move the original without editing it."""


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdateFallbacks:
    revision: str
    entries: tuple[FallbackEdit, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class SavedConfig:
    revision: str


MODELS_FALLBACKS = Method("models.fallbacks", UpdateFallbacks, SavedConfig,
                          "Edit or reorder the profile's fallback models.", Lane.WRITE, (ev.ConfigChanged,))


# The profile's installed pet gallery.


@dataclass(frozen=True, slots=True, kw_only=True)
class PetQuery:
    online: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class PetEntry:
    slug: str
    name: str
    installed: bool
    sheet_url: str = ""
    """A gallery pet's sprite sheet on Petdex ("" once installed): `pets.thumb` draws its idle frame from it."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PetGallery:
    pets: tuple[PetEntry, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class PetThumbRef:
    slug: str
    url: str = ""
    """A gallery pet's `sheet_url`; only a Petdex download address is fetched."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PetThumb:
    slug: str
    data_uri: str
    """The idle frame as a PNG data URI ("" when there is no readable sheet): same-origin, so the window's content
    policy and Petdex's hotlink rules never block it (main's pet.thumb)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PetSelection:
    slug: str
    action: Literal["select", "install", "remove", "rename"]
    name: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class PetAsset:
    slug: str
    export: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class PetFile:
    filename: str
    content_type: str
    data: str


@dataclass(frozen=True, slots=True, kw_only=True)
class PetTask:
    action: Literal["status", "generate", "remix", "hatch", "adopt", "cancel", "discard"] = "status"
    token: str = ""
    name: str = ""
    prompt: str = ""
    style: str = "pixel art"
    provider: str = ""
    reference: str = ""
    choice: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class PetStudio:
    token: str = ""
    stage: Literal["empty", "generating", "choosing", "hatching", "preview", "failed", "cancelled"] = "empty"
    name: str = ""
    prompt: str = ""
    style: str = "pixel art"
    provider: str
    choice: int = 0
    drafts: tuple[str, ...] = ()
    atlas: str = ""
    progress: int = 0
    total: int = 0
    error: str = ""


PETS_STUDIO = Method("pets.studio", PetTask, PetStudio, "Draft, animate and adopt a profile pet.", Lane.WRITE,
                     (ev.ConfigChanged,))
PETS_LIST = Method("pets.list", PetQuery, PetGallery, "Installed pets and optionally the public gallery.")
PETS_SELECT = Method("pets.select", PetSelection, PetGallery, "Manage an installed pet.", Lane.WRITE,
                     (ev.ConfigChanged,))
PETS_READ = Method("pets.read", PetAsset, PetFile, "Load an installed sprite sheet or its export archive.")
PETS_THUMB = Method("pets.thumb", PetThumbRef, PetThumb, "A pet's idle frame for the picker.")


# Config and secrets.


@dataclass(frozen=True, slots=True, kw_only=True)
class GetConfig:
    keys: tuple[str, ...] = ()
    """Dotted keys; empty returns the whole merged config (secrets omitted)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ConfigSnapshot:
    values: Mapping[str, Json]
    """Key to value; a missing key falls back to its default in `config.schema`."""
    explicit: tuple[str, ...] = ()
    """The keys of `values` that config.yaml sets itself; every other value is a default."""
    revision: str
    """Changes whenever config.yaml changes; pass it to `config.set` to refuse a lost update."""
    auxiliary_pins: Mapping[str, str] = field(default_factory=dict)
    """Fingerprint per remote auxiliary task pinned away from the main provider, on full reads only."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SetConfig:
    changes: Mapping[str, Json]
    """Dotted key to new value; null removes the key (it falls back to its default)."""
    revision: str | None = None
    """Refuse with `conflict` if config.yaml changed since this revision."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ConfigSchema:
    fields: tuple[ConfigField, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Secrets:
    secrets: tuple[SecretEntry, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class SetSecret:
    name: str
    value: str | None = field(repr=False)
    """None removes it."""


# Shared metrics: the profile's consent (the desktop's settings switch and first-run strip) and what a client
# measures itself.


@dataclass(frozen=True, slots=True, kw_only=True)
class MetricsConsent:
    """The profile's shared-metrics answer as its own config.yaml holds it (defaults are not an answer)."""

    enabled: bool
    """Counters are kept locally."""
    send: bool
    """They are uploaded to Nous once a day (never without `enabled`)."""
    decided: bool
    """The profile answered; false: offer the question."""
    reask: bool
    """An old "No thanks" that may never have been seen: offer it once more, with the reason."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SetMetricsConsent:
    enabled: bool
    send: bool = False
    """Forced off when `enabled` is off: sending cannot outlive collection."""
    first_run: bool = False
    """The desktop's first-run answer: also counts `hermes.setup.completed` for the desktop."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SlashCommandTyped:
    command: str
    """What the person typed (`/model gpt-5`, `model`): only its registry name (or `skill`, `plugin`,
    `unknown`) is counted."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ClientReady:
    surface: Literal["tui", "desktop", "desktop_attach"]
    elapsed_ms: int
    """Launch to usable, as the client measured it."""
    launch_id: str = ""
    """The client's per-launch id: a reconnect to this backend never counts twice."""


@dataclass(frozen=True, slots=True, kw_only=True)
class FeatureUsed:
    area: str
    """A Desktop area in `main`'s words (`settings_keys`, `starmap`, ...); another word counts as `other`."""


@dataclass(frozen=True, slots=True, kw_only=True)
class FrictionSeen:
    friction: Literal["backend_disconnect", "error_toast", "limit_card_shown", "notice_dismissed", "renderer_crash",
                  "slow_frame"]
    """What got in the way (main's `kind`; a params field may not be named `kind` on this wire)."""
    detail: str
    """One of the friction's own details (`network`, `oom`, a notice id, ...); another word counts as `other`."""


@dataclass(frozen=True, slots=True, kw_only=True)
class OnboardingStepped:
    step: Literal["choose_later", "consent", "first_message", "free_tier_ready", "guide", "guide_skip", "model_pick",
                  "provider_api_key", "provider_local", "provider_oauth", "provider_setup", "sign_in"]
    event: Literal["abandoned", "completed", "reached"]


@dataclass(frozen=True, slots=True, kw_only=True)
class FrameCount:
    bucket: Literal["50ms_to_100ms", "100ms_to_250ms", "250ms_to_1s", "1s_to_5s", "gte_5s"]
    count: int


@dataclass(frozen=True, slots=True, kw_only=True)
class LongFramesDay:
    day: str
    """The finished UTC day, `YYYY-MM-DD`."""
    frames: tuple[FrameCount, ...] = ()
    visible_ms: int = 0
    """How long the window was visible that day."""


@dataclass(frozen=True, slots=True, kw_only=True)
class DayRecorded:
    recorded: bool
    """Settled (counted, or too old to count): the client drops its copy. False while the profile does
    not collect: the client keeps it."""


METRICS_STATUS = Method("shared_metrics.status", Empty, MetricsConsent, "The profile's shared-metrics answer.")
METRICS_SET = Method("shared_metrics.set", SetMetricsConsent, MetricsConsent,
                     "Write both opt-ins and the offer version in one locked write; reconcile the send window.",
                     Lane.WRITE)
METRICS_SLASH_COMMAND = Method("shared_metrics.slash_command", SlashCommandTyped, Ok,
                               "Count one slash command a person typed in the client, a locally handled one too.",
                               Lane.WRITE)
METRICS_STARTUP = Method("shared_metrics.startup_latency", ClientReady, Ok,
                         "Count the client's launch-to-ready time once per launch.", Lane.WRITE)
METRICS_FEATURE_USE = Method("shared_metrics.desktop_feature_use", FeatureUsed, Ok,
                             "Count a Desktop area the person opened, once a UTC day per area.", Lane.WRITE)
METRICS_FRICTION = Method("shared_metrics.desktop_friction", FrictionSeen, Ok,
                          "Count one Desktop friction event (at most 50 a day per kind and detail).", Lane.WRITE)
METRICS_ONBOARDING = Method("shared_metrics.desktop_onboarding", OnboardingStepped, Ok,
                            "Count one Desktop first-run step, once per profile.", Lane.WRITE)
METRICS_LONG_FRAMES = Method("shared_metrics.desktop_long_frames", LongFramesDay, DayRecorded,
                             "Count one finished Desktop day of long frames, in that day's period.", Lane.WRITE)

CONFIG_GET = Method("config.get", GetConfig, ConfigSnapshot, "Read config values.")
CONFIG_SET = Method("config.set", SetConfig, ConfigSnapshot, "Change config values in one locked write.",
                    Lane.WRITE, (ev.ConfigChanged,))
CONFIG_SCHEMA = Method("config.schema", Empty, ConfigSchema, "Every known config key with its type and default.")
SECRETS_LIST = Method("secrets.list", Empty, Secrets,
                      "Known credentials and whether each is set; values are never sent.")
SECRETS_SET = Method("secrets.set", SetSecret, SecretEntry, "Set or remove a credential in `.env`.", Lane.WRITE)


# Provider sign-in. Each attempt belongs to the connection which started it.


@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderAccount:
    id: str
    name: str
    flow: Literal["pkce", "device_code", "external"]
    logged_in: bool
    free_tier: bool
    disconnectable: bool
    disconnect_command: str | None
    disconnect_hint: str | None
    cli_command: str
    docs_url: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderAccounts:
    accounts: tuple[ProviderAccount, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderRef:
    id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LoginStart(ProviderRef):
    """Only an explicit upgrade can replace the free tier and move its apps."""
    upgrade: bool = False
    step_up: bool = False
    """Nous only: the signed-in account signs in again asking also for `billing:manage` (main's
    `step_up_nous_billing_scope`: Remote Spending, granted only when an admin ticks "Allow Remote Spending")."""


@dataclass(frozen=True, slots=True, kw_only=True)
class LoginRef:
    attempt: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LoginAnswer:
    attempt: str
    answer: str = field(repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class LoginWorking:
    kind: Literal["working"] = "working"


@dataclass(frozen=True, slots=True, kw_only=True)
class LoginBrowser:
    kind: Literal["browser"] = "browser"
    url: str
    code: str | None
    expires_at: float | None


@dataclass(frozen=True, slots=True, kw_only=True)
class LoginQuestion:
    kind: Literal["question"] = "question"
    question: str
    secret: bool
    url: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LoginTransfer:
    """The free-tier apps moved by this sign-in, with any that need reconnecting."""
    lines: tuple[str, ...]
    dropped_toolkits: tuple[str, ...]
    probably_moved: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class LoginDone:
    kind: Literal["done"] = "done"
    label: str
    transfer: LoginTransfer | None = None
    remote_spending: bool | None = None
    """A Nous step-up: whether the Portal granted `billing:manage` (it silently narrows the scope when the person
    did not allow Remote Spending). None for every other sign-in."""


@dataclass(frozen=True, slots=True, kw_only=True)
class LoginFailure:
    kind: Literal["failure"] = "failure"
    reason: Literal["cancelled", "denied", "expired", "failed"]
    message: str


type LoginStep = LoginWorking | LoginBrowser | LoginQuestion | LoginDone | LoginFailure


@dataclass(frozen=True, slots=True, kw_only=True)
class LoginProgress:
    attempt: str
    step: LoginStep


@dataclass(frozen=True, slots=True, kw_only=True)
class ProbeEndpoint:
    base_url: str
    api_key: str = field(default="", repr=False)
    api_mode: Literal["", "chat_completions", "codex_responses", "anthropic_messages"] = ""
    model: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class EndpointModels:
    base_url: str
    models: tuple[str, ...]


PROVIDERS_ACCOUNTS = Method("providers.accounts", Empty, ProviderAccounts, "Sign-ins in this profile.")
PROVIDERS_DISCONNECT = Method("providers.disconnect", ProviderRef, ProviderAccounts, "Remove a local sign-in.",
                              Lane.WRITE, (ev.ConfigChanged,))
PROVIDERS_LOGIN = Method("providers.login", LoginStart, LoginProgress, "Begin a provider sign-in.", Lane.WRITE)
PROVIDERS_POLL = Method("providers.poll", LoginRef, LoginProgress, "Check a provider sign-in.")
PROVIDERS_ANSWER = Method("providers.answer", LoginAnswer, LoginProgress, "Submit a sign-in code.", Lane.WRITE)
PROVIDERS_CANCEL = Method("providers.cancel", LoginRef, Ok, "Stop a provider sign-in.", Lane.WRITE)
ENDPOINTS_PROBE = Method("endpoints.probe", ProbeEndpoint, EndpointModels, "Discover a custom endpoint's models.")


@dataclass(frozen=True, slots=True, kw_only=True)
class CustomEndpoint:
    id: str
    name: str
    base_url: str
    model: str
    models: tuple[str, ...]
    api_mode: str
    context_length: int | None
    discover_models: bool
    has_key: bool
    active: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class EndpointList:
    revision: str
    endpoints: tuple[CustomEndpoint, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class SaveEndpoint:
    revision: str
    id: str
    name: str
    base_url: str
    model: str
    editing: bool = False
    make_default: bool = False
    discover_models: bool = True
    models: tuple[str, ...] = ()
    api_mode: Literal["", "chat_completions", "codex_responses", "anthropic_messages"] = ""
    context_length: int | Literal["keep"] | None = "keep"
    """Leave the pin at its current scope when omitted. Explicit null or zero clears it."""
    api_key: str | None = field(default=None, repr=False)  # keep unless explicitly set or cleared


@dataclass(frozen=True, slots=True, kw_only=True)
class EndpointRef:
    revision: str
    id: str


ENDPOINTS_LIST = Method("endpoints.list", Empty, EndpointList, "List this profile's custom endpoints.")
ENDPOINTS_SAVE = Method("endpoints.save", SaveEndpoint, EndpointList, "Save a custom endpoint and model.",
                        Lane.WRITE, (ev.ConfigChanged,))
ENDPOINTS_REMOVE = Method("endpoints.remove", EndpointRef, EndpointList, "Disconnect a custom endpoint.",
                          Lane.WRITE, (ev.ConfigChanged,))
ENDPOINTS_ACTIVATE = Method("endpoints.activate", EndpointRef, EndpointList, "Use this endpoint for new chats.",
                            Lane.WRITE, (ev.ConfigChanged,))


# Command Center.


@dataclass(frozen=True, slots=True, kw_only=True)
class UsageWindow:
    days: int


@dataclass(frozen=True, slots=True, kw_only=True)
class DailyUsage:
    date: str
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True, slots=True, kw_only=True)
class UsageCount:
    name: str
    count: int


@dataclass(frozen=True, slots=True, kw_only=True)
class UsageSummary:
    sessions: int
    api_calls: int
    input_tokens: int
    output_tokens: int
    daily: tuple[DailyUsage, ...]
    models: tuple[UsageCount, ...]
    skills: tuple[UsageCount, ...]
    tools: tuple[UsageCount, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class ReadLogs:
    file: Literal["agent", "errors", "gateway", "desktop", "gui"] = "agent"
    level: Literal["all", "info", "warning", "error"] = "all"
    lines: int = 100
    search: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class LogLines:
    lines: tuple[str, ...]


USAGE_SUMMARY = Method("usage.summary", UsageWindow, UsageSummary, "Session, token and skill activity by profile.")
LOGS_READ = Method("logs.read", ReadLogs, LogLines, "The filtered tail of a profile log.")


# Group conversations.


@dataclass(frozen=True, slots=True, kw_only=True)
class Groups:
    groups: tuple[Group, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateGroup:
    room_id: RoomId
    name: str
    members: tuple[GroupMember, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class RenameGroup:
    room_id: RoomId
    name: str
    revision: int


@dataclass(frozen=True, slots=True, kw_only=True)
class EditGroupMembers:
    observed: GroupVersion
    request: RequestId
    members: tuple[GroupMember, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class EditGroupSettings:
    observed: GroupVersion
    request: RequestId
    settings: GroupSettings


@dataclass(frozen=True, slots=True, kw_only=True)
class ReadGroup:
    room_id: RoomId
    after: int = 0
    epoch: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class DownloadGroupAttachment:
    room_id: RoomId
    epoch: int
    event_id: str
    attachment: GroupAttachment
    offset: int = 0
    version: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class GroupLog:
    group: Group
    events: tuple[GroupEvent, ...]
    pending: tuple[str, ...] = ()
    pauses: tuple[GroupPause, ...] = ()
    activity: gt.GroupActivity | None = None
    """The turn the group waits on now."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolveGroupPause:
    observed: GroupVersion
    discussion: str
    action: Literal["continue", "stop"]


@dataclass(frozen=True, slots=True, kw_only=True)
class GroupPost:
    room_id: RoomId
    epoch: int
    revision: int
    request: RequestId
    text: str
    files: tuple[str, ...] = ()
    """Attachment ids from groups.upload: bound to this message and the members in the group now."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PostedGroup:
    seq: int
    duplicate: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class StopGroup:
    room_id: RoomId
    epoch: int
    discussion: str


GROUPS_SEND = Method("groups.send", GroupPost, PostedGroup, "Admit a message to this group once.", Lane.WRITE)
GROUPS_STOP = Method("groups.stop", StopGroup, Ok, "Stop the observed group discussion.", Lane.WRITE)
GROUPS_RESOLVE = Method("groups.resolvePause", ResolveGroupPause, PostedGroup,
                        "Continue a capped discussion once or leave it stopped.", Lane.WRITE)
GROUPS_LIST = Method("groups.list", Empty, Groups, "Group chats hosted by this profile.")
GROUPS_CREATE = Method("groups.create", CreateGroup, Group, "Create a group with local agents.", Lane.WRITE)
GROUPS_RENAME = Method("groups.rename", RenameGroup, Group, "Rename a group at a known revision.", Lane.WRITE)
GROUPS_MEMBERS = Method("groups.members.update", EditGroupMembers, Group, "Update local group members.", Lane.WRITE)
GROUPS_SETTINGS = Method("groups.configure", EditGroupSettings, Group, "Save shared notes and routing.", Lane.WRITE)
GROUPS_DISBAND = Method("groups.disband", GroupVersion, Ok, "Disband the observed group.", Lane.WRITE)
GROUPS_LOG = Method("groups.log", ReadGroup, GroupLog, "Replay the next group events from a known authority epoch.")
GROUPS_DOWNLOAD = Method("groups.download", DownloadGroupAttachment, ArtifactChunk,
                         "Read one verified block of a file published in group history.")
GROUPS_RETRY = Method("groups.retry", gt.GroupTurn, Ok, "Run a held turn again as a new attempt.", Lane.WRITE)
GROUPS_DISCARD = Method("groups.discard", gt.GroupTurn, Ok, "End a held turn without its answer.", Lane.WRITE)
GROUPS_UPLOAD = Method("groups.upload", gt.UploadGroupFile, GroupAttachment,
                       "Keep a composer file for the next message.", Lane.WRITE)
GROUPS_APPROVE = Method("groups.approve", gt.ApproveGroupTurn, Ok,
                        "Allow once or deny a member's pending tool call.", Lane.WRITE)
GROUPS_ROOM_LINK = Method("groups.roomLink", Empty, gt.RoomLinkState,
                          "Whether a group on another install can seat this profile's agent.")
GROUPS_PEER_INVITE = Method("groups.peer.invite", gt.InviteRoomMember, gt.RoomMemberGrant,
                            "Seat this profile's agent in a group hosted on another install.", Lane.WRITE)
GROUPS_PEER_REVOKE = Method("groups.peer.revoke", gt.RevokeRoomMember, Ok,
                            "Take back a seat this gateway granted.", Lane.WRITE)


# Agent Screen.


DISPLAY_STATUS = Method("display.status", Empty, dt.DisplayStatus, "Inspect the agent's private display.")
DISPLAY_START = Method("display.start", Empty, dt.DisplayStatus, "Start a private display.", Lane.WRITE)
DISPLAY_STOP = Method("display.stop", dt.DisplayChange, dt.DisplayStatus, "Stop this display.", Lane.WRITE)
DISPLAY_FRAME = Method("display.frame", Empty, dt.DisplayFrame, "Observe this agent's Screen.")
DISPLAY_THUMBNAIL = Method("display.thumbnail", dt.DisplayChange, dt.DisplayFrame,
                           "Preview this generation while the agent controls it.")
DISPLAY_DETACH = Method("display.detach", Empty, Ok, "Close the viewer and release control.", Lane.WRITE)
DISPLAY_ACQUIRE = Method("display.lease.acquire", dt.DisplayChange, dt.DisplayStatus,
                         "Take control of this display.", Lane.WRITE)
DISPLAY_RELEASE = Method("display.lease.release", dt.DisplayChange, dt.DisplayStatus,
                         "Hand this display back to the agent.", Lane.WRITE)
DISPLAY_PASTE = Method("display.paste", dt.DisplayPaste, Ok, "Paste plain text while holding control.", Lane.WRITE)
DISPLAY_INPUT = Method("display.input", dt.DisplayInput, Ok, "Send input while holding control.", Lane.WRITE)


# Profiles.


@dataclass(frozen=True, slots=True, kw_only=True)
class BotChat:
    """The current chat in this profile. Reading the roster never mints a session."""
    session: Session | None
    created: bool = False


BOTS_GET = Method("bots.get", Empty, BotChat, "Read the profile's permanent conversation.")
BOTS_ACTIVITY = Method("bots.activity", RosterRead, BotActivity, "Read the profile's latest visible activity.")
BOTS_OPEN = Method("bots.open", Empty, BotChat, "Open the profile's permanent chat, creating it if needed.",
                   Lane.WRITE, (ev.SessionsChanged,))
BOTS_DELIVERIES = Method("bots.deliveries", Empty, bt.TeammateDeliveries,
                         "This agent's requests to its teammates that are not answered yet.")
BOT_RELAY_ROSTER = Method("bot_relay.roster.sync", bt.RelayRoster, bt.RelayCount,
                          "Replace this profile's view of the agents on the desktop's other connections.", Lane.WRITE)
BOT_RELAY_DRAIN = Method("bot_relay.outbox.drain", Empty, bt.RelayEnvelopes,
                         "Claim the messages this profile's agents queued for agents on other connections.", Lane.WRITE)
BOT_RELAY_DELIVER = Method("bot_relay.deliver", bt.RelayDeliver, bt.RelayReceipt,
                           "Carry one relayed message into a Bot Chat on this gateway, once per id; where it stands.",
                           Lane.WRITE)
BOT_RELAY_REPLY = Method("bot_relay.reply", bt.RelayReply, Ok,
                         "Keep the answer to a relayed message for the agent that sent it.", Lane.WRITE)


@dataclass(frozen=True, slots=True, kw_only=True)
class Profiles:
    profiles: tuple[Profile, ...]
    serving: str
    """The profile this server serves."""


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateProfile:
    name: str
    clone_from: str | None = None
    """Copy config, `.env` and skills from this profile."""
    share_auth: bool | None = None
    """Share the root's logins or copy reusable accounts once. Omission preserves legacy creation."""
    no_skills: bool = False
    """Only seed essential skills into a fresh agent. A clone already takes its source's skills."""
    soul: str | None = None
    description: str = ""
    display_name: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class ProfileRef:
    name: str


@dataclass(frozen=True, slots=True, kw_only=True)
class RenameProfile:
    name: str
    to: str


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdateProfile:
    name: str
    description: str | None = None
    display_name: str | None = None
    section: AgentSection | None = None
    color: str | None = None
    """Hexadecimal avatar color."""
    shape: str | None = None
    """Artwork in the form orb:<0..255> with an optional :inv suffix."""
    avatar: str | None = None
    """PNG/JPEG/WebP data URL. An empty string removes the current photo."""
    avatar_revision: str | None = None
    """Photo token from profiles.list, required when replacing or removing a photo."""
    pinned: bool | None = None
    screen_auto_open: bool | None = None
    groups: tuple[str, ...] | None = None
    revision: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ProfileAvatar:
    data: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ProfileSoul:
    exists: bool
    content: str
    revision: str


@dataclass(frozen=True, slots=True, kw_only=True)
class SetProfileSoul:
    name: str
    content: str
    revision: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ProfileAppearance:
    """The version 1 desktop.json overlay. Layout and theme definitions belong to Desktop."""
    skin: str
    mode: Literal["light", "dark", "system"]
    profile_color: str | None
    layout_tree: Json
    themes: Mapping[str, Json]


@dataclass(frozen=True, slots=True, kw_only=True)
class ExportProfile:
    name: str
    destination: str
    desktop: ProfileAppearance


@dataclass(frozen=True, slots=True, kw_only=True)
class ProfileArchive:
    archive: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ImportProfile:
    archive: str
    name: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ImportedProfile:
    name: str
    desktop: ProfileAppearance | None


PROFILES_DESCRIBE = Method(
    "profiles.describe", ProfileRef, Profile, "Generate a description from the profile's skills.", Lane.WRITE,
)
PROFILES_UPDATE = Method("profiles.update", UpdateProfile, Profile, "Change profile presentation.", Lane.WRITE)
PROFILES_AVATAR = Method("profiles.avatar", ProfileRef, ProfileAvatar, "Read a profile photo as a data URL.")
PROFILES_GET_SOUL = Method("profiles.get_soul", ProfileRef, ProfileSoul, "Read SOUL.md and its revision.")
PROFILES_SET_SOUL = Method("profiles.set_soul", SetProfileSoul, ProfileSoul, "Replace a profile's SOUL.md.", Lane.WRITE)
PROFILES_EXPORT = Method("profiles.export", ExportProfile, ProfileArchive, "Export a portable profile.", Lane.WRITE)
PROFILES_IMPORT = Method("profiles.import", ImportProfile, ImportedProfile, "Import as a new profile.", Lane.WRITE)
PROFILES_LIST = Method("profiles.list", Empty, Profiles, "Every profile on this machine.")
PROFILES_CREATE = Method("profiles.create", CreateProfile, Profile, "Create a profile.", Lane.WRITE)
PROFILES_DELETE = Method("profiles.delete", ProfileRef, Deleted, "Delete a profile and its home.", Lane.WRITE)
PROFILES_RENAME = Method("profiles.rename", RenameProfile, Profile, "Rename a profile.", Lane.WRITE)
PROFILES_ACTIVATE = Method("profiles.activate", ProfileRef, Profile, "Make a profile the sticky default.", Lane.WRITE)


# Skills, tools, memory.


@dataclass(frozen=True, slots=True, kw_only=True)
class Skills:
    skills: tuple[Skill, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillRef:
    name: str


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillDocument:
    name: str
    content: str
    """The SKILL.md text."""
    revision: str
    """The reviewed file and its contents. Supply this when saving an edit."""
    locked: bool
    """Protect the skill from agent edits while allowing the user to edit it."""


@dataclass(frozen=True, slots=True, kw_only=True)
class EditSkill:
    name: str
    revision: str
    content: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LockSkill:
    name: str
    locked: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class EnableSkill:
    name: str
    enabled: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class Toolsets:
    toolsets: tuple[Toolset, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class EnableToolset:
    name: str
    enabled: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class Memory:
    memory: str
    """The agent's notes (MEMORY.md)."""
    user: str
    """What the agent knows about the user (USER.md)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SetMemory:
    target: Literal["memory", "user"]
    content: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CapabilitySwitches:
    names: tuple[str, ...]
    enabled: bool


SKILLS_SET_ENABLED = Method("skills.set_enabled", CapabilitySwitches, Skills, "Switch selected skills in one write.",
                            Lane.WRITE, (ev.ConfigChanged,))
TOOLS_SET_ENABLED = Method("tools.set_enabled", CapabilitySwitches, Toolsets, "Switch selected toolsets in one write.",
                           Lane.WRITE, (ev.ConfigChanged,))
SKILLS_SEARCH = Method("skills.search", st.SearchSkills, st.SkillMatches, "Search the Skills Hub index.", Lane.PLUGIN)
SKILLS_CATALOG = Method("skills.catalog", Empty, st.SkillOffers, "Optional skills available for this profile.")
SKILLS_PREVIEW = Method("skills.preview", st.PreviewSkill, st.SkillPreview, "Inspect a skill package.", Lane.PLUGIN)
SKILLS_INSTALL = Method("skills.install", st.InstallSkill, Ok, "Install the reviewed skill.", Lane.PLUGIN,
                        (ev.ConfigChanged,))
SKILLS_UPDATES = Method("skills.updates", Empty, st.SkillUpdates, "Check installed Hub skills.", Lane.PLUGIN)
SKILLS_UPDATE = Method("skills.update", st.UpdateSkill, st.SkillUpdated, "Apply a reviewed update.", Lane.PLUGIN,
                       (ev.ConfigChanged,))
SKILLS_UNINSTALL = Method("skills.uninstall", st.UninstallSkill, Ok, "Remove a hub skill, keeping a backup.",
                          Lane.WRITE, (ev.ConfigChanged,))
SKILLS_LIST = Method("skills.list", Empty, Skills, "Installed skills.")
SKILLS_VIEW = Method("skills.view", SkillRef, SkillDocument, "One skill's document.")
SKILLS_EDIT = Method("skills.edit", EditSkill, SkillDocument, "Save an edited SKILL.md.", Lane.WRITE,
                     (ev.ConfigChanged,))
SKILLS_LOCK = Method("skills.lock", LockSkill, SkillDocument, "Set a skill's agent edit lock.", Lane.WRITE,
                     (ev.ConfigChanged,))
SKILLS_ENABLE = Method("skills.enable", EnableSkill, Skill, "Turn a skill on or off.", Lane.WRITE, (ev.ConfigChanged,))
TOOLS_LIST = Method("tools.list", Empty, Toolsets, "Toolsets and whether each is enabled.")
TERMINAL_BACKENDS = Method("tools.terminal.backends", Empty, tt.TerminalBackends,
                           "Where the agent can run commands, each with a readiness probe.", Lane.PLUGIN)
TERMINAL_BACKEND_SELECT = Method("tools.terminal.select", tt.SelectTerminalBackend, tt.TerminalBackendSelected,
                                 "Choose where the agent runs commands (terminal.backend).", Lane.WRITE,
                                 (ev.ConfigChanged,))
TOOLS_ENABLE = Method("tools.enable", EnableToolset, Toolset, "Turn a toolset on or off for new sessions.", Lane.WRITE,
                      (ev.ConfigChanged,))
MEMORY_GET = Method("memory.get", Empty, Memory, "The agent's memory files.")
MEMORY_SET = Method("memory.set", SetMemory, Memory, "Replace one memory file.", Lane.WRITE)


type MemoryProviderStatus = Literal["ready", "unavailable", "disabled", "remote", "installed", "not_in_version"]


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryProvider:
    name: str
    status: MemoryProviderStatus
    """`ready` / `unavailable`: the saved provider was asked and answered. `installed`: a provider this build can
    run, not selected (not asked). `disabled`: its plugin is turned off. `remote`: the profile runs elsewhere.
    `not_in_version`: the saved provider is not part of this version of Hermes (no plugin here provides it);
    built-in memory is used and its settings are left as they are."""


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryStatus:
    active: str
    """`memory.provider` as saved; "" when only built-in memory is used."""
    providers: tuple[MemoryProvider, ...]
    """The providers this build can run for the profile, and the saved one when it cannot run it."""


MEMORY_STATUS = Method("memory.status", Empty, MemoryStatus,
                       "The saved memory provider and whether this build can run it, with the providers it can.",
                       Lane.PLUGIN)


@dataclass(frozen=True, slots=True, kw_only=True)
class VaultItem:
    """Metadata only. The contents of an item never leave the vault in a reply."""

    id: str
    kind: str
    label: str
    origin: str | None
    identifier_type: str | None
    identifier: str | None
    has_otp: bool
    created_at: str
    backend: str = "local"
    """Where it lives: the local vault, or the password manager that lists it (`onepassword`, `bitwarden`)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class VaultItems:
    items: tuple[VaultItem, ...]


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class VaultFields:
    """Write-only fields. An omitted value preserves that field on an edit."""

    identifier_type: Literal["email", "phone", "username"] | None = None
    identifier: str | None = None
    password: str | None = None
    otp_secret: str | None = None
    card_number: str | None = None
    cardholder_name: str | None = None
    exp_month: str | None = None
    exp_year: str | None = None
    cvc: str | None = None
    billing_postal_code: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class AddVaultItem:
    category: Literal["login", "payment", "address"]
    label: str
    secret: VaultFields
    origin: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdateVaultItem:
    id: str
    label: str | None = None
    origin: str | None = None
    secret: VaultFields | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class VaultRef:
    id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class RealProfileSupport:
    """Whether `browser.use_real_profile` can work on the machine running Hermes (main's `/api/status`
    `real_browser_profile` and `real_browser_profile_blocker`)."""

    available: bool
    blocker: Literal["no_default_browser", "no_profile"] | None = None
    """`no_default_browser`: the default browser is no installed stable Chromium; `no_profile`: it was never
    launched, so it has no profile to copy. None when available."""


@dataclass(frozen=True, slots=True, kw_only=True)
class VaultSource:
    """A login source: the local vault, or a password manager (main methods_vault.py `vault.sources`)."""

    name: str
    display_name: str
    enabled: bool
    needs_unlock: bool
    unlocked: bool
    installed: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class VaultSources:
    sources: tuple[VaultSource, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class VaultSourceSwitch:
    name: str
    enabled: bool


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class VaultUnlock:
    """The master password is handed to the manager's CLI and dropped: never stored, never logged."""

    name: str
    password: str


@dataclass(frozen=True, slots=True, kw_only=True)
class VaultUnlocked:
    name: str
    unlocked: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class VaultLock:
    """One manager, or every one when omitted."""

    name: str | None = None


BROWSER_REAL_PROFILE = Method("browser.real_profile", Empty, RealProfileSupport,
                              "Whether browsing with the user's own signed-in browser profile can work here.")
VAULT_LIST = Method("vault.list", Empty, VaultItems, "List this profile's vault items and unlocked managers' logins.")
VAULT_SOURCES = Method("vault.sources", Empty, VaultSources, "Status of every login source.")
VAULT_SOURCE_SET = Method("vault.source.set", VaultSourceSwitch, VaultSourceSwitch,
                          "Turn a detected password manager on or off for this profile.", Lane.WRITE)
VAULT_UNLOCK = Method("vault.unlock", VaultUnlock, VaultUnlocked,
                      "Unlock a password manager for this session with its master password.", Lane.WRITE)
VAULT_LOCK = Method("vault.lock", VaultLock, Ok, "Forget a password manager's session (or every one).", Lane.WRITE)
VAULT_ADD = Method("vault.add", AddVaultItem, VaultItem, "Store an encrypted browser credential.", Lane.WRITE)
VAULT_UPDATE = Method("vault.update", UpdateVaultItem, VaultItem, "Edit a saved browser credential.", Lane.WRITE)
VAULT_REMOVE = Method("vault.remove", VaultRef, Ok, "Remove an encrypted browser credential.", Lane.WRITE)


@dataclass(frozen=True, slots=True, kw_only=True)
class BillingTier:
    name: str
    price_usd: str | None
    monthly_credits: str | None
    current: bool
    tier_id: str = ""
    """The stable id `subscription.preview` / `change` / `upgrade` take ("" when the Portal sent none)."""
    tier_order: int = 0
    """Ranks the tiers: above the current one is an upgrade (charges now), below a scheduled downgrade."""


@dataclass(frozen=True, slots=True, kw_only=True)
class BillingState:
    status: Literal["signed_out", "guest", "ready", "expired", "unavailable"]
    portal_url: str | None = None
    organization: str | None = None
    role: str | None = None
    balance_usd: str | None = None
    monthly_cap_usd: str | None = None
    auto_refill: bool | None = None
    refill_threshold_usd: str | None = None
    refill_to_usd: str | None = None
    keep_going: bool | None = None
    plan: str | None = None
    subscribed: bool | None = None
    monthly_credits: str | None = None
    credits_remaining: str | None = None
    cycle_ends_at: str | None = None
    cancel_at_period_end: bool | None = None
    tiers: tuple[BillingTier, ...] = ()
    can_change_plan: bool = False
    """main's can_change_plan: the Portal's own answer when it sends one, else an OWNER or ADMIN role."""
    team: bool = False
    """A team plan: changed on the Portal by its admins, not here."""
    pending_tier_name: str = ""
    """A scheduled downgrade's tier ("" when none); `subscription.resume` clears it, or a cancellation."""
    pending_at: str = ""
    cancellation_effective_at: str = ""
    monthly_spent_usd: str | None = None
    """Spent against `monthly_cap_usd` this month (main's monthlyCap.spentThisMonthUsd)."""
    monthly_cap_default: bool = False
    """The cap is the Portal's default ceiling, not one the account set (main's isDefaultCeiling)."""
    org_id: str = ""
    """The account's organisation id ("" when unknown): the Portal's manage-subscription page takes it (main's
    org_id)."""


BILLING_STATE = Method("billing.state", Empty, BillingState, "Read the signed-in Nous plan and available credits.",
                       Lane.PLUGIN)
BILLING_CHARGE = Method("billing.charge", bl.BuyCredits, bl.CreditsCharge, "Buy Nous credits with the card on file.",
                        Lane.PLUGIN)
BILLING_CHARGE_STATUS = Method("billing.charge_status", bl.ChargeRef, bl.ChargeStatus,
                               "Read whether a credits charge has settled.", Lane.PLUGIN)
BILLING_AUTO_RELOAD = Method("billing.auto_reload", bl.SetAutoReload, bl.BillingChanged,
                             "Turn Nous credit auto-reload on or off.", Lane.PLUGIN)
BILLING_KEEP_GOING = Method("billing.keep_going_on_credits", bl.SetKeepGoing, bl.BillingChanged,
                            "Let a plan with usage windows keep going on credits.", Lane.PLUGIN)
SUBSCRIPTION_PREVIEW = Method("subscription.preview", bl.PlanRef, bl.PlanPreview,
                              "Quote what choosing a plan would do, charging nothing.", Lane.PLUGIN)
SUBSCRIPTION_CHANGE = Method("subscription.change", bl.ChangePlan, bl.PlanChanged,
                             "Schedule a plan downgrade or a cancellation at the end of the period.", Lane.PLUGIN)
SUBSCRIPTION_RESUME = Method("subscription.resume", Empty, bl.PlanChanged,
                             "Clear a scheduled downgrade or cancellation.", Lane.PLUGIN)
SUBSCRIPTION_UPGRADE = Method("subscription.upgrade", bl.UpgradePlan, bl.PlanUpgrade,
                              "Upgrade the plan now, charging the card on file.", Lane.PLUGIN)


@dataclass(frozen=True, slots=True, kw_only=True)
class MaintenanceAction:
    action: Literal["doctor", "backup", "security_audit", "debug_share"]
    consent: bool = False
    """Required before sharing a diagnostic summary with a public paste service."""
    routines_paused: bool = False
    """Pause scheduled jobs in a backup created for transfer."""


@dataclass(frozen=True, slots=True, kw_only=True)
class MaintenanceResult:
    output: str
    success: bool
    path: str | None = None
    url: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CuratorStatus:
    enabled: bool
    paused: bool
    last_run_at: str | None
    summary: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class CuratorPause:
    paused: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class ResetMemory:
    target: Literal["memory", "user", "all"]


MAINTENANCE_RUN = Method("maintenance.run", MaintenanceAction, MaintenanceResult,
                         "Run a diagnostic or create a local backup.", Lane.PLUGIN)
CURATOR_STATUS = Method("curator.status", Empty, CuratorStatus, "Read the skill curator's state.")
CURATOR_PAUSE = Method("curator.pause", CuratorPause, CuratorStatus, "Pause or resume skill curation.", Lane.WRITE)
CURATOR_RUN = Method("curator.run", Empty, CuratorStatus, "Review skills for inactivity.",
                     Lane.WRITE, (ev.ConfigChanged,))
MEMORY_RESET = Method("memory.reset", ResetMemory, Memory, "Delete selected profile memory files.", Lane.WRITE)


# The Star Map: what the agent has learned.

LEARNING_GRAPH = Method("learning.graph", Empty, sm.LearningGraph,
                        "Learned skills and memory entries as the Star Map's graph.")
LEARNING_NODE = Method("learning.node", sm.NodeRef, sm.NodeDetail, "One learned node's content, for an edit.")
LEARNING_EDIT = Method("learning.edit", sm.EditNode, sm.NodeChange, "Rewrite a learned skill or a memory entry.",
                       Lane.WRITE, (ev.ConfigChanged,))
LEARNING_DELETE = Method("learning.delete", sm.NodeRef, sm.NodeChange,
                         "Archive a learned skill or delete a memory entry.", Lane.WRITE, (ev.ConfigChanged,))



# Cron, kanban, gateway.


@dataclass(frozen=True, slots=True, kw_only=True)
class CronJobs:
    jobs: tuple[CronJob, ...]
    live: tuple[ct.CronAttempt, ...] = ()
    options: tuple[ct.CronOptions, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class SaveCronJob:
    id: CronJobId | None
    """None creates a job."""
    name: str
    schedule: str
    prompt: str
    enabled: bool = True
    deliver: str = "local"
    model: ModelChoice | None = None
    """Select a job-specific model. None leaves the existing pin alone."""
    reset_model: bool = False
    skills: tuple[str, ...] | None = None
    """Skills to load for a new job prefilled from a blueprint."""
    catch_up: Literal["default", "run", "skip"] | None = None
    """An omitted choice preserves the saved setting, default inherits the profile."""
    run_limit: int | None = None
    """Total runs over the job's lifetime. Zero clears the limit. Omission preserves it."""
    remember: bool | None = None
    """Add or remove self from context_from without disturbing upstream jobs."""
    revision: str | None = None
    """When editing, check the revision returned by cron.list or cron.profile before saving."""


@dataclass(frozen=True, slots=True, kw_only=True)
class CronJobRef:
    id: CronJobId
    revision: str | None = None
    """When supplied, require the exact job revision the caller reviewed."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RunCronJob(CronJobRef):
    resume: bool = False
    """Resume a paused job and queue the run in one write."""


@dataclass(frozen=True, slots=True, kw_only=True)
class CronRun:
    session: SessionId | None
    """The session the run writes to, once it starts."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ListInbox:
    limit: int = 50


@dataclass(frozen=True, slots=True, kw_only=True)
class InboxItem:
    session: SessionId
    job_id: CronJobId
    job_name: str
    delivered_at: float
    preview: str
    unread: bool
    running: bool
    """A result still being written by the scheduler can only be viewed."""


@dataclass(frozen=True, slots=True, kw_only=True)
class InboxPage:
    items: tuple[InboxItem, ...]
    unread_count: int
    """Unread results across the newest 200 runs, even when fewer were requested."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ReadInbox:
    session: SessionId
    read: bool = True


@dataclass(frozen=True, slots=True, kw_only=True)
class InboxReceipt:
    session: SessionId
    unread: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class KanbanBoard:
    board: str
    columns: tuple[str, ...]
    tasks: tuple[KanbanTask, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class GetBoard:
    board: str | None = None
    """None reads the current board."""
    archived: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class BoardInfo:
    slug: str
    name: str
    project: str | None
    directory: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class BoardList:
    boards: tuple[BoardInfo, ...]
    current: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateBoard:
    slug: str
    name: str
    project: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdateBoard:
    before: BoardInfo
    name: str
    project: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ArchiveBoard:
    before: BoardInfo


@dataclass(frozen=True, slots=True, kw_only=True)
class BoardArchive:
    destination: str


@dataclass(frozen=True, slots=True, kw_only=True)
class BoardOptions:
    profiles: tuple[str, ...]
    assignee: str
    workspace: Literal["scratch", "dir", "worktree"]
    directory: str | None
    efforts: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateTask:
    board: str
    request: RequestId
    fields: TaskFields
    workspace: Literal["scratch", "dir", "worktree"]
    directory: str | None = None
    parents: tuple[str, ...] = ()
    skills: tuple[str, ...] = ()
    start: Literal["triage", "queue", "blocked"] = "queue"
    goal: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskRef:
    board: str
    task: str


@dataclass(frozen=True, slots=True, kw_only=True)
class EditTask:
    board: str
    task: str
    before: TaskFields
    fields: TaskFields


@dataclass(frozen=True, slots=True, kw_only=True)
class CommentTask:
    board: str
    task: str
    body: str


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskActivity:
    kind: str
    created_at: int
    detail: str | None = None
    run: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskAttempt:
    status: str
    started_at: int
    summary: str | None
    error: str | None
    id: int | None = None
    ended_at: int | None = None
    profile: str | None = None
    outcome: str | None = None
    metadata: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskDetail:
    card: KanbanTask
    fields: TaskFields
    parents: tuple[str, ...]
    children: tuple[str, ...]
    comments: tuple[TaskComment, ...]
    activity: tuple[TaskActivity, ...]
    runs: tuple[TaskAttempt, ...]
    result: str | None
    workspace: str
    skills: tuple[str, ...]
    goal: bool
    attachments: tuple[kt.TaskFile, ...] = ()
    diagnostics: tuple[kt.TaskProblem, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class MoveTask:
    board: str | None
    task: str
    status: str


@dataclass(frozen=True, slots=True, kw_only=True)
class GatewayStatus:
    running: bool
    pid: int | None
    platforms: tuple[PlatformStatus, ...]


CRON_LIST = Method("cron.list", Empty, CronJobs, "Scheduled jobs.")
CRON_PROFILE = Method("cron.profile", ProfileRef, CronJobs, "List scheduled jobs without starting the profile.")
CRON_SAVE = Method("cron.save", SaveCronJob, CronJob, "Create or change a scheduled job.", Lane.WRITE)
CRON_DELETE = Method("cron.delete", CronJobRef, Deleted, "Delete a scheduled job.", Lane.WRITE)
CRON_REMOVAL = Method("cron.removal", ct.CronRemoval, ct.CronRemovalState, "Hold or undo deletion.", Lane.WRITE)
CRON_BLUEPRINTS = Method("cron.blueprints", Empty, ct.CronBlueprints, "Available automation templates.")
CRON_INSTANTIATE = Method("cron.instantiate", ct.ScheduleBlueprint, CronJob, "Schedule a blueprint.", Lane.WRITE)
CRON_TARGETS = Method("cron.targets", Empty, ct.CronTargets, "Configured destinations for scheduled results.")
CRON_HISTORY = Method("cron.history", ct.CronRuns, ct.CronHistory, "A scheduled job's newest runs.")
CRON_CANCEL = Method("cron.cancel", ct.CancelCron, ct.CronCancellation, "Stop this execution only.", Lane.WRITE)
CRON_RUN = Method("cron.run", RunCronJob, CronRun, "Run a job now.", Lane.WRITE, (ev.SessionsChanged,))
INBOX_LIST = Method("inbox.list", ListInbox, InboxPage, "Scheduled results delivered to this profile.")
INBOX_READ = Method("inbox.read", ReadInbox, InboxReceipt, "Mark a scheduled result read or unread.",
                    Lane.WRITE, (ev.SessionsChanged,))
KANBAN_EVENTS = Method("kanban.events", kt.BoardPoll, kt.BoardDelta, "Read board changes since the last observation.")
KANBAN_BOARD = Method("kanban.board", GetBoard, KanbanBoard, "A kanban board and its tasks.")
KANBAN_BOARDS = Method("kanban.boards", Empty, BoardList, "Live boards and the current board.")
KANBAN_CREATE_BOARD = Method("kanban.create_board", CreateBoard, BoardInfo, "Create a new board.", Lane.WRITE)
KANBAN_UPDATE_BOARD = Method("kanban.update_board", UpdateBoard, BoardInfo, "Edit board settings.", Lane.WRITE)
KANBAN_ARCHIVE_BOARD = Method("kanban.archive_board", ArchiveBoard, BoardArchive, "Archive a board.", Lane.WRITE)
KANBAN_OPTIONS = Method("kanban.options", GetBoard, BoardOptions, "Task editor choices and board defaults.")
KANBAN_CREATE = Method("kanban.create", CreateTask, KanbanTask, "Create and link a new task.", Lane.WRITE)
KANBAN_DETAIL = Method("kanban.detail", TaskRef, TaskDetail, "Read a task, its dependencies, runs and comments.")
KANBAN_EDIT = Method("kanban.edit", EditTask, KanbanTask, "Save a task if its fields are unchanged.", Lane.WRITE)
KANBAN_COMMENT = Method("kanban.comment", CommentTask, TaskComment, "Add a comment to a card.", Lane.WRITE)
KANBAN_DELETE = Method("kanban.delete", TaskRef, Deleted, "Permanently remove an archived card.", Lane.WRITE)
KANBAN_MOVE = Method("kanban.move", MoveTask, KanbanTask, "Move a task to another column.", Lane.WRITE)
KANBAN_LOG = Method("kanban.log", TaskRef, kt.WorkerLog, "Read the end of the worker log.")
KANBAN_RECLAIM = Method("kanban.reclaim", kt.WorkerChange, KanbanTask, "Reclaim the displayed run.", Lane.WRITE)
KANBAN_REASSIGN = Method("kanban.reassign", kt.WorkerChange, KanbanTask, "Change a task's worker.", Lane.WRITE)
KANBAN_ATTACH = Method("kanban.attach", kt.TaskUpload, kt.TaskFile, "Upload an attachment.", Lane.WRITE)
KANBAN_DOWNLOAD = Method("kanban.download", kt.TaskFileRef, kt.TaskDownload, "Read an attached file.")
KANBAN_DETACH = Method("kanban.detach", kt.TaskFileRef, Deleted, "Remove a task attachment.", Lane.WRITE)
KANBAN_ESTIMATE = Method("kanban.estimate", kt.EstimateTask, kt.TaskEstimate, "Estimate worker effort.", Lane.WRITE)
KANBAN_DEPENDENCY = Method("kanban.dependency", kt.TaskDependency, KanbanTask, "Edit a dependency.", Lane.WRITE)
KANBAN_EXPORT_BOARD = Method(
    "kanban.export_board", kt.ExportBoard, BoardArchive, "Export a portable board.", Lane.WRITE,
)
KANBAN_IMPORT_BOARD = Method(
    "kanban.import_board", kt.ImportBoard, kt.ImportedBoard, "Import a portable board.", Lane.WRITE,
)
KANBAN_PLAN = Method("kanban.plan", kt.PlanTask, KanbanTask, "Plan a triage task.", Lane.WRITE)
GATEWAY_RESTART = Method("gateway.restart", Empty, Ok, "Request a messaging gateway restart.", Lane.WRITE)
MESSAGING_LIST = Method("messaging.list", Empty, msg.MessagingChannels, "Messaging platforms on this profile.")
MESSAGING_UPDATE = Method("messaging.update", msg.UpdateChannel, msg.MessagingChannel,
                          "Save channel fields or switch a platform on or off.", Lane.WRITE, (ev.ConfigChanged,))
TELEGRAM_START = Method("messaging.telegramStart", msg.TelegramStart, msg.TelegramInvitation,
                        "Ask Telegram for a bot setup link.", Lane.WRITE)
TELEGRAM_POLL = Method("messaging.telegramPoll", msg.TelegramRef, msg.TelegramStatus,
                       "Check Telegram confirmation without disclosing the bot token.", Lane.WRITE)
TELEGRAM_APPLY = Method("messaging.telegramApply", msg.TelegramApply, msg.MessagingChannel,
                        "Save the confirmed bot and allowed Telegram users.", Lane.WRITE, (ev.ConfigChanged,))
TELEGRAM_CANCEL = Method("messaging.telegramCancel", msg.TelegramRef, Ok,
                         "Forget a pending Telegram bot setup.", Lane.WRITE)
RELAY_LIST = Method("messaging.relayList", msg.RelayPlatform, msg.RelayAccounts,
                    "List this profile's linked Team Gateway accounts.")
RELAY_INVITE = Method("messaging.relayInvite", msg.RelayPlatform, msg.RelayInvitation,
                      "Issue one Team Gateway link code.", Lane.WRITE)
RELAY_POLL = Method("messaging.relayPoll", msg.RelayPoll, msg.RelayProgress,
                    "Check for a newly linked messaging account.")
RELAY_UNLINK = Method("messaging.relayUnlink", msg.RelayUnlink, Ok,
                      "Unlink the selected Team Gateway account.", Lane.WRITE)
PAIRING_LIST = Method("pairing.list", Empty, msg.Pairings, "Pending and approved messaging users.")
PAIRING_APPROVE = Method("pairing.approve", msg.ApprovePairing, Ok, "Approve a pending request by id.", Lane.WRITE)
PAIRING_REVOKE = Method("pairing.revoke", msg.RevokePairing, Ok, "Revoke paired messaging access.", Lane.WRITE)
GATEWAY_STATUS = Method("gateway.status", Empty, GatewayStatus, "The messaging gateway and its platforms.")


# Slash commands, files, attachments, voice.


@dataclass(frozen=True, slots=True, kw_only=True)
class CommandScope:
    session: SessionId | None = None
    cwd: str | None = None
    """New conversation folder. A stored session uses its own workspace."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Commands:
    commands: tuple[Command, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class RunCommand:
    request: RequestId
    line: str
    """The whole line as typed, starting with "/"."""
    session: SessionId | None = None
    answer: str = ""
    """The key of the choice the user made when `line` answered with `CommandResult.confirm` (empty: none made)."""
    create: NewSession | None = None
    """A conversation not stored yet (a draft, `session` null): how a turn the command starts creates it (the
    draft's model, title...), and `cwd` the folder the command reads (`/init`, `/diff`) until it is stored."""
    pickers: bool = False
    """The client draws pickers (`CommandPick`). False: a command that would ask answers as if the user
    cancelled (a plugin's own listing, as before pickers)."""
    picked: tuple[str, ...] = ()
    """With `pickers`: the answers to the questions this line asked so far, in order ("" for one the user
    cancelled)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class CommandSpan:
    text: str
    tone: Literal["plain", "dim", "bold", "accent", "error", "warn", "ok"] = "plain"
    """How the client draws it: the skin's accent, a dimmed hint, an error..."""


@dataclass(frozen=True, slots=True, kw_only=True)
class CommandChoice:
    key: str
    """What `commands.run` is given back: a confirm's `answer` ("once", "always", "cancel"), a pick's value in
    `picked`."""
    label: str
    detail: str


@dataclass(frozen=True, slots=True, kw_only=True)
class CommandConfirm:
    """A destructive command waiting for a yes (`approvals.destructive_slash_confirm`): ask, then run
    `commands.run` again with the same `line` and `answer` set to the chosen key."""

    kind: Literal["confirm"] = "confirm"
    command: str
    title: str
    detail: str
    choices: tuple[CommandChoice, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class CommandPick:
    """A command that needs one of `choices` before it answers (a plugin's `ask_choice`), to a client that
    sent `pickers`: ask, then run `commands.run` again with the same `line`, `pickers`, and `picked` = this
    `picked` plus the chosen key ("" when the user cancelled). The answer may be the next question."""

    kind: Literal["pick"] = "pick"
    title: str
    choices: tuple[CommandChoice, ...]
    picked: tuple[str, ...]
    """The answers so far, the ones this question follows."""


@dataclass(frozen=True, slots=True, kw_only=True)
class CommandEffect:
    """What only the client can do after a command. `value`: the text for `draft`, the setting's
    name for `setting`, the new title for `new_session`, "delete" for an `exit` that deletes; `commands`: the
    commands offered changed (`/reload skills`), so the client lists them again (`commands.list`)."""

    kind: Literal["exit", "new_session", "clear", "redraw", "setting", "draft", "commands"]
    value: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class CommandResult:
    output: str
    """Text to show the user (markdown): `lines` flattened, for a client that draws no tones."""
    session: SessionId | None = None
    """A session the command created or switched to (/new, /branch, /resume); open it."""
    lines: tuple[tuple[CommandSpan, ...], ...] = ()
    """The reply's lines, each a run of spans with their tone."""
    effect: CommandEffect | CommandConfirm | CommandPick | None = None
    """What the client does after drawing `lines`: apply an effect, or ask the question first."""


@dataclass(frozen=True, slots=True, kw_only=True)
class CompletePath:
    prefix: str
    cwd: str | None = None
    limit: int = 50
    reference: Literal["any", "file", "folder"] | None = None
    """For @references, search the workspace and filter by kind before the limit."""
    session: SessionId | None = None
    """The chat whose terminal owns the paths. A draft uses the chosen workspace."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Completions:
    items: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class BrowseFolders:
    path: str | None = None
    """Absolute directory on the gateway. Omit for the gateway user's home."""
    session: SessionId | None = None
    source: str | None = None
    after: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateFolder:
    path: str
    source: str
    name: str
    session: SessionId | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class FolderPage:
    path: str
    parent: str | None
    folders: tuple[str, ...]
    """Immediate child names, without file contents or symlinks."""
    can_create: bool
    source: str
    more: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class ListWorkspace:
    session: SessionId
    cwd: str
    """The directory shown for this conversation. A move requires a new listing."""
    path: str = ""
    """Relative to the workspace. Empty for its top level."""
    source: str | None = None
    """The filesystem identity returned with the root listing."""
    after: str | None = None
    """Last displayed entry name on the previous page."""


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceEntry:
    name: str
    directory: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceDirectory:
    source: str
    entries: tuple[WorkspaceEntry, ...]
    more: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceBrowse(WorkspaceDirectory):
    versions: Mapping[str, str]
    """Listing version of each entry, required for download and rename."""
    can_rename: bool
    """The host offers atomic rename without replacement."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RenameWorkspace:
    session: SessionId
    cwd: str
    path: str
    """The exact relative path displayed in this session's listing."""
    source: str
    version: str
    """The listed entry's rename version."""
    name: str
    """A single new name in the same folder."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PreviewWorkspace:
    session: SessionId
    cwd: str
    path: str
    source: str


@dataclass(frozen=True, slots=True, kw_only=True)
class DownloadWorkspace(PreviewWorkspace):
    version: str
    """The selected entry's listing version, rechecked on every block."""
    offset: int = 0
    """Byte offset, initially zero."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PutAttachment:
    name: str
    mime: str
    data: str
    """Base64 of the file's bytes."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PreviewAttachment:
    attachment: Attachment
    """The receipt returned by this profile when it staged the file."""
    thumbnail: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class AttachPath:
    path: str
    """A file on the server's machine (drag and drop from a local file manager)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Transcribe:
    audio: str
    """Base64 of the recording."""
    mime: str
    echo_of: str | None = None
    """Reply heard over speakers during or immediately before speech began, for echo rejection."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Transcription:
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Speak:
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class SpeechPart:
    audio: str
    """Base64 of the audio."""
    mime: str
    text: str = field(default="", repr=False)
    """Cleaned text spoken by this clip, when reported by the gateway."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Speech:
    audio: str
    """Base64 of the first playable part."""
    mime: str
    remaining: tuple[SpeechPart, ...] = ()
    """Long replies can span several independently encoded clips, played in order."""
    text: str = field(default="", repr=False)
    """Cleaned text spoken by the first clip, when reported by the gateway."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PluginCall:
    plugin: str
    """The plugin's id."""
    method: str
    """One of the plugin's `[[rpc]]` methods."""
    params: Json = None
    session: SessionId | None = None
    """The session the call is about, when it is about one (the plugin reads it as `call.session_id`)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PluginResult:
    result: Json


COMMANDS_LIST = Method("commands.list", CommandScope, Commands, "Slash commands for completion, including skills.")
COMMANDS_RUN = Method("commands.run", RunCommand, CommandResult, "Run a server slash command.", Lane.WRITE,
                      (ev.SessionUpdated, ev.SessionsChanged, ev.Notice))
FILES_COMPLETE = Method("files.complete", CompletePath, Completions, "Complete a path for @-mentions and /commands.")
FOLDERS_LIST = Method("folders.list", BrowseFolders, FolderPage, "Choose a working directory on the gateway.")
FOLDERS_CREATE = Method("folders.create", CreateFolder, FolderPage, "Create a child of a listed folder.", Lane.WRITE)
FILES_LIST = Method("files.list", ListWorkspace, WorkspaceDirectory, "Browse the active conversation's workspace.")
FILES_BROWSE = Method("files.browse", ListWorkspace, WorkspaceBrowse,
                      "Browse a workspace and return entry versions for download and rename.")
FILES_PREVIEW = Method("files.preview", PreviewWorkspace, ArtifactFile, "Read a file from a workspace listing.")
FILES_DOWNLOAD = Method("files.download", DownloadWorkspace, ArtifactChunk, "Read a block of a listed workspace file.")
FILES_RENAME = Method("files.rename", RenameWorkspace, WorkspaceEntry,
                      "Rename a listed workspace entry without replacing any existing name.", Lane.WRITE)
ATTACHMENTS_PUT = Method("attachments.put", PutAttachment, Attachment, "Upload a file to attach to the next send.",
                         Lane.WRITE)
ATTACHMENTS_PREVIEW = Method("attachments.preview", PreviewAttachment, ArtifactFile,
                             "Read a bounded preview of a staged attachment in this profile.")
ATTACHMENTS_ADD_PATH = Method("attachments.add_path", AttachPath, Attachment,
                              "Attach a file that is already on the server's machine.", Lane.WRITE)
VOICE_TRANSCRIBE = Method("voice.transcribe", Transcribe, Transcription, "Speech to text.", Lane.WRITE)
VOICE_STREAM = Method("voice.stream", vt.DictationControl, vt.DictationResult,
                      "Stream microphone frames for live partial and final transcription.", Lane.WRITE)
VOICE_SPEAK = Method("voice.speak", Speak, Speech, "Text to speech.", Lane.WRITE)
VOICE_RENDER = Method("voice.render", Speak, Transcription, "The speakable text of a reply, without audio.")
VOICE_LIVE_STATUS = Method("voice.live_status", Empty, vt.LiveVoiceStatus,
                           "The profile's live voice mode and credential readiness.")
VOICE_LIVE_SESSION = Method("voice.live_session", vt.LiveVoiceOffer, vt.LiveVoiceAnswer,
                            "Exchange a WebRTC offer for a live voice answer.", Lane.WRITE)
VOICE_ELEVENLABS_VOICES = Method("voice.elevenlabs_voices", Empty, vt.ElevenLabsVoices,
                                 "The ElevenLabs account's voices for the voice picker; the key stays here.",
                                 Lane.PLUGIN)
WAKE_CONTROL = Method("wake.control", vt.WakeControl, vt.WakeStatus,
                      "Start, feed or stop the profile's on-device wake word listener.", Lane.WRITE)
CONNECTORS_LIST = Method("connectors.list", cn.ConnectorQuery, cn.ConnectorList,
                         "List available hosted apps without creating an account.", Lane.PLUGIN)
CONNECTORS_CONNECT = Method("connectors.connect", cn.ConnectApp, cn.ConnectorProgress,
                            "Start a hosted app sign-in or repair an account.", Lane.PLUGIN)
CONNECTORS_STATUS = Method("connectors.operation.status", cn.ConnectorWatch, cn.ConnectorProgress,
                           "Check only the account that started this sign-in.", Lane.PLUGIN)
CONNECTORS_RENAME = Method("connectors.accounts.rename", cn.RenameConnector, Ok,
                           "Rename the reviewed app account.", Lane.PLUGIN)
CONNECTORS_REMOVE = Method("connectors.accounts.remove", cn.ConnectorAccountRef, Ok,
                           "Remove the reviewed app account.", Lane.PLUGIN)
CONNECTORS_TOOLS = Method("connectors.tools", cn.ConnectorRef, cn.ConnectorTools,
                          "Read the app's tools and the current member policy.", Lane.PLUGIN)
CONNECTORS_POLICY = Method("connectors.policy.set", cn.ConnectorPolicy, Ok,
                           "Update the reviewed member settings for one app.", Lane.PLUGIN)

MCP_LIST = Method("mcp.list", Empty, mt.McpServers, "List configured MCP servers without connecting.")
MCP_ADD = Method("mcp.add", mt.AddMcp, Ok, "Add a new MCP server.", Lane.WRITE, (ev.ConfigChanged,))
MCP_ENABLE = Method("mcp.enable", mt.EnableMcp, Ok, "Enable or disable an MCP server.", Lane.WRITE, (ev.ConfigChanged,))
MCP_FILTER = Method("mcp.filter", mt.FilterMcp, Ok, "Choose an MCP server's tools.", Lane.WRITE, (ev.ConfigChanged,))
MCP_REMOVE = Method("mcp.remove", mt.McpRef, Ok, "Remove an MCP server and tokens.", Lane.WRITE, (ev.ConfigChanged,))
MCP_PROBE = Method("mcp.probe", mt.ProbeMcp, mt.McpProbe,
                   "List an MCP server's tools: from an open conversation's live connection, else connect once.",
                   Lane.PLUGIN)
MCP_LOGIN = Method("mcp.login", mt.StartMcpSignIn, mt.McpLogin, "Start MCP OAuth sign-in.", Lane.PLUGIN)
MCP_LOGIN_CALLBACK = Method("mcp.login.callback", mt.McpSignInCallback, mt.McpSignIn,
                            "Relay a browser redirect the client caught into a started MCP sign-in.", Lane.PLUGIN)
MCP_LOGIN_POLL = Method("mcp.login.poll", mt.McpSignInRef, mt.McpSignIn, "Whether a started MCP sign-in came back.")
MCP_LOGIN_CANCEL = Method("mcp.login.cancel", mt.McpSignInRef, mt.McpSignIn,
                          "Cancel an MCP sign-in still waiting for the browser.", Lane.CONTROL)
MCP_LOGOUT = Method("mcp.logout", mt.McpRef, Ok, "Clear an MCP server's sign-in.", Lane.WRITE, (ev.ConfigChanged,))
MCP_SET_KEY = Method("mcp.set_key", mt.SetMcpKey, mt.McpKeySaved, "Save an MCP server's API key to the profile's .env.",
                     Lane.WRITE, (ev.ConfigChanged,))
MCP_STATUS = Method("mcp.status", Empty, mt.McpStatus,
                    "MCP servers as running conversations last saw them; never connects.")
PLUGINS_LIST = Method("plugins.list", Empty, pt.PluginList, "Installed plugins and their declared capabilities.")
PLUGINS_SEARCH = Method("plugins.search", pt.SearchPlugins, pt.PluginMatches,
                        "Search shipped plugin ports and pinned catalog entries.", Lane.PLUGIN)
PLUGINS_ENABLE = Method("plugins.enable", pt.EnablePlugin, pt.PluginInfo, "Enable or disable a reviewed plugin.",
                        Lane.WRITE, (ev.ConfigChanged,))
PLUGINS_SETTINGS = Method("plugins.settings", pt.PluginSettings, pt.PluginInfo, "Set declared plugin options.",
                          Lane.WRITE, (ev.ConfigChanged,))
PLUGINS_REMOVE = Method("plugins.remove", pt.RemovePlugin, Deleted, "Remove a plugin, retaining its settings and data.",
                        Lane.WRITE, (ev.ConfigChanged,))
PLUGINS_INSPECT = Method("plugins.inspect", pt.InspectPlugin, pt.PluginInfo, "Review a plugin before installation.",
                         Lane.PLUGIN)
PLUGINS_INSTALL = Method("plugins.install", pt.InstallPlugin, pt.PluginInfo, "Install exactly the reviewed plugin.",
                         Lane.PLUGIN, (ev.ConfigChanged,))

PLUGINS_PAGE = Method("plugins.page", pt.PluginRef, pt.DesktopPage,
                      "The source of an enabled plugin's desktop page, for the Desktop's plugin frame.", Lane.PLUGIN)

PLUGIN_CALL = Method("plugin.call", PluginCall, PluginResult,
                     "Call a method an enabled plugin declares; its events arrive as `plugin.event`.", Lane.PLUGIN,
                     (ev.PluginEvent,))

# Local models: the managed llama.cpp runtime (machine-wide), the default model (this profile).

LOCAL_MODELS_STATUS = Method("local_models.status", Empty, lm.LocalModelsStatus,
                             "The runtime, the server, the downloaded models and the profile's local default.")
LOCAL_MODELS_HARDWARE = Method("local_models.hardware", Empty, lm.LocalHardware, "GPU and system memory right now.")
LOCAL_MODELS_CATALOG = Method("local_models.catalog", Empty, lm.LocalCatalog,
                              "The curated models, each priced for this machine.")
LOCAL_MODELS_JOBS = Method("local_models.jobs", Empty, lm.LocalJobs, "Running, paused and recent local-model jobs.")
LOCAL_MODELS_JOB = Method("local_models.job", lm.LocalJobRef, lm.LocalJob, "One local-model job.")
LOCAL_MODELS_INSTALL_RUNTIME = Method("local_models.install_runtime", lm.LocalInstallRuntime, lm.LocalRuntimeStarted,
                                      "Install or update the pinned llama.cpp engine (a job).", Lane.WRITE)
LOCAL_MODELS_DOWNLOAD = Method("local_models.download", lm.LocalModelRef, lm.LocalDownloadStarted,
                               "Download this machine's build of a catalog model (a job).", Lane.WRITE)
LOCAL_MODELS_DOWNLOAD_BROWSED = Method("local_models.download_browsed", lm.LocalDownloadBrowsed,
                                       lm.LocalDownloadStarted, "Download a GGUF found on Hugging Face (a job).",
                                       Lane.WRITE)
LOCAL_MODELS_PAUSE = Method("local_models.pause", lm.LocalJobRef, lm.LocalPaused, "Pause a job's download.",
                            Lane.WRITE)
LOCAL_MODELS_RESUME = Method("local_models.resume", lm.LocalJobRef, lm.LocalResumed, "Resume a paused job.", Lane.WRITE)
LOCAL_MODELS_DELETE = Method("local_models.delete", lm.LocalModelRef, Ok, "Delete a model's files from this machine.",
                             Lane.WRITE)
LOCAL_MODELS_QUICKSTART = Method("local_models.quickstart", lm.LocalQuickstart, lm.LocalQuickstartStarted,
                                 "Engine, model, server and default in one job.", Lane.WRITE, (ev.ConfigChanged,))
LOCAL_MODELS_SERVER = Method("local_models.server", lm.LocalServerAction, Ok, "Turn the local server on or off.",
                             Lane.WRITE, (ev.ConfigChanged,))
LOCAL_MODELS_EJECT = Method("local_models.eject", lm.LocalModelRef, Ok, "Free a loaded model's memory now.", Lane.WRITE)
LOCAL_MODELS_ACTIVATE = Method("local_models.activate", lm.LocalModelRef, lm.LocalJobStarted,
                               "Make a downloaded model the default for new chats (a job).", Lane.WRITE,
                               (ev.ConfigChanged,))
LOCAL_MODELS_SEARCH = Method("local_models.search", lm.LocalSearch, lm.LocalHubHits,
                             "Search Hugging Face for GGUF models.")
LOCAL_MODELS_SEARCH_FILES = Method("local_models.search_files", lm.LocalRepoRef, lm.LocalRepoFiles,
                                   "The builds a Hugging Face repository offers, with a fit for this machine.")
LOCAL_MODELS_SIDELOAD = Method("local_models.sideload", lm.LocalSideload, lm.LocalSideloaded,
                               "Add a GGUF already on this machine.", Lane.WRITE)


METHODS: tuple[Method, ...] = (
    HELLO, PING, DEVICE_DECLARE, CLIENT_ACTIVITY,
    SESSIONS_ARTIFACTS, SESSIONS_READ_ARTIFACT, SESSIONS_DOWNLOAD_ARTIFACT,
    LINKS_PREVIEW, FOREIGN_LIST, FOREIGN_PREVIEW, FOREIGN_IMPORT,
    SESSIONS_PRUNE_ADVICE, SESSIONS_PRUNE_DECIDE,
    VOICE_RECORD, VOICE_PLAY, SKIN_GET, I18N_CATALOG, SYSTEM_BATTERY, SHELL_EXEC,
    SESSIONS_LIST, SESSIONS_QUERY, SESSIONS_SEARCH,
    SESSIONS_FIND,
    SESSIONS_GET,
    SESSIONS_MESSAGES,
    SESSIONS_UPDATE,
    SESSIONS_DELETE,
    SESSIONS_BRANCH, SESSIONS_EXPORT, SESSIONS_REWIND, PROCESSES_LIST, PROCESSES_STOP, PROCESSES_FOLLOW,
    DELEGATIONS_LIST,
    DELEGATIONS_CONTROL, ROLLBACK_LIST, ROLLBACK_DIFF, ROLLBACK_RESTORE, PROJECTS_LIST, PROJECTS_OPEN, PROJECTS_CREATE, PROJECTS_DELETE,
    PROJECTS_UPDATE, PROJECTS_ADD_FOLDER, PROJECTS_SET_ACTIVE,
    PROJECTS_COUNTS, PROJECTS_SESSIONS,
    SESSION_INFO, SESSION_CONTEXT_BREAKDOWN, SESSION_COMPRESS, SESSION_PRUNE, SESSION_FOLLOW, SESSION_UNFOLLOW,
    TURN_SEND, TURN_INTERRUPT, TURN_UNQUEUE, TURN_RESUME, TURN_RESPOND, TURN_LOCK_ANSWER,
    SETUP_RUNTIME_CHECK, MODELS_LIST, MODELS_PLAN, MODELS_SET_DEFAULT, MODELS_PRESET, MODELS_FALLBACKS,
    PETS_LIST, PETS_SELECT, PETS_READ, PETS_THUMB, PETS_STUDIO,
    CONFIG_GET, CONFIG_SET, CONFIG_SCHEMA, SECRETS_LIST, SECRETS_SET,
    METRICS_STATUS, METRICS_SET, METRICS_SLASH_COMMAND, METRICS_STARTUP,
    METRICS_FEATURE_USE, METRICS_FRICTION, METRICS_ONBOARDING, METRICS_LONG_FRAMES,
    PROVIDERS_ACCOUNTS, PROVIDERS_DISCONNECT, PROVIDERS_LOGIN, PROVIDERS_POLL, PROVIDERS_ANSWER,
    PROVIDERS_CANCEL, ENDPOINTS_PROBE, ENDPOINTS_LIST, ENDPOINTS_SAVE, ENDPOINTS_REMOVE, ENDPOINTS_ACTIVATE,
    USAGE_SUMMARY, LOGS_READ, GATEWAY_RESTART,
    DISPLAY_STATUS, DISPLAY_START, DISPLAY_STOP, DISPLAY_FRAME, DISPLAY_THUMBNAIL, DISPLAY_DETACH,
    DISPLAY_ACQUIRE, DISPLAY_RELEASE, DISPLAY_INPUT, DISPLAY_PASTE,
    BOTS_GET, BOTS_ACTIVITY, BOTS_OPEN, BOTS_DELIVERIES, BOT_RELAY_ROSTER, BOT_RELAY_DRAIN, BOT_RELAY_DELIVER,
    BOT_RELAY_REPLY, GROUPS_SEND, GROUPS_STOP, GROUPS_RESOLVE, GROUPS_LIST,
    GROUPS_CREATE, GROUPS_RENAME, GROUPS_LOG, GROUPS_DOWNLOAD, GROUPS_RETRY, GROUPS_DISCARD, GROUPS_APPROVE,
    GROUPS_UPLOAD, GROUPS_MEMBERS, GROUPS_SETTINGS, GROUPS_DISBAND, GROUPS_ROOM_LINK, GROUPS_PEER_INVITE,
    GROUPS_PEER_REVOKE,
    PROFILES_LIST, PROFILES_CREATE, PROFILES_DELETE, PROFILES_RENAME, PROFILES_ACTIVATE,
    PROFILES_UPDATE, PROFILES_AVATAR, PROFILES_DESCRIBE, PROFILES_GET_SOUL, PROFILES_SET_SOUL,
    PROFILES_EXPORT, PROFILES_IMPORT,
    SKILLS_SET_ENABLED, TOOLS_SET_ENABLED,
    SKILLS_SEARCH, SKILLS_CATALOG, SKILLS_PREVIEW, SKILLS_INSTALL, SKILLS_UNINSTALL,
    SKILLS_UPDATES, SKILLS_UPDATE,
    SKILLS_LIST, SKILLS_VIEW, SKILLS_EDIT, SKILLS_LOCK, SKILLS_ENABLE, TOOLS_LIST, TOOLS_ENABLE, MEMORY_GET, MEMORY_SET,
    MEMORY_STATUS,
    VAULT_LIST, VAULT_ADD, VAULT_UPDATE, VAULT_REMOVE, BROWSER_REAL_PROFILE, VAULT_SOURCES, VAULT_SOURCE_SET,
    VAULT_UNLOCK, VAULT_LOCK,
    BILLING_STATE, BILLING_CHARGE, BILLING_CHARGE_STATUS, BILLING_AUTO_RELOAD, BILLING_KEEP_GOING,
    SUBSCRIPTION_PREVIEW, SUBSCRIPTION_CHANGE, SUBSCRIPTION_RESUME, SUBSCRIPTION_UPGRADE,
    MEMORY_RESET, MAINTENANCE_RUN, CURATOR_STATUS, CURATOR_PAUSE, CURATOR_RUN,
    LEARNING_GRAPH, LEARNING_NODE, LEARNING_EDIT, LEARNING_DELETE,
    CRON_LIST, CRON_PROFILE, CRON_SAVE, CRON_DELETE, CRON_REMOVAL, CRON_RUN, CRON_TARGETS, CRON_HISTORY, CRON_CANCEL,
    CRON_BLUEPRINTS, CRON_INSTANTIATE,
    INBOX_LIST, INBOX_READ, GATEWAY_STATUS,
    MESSAGING_LIST, MESSAGING_UPDATE, TELEGRAM_START, TELEGRAM_POLL, TELEGRAM_APPLY, TELEGRAM_CANCEL,
    RELAY_LIST, RELAY_INVITE, RELAY_POLL, RELAY_UNLINK,
    PAIRING_LIST, PAIRING_APPROVE, PAIRING_REVOKE,
    KANBAN_BOARDS, KANBAN_CREATE_BOARD, KANBAN_UPDATE_BOARD, KANBAN_ARCHIVE_BOARD, KANBAN_EVENTS,
    KANBAN_BOARD, KANBAN_MOVE, KANBAN_OPTIONS, KANBAN_CREATE, KANBAN_DETAIL, KANBAN_EDIT, KANBAN_COMMENT, KANBAN_DELETE,
    KANBAN_LOG, KANBAN_RECLAIM, KANBAN_REASSIGN, KANBAN_ATTACH, KANBAN_DOWNLOAD,
    KANBAN_DETACH, KANBAN_ESTIMATE, KANBAN_DEPENDENCY, KANBAN_PLAN, KANBAN_EXPORT_BOARD, KANBAN_IMPORT_BOARD,
    FOLDERS_LIST, FOLDERS_CREATE,
    COMMANDS_LIST, COMMANDS_RUN, FILES_COMPLETE, FILES_LIST, FILES_BROWSE, FILES_PREVIEW, FILES_DOWNLOAD, FILES_RENAME,
    ATTACHMENTS_PUT, ATTACHMENTS_ADD_PATH, ATTACHMENTS_PREVIEW,
    VOICE_TRANSCRIBE, VOICE_SPEAK,
    VOICE_STREAM, VOICE_RENDER, VOICE_LIVE_STATUS, VOICE_LIVE_SESSION, VOICE_ELEVENLABS_VOICES, WAKE_CONTROL,
    CONNECTORS_LIST, CONNECTORS_CONNECT, CONNECTORS_STATUS, CONNECTORS_RENAME, CONNECTORS_REMOVE,
    CONNECTORS_TOOLS, CONNECTORS_POLICY,
    TERMINAL_BACKENDS, TERMINAL_BACKEND_SELECT,
    MCP_LIST, MCP_ADD, MCP_ENABLE, MCP_FILTER, MCP_REMOVE, MCP_PROBE, MCP_LOGIN, MCP_LOGIN_POLL, MCP_LOGIN_CANCEL,
    MCP_LOGIN_CALLBACK,
    MCP_LOGOUT, MCP_SET_KEY, MCP_STATUS,
    PLUGINS_LIST, PLUGINS_SEARCH, PLUGINS_ENABLE, PLUGINS_SETTINGS, PLUGINS_REMOVE, PLUGINS_INSPECT, PLUGINS_INSTALL,
    PLUGINS_PAGE, PLUGIN_CALL,
    LOCAL_MODELS_STATUS, LOCAL_MODELS_HARDWARE, LOCAL_MODELS_CATALOG, LOCAL_MODELS_JOBS, LOCAL_MODELS_JOB,
    LOCAL_MODELS_INSTALL_RUNTIME, LOCAL_MODELS_DOWNLOAD, LOCAL_MODELS_DOWNLOAD_BROWSED, LOCAL_MODELS_PAUSE,
    LOCAL_MODELS_RESUME, LOCAL_MODELS_DELETE, LOCAL_MODELS_QUICKSTART, LOCAL_MODELS_SERVER, LOCAL_MODELS_EJECT,
    LOCAL_MODELS_ACTIVATE, LOCAL_MODELS_SEARCH, LOCAL_MODELS_SEARCH_FILES, LOCAL_MODELS_SIDELOAD,
)
