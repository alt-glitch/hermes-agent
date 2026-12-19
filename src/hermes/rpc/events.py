"""What the server pushes: one event union, delivered in `EventFrame`s.

Each frame belongs to one stream: a session (`session` set) or the server itself (`session` null,
for list and settings changes). Within a stream and an `epoch` (one server process), `seq` counts
1, 2, 3, ... with no gap: the server stamps it, records the event in the stream's replay log and
hands it to every follower's socket in one locked step, so the wire order is the seq order.

A client keeps `(epoch, seq)` per stream. After a reconnect it calls `session.follow` with that
cursor and receives exactly the frames after it, in order; if the server cannot replay from there
(another epoch, or the log was trimmed), the first frame is a `reset` carrying the whole live
state, and the client replaces what it held. A frame with `seq <= cursor` is a duplicate and is
dropped.

Text deltas carry their character offset within the message, so a delta is applied by position:
applying one twice, or after the stored message, changes nothing.
"""

from dataclasses import dataclass, field
from typing import Literal

from hermes.core.background import OutputChunk, Process
from hermes.core.delegation import Delegation
from hermes.core.program import Program
from hermes.model.errors import Reason
from hermes.rpc.transport.codec import Json
from hermes.rpc.types import (
    ClarifyValue,
    Epoch,
    LiveState,
    LostInput,
    Message,
    MessageId,
    NoticeId,
    Prompt,
    PromptId,
    QueuedInput,
    RefusedBy,
    RequestId,
    Session,
    SessionId,
    ToolCallId,
    ToolEnd,
    ToolLabel,
    TurnId,
    TurnPhase,
    Usage,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class Reset:
    """Replace everything held for this stream. For a session stream `state` is its live state;
    the stored transcript is read with `sessions.messages` and merged by message id."""

    kind: Literal["reset"] = "reset"
    state: LiveState | None


@dataclass(frozen=True, slots=True, kw_only=True)
class TurnStarted:
    """A turn began. `message` is the user's message as stored; its id is the request id the
    client sent, so the optimistic row the client drew is replaced, never duplicated."""

    kind: Literal["turn.started"] = "turn.started"
    turn: TurnId
    request: RequestId
    message: Message


@dataclass(frozen=True, slots=True, kw_only=True)
class MessageStarted:
    """The model began an assistant message; its deltas and its stored row carry this id."""

    kind: Literal["message.started"] = "message.started"
    turn: TurnId
    message: MessageId


@dataclass(frozen=True, slots=True, kw_only=True)
class TextDelta:
    kind: Literal["text.delta"] = "text.delta"
    message: MessageId
    offset: int
    """Characters of this message's text before `text`."""
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ReasoningDelta:
    kind: Literal["reasoning.delta"] = "reasoning.delta"
    message: MessageId
    offset: int
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolStarted:
    kind: Literal["tool.started"] = "tool.started"
    turn: TurnId
    message: MessageId
    """The assistant message that made the call."""
    call: ToolCallId
    name: str
    arguments: str
    preview: str | None = None
    """The few words beside the tool's name (the command, the file, the query; at most 80
    characters), in `main`'s wording; None when there is nothing to show."""
    labels: tuple[ToolLabel, ...] = ()
    """What the line names instead of the bare tool name: one per bridged call, MCP or connector
    tool (`GitHub · create issue`); empty for a stock tool called directly."""
    started_at: float
    """When the call started (Unix seconds, the server's clock): a row shows how long it has run.
    A stored call's duration is its `tool` row's `created_at` minus its assistant row's."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolProgress:
    kind: Literal["tool.progress"] = "tool.progress"
    call: ToolCallId
    text: str
    """The latest progress line; it replaces the previous one."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolFinished:
    kind: Literal["tool.finished"] = "tool.finished"
    call: ToolCallId
    is_error: bool
    result: MessageId
    """The stored `tool` row holding the result (sent in `message.committed`)."""
    end: ToolEnd = "succeeded"
    """How it ended (`is_error` is true for every end but `succeeded`)."""
    duration_s: float | None = None
    """How long it ran (server clock), on every end; None when the server did not see it start."""
    refused_by: RefusedBy | None = None
    """Why a `refused` call did not run (None for every other end)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class MessageCommitted:
    """A message is stored. It supersedes whatever was drawn for its id from deltas."""

    kind: Literal["message.committed"] = "message.committed"
    message: Message
    turn: TurnId | None = None
    """The turn that wrote it; null for a row stored outside a turn (a branch copy, an import)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class TurnPhaseChanged:
    kind: Literal["turn.phase"] = "turn.phase"
    turn: TurnId
    phase: TurnPhase


@dataclass(frozen=True, slots=True, kw_only=True)
class TurnStopping:
    """An interrupt was accepted; the turn is winding down and its `turn.finished` follows."""

    kind: Literal["turn.stopping"] = "turn.stopping"
    turn: TurnId


@dataclass(frozen=True, slots=True, kw_only=True)
class PromptOpened:
    kind: Literal["prompt.opened"] = "prompt.opened"
    prompt: Prompt


@dataclass(frozen=True, slots=True, kw_only=True)
class PromptProgress:
    """One question of an open clarify prompt was answered on its own (`turn.lock_answer`): the answer stands
    however the prompt closes. Every client shows it answered (`ClarifyPrompt.locked`)."""

    kind: Literal["prompt.progress"] = "prompt.progress"
    prompt: PromptId
    question: str
    answer: ClarifyValue


@dataclass(frozen=True, slots=True, kw_only=True)
class PromptClosed:
    """The question is settled: answered (by any client), withdrawn (the turn ended or was
    stopped) or expired (nobody answered in time: an approval's `expires_at`). Its card goes away
    and never comes back."""

    kind: Literal["prompt.closed"] = "prompt.closed"
    prompt: PromptId
    outcome: Literal["answered", "withdrawn", "expired"]
    reason: WithdrawReason | None = None
    """Why a withdrawn question went away: its turn ended or was stopped (`turn_ended`); the asking tool stopped
    waiting (`cancelled`), gave up waiting (`timed_out`) or could not reach anyone (`undelivered`); or an answer came
    after it had closed (`late`). None when answered or expired."""


type WithdrawReason = Literal["turn_ended", "cancelled", "timed_out", "undelivered", "late"]


type TurnOutcome = Literal["answered", "interrupted", "failed", "budget", "truncated"]
type StoppedBy = Literal["nobody", "user", "gateway_shutdown", "cron_run_stopped", "runtime_limit", "kanban_claim_ended",
                         "kanban_claim_lost", "kanban_lease_check_failed", "profile_changed", "session_closed", "stale",
                         "timed_out", "review_cancelled"]
"""Who stopped a turn: `nobody` (it was not stopped), a person (`user`: Stop, Esc, /stop, a message sent to cut in) or
the system that did (`hermes.model.cancel.StopIssuer`; main's `interrupted_by_system(<issuer>)`, #112647)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelFailed:
    """The model call failed past every retry, fallback and repair the model layer tries: `reason` says what to
    offer (sign in for `auth`, wait `retry_after` for `rate_limit`, compress for `context_overflow`...)."""

    kind: Literal["model"] = "model"
    reason: Reason
    message: str
    """The provider's own words, one line (empty when it gave none)."""
    provider: str
    model: str
    status: int | None
    """The HTTP status of the last refusal; None for a failure without one (a timeout, a dropped stream)."""
    retry_after: float | None
    """Seconds the provider asked to wait (`Retry-After`), when it said."""
    attempts: int


@dataclass(frozen=True, slots=True, kw_only=True)
class InputUnavailable:
    """The turn did not start: what it was sent with is gone or will not fit. `input` names it: an attached file
    changed or is missing, the skill it invokes changed or cannot be verified, the workspace files it references are
    too large for the context window."""

    kind: Literal["input"] = "input"
    input: Literal["attachment", "skill", "context"]
    message: str


@dataclass(frozen=True, slots=True, kw_only=True)
class TurnCrashed:
    """The server failed while running the turn (a bug, not the model): `message` is the error's text."""

    kind: Literal["crashed"] = "crashed"
    message: str


type TurnError = ModelFailed | InputUnavailable | TurnCrashed


@dataclass(frozen=True, slots=True, kw_only=True)
class TurnFinished:
    kind: Literal["turn.finished"] = "turn.finished"
    turn: TurnId
    request: RequestId
    """The admitted request, including failures before the first message was stored."""
    outcome: TurnOutcome
    error: str | None = None
    """What the user is told, in `main`'s words (a failure's notice; a budget or a cut reply's note)."""
    usage: Usage = field(default_factory=Usage)
    failure: TurnError | None = None
    """Why a `failed` turn failed, as a value: a surface offers the action by its kind; None for every other
    outcome."""
    stopped_by: StoppedBy = "nobody"
    """Who stopped an `interrupted` turn, so a surface never reports a shutdown or a watchdog as the person's Stop;
    `nobody` for every other outcome."""
    withheld: bool = False
    """A plugin's policy refused the message before the model saw it: the reply is the policy's words, so a surface
    neither speaks it nor listens again for an answer to it (`main`'s chat: a veto never reaches speech)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class QueueChanged:
    kind: Literal["queue.changed"] = "queue.changed"
    queue: tuple[QueuedInput, ...]
    held: bool = False
    """Some queued inputs are held by a person's Stop (each says so: `QueuedInput.held`)."""
    lost: tuple[LostInput, ...] = ()
    """Inputs whose turn a dead process lost, not yet acknowledged (`LiveState.lost`)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionUpdated:
    """The session's header changed: title, model, usage, pin, archive."""

    kind: Literal["session.updated"] = "session.updated"
    session: Session


@dataclass(frozen=True, slots=True, kw_only=True)
class Notice:
    kind: Literal["notice"] = "notice"
    id: NoticeId
    """Unique per notice: key it by this, not by its text."""
    level: Literal["info", "warning", "error"]
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ProcessChanged:
    """A background process of this session started, ended (exactly once: `Exited`, `Signalled` or `Lost`), or
    matched a watch pattern: the whole value each time, so a client that missed one loses nothing."""

    kind: Literal["process.changed"] = "process.changed"
    process: Process


@dataclass(frozen=True, slots=True, kw_only=True)
class ProcessOutput:
    """What a running background process of this session printed, redacted, at most twice a second per process and
    in whole lines; the last one at its end has `done`. Place it by `offset` (characters printed): one that starts
    past what a client holds means it missed some (it then reads `processes.follow` from its own offset); one that
    starts before is a repeat. Sent from the moment a client follows the session: earlier output is
    `processes.follow`'s to read."""

    kind: Literal["process.output"] = "process.output"
    chunk: OutputChunk


@dataclass(frozen=True, slots=True, kw_only=True)
class DelegationChanged:
    """A delegation this session made (`delegate_task`) changed: a child started, began a tool, or ended (exactly
    once: `succeeded`, `failed`, `interrupted` or `timed_out`). The whole tree each time; a child that delegates
    has its own value, whose `parent` is the child's session."""

    kind: Literal["delegation.changed"] = "delegation.changed"
    delegation: Delegation


@dataclass(frozen=True, slots=True, kw_only=True)
class ProgramChanged:
    """A code-mode program (an `execute_code` call with `code_execution.code_mode` on) changed: one of its tool calls
    started or ended, or the program ended (exactly once: `succeeded`, `failed` or `interrupted`). The whole value
    each time; a surface draws it under the `execute_code` call it names."""

    kind: Literal["program.changed"] = "program.changed"
    program: Program


@dataclass(frozen=True, slots=True, kw_only=True)
class HistoryRewound:
    """The end of the stored transcript was taken back (`sessions.rewind`, `/undo`, `/retry`): the
    messages in `removed` left the conversation; `last_message` is now the newest stored one."""

    kind: Literal["history.rewound"] = "history.rewound"
    removed: tuple[MessageId, ...]
    last_message: MessageId | None


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionsChanged:
    """Server stream: a session was created, changed or deleted; refresh list rows for it."""

    kind: Literal["sessions.changed"] = "sessions.changed"
    session: SessionId
    change: Literal["created", "updated", "deleted"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ConfigChanged:
    """Server stream: config keys changed (by any client or by a file edit)."""

    kind: Literal["config.changed"] = "config.changed"
    keys: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class PluginEvent:
    """An event a plugin sent to the clients showing this session (`plugin.emit`); `event` is one its
    manifest declares, `payload` is the plugin's own JSON. Clients that do not know the plugin ignore it."""

    kind: Literal["plugin.event"] = "plugin.event"
    plugin: str
    event: str
    payload: Json


@dataclass(frozen=True, slots=True, kw_only=True)
class RelayPending:
    """Server stream: an agent of this profile queued a message for an agent on another connection; the desktop
    drains this profile's relay outbox now (main's `bot_relay.outbox.pending`, #93091) instead of at its next poll."""

    kind: Literal["bot_relay.outbox.pending"] = "bot_relay.outbox.pending"


type Event = (
    Reset | TurnStarted | MessageStarted | TextDelta | ReasoningDelta | ToolStarted | ToolProgress
    | ToolFinished | MessageCommitted | TurnPhaseChanged | TurnStopping | PromptOpened | PromptProgress | PromptClosed
    | TurnFinished | QueueChanged | SessionUpdated | Notice | HistoryRewound | SessionsChanged | ConfigChanged
    | PluginEvent | ProcessChanged | ProcessOutput | DelegationChanged | ProgramChanged | RelayPending
)

TURN_EVENTS = (TurnStarted, MessageStarted, TextDelta, ReasoningDelta, ToolStarted, ToolProgress, ToolFinished,
               MessageCommitted, TurnPhaseChanged, TurnStopping, PromptOpened, PromptProgress, PromptClosed,
               TurnFinished, QueueChanged, SessionUpdated, Notice)


@dataclass(frozen=True, slots=True, kw_only=True)
class EventFrame:
    """The params of every `event` notification."""

    session: SessionId | None
    """The stream: a session, or null for the server stream."""
    epoch: Epoch
    seq: int
    event: Event
