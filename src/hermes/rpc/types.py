"""The values that cross the wire: ids, sessions, messages, prompts, settings records.

Every type is a frozen dataclass, a `Literal`, or a `NewType` over `str`; the method table
(`methods`) and the event union (`events`) are built from them, and the TypeScript package
`packages/wire` is generated from the same definitions. Field names are the JSON keys.

Identity is carried, never rebuilt from content: a message has one `MessageId` from the moment it
starts streaming to its stored row; a user message's id is the `RequestId` the client minted when
the user pressed Enter; a tool call has one `ToolCallId` from the model's request to its result.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal, NewType

from hermes.core.edits import FileEdit
from hermes.core.ids import SessionId as SessionId  # the kernel's brand is the wire's
from hermes.core.ids import TurnId as TurnId
from hermes.core.program import Program
from hermes.rpc.transport.codec import Json
from hermes.store.queries import Cursor as Cursor  # the store's page position is the wire's
from hermes.store.queries import IdentifierMatch, Span, TitleMatch
from hermes.store.queries import SearchRole as SearchRole  # declared once, in the store

MessageId = NewType("MessageId", str)
"""One transcript row, from its first streamed delta to its stored row."""
RequestId = NewType("RequestId", str)
"""Minted by the client for each user action that changes state (Enter, branch, run command).
The server stores it with the session; sending the same id again, at any delay, returns the first
answer and never runs the action twice."""
ToolCallId = NewType("ToolCallId", str)
PromptId = NewType("PromptId", str)
"""A question the agent asked the user (approval, clarify, secret) and is waiting on."""
AttachmentId = NewType("AttachmentId", str)
Epoch = NewType("Epoch", str)
"""The identity of one server process. Event sequence numbers count within an epoch."""
CronJobId = NewType("CronJobId", str)
NoticeId = NewType("NoticeId", str)

type Role = Literal["user", "assistant", "tool", "system"]
type BusyMode = Literal["queue", "steer", "interrupt"]
"""What a send does while a turn runs: wait for it, join it at its next tool boundary, or stop it
and run next."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolLabel:
    """What a tool line names instead of a bare tool name (`hermes.tools.preview.ToolLabel`)."""

    kind: Literal["tool", "mcp", "connector"]
    app: str
    action: str
    emoji: str
    text: str
    """`app · action`, or `app` alone."""
    name: str
    preview: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class Usage:
    input_tokens: int = 0
    """Prompt tokens neither read from nor written to the provider's cache (`main`'s session input)."""
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    api_calls: int = 0
    cost_usd: float | None = None
    context_tokens: int = 0
    """Current context occupancy. A completed turn uses the agent's reading including reply and
    tool rows. While running, the newest request's prompt count. Zero before the first reading."""
    prompt_tokens: int = 0
    """The newest model request's whole prompt as the provider counted it (`main`'s `last_prompt_tokens`, what a
    chat's footer shows as context used). Zero before the first request."""
    model_seconds: float = 0.0
    """Seconds the model calls took, request to last streamed token, summed: with `api_calls` the
    average latency, with `output_tokens` the tokens per second a status line shows."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelChoice:
    provider: str
    model: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Session:
    """A conversation as the session list and its header show it."""

    id: SessionId
    title: str | None
    source: str
    """Where it started: "cli", "tui", "desktop", "telegram", "cron", ..."""
    model: str | None
    provider: str | None
    started_at: float
    last_active_at: float
    message_count: int
    preview: str
    """The start of the first user message, for a list row without a title."""
    pinned: bool = False
    archived: bool = False
    unread: bool = False
    project: str | None = None
    """A manually assigned project id, empty for an explicit detach, null for automatic folder matching."""
    parent: SessionId | None = None
    """The session this one was branched from."""
    title_source: str | None = None
    """How the current title was assigned. An explicit user title takes precedence over a branch preview."""
    first_branch_message: str | None = None
    """Start of the first visible user prompt after the copied history, if this is a branch."""
    cwd: str | None = None
    usage: Usage = field(default_factory=Usage)
    ended: bool = False
    system_prompt_chars: int | None = None
    """Length of the system prompt the conversation is sent; null until its first message stores it."""
    reasoning: str | None = None
    """Reasoning effort pinned to this conversation's model and provider. Null follows the profile."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolGroup:
    toolset: str
    """The toolset a tool comes from ("file", "web", "browser-use"); "other" for the tool-search bridge
    (`tool_search`, `tool_describe`, `tool_call`) and tools outside every toolset."""
    tools: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionInfo:
    """What a conversation runs with besides its messages: the model and the tools it is sent."""

    session: SessionId
    model: str
    provider: str
    tools: tuple[ToolGroup, ...]
    """The tools[] the model is sent, grouped by toolset, groups in the order their first tool is sent."""
    context_window: int
    """Tokens the model reads at most (configured `model.context_length`, else what is known of it)."""
    cwd: str
    reasoning: str | None = None
    """The route's reasoning setting, including defaults. "none" means disabled."""
    reasoning_levels: tuple[str, ...] = ()
    """Effort choices for this route. An empty list means no supported override."""


