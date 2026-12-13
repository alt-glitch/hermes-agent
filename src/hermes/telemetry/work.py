"""The counters of the agent's own work: tool calls, model replies, turn cost, compression, routes.

Each counter is a frozen dataclass whose fields are `main`'s dimensions with `main`'s closed values
(`hermes_cli/observability/shared_metrics_contract.py`, the harness, efficiency, model, loop and
connector modules). A tool's own name travels only when Hermes ships it (`tool_name`): an MCP
server's tool reads `mcp`, a connector's `connector`, a plugin's `plugin`.
"""

import enum
from dataclasses import dataclass
from functools import cache
from typing import Final

from hermes.telemetry.contract import (
    MODEL_ID_MAX,
    PROVIDER_ID_MAX,
    CallRole,
    Count,
    Counter,
    ErrorClass,
    Metric,
    Surface,
    _bucket,
    _is_identifier,
    _require,
)

MCP_PREFIX: Final = "mcp_"
CONNECTOR_PREFIX: Final = "connectors__"
BRIDGE_TOOLS: Final = frozenset({"tool_call", "tool_describe", "tool_search"})
# Tools this build ships that `main` does not (`main` has no such names in its vocabulary): a call
# to one reads as a plugin's, as it would in `main`, where these are plugin tools or absent.
NOT_IN_MAIN: Final = frozenset({"a2a_call", "a2a_discover", "a2a_history", "a2a_list", "a2a_orchestrate",
                                "kanban_schedule"})
# Toolsets this build ships under names `main` does not use: they read `custom`.
_TOOLSETS_NOT_IN_MAIN: Final = frozenset({"a2a", "browser-cdp", "browser-use"})


@cache
def shipped_tools() -> dict[str, str]:
    """Every built-in tool `main` also names, with its toolset."""
    from hermes.tools.registry import load   # the spec table, read once per process

    return {name: spec.toolset for name, spec in load().items() if name not in NOT_IN_MAIN}


@cache
def shipped_toolsets() -> frozenset[str]:
    from hermes.tools.toolsets import TOOLSETS

    return frozenset(TOOLSETS) - _TOOLSETS_NOT_IN_MAIN


def route_ids(provider: str, model: str) -> None:
    _require(_is_identifier(model, MODEL_ID_MAX) and _is_identifier(provider, PROVIDER_ID_MAX), "route")


# -- tools -----------------------------------------------------------------------------------------------


class ToolCategory(enum.StrEnum):
    BROWSER = "browser"
    CODE_EXECUTION = "code_execution"
    COMMUNICATION = "communication"
    COMPUTER_USE = "computer_use"
    CONNECTOR = "connector"
    DELEGATION = "delegation"
    FILE = "file"
    HOME_AUTOMATION = "home_automation"
    MCP = "mcp"
    MEDIA = "media"
    MEMORY = "memory"
    OTHER = "other"
    PLANNING = "planning"
    PROJECT = "project"
    SCHEDULER = "scheduler"
    SKILL = "skill"
    TERMINAL = "terminal"
    UNKNOWN = "unknown"
    WEB = "web"


_CATEGORY_EXACT: Final = {**{c.value: c for c in ToolCategory},
                          "clarify": ToolCategory.PLANNING, "kanban": ToolCategory.PLANNING,
                          "todo": ToolCategory.PLANNING, "session_search": ToolCategory.MEMORY,
                          "cronjob": ToolCategory.SCHEDULER, "skills": ToolCategory.SKILL, "x_search": ToolCategory.WEB}
_CATEGORY_PREFIXES: Final = (
    (("mcp",), ToolCategory.MCP), (("browser",), ToolCategory.BROWSER),
    (("image", "tts", "video", "vision"), ToolCategory.MEDIA), (("homeassistant",), ToolCategory.HOME_AUTOMATION),
    (("discord", "email", "feishu", "hermes-yuanbao", "slack", "sms"), ToolCategory.COMMUNICATION),
)


