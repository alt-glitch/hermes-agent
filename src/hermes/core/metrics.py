"""Shared metrics: what Hermes counts for Nous, as typed values, and the consent that allows it.

`main` collects these as daily counters and uploads them once a day only when the profile said yes
(`hermes_cli/observability`, wire contract `schemas/hermes.shared_metrics.v4.schema.json`). Each
metric below is one row kind of that contract: a frozen value whose fields are its dimensions, every
one a closed set, a bucket, a public identifier or a shipped name. Nothing here can hold a prompt, a
path, a URL, an error text or a key: a producer turns raw facts into these values with the
functions below (`count_bucket`, `identifier`, ...), and the store counts them per UTC day.

`Consent` is the profile's answer, read from its own config.yaml (never the managed overlay):
`telemetry.shared_metrics.enabled` (collect) and `.send` (upload), plus `offer_version`.

A producer takes a `Recorder` (`hermes.store.metrics.Metrics` is the one implementation) and calls
`record(metric)`; with collection off the recorder drops it. Pure values: importing this module does
no I/O.
"""

import enum
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import ClassVar, Final, Literal, Protocol
from urllib.parse import urlsplit

from hermes.core.units import Millis, Seconds


def _name(dotted: str) -> str:
    """A name in the contract: every metric and the package schema live under `hermes.`."""
    return "hermes." + dotted


SCHEMA_VERSION: Final = _name("shared_metrics.v4")
OFFER_VERSION: Final = 2       # bumped only when every earlier answer must be asked again
DEFAULT_ENDPOINT: Final = "https://telemetry.nousresearch.com/v1/telemetry"
DOCS_URL: Final = "https://hermes-agent.nousresearch.com/docs/developer-guide/relay-shared-metrics"
_LOOPBACK: Final = frozenset({"localhost", "127.0.0.1", "::1"})


# -- consent ------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class Consent:
    """The profile's answer as its raw config.yaml holds it (the shipped defaults are not an answer).

    `send` is true only when collection is on too and the endpoint may be used (https, or http to a
    loopback host for tests): callers never re-check the combination. `reask`: a "No thanks" saved
    before offer version 2 may never have been seen, so it reads undecided and is asked once more."""

    enabled: bool
    send: bool
    decided: bool
    reask: bool
    endpoint: str
    send_requested: bool = False   # `send: true` was written, whatever else holds

    @classmethod
    def parse(cls, tree: object) -> Consent:
        section = tree.get("telemetry") if isinstance(tree, Mapping) else None
        section = section.get("shared_metrics") if isinstance(section, Mapping) else None
        section = section if isinstance(section, Mapping) else {}
        enabled = section.get("enabled") is True
        requested = section.get("send") is True
        answered = "enabled" in section or "send" in section
        reask = answered and not enabled and section.get("offer_version") != OFFER_VERSION
        raw = section.get("endpoint")
        endpoint = raw.strip() if isinstance(raw, str) and raw.strip() else DEFAULT_ENDPOINT
        return cls(enabled, enabled and requested and endpoint_allowed(endpoint), answered and not reask, reask,
                   endpoint, requested)

    @staticmethod
    def answer(opted_in: bool) -> tuple[tuple[tuple[str, ...], object], ...]:
        """The keys every consent surface writes for one answer: both opt-ins and the offer version."""
        base = ("telemetry", "shared_metrics")
        return (((*base, "enabled"), opted_in), ((*base, "send"), opted_in), ((*base, "offer_version"), OFFER_VERSION))


def endpoint_allowed(endpoint: str) -> bool:
    """https anywhere; plain http only to a loopback host (`main`'s rule: tests use a local server)."""
    try:
        parts = urlsplit(endpoint)
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    return parts.scheme == "https" or (parts.scheme == "http" and host in _LOOPBACK)


# -- buckets and identifiers -----------------------------------------------------------------------------

def bucket(value: float, thresholds: tuple[tuple[float, str], ...], last: str) -> str:
    """The label of the first threshold *value* is below (exclusive upper bounds, ascending)."""
    return next((label for upper, label in thresholds if value < upper), last)