# Message parts. A stored row maps to one message; its parts keep the order the model gave them.


@dataclass(frozen=True, slots=True, kw_only=True)
class TextPart:
    kind: Literal["text"] = "text"
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ReasoningPart:
    kind: Literal["reasoning"] = "reasoning"
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolCallPart:
    kind: Literal["tool_call"] = "tool_call"
    call: ToolCallId
    name: str
    arguments: str
    """The arguments as the model sent them (a JSON object in text)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolResultPart:
    kind: Literal["tool_result"] = "tool_result"
    call: ToolCallId
    name: str
    content: str
    is_error: bool = False
    end: ToolEnd | None = None
    """The live tool.finished outcome. Older rows may have no recorded outcome."""
    edits: tuple[FileEdit, ...] = ()
    ending: ToolEnding | None = None
    """How the call ended as its row recorded it: `end` again, why a refused call did not run and how long it ran,
    as `tool.finished` said them live (None for older rows)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolEnding:
    end: ToolEnd
    refused_by: RefusedBy | None = None
    """Why a `refused` call did not run (None for every other end)."""
    duration_s: float | None = None
    """How long the call ran (approval included); None when it never ran."""


@dataclass(frozen=True, slots=True, kw_only=True)
class AttachmentPart:
    kind: Literal["attachment"] = "attachment"
    attachment: AttachmentId
    name: str
    mime: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ProgramPart:
    """After an `execute_code` row's `tool_result` in code mode: the program's calls as its last `program.changed`
    showed them, so a session opened later draws them under the call. The model never sees them."""

    kind: Literal["program"] = "program"
    program: Program


type Part = TextPart | ReasoningPart | ToolCallPart | ToolResultPart | AttachmentPart | ProgramPart


@dataclass(frozen=True, slots=True, kw_only=True)
class Message:
    """One stored transcript row. Assistant rows hold reasoning, text and tool calls; each tool
    result is its own `tool` row whose `ToolResultPart.call` names the call it answers."""

    id: MessageId
    role: Role
    parts: tuple[Part, ...]
    created_at: float
    display_kind: str | None = None
    """How the row is shown when it is not an ordinary message, as stored: `failed_turn` (the notice
    a turn that got no answer leaves; the turn's end already said it live, so draw it from pages),
    `steer` (text the user sent into a running turn), `auto_continue`, `hidden`; None otherwise."""
    widget: str | None = None
    """Source file of a confirmed widget turn. Clients can show its prompt on demand."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Attachment:
    id: AttachmentId
    name: str
    mime: str
    size: int


# Questions the agent asks the user mid-turn. They arrive as `prompt.opened` events and are
# answered with `turn.respond`; `prompt.closed` retires them, whoever answered.


@dataclass(frozen=True, slots=True, kw_only=True)
class ApprovalPrompt:
    """A tool call that needs the user's permission (a dangerous command, a write outside the
    workspace)."""

    kind: Literal["approval"] = "approval"
    id: PromptId
    turn: TurnId
    call: ToolCallId | None
    title: str
    detail: str
    """What will run, e.g. the command line."""
    choices: tuple[ApprovalDecision, ...] = ("once", "session", "always", "deny")
    expires_at: float | None = None
    """When it closes unanswered as `expired` (Unix seconds; `approvals.timeout` after it opened). None: no limit."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ClarifyQuestion:
    id: str
    """The key its answer comes back under (`q0`, `q1`, ...)."""
    question: str
    choices: tuple[str, ...] = ()
    """Suggested answers, best first; the user may also type a free answer. Empty: free text only."""
    multi_select: bool = False
    """The user may pick several choices."""


