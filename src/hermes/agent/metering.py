"""The shared metrics of one conversation, read off the events its turns already emit.

`main` projects its turn, model-call and tool-call lifecycle into counters
(`hermes_cli/observability/relay_shared_metrics.py`, `shared_metrics_contract.py`, `_harness.py`,
`_efficiency.py`, `_model.py`). Here a `Meter` watches each turn's `EventSink` and hands the same
rows to the profile's `Recorder`:

- turn start: `hermes.task_run.started` (and, for a consented session's first turn, the recorder's
  daily `activate`: `hermes.client.active`, the install snapshot, the off-default census);
- each primary reply (`Replied`): `hermes.model_route.count` (one logical call: retries and
  fallbacks inside it are not new calls), `hermes.model_tokens.sum`, `hermes.model_reply_issue.count`,
  and for a reply with calls `hermes.tool_batch.count` and one `hermes.model_tool_quality.count` each;
- each finished tool call: `hermes.tool_call.count`, `hermes.tool.usage.count`, `hermes.tool_call.latency`;
- turn end: `hermes.task_run.finished`, `hermes.task_run.duration`, `hermes.task_cost.count` (a
  turn a person started), a failed or interrupted call's route;
- the conversation's end by its surface (`Session.end`): `hermes.session.count` (delegated children
  and scheduled runs excluded, as `main`).

Only closed sets, buckets, a shipped provider's public model id and built-in tool names leave: a
custom endpoint's model reads `custom`, an MCP tool `mcp`, any other tool outside the built-in table
`plugin`.
"""

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Final, Literal
from urllib.parse import urlsplit

from hermes.agent.census import provider_metric
from hermes.agent.events import (
    CompactionEnded,
    EndReason,
    Event,
    EventSink,
    LoopGuarded,
    MessageStarted,
    Replied,
    Retrying,
    RouteChanged,
    ToolFinished,
    ToolStarted,
    TurnEnded,
    TurnResult,
)
from hermes.agent.loop_guard import Mark
from hermes.agent.questions import QuestionClosed, QuestionOpened
from hermes.core import metrics as m
from hermes.core import units
from hermes.model import AssistantTurn, FellBack, Finish, ReasoningDelta, Route, TextDelta, Usage
from hermes.tools import Status, ToolSurface
from hermes.tools.questions.types import Approval, Outcome
from hermes.tools.toolsets import Table

# Built-in tools `main` ships as plugins or does not have: they report `plugin`, as `main` reports them.
NOT_IN_MAIN: Final = frozenset({"a2a_call", "a2a_discover", "a2a_history", "a2a_list", "a2a_orchestrate",
                                "kanban_schedule"})
NOT_IN_MAIN_TOOLSETS: Final = frozenset({"a2a"})
BRIDGE: Final = frozenset({"tool_call", "tool_describe", "tool_search"})
# Runs nobody watches: no task cost, per-conversation tool rows or friction (`main`'s `attended`).
UNATTENDED: Final = frozenset({"background", "batch", "delegated", "scheduled_task"})
# Runs whose toolsets Hermes or a parent model narrowed on purpose: a built-in they lack says nothing about
# what users should get by default (`main`'s `tool_unavailable_fields`).
NARROWED: Final = frozenset({"background", "delegated", "scheduled_task"})
UNKNOWN_ROUTE: Final = ("unknown", "unknown")
QUICK_ABANDON: Final = 60.0   # seconds from a failed turn to the conversation's close that read as giving up
CONNECTOR_PREFIX: Final = "connectors__"
_TOOLSET_CATEGORY: Final = {"clarify": "planning", "kanban": "planning", "todo": "planning",
                            "session_search": "memory", "cronjob": "scheduler", "skills": "skill", "x_search": "web"}
_PREFIX_CATEGORY: Final = (("mcp", "mcp"), ("browser", "browser"), (("image", "tts", "video", "vision"), "media"),
                           ("homeassistant", "home_automation"),
                           (("discord", "email", "feishu", "hermes-yuanbao", "slack", "sms"), "communication"))
