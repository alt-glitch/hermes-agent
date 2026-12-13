"""The shared-metrics contract: every counter this build records, with its closed dimensions.

A counter is one frozen dataclass. Its `METRIC` is the wire name, its fields are the dimensions,
each a closed `StrEnum` or an identifier already normalized by `hermes.telemetry.names`, so a
value the ingest would refuse cannot be built. The names, fields and values are `main`'s
(`hermes_cli/observability/shared_metrics_contract.py`, package schema `hermes.shared_metrics.v4`);
`tests/telemetry` checks every row this module can produce against `main`'s JSON schema. A build
records a subset of `main`'s counters, never a counter or a value `main` does not send.
"""

import dataclasses
import enum
import re
from dataclasses import dataclass
from typing import ClassVar, Final

from hermes.core.units import Millis, Seconds

NAMESPACE: Final = "hermes"


class Metric(enum.StrEnum):
    """A counter's name inside the ingest's `hermes` namespace; `wire` is the name a package carries."""

    CLIENT_ACTIVE = "client.active"
    SETUP_COMPLETED = "setup.completed"
    SLASH_COMMAND = "slash_command.count"
    STARTUP_LATENCY = "startup.latency"
    MILESTONE = "install.milestone"
    TASK_STARTED = "task_run.started"
    TASK_FINISHED = "task_run.finished"
    TASK_DURATION = "task_run.duration"
    MODEL_ROUTE = "model_route.count"
    MODEL_TOKENS = "model_tokens.sum"
    SESSION = "session.count"
    UPDATE_RUN = "update.run"
    DESKTOP_FEATURE_USE = "desktop.feature_use"
    DESKTOP_FRICTION = "desktop.friction"
    DESKTOP_ONBOARDING = "desktop.onboarding"
    DESKTOP_MODE_USE = "desktop.mode_use"
    DESKTOP_LONG_FRAMES = "desktop.long_frames.sum"
    DESKTOP_CONNECTIONS = "desktop.connections"
    DESKTOP_CONNECTION_SWITCH = "desktop.connection_switch"

    @property
    def wire(self) -> str:
        return f"{NAMESPACE}.{self.value}"

    @classmethod
    def from_wire(cls, name: str) -> Metric:
        """Raises ValueError for a name outside the namespace or not recorded by this build."""
        namespace, _, rest = name.partition(".")
        if namespace != NAMESPACE:
            raise ValueError(name)
        return cls(rest)


# Counters whose value is a summed quantity (tokens, frames) rather than one per event.
SUMS: Final = frozenset({Metric.MODEL_TOKENS, Metric.DESKTOP_LONG_FRAMES})

MODEL_ID_MAX: Final = 256
PROVIDER_ID_MAX: Final = 64
UNKNOWN: Final = "unknown"
_CHARACTERS: Final = frozenset("abcdefghijklmnopqrstuvwxyz0123456789._:/@+-")
_START: Final = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")
_COMMAND: Final = re.compile(r"[a-z][a-z0-9-]{0,63}")

# Auxiliary side tasks Hermes ships (`main`'s `_AUX_TASKS`); any other name reads `other`.
AUX_TASKS: Final = frozenset({
    "approval", "compression", "curator", "group_router", "kanban_decomposer", "mcp", "memory_query_rewrite",
    "profile_describer", "review", "title_generation", "triage_specifier", "tts_audio_tags", "vision", "voice_chat",
})

# Messaging platforms this build ships whose names are in `main`'s public platform vocabulary; any
# other platform (a plugin's) reads `plugin`.
GATEWAY_PLATFORMS: Final = frozenset({
    "a2a", "bluebubbles", "buzz", "dingtalk", "discord", "email", "feishu", "google_chat", "homeassistant", "irc",
    "line", "matrix", "mattermost", "ntfy", "photon", "qqbot", "raft", "relay", "signal", "simplex", "slack", "sms",
    "teams", "telegram", "webhook", "wecom", "weixin", "whatsapp", "whatsapp_cloud", "yuanbao",
})