def tool_category(name: str, toolset: str | None) -> ToolCategory:
    """`main`'s category: a connector's call by its name, anything else by its toolset."""
    if name.startswith(CONNECTOR_PREFIX):
        return ToolCategory.CONNECTOR
    text = (toolset or "").strip().lower()
    if not text:
        return ToolCategory.UNKNOWN
    if text in _CATEGORY_EXACT:
        return _CATEGORY_EXACT[text]
    return next((category for prefixes, category in _CATEGORY_PREFIXES if text.startswith(prefixes)),
                ToolCategory.OTHER)


def tool_name(name: str, toolset: str | None = None) -> str:
    """A shipped tool's own name; a connector's, an MCP server's and a plugin's read as their kind."""
    if name in shipped_tools() or name in BRIDGE_TOOLS:
        return name
    if not name:
        return "unknown"
    if name.startswith(CONNECTOR_PREFIX):
        return "connector"
    return "mcp" if name.startswith(MCP_PREFIX) or tool_category(name, toolset) is ToolCategory.MCP else "plugin"


def toolset_name(toolset: str | None) -> str:
    """A shipped toolset's own name; an MCP server's, a plugin's or the user's read `custom`."""
    return toolset if toolset is not None and toolset in shipped_toolsets() else "custom"


class ToolOutcome(enum.StrEnum):
    BLOCKED = "blocked"
    CANCELLED = "cancelled"
    FAILED = "failed"
    SUCCESS = "success"
    TIMED_OUT = "timed_out"
    UNKNOWN = "unknown"


class ToolError(enum.StrEnum):
    ALIAS = "alias"
    BLOCKED = "blocked"
    CONNECTION_REQUIRED = "connection_required"
    CONNECTOR_BACKEND = "connector_backend"
    CONTRACT_VIOLATION = "contract_violation"
    EXCEPTION = "exception"
    INTERRUPTED = "interrupted"
    INVALID_ARGUMENTS = "invalid_arguments"
    NONE = "none"
    NOT_ALLOWED = "not_allowed"
    TIMEOUT = "timeout"
    TOOL_ERROR = "tool_error"
    UNKNOWN = "unknown"


class ApprovalOutcome(enum.StrEnum):
    APPROVED = "approved"
    CANCELLED = "cancelled"
    DENIED = "denied"
    NOT_REQUIRED = "not_required"
    TIMED_OUT = "timed_out"
    UNKNOWN = "unknown"


class ToolLatency(enum.StrEnum):
    LT_100MS = "lt_100ms"
    MS100_TO_250MS = "100ms_to_250ms"
    MS250_TO_500MS = "250ms_to_500ms"
    MS500_TO_1S = "500ms_to_1s"
    S1_TO_2S = "1s_to_2s"
    S2_TO_5S = "2s_to_5s"
    S5_TO_10S = "5s_to_10s"
    S10_TO_30S = "10s_to_30s"
    GTE_30S = "gte_30s"
    UNKNOWN = "unknown"


def tool_latency_bucket(milliseconds: float) -> ToolLatency:
    return _bucket(max(0.0, milliseconds), (
        (100, ToolLatency.LT_100MS), (250, ToolLatency.MS100_TO_250MS), (500, ToolLatency.MS250_TO_500MS),
        (1_000, ToolLatency.MS500_TO_1S), (2_000, ToolLatency.S1_TO_2S), (5_000, ToolLatency.S2_TO_5S),
        (10_000, ToolLatency.S5_TO_10S), (30_000, ToolLatency.S10_TO_30S)), ToolLatency.GTE_30S)


class RetryCount(enum.StrEnum):
    """A tool call's explicit retries; Hermes records none, so `unknown` (as `main` reads it)."""

    UNKNOWN = "unknown"


def _shipped_name(name: str) -> None:
    _require(name in shipped_tools() or name in BRIDGE_TOOLS or name in {"connector", "mcp", "plugin", "unknown"},
             "tool_name")


@dataclass(frozen=True, slots=True)
class ToolCallCount(Counter):
    METRIC = Metric.TOOL_CALL
    approval_outcome: ApprovalOutcome
    outcome: ToolOutcome
    tool_category: ToolCategory


@dataclass(frozen=True, slots=True)
class ToolCallLatency(Counter):
    METRIC = Metric.TOOL_LATENCY
    latency_bucket: ToolLatency
    retry_count_bucket: RetryCount
    tool_category: ToolCategory