_COUNT = ((1, "0"), (2, "1"), (3, "2"), (6, "3_to_5"), (11, "6_to_10"))
_SIZE = (*_COUNT, (26, "11_to_25"), (101, "26_to_100"), (251, "101_to_250"))
_LONG_SIZE = (*_SIZE, (1001, "251_to_1000"))
_ACTIVITY = (*_COUNT, (26, "11_to_25"), (51, "26_to_50"), (101, "51_to_100"))
_DURATION_MS = ((1_000, "lt_1s"), (5_000, "1s_to_5s"), (30_000, "5s_to_30s"), (120_000, "30s_to_2m"),
                (600_000, "2m_to_10m"))
_LATENCY_MS = ((100, "lt_100ms"), (250, "100ms_to_250ms"), (500, "250ms_to_500ms"), (1_000, "500ms_to_1s"),
               (2_000, "1s_to_2s"), (5_000, "2s_to_5s"), (10_000, "5s_to_10s"), (30_000, "10s_to_30s"))
_TTFT_S = ((0.5, "lt_500ms"), (1.0, "500ms_to_1s"), (2.0, "1s_to_2s"), (5.0, "2s_to_5s"), (15.0, "5s_to_15s"))
_STARTUP_MS = ((500, "lt_500ms"), (1_000, "500ms_to_1s"), (2_000, "1s_to_2s"), (5_000, "2s_to_5s"),
               (10_000, "5s_to_10s"))
_SESSION_MS = ((60_000, "lt_1m"), (300_000, "1m_to_5m"), (1_800_000, "5m_to_30m"), (7_200_000, "30m_to_2h"),
               (28_800_000, "2h_to_8h"))
_AGE_S = ((3_600, "lt_1h"), (86_400, "1h_to_1d"), (604_800, "1d_to_7d"), (2_592_000, "7d_to_30d"),
          (7_776_000, "30d_to_90d"))
_TOKENS = ((2_000, "lt_2k"), (10_000, "2k_to_10k"), (50_000, "10k_to_50k"), (200_000, "50k_to_200k"),
           (1_000_000, "200k_to_1m"))
_FILL = ((50, "lt_50"), (75, "50_to_75"), (90, "75_to_90"), (100, "90_to_100"))
_WINDOW = ((32_000, "lt_32k"), (128_000, "32k_to_128k"), (256_000, "128k_to_256k"), (1_000_000, "256k_to_1m"))
_SCHEMA_TOKENS = ((1, "0"), (2_000, "lt_2k"), (5_000, "2k_to_5k"), (10_000, "5k_to_10k"), (20_000, "10k_to_20k"),
                  (40_000, "20k_to_40k"))
_OUTPUT = ((1_000, "lt_1k"), (10_000, "1k_to_10k"), (50_000, "10k_to_50k"), (100_000, "50k_to_100k"),
           (500_000, "100k_to_500k"))


def count_bucket(n: int) -> str:
    """Per-task counts: 0, 1, 2, 3_to_5, 6_to_10, gte_11."""
    return bucket(max(0, n), _COUNT, "gte_11")


def size_bucket(n: int) -> str:
    """Install-scale counts, up to gte_251."""
    return bucket(max(0, n), _SIZE, "gte_251")


def long_size_bucket(n: int) -> str:
    """Conversation-scale counts, up to gte_1001."""
    return bucket(max(0, n), _LONG_SIZE, "gte_1001")


def activity_bucket(n: int) -> str:
    """Per-turn call counts for task cost, up to gte_101."""
    return bucket(max(0, n), _ACTIVITY, "gte_101")


def duration_bucket(elapsed: Millis) -> str:
    return bucket(max(0, elapsed), _DURATION_MS, "gte_10m")


def latency_bucket(elapsed: Millis) -> str:
    return bucket(max(0, elapsed), _LATENCY_MS, "gte_30s")


def ttft_bucket(first_chunk: Seconds | None) -> str:
    """Seconds from the request to its first streamed chunk; `not_streamed` when nothing streamed."""
    return "not_streamed" if first_chunk is None else bucket(max(0.0, first_chunk), _TTFT_S, "gte_15s")


def startup_bucket(elapsed: Millis) -> str:
    return bucket(max(0, elapsed), _STARTUP_MS, "gte_10s")