def identifier(value: str, max_length: int) -> str:
    """A structurally safe identifier (lowercase, a closed alphabet, bounded), else `unknown`."""
    text = value.strip().lower()
    if not text or len(text) > max_length or text[0] not in _START or not _CHARACTERS.issuperset(text):
        return UNKNOWN
    return text


def _require(ok: bool, what: str) -> None:
    if not ok:
        raise ValueError(f"not a shared-metrics value: {what}")


def _is_identifier(value: str, max_length: int) -> bool:
    return identifier(value, max_length) == value


# -- shared taxonomies ---------------------------------------------------------------------------------


class Surface(enum.StrEnum):
    """`execution_surface`: where the work ran."""

    ACP = "acp"
    API = "api"
    BATCH = "batch"
    CLI = "cli"
    DESKTOP = "desktop"
    GATEWAY = "gateway"
    PYTHON = "python"
    SCHEDULED_TASK = "scheduled_task"
    TUI = "tui"
    OTHER = "other"
    UNKNOWN = "unknown"


class Entrypoint(enum.StrEnum):
    API = "api"
    BACKGROUND = "background"
    BATCH = "batch"
    DELEGATED = "delegated"
    GATEWAY_MESSAGE = "gateway_message"
    INTERACTIVE = "interactive"
    ONE_SHOT = "one_shot"
    OTHER = "other"
    PYTHON = "python"
    SCHEDULED_TASK = "scheduled_task"
    UNKNOWN = "unknown"


class TaskOutcome(enum.StrEnum):
    CANCELLED = "cancelled"
    FAILED = "failed"
    SUCCESS = "success"
    TIMED_OUT = "timed_out"
    UNKNOWN = "unknown"


class EndReason(enum.StrEnum):
    APPROVAL_DENIED = "approval_denied"
    COMPLETED = "completed"
    FAILED = "failed"
    GUARDRAIL_BLOCKED = "guardrail_blocked"
    ITERATION_LIMIT = "iteration_limit"
    SYSTEM_ABORTED = "system_aborted"
    TIMED_OUT = "timed_out"
    UNKNOWN = "unknown"
    USER_CANCELLED = "user_cancelled"


class Termination(enum.StrEnum):
    NONE = "none"
    SYSTEM_ABORTED = "system_aborted"
    TIMED_OUT = "timed_out"
    UNKNOWN = "unknown"
    USER_CANCELLED = "user_cancelled"


class ErrorClass(enum.StrEnum):
    """The model layer's failure reasons (`hermes.model.errors.Reason`), `main`'s `FailoverReason` set."""

    AUTH = "auth"
    AUTH_PERMANENT = "auth_permanent"
    BILLING = "billing"
    CONTENT_POLICY_BLOCKED = "content_policy_blocked"
    CONTEXT_OVERFLOW = "context_overflow"
    DATA_POLICY_DENIED = "data_policy_denied"
    FORMAT_ERROR = "format_error"
    GUARDRAIL_BLOCKED = "guardrail_blocked"
    IMAGE_CORRUPT = "image_corrupt"
    IMAGE_TOO_LARGE = "image_too_large"
    INCOMPLETE_RESPONSE = "incomplete_response"
    INVALID_ENCRYPTED_CONTENT = "invalid_encrypted_content"
    LLAMA_CPP_GRAMMAR_PATTERN = "llama_cpp_grammar_pattern"
    LONG_CONTEXT_TIER = "long_context_tier"
    MODEL_ENTITLEMENT = "model_entitlement"
    MODEL_NOT_FOUND = "model_not_found"
    MULTIMODAL_TOOL_CONTENT_UNSUPPORTED = "multimodal_tool_content_unsupported"
    NONE = "none"
    OAUTH_LONG_CONTEXT_BETA_FORBIDDEN = "oauth_long_context_beta_forbidden"
    OVERLOADED = "overloaded"
    PAYLOAD_TOO_LARGE = "payload_too_large"
    PROVIDER_POLICY_BLOCKED = "provider_policy_blocked"
    RATE_LIMIT = "rate_limit"
    REASONING_CONFIGURATION = "reasoning_configuration"
    REASONING_MANDATORY = "reasoning_mandatory"
    REGION_BLOCKED = "region_blocked"
    ROLE_ALTERNATION = "role_alternation"
    SERVER_ERROR = "server_error"
    SSL_CERT_VERIFICATION = "ssl_cert_verification"
    THINKING_SIGNATURE = "thinking_signature"
    TIMEOUT = "timeout"
    UNKNOWN = "unknown"
    UPSTREAM_BLOCKED = "upstream_blocked"
    UPSTREAM_RATE_LIMIT = "upstream_rate_limit"


