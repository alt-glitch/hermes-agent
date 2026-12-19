"""The tool layer's data: a tool is a `ToolSpec` row, a call is a `ToolCall`, and a handler is a
plain function `handler(args, ctx) -> str` that the registry imports on its first call.

Stdlib only, so building `tools[]` imports no handler module.
"""

import enum
import importlib
import threading
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypedDict

from hermes.model import Cancel
from hermes.model.cancel import Stop, StopIssuer
from hermes.tools.registry.spillover import Budget
from pm import InstallError

if TYPE_CHECKING:
    from hermes_plugin.hooks import ToolStart
    from hermes_plugin.terminal import TerminalSetup

    from hermes.core.background import OutputChunk, Process
    from hermes.core.config.store import Config
    from hermes.core.delegation import Delegation
    from hermes.core.edits import FileEdit
    from hermes.core.home import Home
    from hermes.core.profiles.ownership import ProfileOwner
    from hermes.core.program import Program
    from hermes.tools.bots.message import BotDoor
    from hermes.tools.device.route import DeviceCall, DeviceRoute
    from hermes.tools.exec.backends import Backend
    from hermes.tools.mcp import Hub
    from hermes.tools.questions.types import Asker
    from hermes.tools.registry.surface import ToolSurface
    from hermes.tools.shell_hooks import Live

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
        """Install the extra now if it is missing; raises `pm.InstallError` with the reason when it cannot."""
        ...

    def ensure_tool(self, name: str) -> None:
        """Install pm's program *name* (`ffmpeg`, `node`, ...) if it is missing; raises `pm.InstallError`."""
        ...


@dataclass(frozen=True, slots=True)
class NoProvisioner:
    """The answers for a copy of Hermes with no project file to read its extras from (and for tests that
    want no optional package): no extra is installed, every extra counts as installable on this machine
    (no platform gate is known, which is `pm`'s own reading of a missing gate), and installing fails with
    a plain message."""

    def available(self, name: str) -> bool:
        return False

    def supported(self, name: str) -> bool:
        return True

    def ensure(self, name: str) -> None:
        raise InstallError(name, "this copy of Hermes has no project file to install optional packages from",
                           "reinstall Hermes with its installer")

    def ensure_tool(self, name: str) -> None:
        raise InstallError(name, "this copy of Hermes cannot install programs", f"install {name} yourself")


class ToolHooks(Protocol):
    """Code that runs around every tool call (plugin `tool.before` / `tool.start` / `tool.after` hooks)."""

    def before(self, session_id: str, call_id: str, name: str, args: Mapping[str, Any]) -> tuple[Any, str]:
        """(arguments to run with instead, or None; a reason to block the call, or "")."""
        ...

    def start(self, event: ToolStart) -> None:
        """The call runs now: every hook, script and approval let it (`main`'s on_tool_start)."""
        ...

    def after(self, session_id: str, call_id: str, name: str, args: Mapping[str, Any], result: str, status: str,
              duration_ms: int) -> str | None:
        """A replacement for the result the model sees, or None."""
        ...


class Answered:
    """Who tells the after hooks how a call ended: the call itself when it returns, or the turn when it answers the
    call timed out at a parallel segment's deadline; never both (`main` 042a2cf3d7: no second `post_tool_call` for a
    call already answered). The turn never waits for the call's hooks: a wedged hook does not hold the round."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_turn = self._by_call = False

    @contextmanager
    def by_call(self) -> Generator[bool]:
        """Held while the call's own after hooks run; whether they may (the turn has not answered it)."""
        with self._lock:
            mine = not self._by_turn
            self._by_call = self._by_call or mine
            yield mine

    def by_turn(self) -> bool:
        """Whether the turn reports the call (the call has not, and is not reporting now)."""
        if not self._lock.acquire(blocking=False):
            return False
        try:
            self._by_turn = not self._by_call
            return self._by_turn
        finally:
            self._lock.release()


@dataclass(frozen=True, slots=True)
class DelegationSchema:
    """What the session's delegation backend (`delegation.backend`) adds to `delegate_task`: per-task properties
    and a description addendum; `backend` is pinned with the tools (the session routes on it)."""

    backend: str = "default"
    parameters: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    description: str = ""