def session_duration_bucket(active: Millis) -> str:
    return bucket(max(0, active), _SESSION_MS, "gte_8h")


def install_age_bucket(age: Seconds | None) -> str:
    return "unknown" if age is None else bucket(max(0.0, age), _AGE_S, "gte_90d")


def tokens_bucket(tokens: int | None) -> str:
    return "unknown" if tokens is None else bucket(max(0, tokens), _TOKENS, "gte_1m")


def fill_bucket(tokens: int, window: int) -> str:
    """Percent of a context window a prompt filled."""
    return "unknown" if window <= 0 else bucket(100 * max(0, tokens) / window, _FILL, "gte_100")


def window_bucket(window: int) -> str:
    return "unknown" if window <= 0 else bucket(window, _WINDOW, "gte_1m")


def schema_tokens_bucket(tokens: int) -> str:
    return bucket(max(0, tokens), _SCHEMA_TOKENS, "gte_40k")


def output_size_bucket(chars: int) -> str:
    return bucket(max(0, chars), _OUTPUT, "gte_500k")


_ID_START: Final = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")
_ID_CHARS: Final = _ID_START | frozenset("._:/@+-")
MODEL_MAX: Final = 256
PROVIDER_MAX: Final = 64


def identifier(raw: object, max_length: int) -> str:
    """A structurally safe identifier (lowercase, `[a-z0-9][a-z0-9._:/@+-]*`, bounded), else `unknown`."""
    if not isinstance(raw, str):
        return "unknown"
    text = raw.strip().lower()
    if not text or len(text) > max_length or text[0] not in _ID_START or not _ID_CHARS.issuperset(text):
        return "unknown"
    return text


def name_token(raw: object) -> str:
    """A short name dimension (`[a-z0-9][a-z0-9_.-]{0,63}`), else `unknown`."""
    text = raw.strip().lower() if isinstance(raw, str) else ""
    ok = 0 < len(text) <= 64 and text[0] in _ID_START and set(text) <= (_ID_START | {"_", ".", "-"})
    return text if ok else "unknown"


# -- the metrics ---------------------------------------------------------------------------------------

class Latch(enum.Enum):
    """How often a row may count: every time, once per rolling 24 hours per install, once per UTC day
    per dimension set, or once per install ever."""

    EVERY = "every"
    ROLLING_DAY = "rolling_day"
    DAILY_ONCE = "daily_once"
    ONCE_EVER = "once_ever"


Surface = Literal["acp", "api", "batch", "cli", "desktop", "gateway", "other", "python", "scheduled_task", "tui",
                  "unknown"]
Entrypoint = Literal["api", "background", "batch", "delegated", "gateway_message", "interactive", "one_shot",
                     "other", "python", "scheduled_task", "unknown"]
TaskOutcome = Literal["cancelled", "failed", "success", "timed_out", "unknown"]
EndReason = Literal["approval_denied", "completed", "failed", "guardrail_blocked", "iteration_limit",
                    "system_aborted", "timed_out", "unknown", "user_cancelled"]
Termination = Literal["none", "system_aborted", "timed_out", "unknown", "user_cancelled"]
ToolOutcome = Literal["blocked", "cancelled", "failed", "success", "timed_out", "unknown"]
CallRole = Literal["auxiliary", "primary"]
ModelOutcome = Literal["cancelled", "failed", "success"]
TokenType = Literal["cache_read", "cache_write", "input", "output", "reasoning"]
StartupSurface = Literal["cli", "desktop_attach", "gateway_boot", "serve_boot", "tui"]
SetupSurface = Literal["cli", "desktop", "other"]
ReplyIssue = Literal["empty", "none", "reasoning_only", "refusal", "truncated_length"]
ToolCallIssue = Literal["empty_arguments", "invalid_json", "none", "repaired", "schema_mismatch", "unknown_tool"]
CostOutcome = Literal["completed", "failed", "interrupted"]
Milestone = Literal["first_delegation", "first_gateway_message", "first_long_session", "first_mcp_tool_success",
                    "first_scheduled_task", "first_skill_created", "first_skill_reused", "first_task_started",
                    "first_task_success", "first_tool_success", "setup_completed"]