class TaskFailure(enum.StrEnum):
    """`failure_class` on a finished task: a model error class, or why a turn failed without one."""

    NONE = "none"
    OTHER = "other"
    EMPTY_RESPONSE = "empty_response"
    CONTEXT_COMPRESSION = "context_compression"
    LOCAL_ERROR = "local_error"
    REPEATED_ERRORS = "repeated_errors"
    PERSISTENCE = "persistence"
    RESTART_LIMIT = "restart_limit"
    SESSION_BUSY = "session_busy"
    SHUTDOWN = "shutdown"
    EXCEPTION = "exception"
    UNKNOWN = "unknown"


class CallRole(enum.StrEnum):
    AUXILIARY = "auxiliary"
    PRIMARY = "primary"


class CallOutcome(enum.StrEnum):
    CANCELLED = "cancelled"
    FAILED = "failed"
    SUCCESS = "success"


class TokenType(enum.StrEnum):
    INPUT = "input"
    OUTPUT = "output"
    CACHE_READ = "cache_read"
    CACHE_WRITE = "cache_write"
    REASONING = "reasoning"


class Ttft(enum.StrEnum):
    LT_500MS = "lt_500ms"
    MS500_TO_1S = "500ms_to_1s"
    S1_TO_2S = "1s_to_2s"
    S2_TO_5S = "2s_to_5s"
    S5_TO_15S = "5s_to_15s"
    GTE_15S = "gte_15s"
    NOT_STREAMED = "not_streamed"
    UNKNOWN = "unknown"


class Duration(enum.StrEnum):
    LT_1S = "lt_1s"
    S1_TO_5S = "1s_to_5s"
    S5_TO_30S = "5s_to_30s"
    S30_TO_2M = "30s_to_2m"
    M2_TO_10M = "2m_to_10m"
    GTE_10M = "gte_10m"


class Count(enum.StrEnum):
    """A per-task count: 0, 1, 2, 3-5, 6-10, 11+."""

    N0 = "0"
    N1 = "1"
    N2 = "2"
    N3_TO_5 = "3_to_5"
    N6_TO_10 = "6_to_10"
    GTE_11 = "gte_11"


class Size(enum.StrEnum):
    """An install-scale count: 0, 1, 2, 3-5, 6-10, 11-25, 26-100, 101-250, 251+."""

    N0 = "0"
    N1 = "1"
    N2 = "2"
    N3_TO_5 = "3_to_5"
    N6_TO_10 = "6_to_10"
    N11_TO_25 = "11_to_25"
    N26_TO_100 = "26_to_100"
    N101_TO_250 = "101_to_250"
    GTE_251 = "gte_251"


class LongSize(enum.StrEnum):
    """A conversation-scale count: `Size` with 251-1000 and 1001+ at the top."""

    N0 = "0"
    N1 = "1"
    N2 = "2"
    N3_TO_5 = "3_to_5"
    N6_TO_10 = "6_to_10"
    N11_TO_25 = "11_to_25"
    N26_TO_100 = "26_to_100"
    N101_TO_250 = "101_to_250"
    N251_TO_1000 = "251_to_1000"
    GTE_1001 = "gte_1001"