class PluginTerminal(Protocol):
    """An enabled plugin's terminal backend (`[[backend]] family = "terminal"`), as `hermes.plugins` binds it: every
    call into the plugin goes through its call boundary there."""

    name: str
    label: str

    def unavailable(self) -> str | None:
        """Why it cannot run here, or None (the plugin's `check`, bounded)."""
        ...

    def create(self, setup: TerminalSetup) -> Backend:
        """One backend for a conversation (raises `BackendError` with the reason it cannot be made)."""
        ...


@dataclass(frozen=True, slots=True)
class PluginTerminals:
    """The terminal backends enabled plugins provide, beside the built-in table (`hermes.tools.exec.policy.BACKENDS`);
    `refused` names, for a backend an installed plugin declares but cannot serve now (disabled, not enabled, the
    previous plugin API), the sentence that says so and what to do."""

    rows: tuple[PluginTerminal, ...] = ()
    refused: Mapping[str, str] = field(default_factory=dict)

    def get(self, name: str) -> PluginTerminal | None:
        return next((row for row in self.rows if row.name == name), None)


class PluginPage(Protocol):
    """An enabled plugin's browser that holds its own pages (`[[backend]] family = "browser_page"`), bound to one
    conversation by `hermes.plugins`: both calls go through the plugin's call boundary there."""

    name: str
    label: str

    def has_page(self) -> bool:
        """It holds a live page for the conversation (False on any failure of the plugin's)."""
        ...

    def evaluate(self, expression: str, *, secret: bool) -> object:
        """The expression's value on that page; raises `RuntimeError` with the reason (empty when *secret*)."""
        ...


@dataclass(frozen=True, slots=True)
class PluginPages:
    """The enabled plugins' page-holding browsers for one conversation, which browser_vault asks before CDP."""

    rows: tuple[PluginPage, ...] = ()

    def holding(self) -> PluginPage | None:
        """The browser holding the conversation's live page, if one does."""
        return next((row for row in self.rows if row.has_page()), None)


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
    active_session: bool = True  # offline diagnostics can simulate a platform without joining a session
    delegation: DelegationSchema = DelegationSchema()
    terminals: PluginTerminals = PluginTerminals()   # enabled plugins' terminal backends


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """One tool. `schema` is `{"name", "description", "parameters"}` in wire key order.

    - `handler`: where the implementation lives; None while no lead has ported it yet (the call
      is answered with a "not available in this build" error, never silently dropped).
    - `available(ctx) -> bool`: cheap (env, config, `which`); None means always.
    - `render(schema, ctx) -> schema | None`: the per-surface schema; None drops the tool.
    - `deferred`: listed in the `tool_search` catalog instead of `tools[]`.
    - `parallel_safe`: may run concurrently with the other calls of the same round.
    - `claims(args, ctx) -> tuple[rounds.Claim, ...]`: the paths a call reads or writes; it runs beside the
      round's other calls unless a claim conflicts (`hermes.tools.registry.rounds`). Empty: it runs alone.
    - `guard`: names what the approval gate must clear before the handler runs (a command line,
      a script); None means the tool needs no consent.
    - `own_deadline`: the seconds one call may take by its author's own declaration (an MCP server's `timeout`); a
      round's deadline never cuts it short: a call whose budget is longer runs alone (`main` f30020ed5e).
    - `deadline_floor(args, ctx) -> float | None`: how long this call blocks by its own arguments (a foreground
      command's timeout); the deadline of a call run alone clears it, so the tool's own timeout fires first and
      returns what it collected (`main` e1ac37eba1).
    """

    name: str
    toolset: str
    schema: Mapping[str, Any]
    handler: Ref | None = None
    available: Ref | None = None
    render: Ref | None = None
    deferred: bool = False
    parallel_safe: bool = False
    claims: Ref | None = None
    max_result_chars: int | None = None
    guard: Ref | None = None           # guard(args, ctx) -> approval Request | None: what needs consent
    # an MCP server's or a plugin's tool: its schema is its author's promise, not a description of a handler of ours
    # (a schema that closes the object refuses undeclared names; no bound in it is waived for a handler to clamp)
    third_party: bool = False
    # the parameters with rules `schema` cannot carry to a provider (a root oneOf/anyOf/allOf/enum/not):
    # arguments are validated against these; None: `schema`'s parameters say everything
    rules: Mapping[str, object] | None = None
    own_deadline: float | None = None
    deadline_floor: Ref | None = None