class _Row:
    """A metric's identity and dimensions; each subclass is a frozen dataclass whose fields (all but
    `amount`) are its dimensions."""

    __slots__ = ()
    __match_args__: ClassVar[tuple[str, ...]] = ()   # a dataclass's fields, in order
    NAME: ClassVar[str]
    LATCH: ClassVar[Latch] = Latch.EVERY

    def dimensions(self) -> dict[str, str]:
        return {name: getattr(self, name) for name in self.__match_args__ if name != "amount"}

    @property
    def count(self) -> int:
        """What the row adds: 1, or a sum metric's amount."""
        return 1

    def milestones(self) -> tuple[Milestone, ...]:
        """Install milestones this row reaches (each latched once per install by the store)."""
        return ()


@dataclass(frozen=True, slots=True)
class ClientActive(_Row):
    """A consented session started (at most one per install per rolling 24 hours)."""

    NAME: ClassVar[str] = _name("client.active")
    LATCH: ClassVar[Latch] = Latch.ROLLING_DAY


@dataclass(frozen=True, slots=True)
class TaskStarted(_Row):
    NAME: ClassVar[str] = _name("task_run.started")
    entrypoint: Entrypoint
    execution_surface: Surface
    platform: str = "none"

    def milestones(self) -> tuple[Milestone, ...]:
        reached: list[Milestone] = ["first_task_started"]
        if self.platform != "none":
            reached.append("first_gateway_message")
        if self.entrypoint == "scheduled_task":
            reached.append("first_scheduled_task")
        return tuple(reached)


@dataclass(frozen=True, slots=True)
class TaskFinished(_Row):
    NAME: ClassVar[str] = _name("task_run.finished")
    end_reason: EndReason
    entrypoint: Entrypoint
    execution_surface: Surface
    failure_class: str
    outcome: TaskOutcome
    platform: str
    termination: Termination

    def milestones(self) -> tuple[Milestone, ...]:
        return ("first_task_success",) if self.outcome == "success" else ()


@dataclass(frozen=True, slots=True)
class TaskDuration(_Row):
    NAME: ClassVar[str] = _name("task_run.duration")
    duration_bucket: str
    execution_surface: Surface
    outcome: TaskOutcome
    retry_count_bucket: str


@dataclass(frozen=True, slots=True)
class ModelRoute(_Row):
    """One logical model call (fallback attempts and retries inside it are not new calls)."""

    NAME: ClassVar[str] = _name("model_route.count")
    call_role: CallRole
    error_class: str
    model: str
    outcome: ModelOutcome
    provider: str
    ttft_bucket: str


@dataclass(frozen=True, slots=True)
class ModelTokens(_Row):
    NAME: ClassVar[str] = _name("model_tokens.sum")
    aux_task: str
    call_role: CallRole
    model: str
    provider: str
    token_type: TokenType
    amount: int = 1

    @property
    def count(self) -> int:
        return self.amount


@dataclass(frozen=True, slots=True)
class ModelReplyIssue(_Row):
    NAME: ClassVar[str] = _name("model_reply_issue.count")
    issue: ReplyIssue
    model: str
    provider: str


@dataclass(frozen=True, slots=True)
class ModelToolQuality(_Row):
    NAME: ClassVar[str] = _name("model_tool_quality.count")
    call_role: CallRole
    issue: ToolCallIssue
    model: str
    provider: str


@dataclass(frozen=True, slots=True)
class ToolBatch(_Row):
    NAME: ClassVar[str] = _name("tool_batch.count")
    connector_share: Literal["all", "none", "some"]
    model: str
    provider: str
    size_bucket: str


@dataclass(frozen=True, slots=True)
class ToolCallCount(_Row):
    NAME: ClassVar[str] = _name("tool_call.count")
    approval_outcome: Literal["approved", "cancelled", "denied", "not_required", "timed_out", "unknown"]
    outcome: ToolOutcome
    tool_category: str


@dataclass(frozen=True, slots=True)
class ToolLatency(_Row):
    NAME: ClassVar[str] = _name("tool_call.latency")
    latency_bucket: str
    retry_count_bucket: str
    tool_category: str