# A provider whose model ids the user names (their own server): the model reads `custom`.
_LOOPBACK: Final = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})
_SURFACES: Final[dict[str, m.Surface]] = {"cli": "cli", "oneshot": "cli", "tui": "tui", "desktop": "desktop",
                                          "acp": "acp", "api_server": "api", "batch": "batch", "python": "python",
                                          "cron": "scheduled_task", "kanban": "cli", "a2a": "cli", "curator": "cli"}
_NOT_GATEWAY: Final = frozenset({"cli", "tui", "desktop", "acp", "api_server", "batch", "python", "cron",
                                 "oneshot", "kanban", "a2a", "curator", "subagent", "dashboard", "webui"})
# Sources of this build that are not a messaging platform and that `main` does not have: a hosted room's
# turns and the API server's browser sessions read as `main` reads a surface it does not know.
_OTHER_SOURCES: Final = frozenset({"bot_room", "hermes_browser", "browser", "group_chat"})


@dataclass(frozen=True, slots=True)
class Attribution:
    """Who dispatched a conversation's turns (`main`'s entrypoint), on which surface, and for a
    gateway turn the messaging platform."""

    entrypoint: m.Entrypoint
    surface: m.Surface
    platform: m.GatewayPlatform = "none"

    @classmethod
    def of(cls, source: str, *, oneshot: bool = False) -> Attribution:
        """From `sessions.source`: `cli`/`tui`/`desktop` are a person in a chat, `oneshot` a finite run,
        `kanban`/`a2a` an unattended dispatch, `cron` a schedule, a messaging platform a gateway message.
        A platform reports its name only when `main` ships it; any other (a plugin's, whatever it is
        called) reads `plugin` (`main`'s `gateway_platform`)."""
        key = source.strip().lower()
        if key in ("kanban", "a2a", "curator"):
            return cls("background", "cli")
        if oneshot or key == "oneshot":
            return cls("one_shot", "cli")
        if key == "cron":
            return cls("scheduled_task", "scheduled_task")
        if key in _SURFACES:
            surface = _SURFACES[key]
            entry: dict[m.Surface, m.Entrypoint] = {"api": "api", "batch": "batch", "python": "python"}
            return cls(entry.get(surface, "interactive"), surface)
        if key in _OTHER_SOURCES:
            return cls("other", "other")
        if key and key not in _NOT_GATEWAY:
            return cls("gateway_message", "gateway", m.GATEWAY_PLATFORMS.get(key, "plugin"))
        return cls("unknown", "unknown")

    def delegated(self) -> Attribution:
        return Attribution("delegated", self.surface, self.platform)


def provider_name(route: Route) -> str:
    return provider_metric(route.provider or "custom")


def chosen_names(provider: str, model: str) -> tuple[str, str]:
    """The public (provider, model) of a stored choice (a session's pinned model, a pick), which names no
    endpoint: a user-named provider's model reads `custom`, as `model_name` reads it for a route."""
    name = provider_metric(provider or "custom")
    if name in ("custom", "unknown"):
        return name, name
    public = m.identifier(model, m.MODEL_MAX)
    return name, "custom" if public != "unknown" and (_names_location(public) or name.startswith("azure")) else public


def model_name(route: Route, provider: str, reported: str = "") -> str:
    """The public model id of a shipped remote provider; `custom` for the user's own server, an unknown
    provider, or an id that names a location (a URL, a path, a weight file, host:port, an ARN)."""
    host = (urlsplit(route.endpoint.url).hostname or "").lower() if route.endpoint.url else ""
    if provider in ("custom", "unknown") or host in _LOOPBACK or route.local_runtime:
        return "custom" if provider != "unknown" else "unknown"
    model = m.identifier(reported, m.MODEL_MAX) if reported else "unknown"
    if model == "unknown":
        model = m.identifier(route.model, m.MODEL_MAX)
    if model == "unknown":
        return model
    if _names_location(model) or provider.startswith("azure"):
        return "custom"
    return model