type ClarifyValue = str | tuple[str, ...] | None
"""One question's answer: a choice or free text (several for a multi-select question); null skips it."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ClarifyPrompt:
    """One to five questions asked together: answered together with a `ClarifyAnswer`, or one at a time with
    `turn.lock_answer` (`main`'s clarify.lock), the last lock closing it."""

    kind: Literal["clarify"] = "clarify"
    id: PromptId
    turn: TurnId
    call: ToolCallId | None = None
    questions: tuple[ClarifyQuestion, ...]
    expires_at: float | None = None
    """When nobody has answered by then (`agent.clarify_timeout`), it expires and the model reads `timed_out`."""
    locked: Mapping[str, ClarifyValue] = field(default_factory=dict)
    """The answers given one at a time so far, by question id (`prompt.progress` adds each). They stand however the
    prompt closes: a stop or an expiry tells the model these and `cancelled` or `timed_out` for the rest."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SecretPrompt:
    """The agent needs a credential (an API key, a sudo password) that is never written to the
    transcript."""

    kind: Literal["secret"] = "secret"
    id: PromptId
    turn: TurnId
    call: ToolCallId | None = None
    name: str
    description: str


type Prompt = ApprovalPrompt | ClarifyPrompt | SecretPrompt

type ApprovalDecision = Literal["once", "session", "always", "deny"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ApprovalAnswer:
    kind: Literal["approval"] = "approval"
    decision: ApprovalDecision
    reason: str | None = None
    """With a deny: the person's words for why (a chat's `/deny <reason>`), relayed to the agent."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ClarifyAnswer:
    kind: Literal["clarify"] = "clarify"
    answers: Mapping[str, ClarifyValue]
    """By question id: a choice or free text (several for a multi-select question); null skips
    the question; a missing id leaves it unanswered. Laid over the answers locked one at a time."""


@dataclass(frozen=True, slots=True, kw_only=True)
class SecretAnswer:
    kind: Literal["secret"] = "secret"
    value: str | None = field(repr=False)
    """None declines."""


type Answer = ApprovalAnswer | ClarifyAnswer | SecretAnswer


# Live state of a session: what a client that just followed it needs to draw the turn in flight.