class Status(enum.Enum):
    """How a call ended. The transcript picks the wire shape and the synthetic wording from it."""

    OK = "ok"                          # the handler ran and returned
    ERROR = "error"                    # the handler ran and failed: raised, or said so (`verdict.reads_failed`)
    DENIED = "denied"                  # blocked by a policy, plugin or approval decision
    INVALID = "invalid"                # refused before the handler: bad JSON, missing arguments
    UNKNOWN_TOOL = "unknown_tool"      # no such tool on this surface or in the catalog
    NOT_RUN = "not_run"                # never started (stop, failed save): synthetic result
    OUTCOME_UNKNOWN = "outcome_unknown"  # started, result lost (stop while running): synthetic
    TIMED_OUT = "timed_out"            # started, still running at the round's deadline (`registry.deadline`)


type DeniedBy = Literal["person", "expired", "withdrawn", "policy", "hard_block", "hook"]
"""Who refused a `DENIED` call: the person asked (`person`), nobody answered in time (`expired`), the question was
withdrawn (the turn was interrupted, or no surface could take it: `withdrawn`), the approval policy or a rule
(`policy`: approvals off for this surface, a deny rule, an unattended scope), a command that is never allowed
(`hard_block`), or a plugin or shell hook (`hook`)."""


@dataclass(frozen=True, slots=True)
class TextPart:
    """Text inside a tool result that carries pictures."""

    text: str


@dataclass(frozen=True, slots=True)
class ImagePart:
    """A picture inside a tool result: *url* is a `data:<mime>;base64,...` URL (or a remote URL an MCP server
    named); *detail* is the OpenAI-style resolution hint, None to leave it to the provider."""

    url: str
    detail: str | None = None


type Part = TextPart | ImagePart


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    """The one result a call gets: the text the model sees, and how it was produced.

    *parts*, when a tool captured a picture (a screenshot, an image an MCP server returned): the result
    as typed parts, which the conversation sends instead of *content* on a route that takes images in a
    tool result. They become a provider's content in one place, the agent's serializer
    (`hermes.agent.conversation.wire.tool_sent`). *content* stays the text every text-only reader and
    route uses. Only a tool told it may (`ToolContext.pictures`) returns parts."""

    content: str
    status: Status
    parts: tuple[Part, ...] = ()

    @property
    def pictures(self) -> bool:
        return any(isinstance(part, ImagePart) for part in self.parts)
    denied_by: DeniedBy | None = None  # who refused it, for a DENIED call (None for every other status)
    deferred_tool: str | None = None  # actual source when the model invoked tool_call
    shown: tuple[FileEdit, ...] | Program = ()
    """Display only, never sent: a write's file edits (excluding unchanged and refused writes), or the calls a
    code-mode program made (`execute_code`). One or the other: a call is a write or a program."""
    stopped: bool = False             # the handler returned because its turn was stopped (status stays main's reading)

    @property
    def edits(self) -> tuple[FileEdit, ...]:
        return self.shown if isinstance(self.shown, tuple) else ()

    @property
    def program(self) -> Program | None:
        return None if isinstance(self.shown, tuple) else self.shown


@dataclass(frozen=True, slots=True)
class Ran:
    """A call as the registry ran it (`run`): its outcome, with the result cap applied, and what was measured on
    the way."""

    outcome: ToolOutcome
    produced: int        # characters the handler returned (text parts summed), before the result cap
    capped: bool         # the result cap saved the full text to a file and sent a summary
    took: float          # seconds the registry spent on it, from its arguments to its result (approval included)


@dataclass(slots=True)
class ApprovalState:
    """One conversation's approval memory: `/yolo`, the keys the user allowed "for this session",
    and the run of consecutive guardian denials (the circuit breaker)."""

    yolo: bool = False
    session_keys: set[str] = field(default_factory=set)
    denials: int = 0


class JobRewrite(TypedDict):
    job_id: str
    job_name: object
    before: list[str]
    after: list[str]
    mapped: dict[str, str]
    dropped: list[str]