@dataclass(frozen=True, slots=True)
class ToolUsage(_Row):
    NAME: ClassVar[str] = _name("tool.usage.count")
    error_class: str
    outcome: ToolOutcome
    tool_name: str

    def milestones(self) -> tuple[Milestone, ...]:
        if self.outcome != "success":
            return ()
        extra: dict[str, Milestone] = {"mcp": "first_mcp_tool_success", "delegate_task": "first_delegation"}
        return ("first_tool_success", extra[self.tool_name]) if self.tool_name in extra else ("first_tool_success",)


@dataclass(frozen=True, slots=True)
class ToolOutputTruncation(_Row):
    NAME: ClassVar[str] = _name("tool_output_truncation.count")
    original_size_bucket: str
    tool: str
    truncated: Literal["no", "yes"]


@dataclass(frozen=True, slots=True)
class TaskCost(_Row):
    NAME: ClassVar[str] = _name("task_cost.count")
    api_calls_bucket: str
    model: str
    outcome: CostOutcome
    provider: str
    tokens_bucket: str
    tool_calls_bucket: str


@dataclass(frozen=True, slots=True)
class SessionCount(_Row):
    """One conversation, written when its surface closes it."""

    NAME: ClassVar[str] = _name("session.count")
    active_duration_bucket: str
    entrypoint: Entrypoint
    execution_surface: Surface
    failed_turn_count_bucket: str
    last_outcome: TaskOutcome
    message_count_bucket: str
    model_call_count_bucket: str
    platform: str
    tool_call_count_bucket: str
    turn_count_bucket: str

    def milestones(self) -> tuple[Milestone, ...]:
        short = {"0", "1", "2", "3_to_5"}
        return () if self.turn_count_bucket in short else ("first_long_session",)


@dataclass(frozen=True, slots=True)
class ContextPeak(_Row):
    """A closed conversation's fullest context against its model's window."""

    NAME: ClassVar[str] = _name("context_peak.count")
    limit_hit: Literal["no", "yes"]
    model: str
    peak_fill_bucket: str
    provider: str
    window_bucket: str


@dataclass(frozen=True, slots=True)
class ToolOverhead(_Row):
    """What a closed conversation paid to carry tool definitions."""

    NAME: ClassVar[str] = _name("tool_overhead.count")
    enabled_tool_count_bucket: str
    execution_surface: Surface
    tool_schema_tokens_bucket: str


@dataclass(frozen=True, slots=True)
class ToolEnabledUnused(_Row):
    """One shipped toolset (else `custom`) a closed conversation carried, and whether a turn used it."""

    NAME: ClassVar[str] = _name("tool_enabled_unused.count")
    toolset: str
    used: Literal["no", "yes"]


@dataclass(frozen=True, slots=True)
class ModelFriction(_Row):
    NAME: ClassVar[str] = _name("model_friction.count")
    model: str
    provider: str
    signal: Literal["interrupt", "quick_abandon", "retry", "switch_away", "undo"]


@dataclass(frozen=True, slots=True)
class LoopGuard(_Row):
    """A turn's harness guard, at most once per turn per (signal, detector)."""

    NAME: ClassVar[str] = _name("loop_guard.count")
    detector: Literal["exact_failure", "idempotent_no_progress", "identical_call_streak", "identical_cycle",
                      "iteration_budget", "same_tool_failure", "subagent_cap", "web_search_cap"]
    model: str
    provider: str
    signal: Literal["iteration_cap", "loop_detected", "repeated_tool_call"]


@dataclass(frozen=True, slots=True)
class InstallMilestone(_Row):
    NAME: ClassVar[str] = _name("install.milestone")
    LATCH: ClassVar[Latch] = Latch.ONCE_EVER
    install_age_bucket: str
    milestone: Milestone


@dataclass(frozen=True, slots=True)
class SetupCompleted(_Row):
    NAME: ClassVar[str] = _name("setup.completed")
    provider: str
    surface: SetupSurface

    def milestones(self) -> tuple[Milestone, ...]:
        return ("setup_completed",)


@dataclass(frozen=True, slots=True)
class SlashCommand(_Row):
    NAME: ClassVar[str] = _name("slash_command.count")
    command: str
    execution_surface: Surface