class SessionDuration(enum.StrEnum):
    LT_1M = "lt_1m"
    M1_TO_5M = "1m_to_5m"
    M5_TO_30M = "5m_to_30m"
    M30_TO_2H = "30m_to_2h"
    H2_TO_8H = "2h_to_8h"
    GTE_8H = "gte_8h"


class ActiveMinutes(enum.StrEnum):
    ZERO = "0"
    LT_5M = "lt_5m"
    M5_TO_30M = "5m_to_30m"
    M30_TO_2H = "30m_to_2h"
    H2_TO_6H = "2h_to_6h"
    GTE_6H = "gte_6h"


def _bucket[E: enum.StrEnum](value: float, thresholds: tuple[tuple[float, E], ...], last: E) -> E:
    return next((label for upper, label in thresholds if value < upper), last)


def duration_bucket(milliseconds: Millis) -> Duration:
    return _bucket(max(0.0, milliseconds), ((1_000, Duration.LT_1S), (5_000, Duration.S1_TO_5S),
                                            (30_000, Duration.S5_TO_30S), (120_000, Duration.S30_TO_2M),
                                            (600_000, Duration.M2_TO_10M)), Duration.GTE_10M)


def count_bucket(count: int) -> Count:
    return _bucket(max(0, count), ((1, Count.N0), (2, Count.N1), (3, Count.N2), (6, Count.N3_TO_5),
                                   (11, Count.N6_TO_10)), Count.GTE_11)


def size_bucket(count: int) -> Size:
    return _bucket(max(0, count), ((1, Size.N0), (2, Size.N1), (3, Size.N2), (6, Size.N3_TO_5), (11, Size.N6_TO_10),
                                   (26, Size.N11_TO_25), (101, Size.N26_TO_100), (251, Size.N101_TO_250)), Size.GTE_251)


def long_size_bucket(count: int) -> LongSize:
    return _bucket(max(0, count), ((1, LongSize.N0), (2, LongSize.N1), (3, LongSize.N2), (6, LongSize.N3_TO_5),
                                   (11, LongSize.N6_TO_10), (26, LongSize.N11_TO_25), (101, LongSize.N26_TO_100),
                                   (251, LongSize.N101_TO_250), (1001, LongSize.N251_TO_1000)), LongSize.GTE_1001)


def session_duration_bucket(milliseconds: Millis) -> SessionDuration:
    minute = 60_000
    return _bucket(max(0.0, milliseconds), ((minute, SessionDuration.LT_1M), (5 * minute, SessionDuration.M1_TO_5M),
                                            (30 * minute, SessionDuration.M5_TO_30M),
                                            (120 * minute, SessionDuration.M30_TO_2H),
                                            (480 * minute, SessionDuration.H2_TO_8H)), SessionDuration.GTE_8H)


def active_minutes_bucket(milliseconds: Millis) -> ActiveMinutes:
    if milliseconds <= 0:
        return ActiveMinutes.ZERO
    return _bucket(milliseconds, ((300_000, ActiveMinutes.LT_5M), (1_800_000, ActiveMinutes.M5_TO_30M),
                                  (7_200_000, ActiveMinutes.M30_TO_2H), (21_600_000, ActiveMinutes.H2_TO_6H)),
                   ActiveMinutes.GTE_6H)


def ttft_bucket(seconds: Seconds) -> Ttft:
    return _bucket(max(0.0, seconds), ((0.5, Ttft.LT_500MS), (1.0, Ttft.MS500_TO_1S), (2.0, Ttft.S1_TO_2S),
                                       (5.0, Ttft.S2_TO_5S), (15.0, Ttft.S5_TO_15S)), Ttft.GTE_15S)