@dataclass(slots=True)
class SkillMerge:
    source: str
    target: str
    scanned: int
    revisions: list[str] = field(default_factory=list)
    rewrites: list[JobRewrite] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Workdir:
    """Where the conversation's terminal is: the directory its last command ended in (a `cd` carries)."""

    path: str                          # in the terminal's own namespace
    host: bool                         # a directory on this host (the terminal runs here); else in a sandbox


@dataclass(slots=True)
class ConversationState:
    """Mutable state one conversation's tools share (read stamps for the stale-write guard,
    background processes, ...). Owned by the conversation, never global.

    A tool that starts something outliving one call (a background process, a sandbox) registers its
    teardown with `on_close`; the conversation's owner calls `close()` once when the conversation
    ends."""

    read_stamps: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)
    skill_env: dict[str, str] = field(default_factory=dict, repr=False)
    """Only the third-party settings granted by skills loaded in this conversation."""
    approvals: ApprovalState = field(default_factory=ApprovalState)
    closers: list[Callable[[], None]] = field(default_factory=list)
    observe_process: Callable[[Process], None] | None = None
    """Told each background process's value when it starts, when it ends and at each watch match: the host that
    shows the conversation (the rpc server) sets it; None: nobody is watching."""
    observe_notice: Callable[[], None] | None = None
    """Told each time a background process leaves a notice for the conversation (its completion, a watch match, a
    heartbeat; `Session.notices` hands them over): the host that runs turns between the user's runs them. None:
    nobody runs them."""
    observe_output: Callable[[OutputChunk], None] | None = None
    """Told what a running background process printed, at most twice a second per process, in whole lines, redacted
    (`OutputChunk`); the last one at its end has `done`. None: nobody follows output."""
    delegations: dict[str, Delegation] = field(default_factory=dict)
    """The newest value of each delegation this conversation made (`hermes.agent.delegation.tree`)."""
    observe_delegation: Callable[[Delegation], None] | None = None
    """Told a delegation's whole value each time one of its children starts, changes tool or ends."""
    observe_program: Callable[[Program], None] | None = None
    """Told a code-mode program's whole value each time one of its calls starts or ends, and when it ends
    (`hermes.tools.exec.code.program`); None: nobody is watching."""

    profile_owner: ProfileOwner | None = None
    """The profile directory attached to this conversation before its first turn."""

    reviewed_skills: set[str] | None = None
    """Revisions loaded by this autonomous review. None for foreground tools."""

    curator: Literal["preview", "live"] | None = None
    """An explicit preview must not save proposals or count reads as activity."""

    approved_job_revisions: tuple[str, ...] | None = None
    curator_merges: list[SkillMerge] = field(default_factory=list)
    """Local receipts for the report. Never include job details in model-facing tool results."""

    workdir: Workdir | None = None
    """The terminal's directory after its last command; None until one ended somewhere, and again once the terminal's
    backend is replaced. The terminal writes it; relative file paths start there (`ToolContext.workdir`), as `main`
    anchors them on the session's own terminal directory (`_authoritative_workspace_root`, 75e05d827a)."""

    epoch: int = 0
    """Which stretch of the conversation the model sees: it goes up each time tool results leave it (a compaction
    summarized them, a rewind took them back; `results_left`). What a tool served in an earlier epoch is no longer in
    front of the model, so a repeat must serve the content again (main `_reset_read_dedup_caches`, #32106)."""
    _served: dict[str, tuple[int, Any]] = field(default_factory=dict, repr=False)

    def served[T](self, key: str, fresh: Callable[[], T]) -> T:
        """The record a tool keeps under *key* of what it already put in front of the model (read dedup, skill views,
        the last screenshot), for this epoch only: a new epoch starts it again from *fresh*."""
        found = self._served.get(key)
        if found is None or found[0] != self.epoch:
            found = self._served[key] = (self.epoch, fresh())
        return found[1]

    def results_left(self) -> None:
        """Tool results left the conversation the model sees (a compaction or a rewind committed)."""
        self.epoch += 1

    def on_close(self, teardown: Callable[[], None]) -> None:
        self.closers.append(teardown)

    def close(self) -> None:
        """Run every registered teardown, newest first. Idempotent."""
        self.skill_env.clear()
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