@dataclass(frozen=True, slots=True)
class ToolUsage(Counter):
    METRIC = Metric.TOOL_USAGE
    error_class: ToolError
    outcome: ToolOutcome
    tool_name: str          # `tool_name(...)`

    def __post_init__(self) -> None:
        _shipped_name(self.tool_name)


class Attribution(enum.StrEnum):
    TOOL_CALL = "tool_call"
    UNATTRIBUTED = "unattributed"


@dataclass(frozen=True, slots=True)
class ToolApproval(Counter):
    METRIC = Metric.TOOL_APPROVAL
    attribution: Attribution
    outcome: ApprovalOutcome


class ConnectorShare(enum.StrEnum):
    ALL = "all"
    NONE = "none"
    SOME = "some"


@dataclass(frozen=True, slots=True)
class ToolBatch(Counter):
    """One model reply's tool calls (a `tool_call` batch counted entry by entry)."""

    METRIC = Metric.TOOL_BATCH
    connector_share: ConnectorShare
    model: str
    provider: str
    size_bucket: Count

    def __post_init__(self) -> None:
        route_ids(self.provider, self.model)


class CallIssue(enum.StrEnum):
    EMPTY_ARGUMENTS = "empty_arguments"
    INVALID_JSON = "invalid_json"
    NONE = "none"
    REPAIRED = "repaired"
    SCHEMA_MISMATCH = "schema_mismatch"
    UNKNOWN_TOOL = "unknown_tool"


@dataclass(frozen=True, slots=True)
class ModelToolQuality(Counter):
    METRIC = Metric.MODEL_TOOL_QUALITY
    call_role: CallRole
    issue: CallIssue
    model: str
    provider: str

    def __post_init__(self) -> None:
        route_ids(self.provider, self.model)


@dataclass(frozen=True, slots=True)
class ToolUnavailable(Counter):
    """A model called a tool Hermes ships that this conversation did not enable."""

    METRIC = Metric.TOOL_UNAVAILABLE
    model: str
    provider: str
    tool_name: str

    def __post_init__(self) -> None:
        route_ids(self.provider, self.model)
        _require(self.tool_name in shipped_tools(), "tool_name")


class ReplyIssue(enum.StrEnum):
    EMPTY = "empty"
    NONE = "none"
    REASONING_ONLY = "reasoning_only"
    REFUSAL = "refusal"
    TRUNCATED_LENGTH = "truncated_length"


@dataclass(frozen=True, slots=True)
class ModelReplyIssue(Counter):
    METRIC = Metric.MODEL_REPLY_ISSUE
    issue: ReplyIssue
    model: str
    provider: str

    def __post_init__(self) -> None:
        route_ids(self.provider, self.model)


class OutputSize(enum.StrEnum):
    LT_1K = "lt_1k"
    K1_TO_10K = "1k_to_10k"
    K10_TO_50K = "10k_to_50k"
    K50_TO_100K = "50k_to_100k"
    K100_TO_500K = "100k_to_500k"
    GTE_500K = "gte_500k"
    UNKNOWN = "unknown"


def output_size_bucket(size: int) -> OutputSize:
    return _bucket(max(0, size), ((1_000, OutputSize.LT_1K), (10_000, OutputSize.K1_TO_10K),
                                  (50_000, OutputSize.K10_TO_50K), (100_000, OutputSize.K50_TO_100K),
                                  (500_000, OutputSize.K100_TO_500K)), OutputSize.GTE_500K)


class YesNo(enum.StrEnum):
    NO = "no"
    YES = "yes"


def yes_no(value: bool) -> YesNo:
    return YesNo.YES if value else YesNo.NO


@dataclass(frozen=True, slots=True)
class ToolOutputTruncation(Counter):
    METRIC = Metric.TOOL_OUTPUT_TRUNCATION
    original_size_bucket: OutputSize
    tool: str
    truncated: YesNo

    def __post_init__(self) -> None:
        _shipped_name(self.tool)


class NextOutcome(enum.StrEnum):
    ERROR = "error"
    GAVE_UP = "gave_up"
    NO_TOOL_CALL = "no_tool_call"
    SUCCESS = "success"


class NextTool(enum.StrEnum):
    DIFFERENT = "different"
    NONE = "none"
    SAME = "same"


