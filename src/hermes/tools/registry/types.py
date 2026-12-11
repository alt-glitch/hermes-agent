"""The tool layer's data: a tool is a `ToolSpec` row, a call is a `ToolCall`, and a handler is a
plain function `handler(args, ctx) -> str` that the registry imports on its first call.

Stdlib only, so building `tools[]` imports no handler module.
"""

import enum
import importlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol, assert_never

if TYPE_CHECKING:
    from hermes.core.background import Process, ProcId
    from hermes.core.config.store import Config
    from hermes.core.home import Home
    from hermes.model import Cancel
    from hermes.tools.knowledge.skills.plugin_skills import PluginSkill
    from hermes.tools.mcp.hub import Hub
    from hermes.tools.questions.types import Asker

def _cancel() -> Cancel:
    # The model layer costs ~80 ms to import; a ToolContext is made long after start-up, the module is read at it.
    from hermes.model import Cancel

    return Cancel()


# "package.module:function", imported on first use; plugins and MCP pass a callable instead.
Ref = str | Callable[..., Any]


def resolve_ref(ref: Ref) -> Callable[..., Any]:
    if callable(ref):
        return ref
    module, _, name = ref.partition(":")
    return getattr(importlib.import_module(module), name)


class Provisioner(Protocol):
    """Optional packages ("extras") the tools may use. `pm`'s `Extras` has this shape."""

    def available(self, name: str) -> bool:
        """The extra is installed and importable now. Cheap and side-effect free."""
        ...

    def supported(self, name: str) -> bool:
        """The extra can be installed on this machine (its platform gate admits it)."""
        ...

    def ensure(self, name: str) -> None:
        """Install the extra now if it is missing; raises with the reason when it cannot."""
        ...


class ProvisioningUnavailable(Exception):
    """Installing packages needs `pm`, which this build does not have yet."""


@dataclass(frozen=True, slots=True)
class NoProvisioner:
    """The answers while `pm` is not wired in: no extra is installed, every extra counts as
    installable on this machine (no platform gate is known, which is `pm`'s own reading of a
    missing gate), and installing fails with a plain message."""

    def available(self, name: str) -> bool:
        return False

    def supported(self, name: str) -> bool:
        return True

    def ensure(self, name: str) -> None:
        raise ProvisioningUnavailable(f"cannot install {name}: package provisioning is not in this build yet")


class ToolHooks(Protocol):
    """Code that runs around every tool call (plugin `tool.before` / `tool.after` hooks)."""

    def before(self, session_id: str, call_id: str, name: str, args: Mapping[str, Any]) -> tuple[Any, str]:
        """(arguments to run with instead, or None; a reason to block the call, or "")."""
        ...

    def after(self, session_id: str, call_id: str, name: str, args: Mapping[str, Any], result: str, status: str,
              duration_ms: int) -> str | None:
        """A replacement for the result the model sees, or None."""
        ...


@dataclass(frozen=True, slots=True)
class SurfaceContext:
    """What a surface build may look at. Parsed once by the caller; renders and availability
    predicates read only this (no environment, no config file, no network)."""

    platform: str                      # "cli", "telegram", ...
    model: str
    provider: str
    oneshot: bool                      # no later-result consumer (one-shot CLI, cron)
    config: Config
    environ: Mapping[str, str]
    enabled_toolsets: tuple[str, ...] | None = None   # None = the platform's default toolset
    disabled_toolsets: tuple[str, ...] = ()
    packages: Provisioner = NoProvisioner()
    assume_available: bool = False     # inspection only: every availability check passes
    mcp: Hub | None = None             # the profile's MCP servers; None offers no MCP tools
    plugin_specs: tuple[ToolSpec, ...] = ()   # enabled plugins' tools (`hermes.plugins`), on unless disabled
    # Model providers served by plugin code (no key or endpoint to look for): a side task can always reach one.
    plugin_providers: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """One tool. `schema` is `{"name", "description", "parameters"}` in wire key order.

    - `handler`: where the implementation lives; None while no lead has ported it yet (the call
      is answered with a "not available in this build" error, never silently dropped).
    - `available(ctx) -> bool`: cheap (env, config, `which`); None means always.
    - `render(schema, ctx) -> schema | None`: the per-surface schema; None drops the tool.
    - `deferred`: listed in the `tool_search` catalog instead of `tools[]`.
    - `parallel_safe`: may run concurrently with the other calls of the same round.
    - `guard`: names what the approval gate must clear before the handler runs (a command line,
      a script); None means the tool needs no consent.
    """

    name: str
    toolset: str
    schema: Mapping[str, Any]
    handler: Ref | None = None
    available: Ref | None = None
    render: Ref | None = None
    deferred: bool = False
    parallel_safe: bool = False
    max_result_chars: int | None = None
    guard: Ref | None = None           # guard(args, ctx) -> approval Request | None: what needs consent