def _names_location(model: str) -> bool:
    if model.startswith("arn:") or ":/" in model or model.endswith((".gguf", ".bin", ".safetensors")):
        return True
    head = model.split("/", 1)[0]
    host, _, port = head.rpartition(":")
    if host and port.isdigit() and 2 <= len(port) <= 5 and ":" not in host:
        return True
    first = head.split(":", 1)[0]
    return first == "localhost" or (first.count(".") == 3 and all(p.isdigit() for p in first.split(".")))


def tool_category(name: str, toolset: str) -> str:
    """`main`'s category of a tool from its toolset (custom toolsets read `other`)."""
    if name.lower().startswith(CONNECTOR_PREFIX):
        return "connector"
    key = toolset.strip().lower()
    if not key:
        return "unknown"
    if key in m.TOOL_CATEGORIES:
        return key
    if key in _TOOLSET_CATEGORY:
        return _TOOLSET_CATEGORY[key]
    return next((category for prefixes, category in _PREFIX_CATEGORY if key.startswith(prefixes)), "other")


def tool_name(name: str, surface: ToolSurface) -> str:
    """A built-in or bridge tool's own name; connector, MCP and plugin tools read as their kind."""
    key = name.strip().lower()
    if not key:
        return "unknown"
    if key in BRIDGE or (key in surface.toolsets and key not in NOT_IN_MAIN):
        return key
    if key.startswith(CONNECTOR_PREFIX):
        return "connector"
    return "mcp" if key.startswith("mcp_") or toolset_of(name, surface).startswith("mcp") else "plugin"


def toolset_of(name: str, surface: ToolSurface) -> str:
    if (known := surface.toolsets.get(name)) is not None:
        return known
    spec = surface.lookup(name)
    return spec.toolset if spec is not None else ""


_OUTCOMES: Final[dict[Status, m.ToolOutcome]] = {
    Status.OK: "success", Status.ERROR: "failed", Status.DENIED: "blocked", Status.INVALID: "failed",
    Status.UNKNOWN_TOOL: "failed", Status.NOT_RUN: "cancelled", Status.OUTCOME_UNKNOWN: "cancelled",
    Status.TIMED_OUT: "timed_out"}
_ERRORS: Final = {Status.OK: "none", Status.ERROR: "tool_error", Status.DENIED: "blocked",
                  Status.INVALID: "invalid_arguments", Status.UNKNOWN_TOOL: "invalid_arguments",
                  Status.NOT_RUN: "interrupted", Status.OUTCOME_UNKNOWN: "interrupted", Status.TIMED_OUT: "timeout"}


def tool_failed(event: ToolFinished) -> bool:
    """Whether a tool call failed as `main`'s harness reads it: refused, raised, or a result that says it failed
    (the registry decides the last by `main`'s reading, `hermes.tools.registry.verdict`)."""
    return event.status is not Status.OK


def approval_outcome(closed: QuestionClosed) -> m.ApprovalOutcome:
    """`main`'s approval outcome: any allowing answer is `approved`; a prompt nobody answered is
    `timed_out` when the host stopped waiting, else `cancelled` (withdrawn, never shown)."""
    match closed.decision, closed.outcome:
        case "once" | "session" | "always", _:
            return "approved"
        case "deny", _:
            return "denied"
        case None, Outcome.TIMED_OUT:
            return "timed_out"
        case None, Outcome.CANCELLED | Outcome.UNDELIVERED:
            return "cancelled"
        case _:
            return "unknown"