@dataclass(frozen=True, slots=True)
class ModelSwitch(_Row):
    NAME: ClassVar[str] = _name("model_switch.count")
    execution_surface: Surface
    from_provider: str
    to_provider: str


@dataclass(frozen=True, slots=True)
class StartupLatency(_Row):
    NAME: ClassVar[str] = _name("startup.latency")
    latency_bucket: str
    surface: StartupSurface


@dataclass(frozen=True, slots=True)
class ConfigOffDefault(_Row):
    """A shipped setting the profile's config.yaml sets away from its default (key path only)."""

    NAME: ClassVar[str] = _name("config.off_default")
    LATCH: ClassVar[Latch] = Latch.DAILY_ONCE
    origin: Literal["custom", "former_default"]
    setting: str


@dataclass(frozen=True, slots=True)
class GroupChats:
    """Bucketed counts of the group chats a profile's gateway hosts: live, active in 7 days, created in
    7 days, with a member served by another gateway."""

    count: str
    active_7d: str
    created_7d: str
    peer: str

    def dimensions(self) -> dict[str, str]:
        return {"group_chat_count_bucket": self.count, "group_chat_active_7d_count_bucket": self.active_7d,
                "group_chat_created_7d_count_bucket": self.created_7d, "group_chat_peer_count_bucket": self.peer}


@dataclass(frozen=True, slots=True)
class InstallSnapshot(_Row):
    """How the profile is configured, at most once per install per rolling 24 hours."""

    NAME: ClassVar[str] = _name("install.snapshot")
    LATCH: ClassVar[Latch] = Latch.ROLLING_DAY
    behind_bucket: str
    compression_prepare_ahead: Literal["off", "on"]
    cron_job_count_bucket: str
    display_language: str
    gpu_class: str
    hosting: Literal["nous_cloud", "self_hosted"]
    install_age_bucket: str
    local_model_provider_used: Literal["no", "yes"]
    main_provider: str
    mcp_server_count_bucket: str
    memory_provider: str
    messaging_platform_count_bucket: str
    plugin_count_bucket: str
    profile_count_bucket: str
    ram_bucket: str
    release_channel: str
    skill_count_bucket: str
    terminal_backend: str
    version_age_bucket: str
    groups: GroupChats | None = None   # None when a store cannot be read: the fields are left out, as `main`

    def dimensions(self) -> dict[str, str]:
        fields = {name: getattr(self, name) for name in self.__match_args__ if name != "groups"}
        if self.groups is not None:
            fields.update(self.groups.dimensions())
        return fields


type Metric = (ClientActive | TaskStarted | TaskFinished | TaskDuration | ModelRoute | ModelTokens | ModelReplyIssue
               | ModelToolQuality | ToolBatch | ToolCallCount | ToolLatency | ToolUsage | ToolOutputTruncation
               | TaskCost | SessionCount | ContextPeak | ToolOverhead | ToolEnabledUnused | ModelFriction | LoopGuard
               | InstallMilestone | SetupCompleted | SlashCommand | ModelSwitch
               | StartupLatency | ConfigOffDefault | InstallSnapshot)


@dataclass(frozen=True, slots=True)
class Resource:
    """The client facts every package carries (closed sets, and the version string)."""

    hermes_version: str
    os_family: Literal["android", "linux", "macos", "unknown", "windows"]
    architecture: Literal["arm", "arm64", "unknown", "x86", "x86_64"]
    install_method: str

    def as_dict(self) -> dict[str, str]:
        return {"architecture": self.architecture, "hermes_version": self.hermes_version,
                "install_method": self.install_method, "os_family": self.os_family}


_OS: Final[dict[str, Literal["android", "linux", "macos", "windows"]]] = {
    "linux": "linux", "darwin": "macos", "win32": "windows", "cygwin": "windows", "android": "android"}
_ARCH: Final[dict[str, Literal["arm64", "x86", "x86_64"]]] = {
    "amd64": "x86_64", "x86_64": "x86_64", "arm64": "arm64", "aarch64": "arm64", "x86": "x86", "i386": "x86",
    "i686": "x86"}
_INSTALL_METHODS: Final = frozenset({"apt", "docker", "git", "home-manager", "homebrew", "microsoft-store", "nixos",
                                     "pip", "unknown"})