# -- counters --------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Counter:
    """A counter row's dimensions. Subclasses set `METRIC` and declare the fields."""

    METRIC: ClassVar[Metric]

    def dimensions(self) -> dict[str, str]:
        """The row as the store and the package carry it (field name -> value)."""
        return {f.name: str(getattr(self, f.name)) for f in dataclasses.fields(self)}


@dataclass(frozen=True, slots=True)
class ClientActive(Counter):
    METRIC = Metric.CLIENT_ACTIVE


class SetupSurface(enum.StrEnum):
    CLI = "cli"
    DESKTOP = "desktop"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class SetupCompleted(Counter):
    METRIC = Metric.SETUP_COMPLETED
    provider: str           # `names.provider` or "none"
    surface: SetupSurface

    def __post_init__(self) -> None:
        _require(self.provider == "none" or _is_identifier(self.provider, PROVIDER_ID_MAX), "provider")


class SlashKind(enum.StrEnum):
    """A command that is not a registry name: its own name never leaves the machine."""

    SKILL = "skill"
    PLUGIN = "plugin"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class SlashCommandUse(Counter):
    METRIC = Metric.SLASH_COMMAND
    command: str            # a registry command's canonical name, or a `SlashKind`
    execution_surface: Surface

    def __post_init__(self) -> None:
        _require(bool(_COMMAND.fullmatch(self.command)), "command")


class StartupSurface(enum.StrEnum):
    CLI = "cli"
    DESKTOP_ATTACH = "desktop_attach"
    GATEWAY_BOOT = "gateway_boot"
    SERVE_BOOT = "serve_boot"
    TUI = "tui"


class Latency(enum.StrEnum):
    LT_500MS = "lt_500ms"
    MS500_TO_1S = "500ms_to_1s"
    S1_TO_2S = "1s_to_2s"
    S2_TO_5S = "2s_to_5s"
    S5_TO_10S = "5s_to_10s"
    GTE_10S = "gte_10s"


def latency_bucket(milliseconds: Millis) -> Latency:
    return _bucket(max(0.0, milliseconds), ((500, Latency.LT_500MS), (1_000, Latency.MS500_TO_1S),
                                            (2_000, Latency.S1_TO_2S), (5_000, Latency.S2_TO_5S),
                                            (10_000, Latency.S5_TO_10S)), Latency.GTE_10S)


@dataclass(frozen=True, slots=True)
class StartupLatency(Counter):
    METRIC = Metric.STARTUP_LATENCY
    latency_bucket: Latency
    surface: StartupSurface


class Milestone(enum.StrEnum):
    FIRST_DELEGATION = "first_delegation"
    FIRST_LONG_SESSION = "first_long_session"
    FIRST_TASK_STARTED = "first_task_started"
    FIRST_TASK_SUCCESS = "first_task_success"
    FIRST_TOOL_SUCCESS = "first_tool_success"
    FIRST_GATEWAY_MESSAGE = "first_gateway_message"
    FIRST_SCHEDULED_TASK = "first_scheduled_task"
    SETUP_COMPLETED = "setup_completed"


class InstallAge(enum.StrEnum):
    LT_1H = "lt_1h"
    H1_TO_1D = "1h_to_1d"
    D1_TO_7D = "1d_to_7d"
    D7_TO_30D = "7d_to_30d"
    D30_TO_90D = "30d_to_90d"
    GTE_90D = "gte_90d"
    UNKNOWN = "unknown"


def install_age_bucket(seconds: Seconds | None) -> InstallAge:
    if seconds is None or seconds < 0:
        return InstallAge.UNKNOWN
    hour = 3_600
    return _bucket(seconds, ((hour, InstallAge.LT_1H), (24 * hour, InstallAge.H1_TO_1D),
                             (7 * 24 * hour, InstallAge.D1_TO_7D), (30 * 24 * hour, InstallAge.D7_TO_30D),
                             (90 * 24 * hour, InstallAge.D30_TO_90D)), InstallAge.GTE_90D)