def compaction_class(event: CompactionEnded) -> tuple[Literal["failed", "skipped", "success"], str]:
    """A compaction attempt's (outcome, failure class) in `main`'s terms. A committed deterministic summary
    is a success that keeps its class; a refusal because the rows changed underneath is `main`'s stale
    snapshot (a skip); a summary that failed and left the rows, or a missing memory checkpoint, is a failure
    whose reason this build does not classify (`other`)."""
    match event.outcome, event.why:
        case "compacted", _:
            return "success", "none"
        case "fallback", _:
            return "success", "summary_generation_failed"
        case "nothing", "few_messages":
            return "skipped", "insufficient_messages"
        case "nothing", _:
            return "skipped", "no_compressible_window"
        case "aborted", "changed":
            return "skipped", "snapshot_stale"
        case "aborted", _:
            return "failed", "other"
        case "grew", _:
            return "failed", "would_grow"


_COMPACTION_TRIGGERS: Final[Mapping[str, Literal["auto", "manual", "overflow"]]] = {
    "preflight": "auto", "post_tool": "auto", "pre_api": "auto", "hygiene": "auto", "overflow": "overflow",
    "manual": "manual"}


def reply_issue(reply: AssistantTurn) -> m.ReplyIssue:
    """`main`'s reply issue: a refusal or length stop by its finish reason, else nothing to show or
    run (`empty`, `reasoning_only`), else `none`."""
    if reply.finish is Finish.CONTENT_FILTER:
        return "refusal"
    if reply.finish is Finish.LENGTH:
        return "truncated_length"
    if reply.tool_calls or reply.text.strip():
        return "none"
    return "reasoning_only" if (reply.reasoning or "").strip() else "empty"


def call_issue(name: str, arguments: str, surface: ToolSurface) -> m.ToolCallIssue:
    """The first problem with one emitted call, most severe first (`main`'s `tool_call_issue`)."""
    if name not in surface.names and surface.lookup(name) is None:
        return "unknown_tool"
    needed = _required(name, surface)
    if not arguments.strip():
        return "empty_arguments" if needed else "none"
    try:
        parsed = json.loads(arguments)
    except ValueError:
        return "invalid_json"
    if not isinstance(parsed, dict) or any(key not in parsed for key in needed):
        return "schema_mismatch"
    return "none"


def _required(name: str, surface: ToolSurface) -> tuple[str, ...]:
    for tool in surface.tools:
        function = tool.get("function")
        if isinstance(function, dict) and function.get("name") == name:
            params = function.get("parameters")
            names = params.get("required") if isinstance(params, dict) else None
            return tuple(n for n in names if isinstance(n, str)) if isinstance(names, list) else ()
    return ()


def _function_name(tool: Mapping[str, object]) -> str:
    function = tool.get("function")
    name = function.get("name") if isinstance(function, Mapping) else tool.get("name")
    return name if isinstance(name, str) else ""


def _schema_tokens(surface: ToolSurface) -> int:
    """`main`'s rough estimate of the tools[] a request carries: name, description and the parameters'
    compact JSON, four characters a token."""
    chars = 0
    for tool in surface.tools:
        function = tool.get("function")
        source = function if isinstance(function, Mapping) else tool
        chars += sum(len(v) for v in (source.get("name") or "", source.get("description") or "") if isinstance(v, str))
        chars += len(json.dumps(source.get("parameters") or {}, ensure_ascii=False, separators=(",", ":")))
    return (chars + 3) // 4


def _tokens(usage: Usage) -> tuple[tuple[m.TokenType, int], ...]:
    return (("input", usage.input_tokens), ("output", max(0, usage.completion_tokens)),
            ("cache_read", max(0, usage.cache_read_tokens)), ("cache_write", max(0, usage.cache_write_tokens)),
            ("reasoning", max(0, usage.reasoning_tokens)))


@dataclass
class _Call:
    started: float
    first_chunk: float | None = None
    retry: str | None = None


@dataclass
class _Session:
    """What `hermes.session.count` reports when the surface closes the conversation."""

    turns: int = 0
    failed: int = 0
    last: m.TaskOutcome = "unknown"
    first_start: float = 0.0
    last_end: float = 0.0
    calls: int = 0
    tools: int = 0
    replies: int = 0
    last_route: tuple[str, str] = UNKNOWN_ROUTE   # (provider, model) of the newest primary call, failed too
    peak: tuple[tuple[str, str], int, int] | None = None   # (route, prompt tokens, window) at the fullest
    limit_hit: bool = False
    used: set[str] = field(default_factory=set)   # toolsets a person's turn called
    failure: tuple[float, tuple[str, str]] | None = None   # when the newest turn failed, and on which route