def resource(version: str, os_name: str, machine: str, method: str) -> Resource:
    """The bounded resource from raw facts: `sys.platform` (or `android`), the machine, the install method."""
    text = version.strip()
    arch = machine.strip().lower().replace("-", "_")
    picked = "nixos" if method.strip().lower() == "nix" else method.strip().lower()
    return Resource(text if 0 < len(text) <= 64 else "unknown", _OS.get(os_name.strip().lower(), "unknown"),
                    _ARCH.get(arch) or ("arm" if arch.startswith("armv") else "unknown"),
                    picked if picked in _INSTALL_METHODS else "unknown")


# -- the off-default census ------------------------------------------------------------------------------

# Values a Hermes release itself once wrote into config.yaml (an older `save_config` dumped its defaults;
# `cli-config.yaml.example` seeds some), by setting: such a value reports `former_default`, not `custom`.
# The facts of `main`'s `data/former_config_defaults.json`.
FORMER_DEFAULTS: Final[Mapping[str, tuple[object, ...]]] = {
    "agent.clarify_timeout": (600,), "agent.gateway_notify_interval": (600,), "agent.max_turns": (500, 60, 90),
    "agent.restart_drain_timeout": (180, 60), "approvals.mode": ("manual",), "approvals.timeout": (60,),
    "auxiliary.moa_aggregator.timeout": (600,), "auxiliary.moa_reference.timeout": (600,),
    "auxiliary.vision.timeout": (30,), "checkpoints.auto_prune": (False,), "checkpoints.enabled": (True,),
    "checkpoints.max_snapshots": (50,), "compression.hygiene_hard_message_limit": (400,),
    "compression.threshold": (0.85,), "curator.archive_after_days": (90,), "curator.backup.keep": (5,),
    "curator.prune_builtins": (True,), "curator.stale_after_days": (30,), "delegation.child_timeout_seconds": (600,),
    "delegation.max_concurrent_children": (3,), "delegation.max_iterations": (50,),
    "display.background_process_notifications": ("all",), "display.personality": ("kawaii",),
    "display.show_reasoning": (False,), "display.streaming": (True,),
    "gateway.scale_to_zero.idle_timeout_minutes": (5,),
    "moa.presets.default.reference_models": ([{"model": "gpt-5.5", "provider": "openai-codex"},
                                             {"model": "deepseek/deepseek-v4-pro", "provider": "openrouter"}],),
    "model": ("anthropic/claude-opus-4.6", {"base_url": "https://openrouter.ai/api/v1",
                                            "default": "anthropic/claude-opus-4.6", "provider": "auto"}),
    "prompt_caching.cache_ttl": ("5m",), "security.redact_secrets": (False,),
    "streaming.fresh_final_after_seconds": (60.0,), "telegram.extra.rich_messages": (True,),
    "terminal.daytona_image": ("nikolaik/python-nodejs:python3.11-nodejs20",),
    "terminal.docker_image": ("nikolaik/python-nodejs:python3.11-nodejs20",),
    "terminal.modal_image": ("nikolaik/python-nodejs:python3.11-nodejs20",), "terminal.vercel_runtime": ("node24",),
    "tools.tool_search.max_search_limit": (20,), "tools.tool_search.threshold_pct": (10,), "toolsets": (["all"],),
    "updates.pre_update_backup": (False, True), "x_search.model": ("grok-4.20-reasoning",),
}
_NOT_SETTINGS: Final = frozenset({("telemetry",), ("onboarding",), ("monitoring", "install_id")})
SETTING_MAX: Final = 96
OFF_DEFAULT_MAX: Final = 200
_ON: Final = frozenset({"true", "yes", "on", "1"})
_OFF: Final = frozenset({"false", "no", "off", "0"})