@dataclass(frozen=True, slots=True)
class ToolRecovery(Counter):
    """What the model did after a failed tool call."""

    METRIC = Metric.TOOL_RECOVERY
    model: str
    next_outcome: NextOutcome
    next_tool: NextTool
    provider: str
    tool: str

    def __post_init__(self) -> None:
        route_ids(self.provider, self.model)
        _shipped_name(self.tool)


class GuardDetector(enum.StrEnum):
    EXACT_FAILURE = "exact_failure"
    IDEMPOTENT_NO_PROGRESS = "idempotent_no_progress"
    IDENTICAL_CALL_STREAK = "identical_call_streak"
    IDENTICAL_CYCLE = "identical_cycle"
    ITERATION_BUDGET = "iteration_budget"
    SAME_TOOL_FAILURE = "same_tool_failure"
    SUBAGENT_CAP = "subagent_cap"
    WEB_SEARCH_CAP = "web_search_cap"


class GuardSignal(enum.StrEnum):
    ITERATION_CAP = "iteration_cap"
    LOOP_DETECTED = "loop_detected"
    REPEATED_TOOL_CALL = "repeated_tool_call"


@dataclass(frozen=True, slots=True)
class LoopGuard(Counter):
    METRIC = Metric.LOOP_GUARD
    detector: GuardDetector
    model: str
    provider: str
    signal: GuardSignal

    def __post_init__(self) -> None:
        route_ids(self.provider, self.model)


# -- what a turn cost ------------------------------------------------------------------------------------


class Activity(enum.StrEnum):
    N0 = "0"
    N1 = "1"
    N2 = "2"
    N3_TO_5 = "3_to_5"
    N6_TO_10 = "6_to_10"
    N11_TO_25 = "11_to_25"
    N26_TO_50 = "26_to_50"
    N51_TO_100 = "51_to_100"
    GTE_101 = "gte_101"


def activity_bucket(count: int) -> Activity:
    return _bucket(max(0, count), ((1, Activity.N0), (2, Activity.N1), (3, Activity.N2), (6, Activity.N3_TO_5),
                                   (11, Activity.N6_TO_10), (26, Activity.N11_TO_25), (51, Activity.N26_TO_50),
                                   (101, Activity.N51_TO_100)), Activity.GTE_101)


class Tokens(enum.StrEnum):
    LT_2K = "lt_2k"
    K2_TO_10K = "2k_to_10k"
    K10_TO_50K = "10k_to_50k"
    K50_TO_200K = "50k_to_200k"
    K200_TO_1M = "200k_to_1m"
    GTE_1M = "gte_1m"
    UNKNOWN = "unknown"


def tokens_bucket(tokens: int | None) -> Tokens:
    if tokens is None:
        return Tokens.UNKNOWN
    return _bucket(max(0, tokens), ((2_000, Tokens.LT_2K), (10_000, Tokens.K2_TO_10K), (50_000, Tokens.K10_TO_50K),
                                    (200_000, Tokens.K50_TO_200K), (1_000_000, Tokens.K200_TO_1M)), Tokens.GTE_1M)