@dataclass(frozen=True, slots=True)
class InstallMilestone(Counter):
    METRIC = Metric.MILESTONE
    install_age_bucket: InstallAge
    milestone: Milestone


_PLATFORMS: Final = GATEWAY_PLATFORMS | {"none", "plugin"}
_TASK_FAILURES: Final = frozenset(ErrorClass) - {ErrorClass.NONE} | frozenset(TaskFailure)


@dataclass(frozen=True, slots=True)
class TaskStarted(Counter):
    METRIC = Metric.TASK_STARTED
    entrypoint: Entrypoint
    execution_surface: Surface
    platform: str           # `names.gateway_platform`: "none" off the gateway

    def __post_init__(self) -> None:
        _require(self.platform in _PLATFORMS, "platform")


@dataclass(frozen=True, slots=True)
class TaskFinished(Counter):
    METRIC = Metric.TASK_FINISHED
    end_reason: EndReason
    entrypoint: Entrypoint
    execution_surface: Surface
    failure_class: str      # an `ErrorClass` other than none, or a `TaskFailure`
    outcome: TaskOutcome
    platform: str
    termination: Termination

    def __post_init__(self) -> None:
        _require(self.platform in _PLATFORMS, "platform")
        _require(self.failure_class in _TASK_FAILURES, "failure_class")


@dataclass(frozen=True, slots=True)
class TaskDuration(Counter):
    METRIC = Metric.TASK_DURATION
    duration_bucket: Duration
    execution_surface: Surface
    outcome: TaskOutcome
    retry_count_bucket: Count


@dataclass(frozen=True, slots=True)
class ModelRoute(Counter):
    METRIC = Metric.MODEL_ROUTE
    call_role: CallRole
    error_class: ErrorClass
    model: str              # `names.model`
    outcome: CallOutcome
    provider: str           # `names.provider`
    ttft_bucket: Ttft

    def __post_init__(self) -> None:
        _require(_is_identifier(self.model, MODEL_ID_MAX) and _is_identifier(self.provider, PROVIDER_ID_MAX), "route")


@dataclass(frozen=True, slots=True)
class ModelTokens(Counter):
    METRIC = Metric.MODEL_TOKENS
    aux_task: str           # "none" for a primary call, `names.aux_task` otherwise
    call_role: CallRole
    model: str
    provider: str
    token_type: TokenType

    def __post_init__(self) -> None:
        _require(_is_identifier(self.model, MODEL_ID_MAX) and _is_identifier(self.provider, PROVIDER_ID_MAX), "route")
        _require(self.aux_task in AUX_TASKS | {"none", "other"}, "aux_task")


@dataclass(frozen=True, slots=True)
class SessionCount(Counter):
    """One closed conversation that ran at least one turn."""

    METRIC = Metric.SESSION
    active_duration_bucket: SessionDuration
    entrypoint: Entrypoint
    execution_surface: Surface
    failed_turn_count_bucket: Count
    last_outcome: TaskOutcome
    message_count_bucket: LongSize
    model_call_count_bucket: LongSize
    platform: str
    tool_call_count_bucket: LongSize
    turn_count_bucket: Size

    def __post_init__(self) -> None:
        _require(self.platform in _PLATFORMS, "platform")


# -- updates ---------------------------------------------------------------------------------------------


class UpdateKind(enum.StrEnum):
    CLI = "cli"
    DESKTOP = "desktop"


class UpdateOutcome(enum.StrEnum):
    FAILED = "failed"
    NOOP = "noop"
    PARTIAL = "partial"
    REFUSED = "refused"
    SUCCESS = "success"


class UpdateStage(enum.StrEnum):
    APPLY = "apply"
    BUILD = "build"
    DEPS = "deps"
    DOWNLOAD = "download"
    NONE = "none"
    OTHER = "other"
    PLAN = "plan"
    RESTART = "restart"
    SNAPSHOT = "snapshot"
    VERIFY = "verify"