class Status(enum.Enum):
    """How a call ended. The transcript picks the wire shape and the synthetic wording from it."""

    OK = "ok"                          # the handler ran and returned
    ERROR = "error"                    # the handler ran and failed (its error text is the content)
    INVALID = "invalid"                # refused before the handler: bad JSON, missing arguments
    UNKNOWN_TOOL = "unknown_tool"      # no such tool on this surface or in the catalog
    NOT_RUN = "not_run"                # never started (stop, failed save): synthetic result
    OUTCOME_UNKNOWN = "outcome_unknown"  # started, result lost (stop while running): synthetic


@dataclass(frozen=True, slots=True)
class TextPart:
    """Text inside a tool result that carries pictures."""

    text: str


@dataclass(frozen=True, slots=True)
class ImagePart:
    """A picture inside a tool result. *url* is a `data:<mime>;base64,...` URL (or a remote URL an MCP server
    named); *detail* is the OpenAI-style resolution hint, None to leave it to the provider."""

    url: str
    detail: str | None = None


Part = TextPart | ImagePart


class ErrorKind(enum.StrEnum):
    """Why a call failed."""

    HANDLER = "handler"                # the handler ran and failed (or is not in this build)
    INVALID = "invalid"                # refused before the handler: bad JSON, arguments the schema refuses
    UNKNOWN_TOOL = "unknown_tool"      # no such tool on this surface or in the catalog


@dataclass(frozen=True, slots=True)
class ToolError:
    kind: ErrorKind
    message: str                       # what the model reads (the result's text)


class DeniedBy(enum.StrEnum):
    """Who refused a call that needed consent."""

    PERSON = "person"                  # the person said no, did not answer in time, or the question went away
    GUARDIAN = "guardian"              # the smart-approval reviewer said no and nobody overrode it
    POLICY = "policy"                  # a rule: `approvals.deny`, an unattended context, sudo without a password
    HARD_BLOCK = "hard_block"          # a command no approval can allow


@dataclass(frozen=True, slots=True)
class Done:
    """The handler ran and returned."""


@dataclass(frozen=True, slots=True)
class Failed:
    error: ToolError


@dataclass(frozen=True, slots=True)
class Denied:
    """Refused before it ran. *pending*: the decision was still open when the call was answered (`main`'s
    `pending_approval` rows; this build answers only after a decision)."""

    by: DeniedBy
    reason: str
    pending: bool = False


@dataclass(frozen=True, slots=True)
class Cancelled:
    """Stopped by the turn: never *started* (a stop before it ran, a failed save), or started and its result lost."""

    started: bool
    reason: str


End = Done | Failed | Denied | Cancelled
"""How a call ended: one value from the tool to the transcript, the store, the wire and every surface."""