class CostOutcome(enum.StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


@dataclass(frozen=True, slots=True)
class TaskCost(Counter):
    """One attended turn's spend."""

    METRIC = Metric.TASK_COST
    api_calls_bucket: Activity
    model: str
    outcome: CostOutcome
    provider: str
    tokens_bucket: Tokens
    tool_calls_bucket: Activity

    def __post_init__(self) -> None:
        route_ids(self.provider, self.model)


class WasteReason(enum.StrEnum):
    INTERRUPT = "interrupt"
    RETRY = "retry"
    UNDO = "undo"


@dataclass(frozen=True, slots=True)
class WastedTokens(Counter):
    METRIC = Metric.WASTED_TOKENS
    model: str
    provider: str
    reason: WasteReason
    tokens_bucket: Tokens

    def __post_init__(self) -> None:
        route_ids(self.provider, self.model)


class FrictionSignal(enum.StrEnum):
    INTERRUPT = "interrupt"
    QUICK_ABANDON = "quick_abandon"
    RETRY = "retry"
    SWITCH_AWAY = "switch_away"
    UNDO = "undo"


@dataclass(frozen=True, slots=True)
class ModelFriction(Counter):
    METRIC = Metric.MODEL_FRICTION
    model: str
    provider: str
    signal: FrictionSignal

    def __post_init__(self) -> None:
        route_ids(self.provider, self.model)


class Fill(enum.StrEnum):
    LT_50 = "lt_50"
    P50_TO_75 = "50_to_75"
    P75_TO_90 = "75_to_90"
    P90_TO_100 = "90_to_100"
    GTE_100 = "gte_100"
    UNKNOWN = "unknown"


def fill_bucket(tokens: float | None, window: float | None) -> Fill:
    if tokens is None or not window:
        return Fill.UNKNOWN
    return _bucket(100 * tokens / window, ((50, Fill.LT_50), (75, Fill.P50_TO_75), (90, Fill.P75_TO_90),
                                           (100, Fill.P90_TO_100)), Fill.GTE_100)


class Window(enum.StrEnum):
    LT_32K = "lt_32k"
    K32_TO_128K = "32k_to_128k"
    K128_TO_256K = "128k_to_256k"
    K256_TO_1M = "256k_to_1m"
    GTE_1M = "gte_1m"
    UNKNOWN = "unknown"


def window_bucket(window: float | None) -> Window:
    if not window:
        return Window.UNKNOWN
    return _bucket(window, ((32_000, Window.LT_32K), (128_000, Window.K32_TO_128K), (256_000, Window.K128_TO_256K),
                            (1_000_000, Window.K256_TO_1M)), Window.GTE_1M)


@dataclass(frozen=True, slots=True)
class ContextPeak(Counter):
    """The fullest a conversation's context got, against the model that served it."""

    METRIC = Metric.CONTEXT_PEAK
    limit_hit: YesNo
    model: str
    peak_fill_bucket: Fill
    provider: str
    window_bucket: Window

    def __post_init__(self) -> None:
        route_ids(self.provider, self.model)


class TurnsBefore(enum.StrEnum):
    N1 = "1"
    N2_TO_3 = "2_to_3"
    N4_TO_10 = "4_to_10"
    N11_TO_30 = "11_to_30"
    GTE_31 = "gte_31"


def turns_before_bucket(turns: int) -> TurnsBefore:
    return _bucket(max(1, turns), ((2, TurnsBefore.N1), (4, TurnsBefore.N2_TO_3), (11, TurnsBefore.N4_TO_10),
                                   (31, TurnsBefore.N11_TO_30)), TurnsBefore.GTE_31)


@dataclass(frozen=True, slots=True)
class ModelSwitchAfter(Counter):
    """How many turns a model served before the person switched away from it."""

    METRIC = Metric.MODEL_SWITCH_AFTER
    model: str
    provider: str
    turns_before_switch_bucket: TurnsBefore

    def __post_init__(self) -> None:
        route_ids(self.provider, self.model)


@dataclass(frozen=True, slots=True)
class ModelSwitch(Counter):
    METRIC = Metric.MODEL_SWITCH
    execution_surface: Surface
    from_provider: str
    to_provider: str

    def __post_init__(self) -> None:
        _require(_is_identifier(self.from_provider, PROVIDER_ID_MAX)
                 and _is_identifier(self.to_provider, PROVIDER_ID_MAX), "provider")


@dataclass(frozen=True, slots=True)
class Fallback(Counter):
    METRIC = Metric.FALLBACK
    error_class: ErrorClass
    from_provider: str
    to_provider: str

    def __post_init__(self) -> None:
        _require(_is_identifier(self.from_provider, PROVIDER_ID_MAX)
                 and _is_identifier(self.to_provider, PROVIDER_ID_MAX), "provider")


# -- compression and the prompt cache --------------------------------------------------------------------


class CompressionTrigger(enum.StrEnum):
    AUTO = "auto"
    MANUAL = "manual"
    OTHER = "other"
    OVERFLOW = "overflow"


class CompressionOutcome(enum.StrEnum):
    FAILED = "failed"
    SKIPPED = "skipped"
    SUCCESS = "success"


class CompressionFailure(enum.StrEnum):
    """Why an attempt did not commit cleanly (`main`'s attempt-log classes this build can tell)."""

    INSUFFICIENT_MESSAGES = "insufficient_messages"
    NO_COMPRESSIBLE_WINDOW = "no_compressible_window"
    NONE = "none"
    OTHER = "other"
    SNAPSHOT_STALE = "snapshot_stale"
    SUMMARY_GENERATION_FAILED = "summary_generation_failed"
    UNKNOWN = "unknown"
    WOULD_GROW = "would_grow"


@dataclass(frozen=True, slots=True)
class Compression(Counter):
    METRIC = Metric.COMPRESSION
    context_fill_bucket: Fill
    failure_class: CompressionFailure
    outcome: CompressionOutcome
    trigger: CompressionTrigger


class CacheCause(enum.StrEnum):
    CACHE_EXPIRED = "cache_expired"
    COMPRESSION = "compression"
    MODEL_SWITCH = "model_switch"
    PROVIDER_REPORTED_MISS = "provider_reported_miss"
    SYSTEM_PROMPT_REBUILD = "system_prompt_rebuild"
    TOOLSET_CHANGE = "toolset_change"


class Divergence(enum.StrEnum):
    ASSISTANT = "assistant"
    MODEL = "model"
    NONE = "none"
    NOT_MEASURED = "not_measured"
    OTHER = "other"
    SYSTEM = "system"
    TOOL = "tool"
    TOOLS = "tools"
    TRUNCATED = "truncated"
    UNKNOWN = "unknown"
    USER = "user"


@dataclass(frozen=True, slots=True)
class CacheBreak(Counter):
    METRIC = Metric.CACHE_BREAK
    cause: CacheCause
    model: str
    prefix_diverged_at: Divergence
    provider: str

    def __post_init__(self) -> None:
        route_ids(self.provider, self.model)


# -- what tools did --------------------------------------------------------------------------------------


class TerminalBackend(enum.StrEnum):
    DAYTONA = "daytona"
    DOCKER = "docker"
    LOCAL = "local"
    MANAGED_MODAL = "managed_modal"
    MODAL = "modal"
    OTHER = "other"
    SINGULARITY = "singularity"
    SSH = "ssh"
    VERCEL_SANDBOX = "vercel_sandbox"


class CommandKind(enum.StrEnum):
    BUILD = "build"
    CONTAINER = "container"
    FILE_OPS = "file_ops"
    GIT = "git"
    NETWORK = "network"
    NODE = "node"
    OTHER = "other"
    PACKAGE_MANAGER = "package_manager"
    PYTHON = "python"
    SHELL = "shell"
    SHELL_BUILTIN = "shell_builtin"
    TEST_RUNNER = "test_runner"


class TerminalOutcome(enum.StrEnum):
    KILLED = "killed"
    NONZERO = "nonzero"
    OK = "ok"
    TIMEOUT = "timeout"


@dataclass(frozen=True, slots=True)
class TerminalCommand(Counter):
    """One foreground command that reached an exit status (or Hermes' deadline)."""

    METRIC = Metric.TERMINAL_OUTCOME
    backend: TerminalBackend
    command_kind: CommandKind
    outcome: TerminalOutcome


class ExecutionKind(enum.StrEnum):
    BROWSER = "browser"
    CODE = "code"
    TERMINAL = "terminal"


class ExecutionOutcome(enum.StrEnum):
    FAILED = "failed"
    SUCCESS = "success"


# Each kind's backends (`main`'s `EXECUTION_BACKENDS_BY_KIND`); any other name reads `other`.
EXECUTION_BACKENDS: Final[dict[ExecutionKind, frozenset[str]]] = {
    ExecutionKind.TERMINAL: frozenset(TerminalBackend),
    ExecutionKind.CODE: frozenset({"local", "other", "remote"}),
    ExecutionKind.BROWSER: frozenset({"browser-use", "browserbase", "camofox", "cdp", "extension", "firecrawl",
                                      "lightpanda", "local", "other"}),
}


@dataclass(frozen=True, slots=True)
class ExecutionBackend(Counter):
    METRIC = Metric.EXECUTION_BACKEND
    backend: str
    error_class: ToolError
    kind: ExecutionKind
    outcome: ExecutionOutcome

    def __post_init__(self) -> None:
        _require(self.backend in EXECUTION_BACKENDS[self.kind], "backend")


class MatchStrategy(enum.StrEnum):
    BLOCK_ANCHOR = "block_anchor"
    CONTEXT_AWARE = "context_aware"
    ESCAPE_NORMALIZED = "escape_normalized"
    EXACT = "exact"
    INDENTATION_FLEXIBLE = "indentation_flexible"
    LINE_TRIMMED = "line_trimmed"
    NONE = "none"
    TRIMMED_BOUNDARY = "trimmed_boundary"
    UNICODE_NORMALIZED = "unicode_normalized"
    WHITESPACE_COLLAPSED = "whitespace_collapsed"
    WHITESPACE_NORMALIZED = "whitespace_normalized"


class EditMode(enum.StrEnum):
    REPLACE = "replace"
    V4A = "v4a"
    WHOLE_FILE = "whole_file"


class EditOutcome(enum.StrEnum):
    ALREADY_APPLIED = "already_applied"
    AMBIGUOUS = "ambiguous"
    APPLIED = "applied"
    FAILED = "failed"
    NO_MATCH = "no_match"


class EditTool(enum.StrEnum):
    PATCH = "patch"
    WRITE_FILE = "write_file"


@dataclass(frozen=True, slots=True)
class FileEdit(Counter):
    METRIC = Metric.FILE_EDIT
    match_strategy: MatchStrategy
    mode: EditMode
    outcome: EditOutcome
    tool: EditTool


class MemoryOpKind(enum.StrEnum):
    ADD = "add"
    OTHER = "other"
    READ = "read"
    REMOVE = "remove"
    REPLACE = "replace"
    SEARCH = "search"


class MemoryOutcome(enum.StrEnum):
    FAILED = "failed"
    REJECTED = "rejected"
    SUCCESS = "success"


class MemoryOrigin(enum.StrEnum):
    BACKGROUND_REVIEW = "background_review"
    FOREGROUND = "foreground"


class MemoryFailure(enum.StrEnum):
    AMBIGUOUS = "ambiguous"
    DISABLED = "disabled"
    DRIFT = "drift"
    EXCEPTION = "exception"
    GATE_REFUSED = "gate_refused"
    INVALID_ARGS = "invalid_args"
    MISSING_CONTENT = "missing_content"
    MISSING_OLD_TEXT = "missing_old_text"
    NO_MATCH = "no_match"
    NONE = "none"
    OTHER = "other"
    OVER_BUDGET = "over_budget"
    PROVIDER_ERROR = "provider_error"
    READ_FAILED = "read_failed"
    RETRY_CAP = "retry_cap"
    SCAN_BLOCKED = "scan_blocked"
    STAGED = "staged"
    STALE_ENTRY = "stale_entry"
    UNKNOWN = "unknown"
    WOULD_EMPTY = "would_empty"


@dataclass(frozen=True, slots=True)
class MemoryOp(Counter):
    METRIC = Metric.MEMORY_OP
    failure_class: MemoryFailure
    op: MemoryOpKind
    origin: MemoryOrigin
    outcome: MemoryOutcome
    provider: str           # "builtin", a memory provider Hermes ships, or "plugin"


class DelegationDepth(enum.StrEnum):
    D1 = "1"
    D2 = "2"
    D3 = "3"
    GTE_4 = "gte_4"


def delegation_depth(depth: int) -> DelegationDepth:
    return _bucket(max(1, depth), ((2, DelegationDepth.D1), (3, DelegationDepth.D2), (4, DelegationDepth.D3)),
                   DelegationDepth.GTE_4)


class DelegationMode(enum.StrEnum):
    BACKGROUND = "background"
    FOREGROUND = "foreground"


class DelegationOutcome(enum.StrEnum):
    CANCELLED = "cancelled"
    FAILED = "failed"
    PARTIAL = "partial"
    SUCCESS = "success"


@dataclass(frozen=True, slots=True)
class DelegationRun(Counter):
    """One `delegate_task` call, once all of its subagents reported back."""

    METRIC = Metric.DELEGATION_RUN
    depth: DelegationDepth
    mode: DelegationMode
    outcome: DelegationOutcome
    subagent_count_bucket: Count


class SearchScope(enum.StrEnum):
    BOTH = "both"
    CONNECTOR = "connector"
    LOCAL = "local"


class SearchOutcome(enum.StrEnum):
    CONNECTOR_UNAVAILABLE = "connector_unavailable"
    ERROR = "error"
    HITS = "hits"
    NO_HITS = "no_hits"


@dataclass(frozen=True, slots=True)
class ToolSearch(Counter):
    METRIC = Metric.TOOL_SEARCH
    hits_bucket: Count
    outcome: SearchOutcome
    scope: SearchScope


@dataclass(frozen=True, slots=True)
class ConnectorChain(Counter):
    """One connector call: how many searches led to it, whether it was described first."""

    METRIC = Metric.CONNECTOR_CHAIN
    described_first: YesNo
    outcome: ToolOutcome
    searches_before_bucket: Count


class SchemaTokens(enum.StrEnum):
    N0 = "0"
    LT_2K = "lt_2k"
    K2_TO_5K = "2k_to_5k"
    K5_TO_10K = "5k_to_10k"
    K10_TO_20K = "10k_to_20k"
    K20_TO_40K = "20k_to_40k"
    GTE_40K = "gte_40k"


def schema_tokens_bucket(tokens: int) -> SchemaTokens:
    return _bucket(max(0, tokens), ((1, SchemaTokens.N0), (2_000, SchemaTokens.LT_2K), (5_000, SchemaTokens.K2_TO_5K),
                                    (10_000, SchemaTokens.K5_TO_10K), (20_000, SchemaTokens.K10_TO_20K),
                                    (40_000, SchemaTokens.K20_TO_40K)), SchemaTokens.GTE_40K)


__all__ = [
    "BRIDGE_TOOLS",
    "CONNECTOR_PREFIX",
    "EXECUTION_BACKENDS",
    "MCP_PREFIX",
    "NOT_IN_MAIN",
    "Activity",
    "ApprovalOutcome",
    "Attribution",
    "CacheBreak",
    "CacheCause",
    "CallIssue",
    "CommandKind",
    "Compression",
    "CompressionFailure",
    "CompressionOutcome",
    "CompressionTrigger",
    "ConnectorChain",
    "ConnectorShare",
    "ContextPeak",
    "CostOutcome",
    "DelegationDepth",
    "DelegationMode",
    "DelegationOutcome",
    "DelegationRun",
    "Divergence",
    "EditMode",
    "EditOutcome",
    "EditTool",
    "ExecutionBackend",
    "ExecutionKind",
    "ExecutionOutcome",
    "Fallback",
    "FileEdit",
    "Fill",
    "FrictionSignal",
    "GuardDetector",
    "GuardSignal",
    "LoopGuard",
    "MatchStrategy",
    "MemoryFailure",
    "MemoryOp",
    "MemoryOpKind",
    "MemoryOrigin",
    "MemoryOutcome",
    "ModelFriction",
    "ModelReplyIssue",
    "ModelSwitch",
    "ModelSwitchAfter",
    "ModelToolQuality",
    "NextOutcome",
    "NextTool",
    "OutputSize",
    "ReplyIssue",
    "RetryCount",
    "SchemaTokens",
    "SearchOutcome",
    "SearchScope",
    "TaskCost",
    "TerminalBackend",
    "TerminalCommand",
    "TerminalOutcome",
    "ToolApproval",
    "ToolBatch",
    "ToolCallCount",
    "ToolCallLatency",
    "ToolCategory",
    "ToolError",
    "ToolLatency",
    "ToolOutcome",
    "ToolOutputTruncation",
    "ToolRecovery",
    "ToolSearch",
    "ToolUnavailable",
    "ToolUsage",
    "Tokens",
    "TurnsBefore",
    "WasteReason",
    "WastedTokens",
    "Window",
    "YesNo",
    "activity_bucket",
    "delegation_depth",
    "fill_bucket",
    "output_size_bucket",
    "schema_tokens_bucket",
    "shipped_tools",
    "shipped_toolsets",
    "tokens_bucket",
    "tool_category",
    "tool_latency_bucket",
    "tool_name",
    "toolset_name",
    "turns_before_bucket",
    "window_bucket",
    "yes_no",
]