type BoundHandler = Callable[[Mapping[str, object], ToolContext], ToolOutcome]
"""`(args, ctx) -> outcome`: one tool's handler, bound to its spec."""
type DeviceDispatch = Callable[[str, Mapping[str, object], DeviceRoute, ToolContext, BoundHandler], ToolOutcome]
"""`(tool name, args without device, route, ctx, handler) -> outcome`: a `device="user"` call the route can take
now, run on the user's computer after consent (`hermes.tools.device.dispatch.run_on_device`). The conversation's
assembly supplies it, so building a tool surface loads no handler; without it such a call is refused."""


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
    surface: str = ""                  # where the conversation is shown: `platform`, but a delegated child's parent's
    cancel: Cancel = field(default_factory=Cancel)   # set when the turn is interrupted
    turn: int = 0                      # which user turn of the conversation the call belongs to
    call_id: str = ""                  # the model's id for this call ("" outside one)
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
    bots: BotDoor | None = None        # Bot Mode's delivery into teammates' Bot Chats; None: no live owner here
    user_device: DeviceRoute | None = None  # the user's own computer, declared by the Desktop; None: none here
    exact_secrets: tuple[tuple[str, str], ...] = ()  # (value, placeholder) a secret source applied: masked in results
    device_call: DeviceCall | None = None   # set inside a `device="user"` call: its commands run on that computer
    device_dispatch: DeviceDispatch | None = None  # runs a `device="user"` call; None: refused here
    mutations: Mutations | None = None  # told before files change (checkpoints); None: nobody watches
    edited: Callable[[FileEdit], None] | None = None  # per call, after publication
    hooks: ToolHooks | None = None     # plugin hooks around every call; None when the profile has none
    answered: Answered | None = None   # set for a call of a segment with a deadline: who reports its end to hooks
    shell_hooks: Live | None = None   # local commands authorized for this profile
    plugin_skills: tuple[tuple[str, Path], ...] = ()  # (namespace, read-only skill root) from enabled manifests
    pictures: bool = False             # the model reads pictures in a tool result: return them in `ToolOutcome.parts`
    turn_images: tuple[str, ...] = ()  # where the images the user attached natively to this turn's message live
    # a delegated child: the platform of the conversation it works for, whose approval settings it is judged under
    # (None: a conversation of the user's)
    delegated_for: str | None = None
    tools: ToolSurface | None = None    # the conversation's tools, set by `dispatch.run` for the call it runs
    budget: Budget = field(default_factory=Budget)  # room for results: per call, per batch (window-scaled)
    terminals: PluginTerminals = PluginTerminals()   # enabled plugins' terminal backends (`terminal.backend`)
    pages: PluginPages = PluginPages()   # enabled plugins' page-holding browsers (browser_vault fills there)
    yield_asked: Callable[[], bool] | None = None
    """True once (it is taken) when a person's message arrived while this round's tools ran: a foreground command
    still running is handed to the background so the message is not held behind it (`main` 463292351f). None:
    nobody can send one."""

    @property
    def workdir(self) -> Path:
        """Where a relative file path starts on this host: the terminal's directory when the terminal runs here,
        else the conversation's (`cwd`)."""
        where = self.state.workdir
        return Path(where.path) if where is not None and where.host else self.cwd

    @property
    def delegated(self) -> bool:
        """A delegated child (it keeps its interpreter between cells until its task ends)."""
        return self.delegated_for is not None

    @property
    def approvals_platform(self) -> str:
        """The platform the approval settings read: a child's parent's (its cron or unattended context goes with it)."""
        return self.delegated_for or self.platform

    def check_profile(self) -> None:
        """Interrupt stale work through the turn's usual cancellation and tool-result path."""
        owner = self.state.profile_owner
        if owner is not None and (problem := owner.problem()):
            self.cancel.set(Stop.by(StopIssuer.PROFILE, problem))
            self.cancel.check()


class Handler(Protocol):
    """Returns the result text, or a `ToolOutcome` (status OK) carrying pictures in its *parts*."""

    def __call__(self, args: Mapping[str, Any], ctx: ToolContext) -> str | ToolOutcome: ...