class ApplyMode(enum.StrEnum):
    EXTERNAL = "external"
    GIT = "git"
    PACKAGE = "package"
    UNKNOWN = "unknown"
    ZIP = "zip"


class UpdateDuration(enum.StrEnum):
    LT_30S = "lt_30s"
    S30_TO_2M = "30s_to_2m"
    M2_TO_5M = "2m_to_5m"
    M5_TO_15M = "5m_to_15m"
    GTE_15M = "gte_15m"


def update_duration_bucket(milliseconds: Millis) -> UpdateDuration:
    return _bucket(max(0.0, milliseconds), ((30_000, UpdateDuration.LT_30S), (120_000, UpdateDuration.S30_TO_2M),
                                            (300_000, UpdateDuration.M2_TO_5M), (900_000, UpdateDuration.M5_TO_15M)),
                   UpdateDuration.GTE_15M)


class VersionAge(enum.StrEnum):
    LT_7D = "lt_7d"
    D7_TO_30D = "7d_to_30d"
    D30_TO_90D = "30d_to_90d"
    GTE_90D = "gte_90d"
    UNKNOWN = "unknown"


def version_age_bucket(milliseconds: Millis | None) -> VersionAge:
    if milliseconds is None or milliseconds < 0:
        return VersionAge.UNKNOWN
    day = 86_400_000
    return _bucket(milliseconds, ((7 * day, VersionAge.LT_7D), (30 * day, VersionAge.D7_TO_30D),
                                  (90 * day, VersionAge.D30_TO_90D)), VersionAge.GTE_90D)


class UpdateFailure(enum.StrEnum):
    """Why an update failed. The Desktop reports a stage, never a reason, so its failed or refused
    runs read `unknown` (`main`'s `desktop_update_fields`)."""

    NONE = "none"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class UpdateRun(Counter):
    METRIC = Metric.UPDATE_RUN
    apply_mode: ApplyMode
    duration_bucket: UpdateDuration
    failed_stage: UpdateStage
    failure_class: UpdateFailure
    from_version_age_bucket: VersionAge
    kind: UpdateKind
    outcome: UpdateOutcome


__all__ = [
    "AUX_TASKS",
    "GATEWAY_PLATFORMS",
    "MODEL_ID_MAX",
    "NAMESPACE",
    "PROVIDER_ID_MAX",
    "SUMS",
    "UNKNOWN",
    "ActiveMinutes",
    "ApplyMode",
    "CallOutcome",
    "CallRole",
    "ClientActive",
    "Count",
    "Counter",
    "Duration",
    "EndReason",
    "Entrypoint",
    "ErrorClass",
    "InstallAge",
    "InstallMilestone",
    "Latency",
    "LongSize",
    "Metric",
    "Milestone",
    "ModelRoute",
    "ModelTokens",
    "SessionCount",
    "SessionDuration",
    "SetupCompleted",
    "SetupSurface",
    "Size",
    "SlashCommandUse",
    "SlashKind",
    "StartupLatency",
    "StartupSurface",
    "Surface",
    "TaskDuration",
    "TaskFailure",
    "TaskFinished",
    "TaskOutcome",
    "TaskStarted",
    "Termination",
    "TokenType",
    "Ttft",
    "UpdateDuration",
    "UpdateFailure",
    "UpdateKind",
    "UpdateOutcome",
    "UpdateRun",
    "UpdateStage",
    "VersionAge",
    "active_minutes_bucket",
    "count_bucket",
    "duration_bucket",
    "identifier",
    "install_age_bucket",
    "latency_bucket",
    "long_size_bucket",
    "session_duration_bucket",
    "size_bucket",
    "ttft_bucket",
    "update_duration_bucket",
    "version_age_bucket",
]