type ToolStatus = Literal["running", "done", "error"]
type ToolEnd = Literal["succeeded", "failed", "refused", "not_run", "interrupted"]
"""How a tool call ended (the tools' `Status`, as the wire says it): it ran and returned; it ran and failed; it was
refused before running (bad arguments, no such tool, denied); it never started (the turn was stopped first); it was
running when the turn was stopped, and its result is lost."""
type RefusedBy = Literal["person", "expired", "withdrawn", "policy", "hard_block", "hook", "arguments", "unknown_tool"]
"""Why a `refused` call did not run: who denied it (the tools' `DeniedBy`: the person asked, nobody answered in time,
the question was withdrawn, a policy or rule, a command never allowed, a plugin or shell hook), or the call itself
(its arguments were invalid; no such tool)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class LiveTool:
    call: ToolCallId
    message: MessageId
    """The assistant message that made the call."""
    name: str
    arguments: str
    status: ToolStatus
    progress: str = ""
    """The latest progress line the tool reported."""
    end: ToolEnd | None = None
    """How it ended, once it has (`status` says done or error; this says which kind)."""
    preview: str | None = None
    labels: tuple[ToolLabel, ...] = ()
    started_at: float
    """When the call started (Unix seconds, the server's clock), so a client that joins mid-call
    shows how long it has run."""


@dataclass(frozen=True, slots=True, kw_only=True)
class LiveMessage:
    """An assistant message still streaming: its text and reasoning so far."""

    id: MessageId
    text: str = ""
    reasoning: str = ""


type TurnPhase = Literal["requesting", "tools", "compressing"]


@dataclass(frozen=True, slots=True, kw_only=True)
class LiveTurn:
    id: TurnId
    request: RequestId
    started_at: float
    phase: TurnPhase
    messages: tuple[LiveMessage, ...] = ()
    """The turn's assistant messages not yet stored, in order."""
    tools: tuple[LiveTool, ...] = ()
    """The turn's tool calls so far, finished ones included."""
    stopping: bool = False
    """An interrupt was accepted and the turn is winding down."""


@dataclass(frozen=True, slots=True, kw_only=True)
class QueuedInput:
    request: RequestId
    text: str
    mode: BusyMode
    attachments: tuple[Attachment, ...] = ()
    held: bool = False
    """A person's Stop holds it: it waits until `turn.resume` (or is removed); later input runs before it."""


@dataclass(frozen=True, slots=True, kw_only=True)
class LostInput:
    """A person's input whose turn a dead process lost mid-way (harness 34): what it did is unknown (its row may be
    stored, a reply may have been cut), and it never runs again by itself. `turn.unqueue` acknowledges it; sending
    its words again as a new request runs them (`main`'s `unknown` admission, `prompt.resolve_unknown`)."""

    request: RequestId
    text: str
    attachments: tuple[Attachment, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class LiveState:
    """Everything about a session that is not in its stored transcript."""

    session: SessionId
    turn: LiveTurn | None
    """The running turn, or None when the session is idle."""
    queue: tuple[QueuedInput, ...] = ()
    """Inputs waiting for the next turn, in the order they will run."""
    held: bool = False
    """Some queued inputs are held by a person's Stop (each says so: `QueuedInput.held`)."""
    lost: tuple[LostInput, ...] = ()
    """Inputs whose turn a dead process lost, oldest first, until each is acknowledged (`turn.unqueue`)."""
    prompts: tuple[Prompt, ...] = ()
    """Questions waiting for an answer."""
    last_message: MessageId | None = None
    """The newest stored message; transcript pages up to it are complete."""


# Settings records.


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelEntry:
    id: str
    name: str
    context_length: int | None = None
    reasoning_levels: tuple[str, ...] = ()
    """Reasoning efforts the provider accepts for this model, in picker order."""


type CredentialState = Literal["ready", "refresh_due", "cooling", "sign_in_again", "missing"]
"""The model layer's `hermes.model.views.CredentialState` as the wire says it (the values are held equal by
`tests/property/test_rpc_contract.py`; the wire does not import the model layer, 60 ms): a turn would send it as it
is; an OAuth login the next turn refreshes first; every key is benched until `until`; the login is spent or revoked
(sign in again); nothing set."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Credential:
    state: CredentialState
    until: float | None = None
    """`cooling`: when the first key is usable again (Unix seconds)."""
    source: str = ""
    """Where it comes from: `env:<VAR>`, `pool:<row id>`, `providers.<id>`; "" when missing or unknown."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderEntry:
    id: str
    name: str
    configured: bool
    """Credentials for it are present."""
    auth_type: str = ""
    """How this provider connects. Empty for a user-defined route."""
    key_env: str = ""
    """Its primary API-key variable name, if any. Never the value."""
    aliases: tuple[str, ...] = ()
    models: tuple[ModelEntry, ...] = ()
    credential: Credential | None = None
    """Its credential's state (a provider of the model layer's catalogue); None for a named endpoint of the user's."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ConfigField:
    key: str
    """Dotted path, e.g. "display.streaming"."""
    type: Literal["string", "integer", "number", "boolean", "list", "mapping", "any"]
    default: Json
    secret: bool = False
    """Stored in `.env`, never in config.yaml; its value is never sent to a client."""
    description: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class SecretEntry:
    name: str
    present: bool
    hint: str = ""
    """The last four characters, when present."""


@dataclass(frozen=True, slots=True, kw_only=True)
class AgentSection:
    id: str
    name: str
    """Older assignments can lack a name. An empty id and name clear the assignment."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Profile:
    name: str
    path: str
    active: bool
    """The profile new commands use (the sticky default)."""
    model: str | None = None
    display_name: str | None = None
    """What to call it: its Bot Mode title (`profile.yaml` `ui_meta.hermes-bots.title`), else `display_name` (main's
    friendly-name order, `bots/roster_probe._display_name`); None: the client names it (`Hermes` for default)."""
    description: str | None = None
    """Its role in a sentence or two (`profile.yaml` `description`)."""
    section: AgentSection | None = None
    color: str | None = None
    shape: str | None = None
    avatar_revision: str | None = None
    """Current photo file token. None when this agent uses artwork."""
    pinned: bool = False
    screen_auto_open: bool = False
    groups: tuple[str, ...] = ()
    revision: int = 0
    """Version required for edits to this profile's hermes-bots metadata."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Skill:
    name: str
    category: str
    description: str
    enabled: bool
    source: Literal["bundled", "user", "hub", "plugin", "external"] = "user"
    available: bool = True
    """Offered on this machine: its platforms, environment and required apps allow it (the agent is
    never offered one that is not, enabled or not)."""
    command: str | None = None
    """The /command to invoke, including its slash, when available."""
    usage: int | None = 0
    """Observed uses, views and patches. None if the usage sidecar cannot be read."""
    locked: bool = False
    essential: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class Toolset:
    name: str
    description: str
    enabled: bool
    tools: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class CronJob:
    id: CronJobId
    name: str
    schedule: str
    """A cron expression or an interval such as "every 30m"."""
    prompt: str
    enabled: bool
    next_run_at: float | None = None
    last_run_at: float | None = None
    last_status: Literal["ok", "error", "running"] | None = None
    deliver: str = "local"
    """Where results go: "local", "origin", or a platform name."""


@dataclass(frozen=True, slots=True, kw_only=True)
class KanbanTask:
    id: str
    title: str
    status: str
    body: str = ""
    assignee: str | None = None
    updated_at: float | None = None
    tenant: str | None = None
    priority: int = 0
    created_at: int | None = None
    created_by: str | None = None
    started_at: int | None = None
    last_heartbeat_at: int | None = None
    scheduled_until: int | None = None
    worker_pid: int | None = None
    run: int | None = None
    consecutive_failures: int = 0
    last_failure_error: str | None = None
    block_kind: str | None = None
    block_recurrences: int = 0
    goal: bool = False
    model: str | None = None
    comments: int = 0
    parents: int = 0
    children: int = 0
    finished_children: int = 0
    files: int = 0
    latest_summary: str | None = None
    diagnostic: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class PlatformStatus:
    name: str
    """"telegram", "discord", "slack", ..."""
    state: Literal["connected", "connecting", "disconnected", "error", "disabled"]
    detail: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class Command:
    """A slash command as the composer completes it."""

    name: str
    description: str
    aliases: tuple[str, ...] = ()
    args: str = ""
    """Argument hint, e.g. "[name]"."""
    category: str = ""
    runs: Literal["server", "client"] = "server"
    """"client" commands are drawn by the client itself (e.g. /clear-screen); the rest go to
    `commands.run`."""
    shared: bool = True
    """Offered on every surface, messaging included; false for the terminal's own commands (a
    palette lists the shared ones first when browsing, as `main` does)."""




@dataclass(frozen=True, slots=True, kw_only=True)
class MessageMatch:
    """The query's text matched messages of the conversation; this is the newest of them."""

    kind: Literal["message"] = "message"
    snippet: str
    """One line around the match."""
    ranges: tuple[Span, ...]
    """The matched characters of `snippet` as [start, end) offsets: draw these highlighted."""
    message: MessageId | None
    """Open the transcript here; null for a row stored before messages had ids."""
    role: SearchRole
    at: float
    hits: int
    """How many messages of the conversation matched."""


type SearchMatch = MessageMatch | TitleMatch | IdentifierMatch


@dataclass(frozen=True, slots=True, kw_only=True)
class ConversationHit:
    """One row of `sessions.query`: a conversation, why it matched, and whether a turn runs in it now."""

    session: Session
    match: SearchMatch | None = None
    """Null when the query had no text."""
    live: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchHit:
    session: Session
    message: MessageId
    role: SearchRole
    snippet: str
    """Matched text with the hit wrapped in `>>>` and `<<<`."""
    at: float