DONE: Final = Done()


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    """The one result a call gets: the text the model sees, and how the call ended (*end*).

    *parts*, when a tool captured a picture (a screenshot, the vision tool's image, an image an MCP server
    returned): the result as text and picture parts, which the conversation sends instead of *content* on a
    route that takes images in a tool result (`hermes.agent.conversation.wire.tool_sent` is the one place they
    become a provider's content). *content* stays the text every text-only reader and route uses (`main`'s
    `text_summary`). Only a tool told it may (`ToolContext.pictures`) returns parts."""

    content: str
    end: End = DONE
    parts: tuple[Part, ...] = ()

    @classmethod
    def failed(cls, content: str, kind: ErrorKind = ErrorKind.HANDLER) -> ToolOutcome:
        return cls(content, Failed(ToolError(kind, content)))

    @property
    def status(self) -> Status:
        """The coarse classification the transcript shapes a row by (`main`'s six), read from *end*."""
        match self.end:
            case Done() | Denied():
                return Status.OK
            case Failed(error=ToolError(kind=kind)):
                return _FAILED[kind]
            case Cancelled(started=started):
                return Status.OUTCOME_UNKNOWN if started else Status.NOT_RUN
            case _:
                assert_never(self.end)

    @property
    def pictures(self) -> bool:
        return any(isinstance(p, ImagePart) for p in self.parts)


_FAILED: Final = {ErrorKind.HANDLER: Status.ERROR, ErrorKind.INVALID: Status.INVALID,
                  ErrorKind.UNKNOWN_TOOL: Status.UNKNOWN_TOOL}


@dataclass(slots=True)
class ApprovalState:
    """One conversation's approval memory: `/yolo`, the keys the user allowed "for this session",
    and the run of consecutive guardian denials (the circuit breaker)."""

    yolo: bool = False
    session_keys: set[str] = field(default_factory=set)
    denials: int = 0


@dataclass(slots=True)
class ConversationState:
    """Mutable state one conversation's tools share (read stamps for the stale-write guard,
    background processes, ...). Owned by the conversation, never global.

    A tool that starts something outliving one call (a background process, a sandbox) registers its
    teardown with `on_close`; the conversation's owner calls `close()` once when the conversation
    ends."""

    read_stamps: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)
    approvals: ApprovalState = field(default_factory=ApprovalState)
    closers: list[Callable[[], None]] = field(default_factory=list)
    observe_process: Callable[[Process], None] | None = None
    """Told each background process's value when it starts, when it ends and at each watch match: the host that
    shows the conversation (the rpc server) sets it; None: nobody is watching."""
    observe_output: Callable[[ProcId], None] | None = None
    """Told a background process printed more: a host with a follower then reads `follow_process`."""

    def on_close(self, teardown: Callable[[], None]) -> None:
        self.closers.append(teardown)

    def close(self) -> None:
        """Run every registered teardown, newest first. Idempotent."""
        while self.closers:
            teardown = self.closers.pop()
            try:
                teardown()
            except Exception:
                continue


Guardian = Callable[[str, str], str]
"""`(system, user) -> answer`: one call to the auxiliary `approval` model. Raising, or an answer
other than APPROVE/DENY, escalates to a person."""

Sampler = Callable[[str, list[tuple[str, str]], int, str | None], tuple[str, str]]
"""`(system, [(role, text)], max_tokens, model or None) -> (reply text, model used)`: one call to the
auxiliary `mcp` model on behalf of an MCP server (`sampling/createMessage`). Raising refuses it."""


Desktop = Callable[[str, Mapping[str, Any]], Any]
"""`(method, params) -> reply`: one request to the Hermes desktop app this conversation is shown in
(routed to the window that owns the turn, or for `message.react` to the chat session). It blocks until
answered. The reply is a JSON object or its JSON text; None or "" means no window answered in time.
It raises, with a reason the model may read, when the request cannot be delivered. `ToolContext.desktop`
is None outside a desktop session, and every desktop tool then answers with `main`'s "only available in
the Hermes desktop app" wording. Methods and params, as `main`'s tools send them:

Events (the reply is ignored):
    pane.reveal      {pane}                                      focus_pane
    preview.open     {url, label}                                desktop_preview open
    preview.close    {url}  ("" closes the whole pane)           desktop_preview close
    tip.show         {selector, text, title?, side?}             show_tip
    terminal.close   {process_id}  (hides the tab, never kills)  close_terminal
Renderer requests (the reply reaches the model as is):
    terminal.read    {start?, count?} -> {total_lines, start, end, viewport_rows, cursor_row, text}
    preview.read     {start?, count?} -> {kind, url, title, text, start, end, total_chars}
    preview.act      drive_preview: {action, ref?, selector?, text?, key?, submit?, full?, to?,
                     allow_shortcut?, amount?, max?} -> the inventory or its delta;
                     annotate_preview: {action: pin|hold|unpin, ref?, selector?, text?}
    window.read      {} -> {window: {app, title, bounds, id}, frontmost, platform, note?} | {error, platform}
    tour             {action, surface, selector?, title?, text?, side?, steps?, step_index?, preset?}
    theme            {accent?, mode?, layout?} -> what was applied | {picker} -> the user's pick
Host operations (the desktop backend owns the store, the cards and the run records):
    message.react    {emoji ("" retracts), message_row_id?, messages_back} -> {success, row_id, reactions}
    project          {action: create|switch|list, name?, path? (absolute)} -> `main`'s desktop_project result
    catalog.search   {query, kind?} -> {results: [{id, kind, display, tier, platforms, installed}], installed_in}
    catalog.install  {items: [{kind, id}], reason?} -> the approval card's settled rows
    onboarding.beat  {beat, question?, value?, skip?, suggest?, options?} -> {..., reminder?}; the host
                     ends the turn (`cancel`) when the user wrote past the card
"""