@dataclass
class _Turn:
    started: float
    route: tuple[str, str] | None = None
    call: _Call | None = None
    calls: int = 0
    retries: int = 0
    tools: int = 0
    tokens: int = 0
    tokens_known: bool = False
    tool_starts: dict[str, float] = field(default_factory=dict)
    asking: dict[str, str | None] = field(default_factory=dict)   # open approval prompts: their tool call
    approvals: dict[str, m.ApprovalOutcome] = field(default_factory=dict)   # tool call -> its prompt's answer
    round: list[tuple[str, bool]] = field(default_factory=list)   # this reply's tool results: (tool, failed)
    failing: list[str] = field(default_factory=list)   # the previous round's failed tools, awaiting what came next
    guarded: set[Mark] = field(default_factory=set)   # loop-guard marks metered this turn (once each)


Clock = Callable[[], float]


class Meter:
    """A conversation's metrics. `turn(sink)` wraps one turn's sink; `end()` reports the conversation."""

    def __init__(self, recorder: m.Recorder, attribution: Attribution, surface: Callable[[], ToolSurface],
                 route: Callable[[], Route], window: Callable[[], int], *, clock: Clock = time.monotonic) -> None:
        self._recorder, self._who, self._surface, self._clock = recorder, attribution, surface, clock
        self._route, self._window = route, window
        self._session = _Session()
        self._turn: _Turn | None = None
        self._activated = False
        self._typed = True
        self._shipped_toolsets = frozenset(Table.load().toolsets) - NOT_IN_MAIN_TOOLSETS

    def turn(self, sink: EventSink, *, typed: bool = True) -> EventSink:
        """Start a turn (*typed*: a person's message started it, not a notice) and return the sink
        that counts its events before passing them on."""
        if not self._activated:
            self._activated = True
            self._recorder.activate()
        who = self._who
        self._turn = _Turn(self._clock())
        self._typed = typed
        self._recorder.record(m.TaskStarted(who.entrypoint, who.surface, who.platform))

        return self.watch(sink)

    def watch(self, sink: EventSink) -> EventSink:
        """*sink*, counting its events first: a turn's (`turn`), or work between turns (`/compress`)."""
        def watch(event: Event) -> None:
            self._observe(event)
            sink(event)

        return watch

    def _observe(self, event: Event) -> None:
        match event:
            case CompactionEnded():
                self._compaction(event)
                return
            case RouteChanged(notice=FellBack() as fell):
                self._recorder.record(m.Fallback(m.model_error_class(fell.reason.value),
                                                 provider_name(fell.previous), provider_name(fell.route)))
                return
            case _:
                pass
        turn = self._turn
        if turn is None:
            return
        match event:
            case MessageStarted():
                turn.call = _Call(self._clock())
            case TextDelta() | ReasoningDelta():
                if turn.call is not None and turn.call.first_chunk is None:
                    turn.call.first_chunk = self._clock()
            case Retrying():
                turn.retries += 1
                if turn.call is not None:
                    turn.call.retry = m.model_error_class(event.reason)
            case Replied():
                self._replied(turn, event)
            case ToolStarted():
                turn.tool_starts[event.call.id] = self._clock()
            case LoopGuarded(marks=marks):
                # a detector that keeps firing is one stuck turn, not N (`main`'s _record_guard)
                provider, model = turn.route or self._configured()
                for signal, detector in marks:
                    if (signal, detector) not in turn.guarded:
                        turn.guarded.add((signal, detector))
                        self._recorder.record(m.LoopGuard(detector, model, provider, signal))
            case QuestionOpened(question=pending) if isinstance(pending.question, Approval):
                turn.asking[pending.id] = pending.call.id if pending.call is not None else None
            case QuestionClosed() if event.id in turn.asking:
                self._approved(turn, turn.asking.pop(event.id), event)
            case ToolFinished():
                self._tool(turn, event)
            case TurnEnded():
                self._ended(turn, event.result)
            case _:
                pass

    def _replied(self, turn: _Turn, event: Replied) -> None:
        self._round_done(turn)
        call, turn.call = turn.call or _Call(self._clock()), None
        provider = provider_name(event.route)
        model = model_name(event.route, provider, event.reply.reported_model)
        turn.route = self._session.last_route = (provider, model)
        turn.calls += 1
        self._session.replies += 1
        now = self._clock()
        first = units.seconds((call.first_chunk if call.first_chunk is not None else now) - call.started)
        record = self._recorder.record
        record(m.ModelRoute("primary", call.retry or "none", model, "success", provider, m.ttft_bucket(first)))
        reply = event.reply
        if reply.usage is not None:
            for kind, amount in _tokens(reply.usage):
                if amount > 0:
                    record(m.ModelTokens("none", "primary", model, provider, kind, amount))
            turn.tokens += max(0, reply.usage.total_tokens or reply.usage.prompt_tokens + reply.usage.completion_tokens)
            turn.tokens_known = True
            self._observe_peak((provider, model), reply.usage.prompt_tokens)
        record(m.ModelReplyIssue(reply_issue(reply), model, provider))
        if reply.tool_calls:
            connectors = sum(c.name.lower().startswith(CONNECTOR_PREFIX) for c in reply.tool_calls)
            share: Literal["all", "none", "some"] = (
                "none" if not connectors else "all" if connectors == len(reply.tool_calls) else "some")
            record(m.ToolBatch(share, model, provider, m.count_bucket(len(reply.tool_calls))))
            surface = self._surface()
            narrowed = self._who.entrypoint in NARROWED
            for call_made in reply.tool_calls:
                issue = call_issue(call_made.name, call_made.arguments, surface)
                record(m.ModelToolQuality("primary", issue, model, provider))
                name = call_made.name
                if issue == "unknown_tool" and not narrowed and name in surface.toolsets \
                        and name not in NOT_IN_MAIN and name not in surface.deferred:
                    record(m.ToolUnavailable(model, provider, name))

    def _tool(self, turn: _Turn, event: ToolFinished) -> None:
        started = turn.tool_starts.pop(event.call.id, None)
        if event.status is Status.UNKNOWN_TOOL:
            return   # no tool ran: `main` refuses the name before any tool hook fires
        elapsed = units.millis((self._clock() - started) * 1000) if started is not None else None
        surface = self._surface()
        category = tool_category(event.call.name, toolset_of(event.call.name, surface))
        outcome = _OUTCOMES[event.status]
        latency = m.latency_bucket(elapsed) if elapsed is not None else "unknown"
        turn.tools += 1
        self._session.tools += 1
        if event.status not in (Status.NOT_RUN, Status.OUTCOME_UNKNOWN):
            turn.round.append((tool_name(event.call.name, surface), tool_failed(event)))
        if self._typed:
            self._session.used.add(self._toolset_name(toolset_of(event.call.name, surface)))
        record = self._recorder.record
        record(m.ToolCallCount(turn.approvals.pop(event.call.id, "not_required"), outcome, category))
        record(m.ToolUsage(_ERRORS[event.status], outcome, tool_name(event.call.name, surface)))
        record(m.ToolLatency(latency, "unknown", category))
        produced = event.produced if event.produced is not None else len(event.content)
        record(m.ToolOutputTruncation(m.output_size_bucket(produced), tool_name(event.call.name, surface),
                                      "yes" if event.capped else "no"))

    def _round_done(self, turn: _Turn) -> None:
        """A round of tool results is complete: each failed tool of the round before it is resolved against
        this round (the next call to the same tool is its retry; with none, the round's first call is what
        the model tried instead), and this round's failures wait for the next (`main`'s
        `finish_tool_round`)."""
        outcomes, turn.round = turn.round, []
        if not outcomes or self._who.entrypoint == "background":
            return
        if turn.failing:
            provider, model = turn.route or self._configured()
            for tool in turn.failing:
                same = next((failed for name, failed in outcomes if name == tool), None)
                failed = outcomes[0][1] if same is None else same
                self._recorder.record(m.ToolRecovery(model, "error" if failed else "success",
                                                     "different" if same is None else "same", provider, tool))
        turn.failing = [name for name, failed in outcomes if failed]

    def _approved(self, turn: _Turn, call: str | None, closed: QuestionClosed) -> None:
        """`hermes.tool_approval.count` for one approval prompt (`main`'s `record_approval`); a tool call's
        answer also goes on that call's `hermes.tool_call.count`."""
        outcome = approval_outcome(closed)
        if call is not None:
            turn.approvals[call] = outcome
        self._recorder.record(m.ToolApproval("tool_call" if call is not None else "unattributed", outcome))

    def _ended(self, turn: _Turn, result: TurnResult) -> None:
        self._turn = None
        now = self._clock()
        outcome, end_reason, termination = _terminal(result)
        who = self._who
        record = self._recorder.record
        session = self._session
        self._round_done(turn)
        if turn.failing and who.entrypoint != "background":   # failed calls the model never followed with another
            provider, model = turn.route or self._configured()
            answered = result.reason is EndReason.ANSWER and bool(result.text.strip())
            for tool in turn.failing:
                record(m.ToolRecovery(model, "no_tool_call" if answered else "gave_up", "none", provider, tool))
        if result.reason is EndReason.BUDGET:
            turn.call = None   # the cap's closing summary request is not one of the turn's model calls
            provider, model = turn.route or self._configured()
            record(m.LoopGuard("iteration_budget", model, provider, "iteration_cap"))
        if turn.call is not None:   # a call in flight when the turn ended: failed or cancelled
            route = turn.route = self._configured()
            turn.calls += 1
            failure = m.model_error_class(result.failure.reason.value) if result.failure is not None else "unknown"
            cancelled = result.reason is EndReason.INTERRUPTED
            record(m.ModelRoute("primary", "none" if cancelled else failure, route[1],
                                "cancelled" if cancelled else "failed", route[0], "unknown"))
            session.last_route = route
            if session.peak is None:
                session.peak = (route, -1, 0)
            session.limit_hit |= failure in ("context_overflow", "payload_too_large")
        failure_class = (m.task_failure_class(result.failure.reason.value) if result.failure is not None else "other"
                         ) if outcome == "failed" else "none"
        record(m.TaskFinished(end_reason, who.entrypoint, who.surface, failure_class, outcome, who.platform,
                              termination))
        record(m.TaskDuration(m.duration_bucket(units.millis((now - turn.started) * 1000)), who.surface, outcome,
                              m.count_bucket(turn.retries)))
        if self._typed and who.entrypoint not in UNATTENDED:
            provider, model = turn.route or ("unknown", "unknown")
            cost: dict[str, m.CostOutcome] = {"success": "completed", "cancelled": "interrupted"}
            record(m.TaskCost(m.activity_bucket(turn.calls), model, cost.get(outcome, "failed"), provider,
                              m.tokens_bucket(turn.tokens if turn.tokens_known else None),
                              m.activity_bucket(turn.tools)))
        if not session.turns:
            session.first_start = turn.started
        session.turns += 1
        session.failed += outcome == "failed"
        session.last = outcome
        session.last_end = now
        session.calls += turn.calls
        session.failure = (now, turn.route or session.last_route) if outcome == "failed" else None
        self._recorder.flush()

    def _compaction(self, event: CompactionEnded) -> None:
        """`hermes.compression.count` for one attempt, in `main`'s classes (`shared_metrics_fields`)."""
        outcome, failure = compaction_class(event)
        trigger = _COMPACTION_TRIGGERS.get(event.trigger, "other")
        self._recorder.record(m.Compression(m.fill_bucket(event.tokens, self._window()), failure, outcome, trigger))

    def _configured(self) -> tuple[str, str]:
        route = self._route()
        provider = provider_name(route)
        return provider, model_name(route, provider)

    def _observe_peak(self, route: tuple[str, str], tokens: int) -> None:
        session, window = self._session, self._window()
        if session.peak is None or session.peak[2] <= 0:
            session.peak = (route, tokens, window) if window > 0 else (session.peak or (route, -1, 0))
        elif window > 0 and tokens / window > session.peak[1] / session.peak[2]:
            session.peak = (route, tokens, window)

    def _toolset_name(self, toolset: str) -> str:
        """A shipped toolset's own name; MCP servers, plugins and user toolsets read `custom`."""
        return toolset if toolset in self._shipped_toolsets else "custom"

    def end(self) -> None:
        """The conversation ended (its surface closed it, or the session closed without that): one
        `hermes.session.count`, its context peak, and for a conversation a person attended its tool
        overhead, each toolset it carried, and a quick abandon (closed within a minute of a failed
        turn). Nothing for a delegated child or a conversation that never ran a turn; once only."""
        session, who = self._session, self._who
        if not session.turns or who.entrypoint == "delegated":
            return
        self._session = _Session()
        record = self._recorder.record
        active = units.millis(max(0.0, session.last_end - session.first_start) * 1000)
        record(m.SessionCount(
            m.session_duration_bucket(active), who.entrypoint, who.surface, m.count_bucket(session.failed),
            session.last, m.long_size_bucket(session.turns + session.replies + session.tools),
            m.long_size_bucket(session.calls), who.platform, m.long_size_bucket(session.tools),
            m.size_bucket(session.turns)))
        if session.peak is not None:
            (provider, model), tokens, window = session.peak
            known = window > 0
            record(m.ContextPeak("yes" if session.limit_hit else "no", model,
                                 m.fill_bucket(tokens, window) if known else "unknown", provider,
                                 m.window_bucket(window) if known else "unknown"))
        if who.entrypoint not in UNATTENDED:
            self._attended_rows(session)
        self._recorder.flush()

    def _attended_rows(self, session: _Session) -> None:
        record, surface = self._recorder.record, self._surface()
        names = {_function_name(tool) for tool in surface.tools}   # what each request carried
        names.discard("")
        toolsets = {self._toolset_name(toolset_of(name, surface)) for name in names}
        record(m.ToolOverhead(m.size_bucket(len(names)), self._who.surface,
                              m.schema_tokens_bucket(_schema_tokens(surface))))
        for toolset in sorted(toolsets):
            record(m.ToolEnabledUnused(toolset, "yes" if toolset in session.used else "no"))
        if session.failure is not None and self._clock() - session.failure[0] <= QUICK_ABANDON:
            provider, model = session.failure[1]
            record(m.ModelFriction(model, provider, "quick_abandon"))


def _terminal(result: TurnResult) -> tuple[m.TaskOutcome, m.EndReason, m.Termination]:
    """`main`'s (outcome, end reason, termination) of a turn, by how it ended. A plugin's pre-LLM veto
    is an answer here as in `main` (its block message is the turn's reply: `completed`)."""
    match result.reason:
        case EndReason.INTERRUPTED:
            return "cancelled", "user_cancelled", "user_cancelled"
        case EndReason.BUDGET:
            return "failed", "iteration_limit", "system_aborted"
        case EndReason.ANSWER | EndReason.ERROR:   # `main`: local_processing_error is not a failed turn
            return "success", "completed", "none"
        case EndReason.MODEL_ERROR | EndReason.TRUNCATED:
            return "failed", "failed", "none"
        case EndReason.REFUSED:   # `Session.turn` refuses before a metered turn starts, as `main` counts none
            raise AssertionError("a refused message never starts a metered turn")