def setting_leaves(defaults: Mapping[str, object]) -> dict[str, tuple[tuple[str, ...], object]]:
    """Every shipped setting path (an empty mapping is a leaf; a non-empty one is listed too, for a
    value that replaced it) with its key tuple and default, as the census reads them."""
    leaves: dict[str, tuple[tuple[str, ...], object]] = {}

    def walk(node: Mapping[str, object], prefix: tuple[str, ...]) -> None:
        for key, value in node.items():
            if not isinstance(key, str) or key.startswith("_"):
                continue
            parts = (*prefix, key)
            path = ".".join(parts)
            if parts in _NOT_SETTINGS or identifier(path, SETTING_MAX) != path:
                continue
            leaves[path] = (parts, value)
            if isinstance(value, Mapping) and value:
                walk(value, parts)

    walk(defaults, ())
    return leaves


def _is_default(value: object, default: object) -> bool:
    if isinstance(default, bool):
        if value is None:
            return not default
        if isinstance(value, str):
            return value.strip().lower() in (_ON if default else _OFF)
        return isinstance(value, (bool, int)) and bool(value) is default
    if default is None or default == "":
        return value is None or value == ""
    if default == [] or default == {}:
        return value is None or value == default
    if isinstance(value, str) and isinstance(default, str):
        return value.strip() == default
    return value == default


def off_default(tree: Mapping[str, object], defaults: Mapping[str, object]) -> list[ConfigOffDefault]:
    """One row per shipped setting the profile's own config.yaml changes (a `${VAR}` template is not
    a change: its value is unknown here), at most 200."""
    found: list[ConfigOffDefault] = []
    for path, (parts, default) in setting_leaves(defaults).items():
        node: object = tree
        for part in parts:
            node = node.get(part, _ABSENT) if isinstance(node, Mapping) else _ABSENT
        if node is _ABSENT or (isinstance(node, str) and "${" in node):
            continue
        if isinstance(default, Mapping) and default:
            changed = node is not None and not isinstance(node, Mapping)
        else:
            changed = not _is_default(node, default)
        if changed:
            former = any(_same(node, value) for value in FORMER_DEFAULTS.get(path, ()))
            found.append(ConfigOffDefault("former_default" if former else "custom", path))
    return found[:OFF_DEFAULT_MAX]


def _same(a: object, b: object) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


_ABSENT: Final = object()


class Recorder(Protocol):
    """Where a producer hands its metrics; with collection off the recorder drops them.

    `activate` says a consented session started (`main`'s `on_session_start`): the install's daily
    `hermes.client.active`, configuration snapshot and off-default census, each latched by the store.
    `flush` follows a finished task: package what is due and send it in the background."""

    def record(self, metric: Metric) -> None: ...

    def activate(self) -> None: ...

    def flush(self) -> None: ...


class Discard:
    """The recorder for a process that keeps no metrics."""

    __slots__ = ()

    def record(self, metric: Metric) -> None:
        del metric

    def activate(self) -> None:
        return None

    def flush(self) -> None:
        return None


DISCARD: Final = Discard()

__all__ = [
    "DEFAULT_ENDPOINT",
    "DISCARD",
    "DOCS_URL",
    "OFFER_VERSION",
    "SCHEMA_VERSION",
    "ClientActive",
    "ConfigOffDefault",
    "Consent",
    "ContextPeak",
    "Discard",
    "GroupChats",
    "InstallMilestone",
    "InstallSnapshot",
    "Latch",
    "Metric",
    "ModelFriction",
    "ModelReplyIssue",
    "ModelRoute",
    "ModelSwitch",
    "ModelTokens",
    "ModelToolQuality",
    "Recorder",
    "Resource",
    "SessionCount",
    "SetupCompleted",
    "SlashCommand",
    "StartupLatency",
    "TaskCost",
    "TaskDuration",
    "TaskFinished",
    "TaskStarted",
    "ToolBatch",
    "ToolCallCount",
    "ToolEnabledUnused",
    "ToolLatency",
    "ToolOutputTruncation",
    "ToolOverhead",
    "ToolUsage",
    "activity_bucket",
    "bucket",
    "count_bucket",
    "duration_bucket",
    "endpoint_allowed",
    "fill_bucket",
    "identifier",
    "install_age_bucket",
    "latency_bucket",
    "long_size_bucket",
    "name_token",
    "off_default",
    "output_size_bucket",
    "resource",
    "schema_tokens_bucket",
    "session_duration_bucket",
    "size_bucket",
    "startup_bucket",
    "tokens_bucket",
    "ttft_bucket",
    "window_bucket",
]