@dataclass(frozen=True, slots=True)
class Mutation:
    """A change a tool is about to make to files on this machine."""

    tool: str                          # write_file, patch, terminal
    path: Path                         # the file a file tool writes; the directory a command runs in
    command: str = ""                  # the terminal command


class Mutations(Protocol):
    """The conversation's watch over file changes (the agent's checkpoints). `before` runs before a
    tool may change files; `landed` after a file tool wrote *path*. Neither may raise."""

    def before(self, mutation: Mutation) -> None: ...

    def landed(self, path: Path) -> None: ...


def _quiet(_text: str) -> None:
    pass


@dataclass(frozen=True, slots=True)
class ToolContext:
    """Everything a handler may use. Handlers read nothing ambient: no `os.environ`, no cwd."""

    home: Home
    cwd: Path                          # the conversation's working directory
    environ: Mapping[str, str]         # environment for child processes (TMPDIR already set)
    config: Config
    session_id: str
    platform: str
    state: ConversationState
    packages: Provisioner = NoProvisioner()
    cancel: Cancel = field(default_factory=_cancel)   # set when the turn is interrupted
    turn: int = 0                      # which user turn of the conversation the call belongs to
    ask: Asker | None = None           # put a question to the user; None when nobody can answer
    progress: Callable[[str], None] = _quiet   # a line of progress for the host to show
    oneshot: bool = False              # `-z` / `-q`: a person asked, but nobody can answer a prompt
    guardian: Guardian | None = None   # the smart-approval model call; None escalates to a person
    approval_note: str | None = None   # set by the gate: why a flagged call was allowed
    async_delivery: bool = True        # a notice can reach the conversation after the turn ends
                                       # (False: one-shot runs, cron, a kanban worker)
    programmatic: bool = False         # an execute_code script made the call: code reads the result, not
                                       # the model (no read dedup or char budget, the page's plain `text`)
    mcp: Hub | None = None             # the profile's MCP servers (manage_connections); None: none here
    sampler: Sampler | None = None     # answers an MCP server's sampling request; None refuses it
    desktop: Desktop | None = None     # the attached desktop app (see `Desktop`); None: not a GUI session
    # run a delegate_task call (the agent's delegation); None where no conversation can spawn children
    delegate: Callable[[Mapping[str, Any], ToolContext], str] | None = None
    mutations: Mutations | None = None  # told before files change (checkpoints); None: nobody watches
    hooks: ToolHooks | None = None     # plugin hooks around every call; None when the profile has none
    plugin_skills: tuple[PluginSkill, ...] = ()   # enabled plugins' skills (`plugin:skill`), read-only
    pictures: bool = False             # the model reads pictures in a tool result: return them in `ToolOutcome.parts`
    turn_images: tuple[str, ...] = ()  # where the images the user attached natively to this turn's message live


class Handler(Protocol):
    """Returns the result text, or a `ToolOutcome` (status OK) carrying pictures in its *parts*."""

    def __call__(self, args: Mapping[str, Any], ctx: ToolContext) -> str | ToolOutcome: ...
