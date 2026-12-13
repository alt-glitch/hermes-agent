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
`record(metric)`; with collection off the recorder drops it. Every dimension is annotated with the
values `main`'s contract allows for it (a `Literal`, a `OneOf` vocabulary, an `Ident` bound or a
shipped `Name`), and `conforms()` checks a row against them: the recorder drops a row that does not
conform when it is recorded, and the store leaves one out when it is packaged (`main`'s
`_validate_counter` and its package-time check, a1d8264f09, 0438ca2da5). Pure values: importing this
module does no I/O.
"""

import dataclasses
import enum
import functools
import json
import typing
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, ClassVar, Final, Literal, Protocol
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

# The one-time offer every surface shows a profile that has not answered (`main`'s
# `shared_metrics_consent`): "No thanks" is highlighted, so Enter never opts anyone in.
OFFER_TITLE: Final = "Help improve Hermes?"
OFFER_CHOICES: Final = (("Share with Nous", True), ("No thanks", False))   # (label, opted in)
NO_THANKS: Final = 1
OFFER_TEXT: Final = (
    "Shared metrics are bounded counters: activity, outcomes, error classes (with a",
    "fixed-list reason when a memory write, compression, update or install fails),",
    "model routes, token totals, feature use, which settings differ from their defaults",
    "(by name; an on/off setting's name shows which way it is set, and one left at a",
    "value an older Hermes shipped is marked as such) and coarse machine facts. Never",
    "prompts, files, paths, error text or other setting values. Sharing sends them to",
    "Nous once a day. Apart from a one-time install note,",
    "data from before you opt in is never sent.",
    f"Details: {DOCS_URL}",
    "Change it any time: hermes setup telemetry",
)
REASK_NOTE: Final = "Asking once more: an earlier version could save \"No thanks\" before you saw this question."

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
    def answer(opted_in: bool, send: bool | None = None) -> tuple[tuple[tuple[str, ...], int], ...]:
        """The keys every consent surface writes for one answer: both opt-ins and the offer version
        (`main`'s `set_answer`). *send* defaults to the answer; sending never outlives collection."""
        base = ("telemetry", "shared_metrics")
        sending = opted_in and (opted_in if send is None else send)
        return (((*base, "enabled"), opted_in), ((*base, "send"), sending), ((*base, "offer_version"), OFFER_VERSION))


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


def labels(thresholds: tuple[tuple[float, str], ...], last: str, *extra: str) -> frozenset[str]:
    """Every label a bucket table can produce, plus the *extra* ones its producers use."""
    return frozenset((*(label for _, label in thresholds), last, *extra))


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


# -- the contract of each dimension -----------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class OneOf:
    """A dimension's closed set spelled as data (bucket labels, `main`'s error classes)."""

    values: frozenset[str]


@dataclass(frozen=True, slots=True)
class Ident:
    """A public identifier (`identifier`): a shipped provider's name or a model id, bounded."""

    max_length: int


@dataclass(frozen=True, slots=True)
class Name:
    """A shipped name (`name_token`) the producer takes from a table this build ships (built-in tools
    and toolsets, slash commands, settings, locales, catalog entries)."""


type Rule = OneOf | Ident | Name

CountBucket = Annotated[str, OneOf(labels(_COUNT, "gte_11"))]
RetryBucket = Annotated[str, OneOf(labels(_COUNT, "gte_11", "unknown"))]
SizeBucket = Annotated[str, OneOf(labels(_SIZE, "gte_251"))]
LongSizeBucket = Annotated[str, OneOf(labels(_LONG_SIZE, "gte_1001"))]
ActivityBucket = Annotated[str, OneOf(labels(_ACTIVITY, "gte_101"))]
DurationBucket = Annotated[str, OneOf(labels(_DURATION_MS, "gte_10m"))]
LatencyBucket = Annotated[str, OneOf(labels(_LATENCY_MS, "gte_30s", "unknown"))]
TtftBucket = Annotated[str, OneOf(labels(_TTFT_S, "gte_15s", "not_streamed", "unknown"))]
StartupBucket = Annotated[str, OneOf(labels(_STARTUP_MS, "gte_10s"))]
SessionBucket = Annotated[str, OneOf(labels(_SESSION_MS, "gte_8h"))]
AgeBucket = Annotated[str, OneOf(labels(_AGE_S, "gte_90d", "unknown"))]
TokensBucket = Annotated[str, OneOf(labels(_TOKENS, "gte_1m", "unknown"))]
FillBucket = Annotated[str, OneOf(labels(_FILL, "gte_100", "unknown"))]
WindowBucket = Annotated[str, OneOf(labels(_WINDOW, "gte_1m", "unknown"))]
SchemaTokensBucket = Annotated[str, OneOf(labels(_SCHEMA_TOKENS, "gte_40k"))]
OutputBucket = Annotated[str, OneOf(labels(_OUTPUT, "gte_500k", "unknown"))]
RamBucket = Annotated[str, OneOf(frozenset({"lt_8g", "8g_to_16g", "16g_to_32g", "32g_to_64g", "64g_to_128g",
                                            "gte_128g", "unknown"}))]
VersionAgeBucket = Annotated[str, OneOf(frozenset({"lt_7d", "7d_to_30d", "30d_to_90d", "gte_90d", "unknown"}))]

# `main`'s classifier reasons (`FailoverReason`), the closed set a failed model call reports.
MODEL_ERROR_CLASSES: Final = frozenset({
    "auth", "auth_permanent", "billing", "content_policy_blocked", "context_overflow", "data_policy_denied",
    "format_error", "guardrail_blocked", "image_corrupt", "image_too_large", "incomplete_response",
    "invalid_encrypted_content", "llama_cpp_grammar_pattern", "long_context_tier", "model_entitlement",
    "model_not_found", "multimodal_tool_content_unsupported", "none", "oauth_long_context_beta_forbidden", "overloaded",
    "payload_too_large", "provider_policy_blocked", "rate_limit", "reasoning_configuration", "reasoning_mandatory",
    "region_blocked", "role_alternation", "server_error", "ssl_cert_verification", "thinking_signature", "timeout",
    "unknown", "upstream_blocked", "upstream_rate_limit"})
# Why a task failed: a model error class, or one of `main`'s local failure classes.
TASK_FAILURE_CLASSES: Final = MODEL_ERROR_CLASSES | frozenset({
    "context_compression", "empty_response", "exception", "local_error", "other", "persistence", "repeated_errors",
    "restart_limit", "session_busy", "shutdown"})
TOOL_CATEGORIES: Final = frozenset({"browser", "code_execution", "communication", "computer_use", "connector",
                                    "delegation", "file", "home_automation", "mcp", "media", "memory", "other",
                                    "planning", "project", "scheduler", "skill", "terminal", "unknown", "web"})
TOOL_ERROR_CLASSES: Final = frozenset({"alias", "blocked", "connection_required", "connector_backend",
                                       "contract_violation", "exception", "interrupted", "invalid_arguments", "none",
                                       "not_allowed", "timeout", "tool_error", "unknown"})
AUX_TASKS: Final = frozenset({"approval", "compression", "curator", "group_router", "kanban_decomposer", "mcp",
                              "memory_query_rewrite", "none", "other", "profile_describer", "review",
                              "title_generation", "triage_specifier", "tts_audio_tags", "vision", "voice_chat"})
TERMINAL_BACKENDS: Final = frozenset({"daytona", "docker", "local", "managed_modal", "modal", "other", "singularity",
                                      "ssh", "vercel_sandbox"})
GPU_CLASSES: Final = frozenset({"amd", "apple_silicon", "intel", "none", "nvidia", "unknown"})
RELEASE_CHANNELS: Final = frozenset({"dev", "main", "stable", "unknown"})

# Why a compaction attempt was skipped or failed (`main`'s attempt-log classes; a skip ended before
# anything could fail, a success that committed a deterministic summary keeps its class).
COMPRESSION_SKIP_CLASSES: Final = frozenset({
    "attempt_superseded", "empty_post_handoff_window", "explicit_interrupt", "insufficient_messages",
    "lock_contended", "no_compressible_window", "snapshot_stale"})
COMPRESSION_FAILURE_CLASSES: Final = COMPRESSION_SKIP_CLASSES | frozenset({
    "aux_model_fallback", "commit_fence_cancelled", "empty_transcript", "exception", "feasibility_skip", "no_progress",
    "none", "other", "pool_saturated", "rollback", "session_split_failed", "stall_deterministic_fallback",
    "stall_interrupted", "summary_auth_failure", "summary_empty_content_failure", "summary_generation_aborted",
    "summary_generation_failed", "summary_network_failure", "summary_overload_degraded", "summary_overload_failure",
    "summary_truncated_failure", "unknown", "would_grow"})

ModelErrorClass = Annotated[str, OneOf(MODEL_ERROR_CLASSES)]
TaskFailureClass = Annotated[str, OneOf(TASK_FAILURE_CLASSES)]
ToolCategory = Annotated[str, OneOf(TOOL_CATEGORIES)]
ToolErrorClass = Annotated[str, OneOf(TOOL_ERROR_CLASSES)]
AuxTask = Annotated[str, OneOf(AUX_TASKS)]


def model_error_class(reason: str) -> str:
    """A classified error's reason as `main` reports it; one `main` does not have reads `unknown`."""
    return reason if reason in MODEL_ERROR_CLASSES else "unknown"


def task_failure_class(reason: str) -> str:
    """Why a task failed, from its classified error; one `main` does not have reads `other`."""
    return reason if reason in TASK_FAILURE_CLASSES - {"none"} else "other"


_ID_START: Final = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")
_ID_CHARS: Final = _ID_START | frozenset("._:/@+-")
MODEL_MAX: Final = 256
PROVIDER_MAX: Final = 64
Model = Annotated[str, Ident(MODEL_MAX)]
Provider = Annotated[str, Ident(PROVIDER_MAX)]
Shipped = Annotated[str, Name()]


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
ApprovalOutcome = Literal["approved", "cancelled", "denied", "timed_out", "unknown"]
# A gateway task's messaging platform: `main`'s core platforms and the ones it ships as bundled plugins
# (`plugins/platforms/`), `none` off the gateway, and `plugin` for every other platform, whatever its name.
GatewayPlatform = Literal["a2a", "bluebubbles", "buzz", "discord", "email", "google_chat", "irc", "line", "matrix",
                          "mattermost", "none", "ntfy", "photon", "plugin", "raft", "relay", "signal", "simplex",
                          "slack", "sms", "teams", "telegram", "webhook", "whatsapp", "whatsapp_cloud"]
GATEWAY_PLATFORMS: Final[Mapping[str, GatewayPlatform]] = {name: name for name in typing.get_args(GatewayPlatform)}
Milestone = Literal["first_delegation", "first_gateway_message", "first_long_session", "first_mcp_tool_success",
                    "first_scheduled_task", "first_skill_created", "first_skill_reused", "first_task_started",
                    "first_task_success", "first_tool_success", "setup_completed"]


@functools.cache
def _rules(cls: type) -> tuple[tuple[str, Rule | frozenset[str] | None], ...]:
    """Each dimension field of a row class with what `main` allows in it: a `Literal`'s values, the
    `Annotated` rule, or None for a field with neither (such a row never conforms)."""
    rules: list[tuple[str, Rule | frozenset[str] | None]] = []
    for name, hint in typing.get_type_hints(cls, include_extras=True).items():
        if typing.get_origin(hint) is ClassVar or name in ("amount", "groups"):
            continue
        if typing.get_origin(hint) is Literal:
            rules.append((name, frozenset(typing.get_args(hint))))
        elif typing.get_origin(hint) is Annotated:
            rules.append((name, next((r for r in hint.__metadata__ if isinstance(r, OneOf | Ident | Name)), None)))
        else:
            rules.append((name, None))
    return tuple(rules)


def _allowed(value: object, rule: Rule | frozenset[str] | None) -> bool:
    if not isinstance(value, str):
        return False
    match rule:
        case frozenset():
            return value in rule
        case OneOf(values):
            return value in values
        case Ident(max_length):
            return identifier(value, max_length) == value
        case Name():
            return name_token(value) == value
        case None:
            return False


class _Row:
    """A metric's identity and dimensions; each subclass is a frozen dataclass whose fields (all but
    `amount`) are its dimensions."""

    __slots__ = ()
    __dataclass_fields__: ClassVar[dict[str, dataclasses.Field[object]]]   # every row kind is a dataclass
    NAME: ClassVar[str]
    LATCH: ClassVar[Latch] = Latch.EVERY
    OPTIONAL: ClassVar[Mapping[str, Rule]] = {}   # dimensions a row carries all of or none of

    def dimensions(self) -> dict[str, str]:
        return {f.name: v for f, v in zip(dataclasses.fields(self), dataclasses.astuple(self), strict=True)
                if f.name != "amount"}

    @classmethod
    def admits(cls, dims: Mapping[str, object]) -> bool:
        """Whether *dims* are exactly this row kind's dimensions (its `OPTIONAL` ones all or none),
        each holding a value `main`'s contract allows for it."""
        rules: dict[str, Rule | frozenset[str] | None] = dict(_rules(cls))
        extra = set(dims) - set(rules)
        if (extra and extra != set(cls.OPTIONAL)) or not set(rules) <= set(dims):
            return False
        if extra:
            rules.update(cls.OPTIONAL)
        return all(_allowed(dims[name], rule) for name, rule in rules.items())

    def conforms(self) -> bool:
        return self.admits(self.dimensions())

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
    platform: GatewayPlatform = "none"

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
    failure_class: TaskFailureClass
    outcome: TaskOutcome
    platform: GatewayPlatform
    termination: Termination

    def milestones(self) -> tuple[Milestone, ...]:
        return ("first_task_success",) if self.outcome == "success" else ()


@dataclass(frozen=True, slots=True)
class TaskDuration(_Row):
    NAME: ClassVar[str] = _name("task_run.duration")
    duration_bucket: DurationBucket
    execution_surface: Surface
    outcome: TaskOutcome
    retry_count_bucket: CountBucket


@dataclass(frozen=True, slots=True)
class ModelRoute(_Row):
    """One logical model call (fallback attempts and retries inside it are not new calls)."""

    NAME: ClassVar[str] = _name("model_route.count")
    call_role: CallRole
    error_class: ModelErrorClass
    model: Model
    outcome: ModelOutcome
    provider: Provider
    ttft_bucket: TtftBucket


@dataclass(frozen=True, slots=True)
class ModelTokens(_Row):
    NAME: ClassVar[str] = _name("model_tokens.sum")
    aux_task: AuxTask
    call_role: CallRole
    model: Model
    provider: Provider
    token_type: TokenType
    amount: int = 1

    @property
    def count(self) -> int:
        return self.amount


@dataclass(frozen=True, slots=True)
class ModelReplyIssue(_Row):
    NAME: ClassVar[str] = _name("model_reply_issue.count")
    issue: ReplyIssue
    model: Model
    provider: Provider


@dataclass(frozen=True, slots=True)
class ModelToolQuality(_Row):
    NAME: ClassVar[str] = _name("model_tool_quality.count")
    call_role: CallRole
    issue: ToolCallIssue
    model: Model
    provider: Provider


@dataclass(frozen=True, slots=True)
class ToolBatch(_Row):
    NAME: ClassVar[str] = _name("tool_batch.count")
    connector_share: Literal["all", "none", "some"]
    model: Model
    provider: Provider
    size_bucket: CountBucket


@dataclass(frozen=True, slots=True)
class ToolCallCount(_Row):
    NAME: ClassVar[str] = _name("tool_call.count")
    approval_outcome: Literal[ApprovalOutcome, "not_required"]
    outcome: ToolOutcome
    tool_category: ToolCategory


@dataclass(frozen=True, slots=True)
class ToolUnavailable(_Row):
    """A model called a built-in tool this conversation did not enable (any other unknown name stays the
    `unknown_tool` quality issue only)."""

    NAME: ClassVar[str] = _name("tool_unavailable.count")
    model: Model
    provider: Provider
    tool_name: Shipped


@dataclass(frozen=True, slots=True)
class ToolRecovery(_Row):
    """What the model did after a failed tool call: called the same tool again, another one, or none
    (answered in text, or the turn ended without its reply)."""

    NAME: ClassVar[str] = _name("tool_recovery.count")
    model: Model
    next_outcome: Literal["error", "gave_up", "no_tool_call", "success"]
    next_tool: Literal["different", "none", "same"]
    provider: Provider
    tool: Shipped


@dataclass(frozen=True, slots=True)
class DelegationRun(_Row):
    """One `delegate_task` call, once its last child reported: how deep, joined or in the background, how
    many children, and how they ended together."""

    NAME: ClassVar[str] = _name("delegation.run.count")
    depth: Literal["1", "2", "3", "gte_4"]
    mode: Literal["background", "foreground"]
    outcome: Literal["cancelled", "failed", "partial", "success"]
    subagent_count_bucket: CountBucket

    @classmethod
    def of(cls, statuses: tuple[str, ...], depth: int, background: bool, subagents: int) -> DelegationRun:
        """`main`'s `delegation_run_fields`: success when every child completed, partial when some did,
        else cancelled when one was interrupted or cancelled, else failed. *depth*: the children's."""
        done = sum(status == "completed" for status in statuses)
        outcome: Literal["cancelled", "failed", "partial", "success"] = (
            "success" if statuses and done == len(statuses) else "partial" if done
            else "cancelled" if any(status in ("interrupted", "cancelled") for status in statuses) else "failed")
        level = max(1, depth)
        return cls("1" if level == 1 else "2" if level == 2 else "3" if level == 3 else "gte_4",
                   "background" if background else "foreground", outcome, count_bucket(subagents))


@dataclass(frozen=True, slots=True)
class ToolApproval(_Row):
    """The user answered (or did not answer) an approval prompt; `tool_call` when it was a tool call's."""

    NAME: ClassVar[str] = _name("tool_approval.count")
    attribution: Literal["tool_call", "unattributed"]
    outcome: ApprovalOutcome


@dataclass(frozen=True, slots=True)
class ToolLatency(_Row):
    NAME: ClassVar[str] = _name("tool_call.latency")
    latency_bucket: LatencyBucket
    retry_count_bucket: RetryBucket
    tool_category: ToolCategory


@dataclass(frozen=True, slots=True)
class ToolUsage(_Row):
    NAME: ClassVar[str] = _name("tool.usage.count")
    error_class: ToolErrorClass
    outcome: ToolOutcome
    tool_name: Shipped

    def milestones(self) -> tuple[Milestone, ...]:
        if self.outcome != "success":
            return ()
        extra: dict[str, Milestone] = {"mcp": "first_mcp_tool_success", "delegate_task": "first_delegation"}
        return ("first_tool_success", extra[self.tool_name]) if self.tool_name in extra else ("first_tool_success",)


@dataclass(frozen=True, slots=True)
class ToolOutputTruncation(_Row):
    NAME: ClassVar[str] = _name("tool_output_truncation.count")
    original_size_bucket: OutputBucket
    tool: Shipped
    truncated: Literal["no", "yes"]


@dataclass(frozen=True, slots=True)
class TaskCost(_Row):
    NAME: ClassVar[str] = _name("task_cost.count")
    api_calls_bucket: ActivityBucket
    model: Model
    outcome: CostOutcome
    provider: Provider
    tokens_bucket: TokensBucket
    tool_calls_bucket: ActivityBucket


@dataclass(frozen=True, slots=True)
class SessionCount(_Row):
    """One conversation, written when its surface closes it."""

    NAME: ClassVar[str] = _name("session.count")
    active_duration_bucket: SessionBucket
    entrypoint: Entrypoint
    execution_surface: Surface
    failed_turn_count_bucket: CountBucket
    last_outcome: TaskOutcome
    message_count_bucket: LongSizeBucket
    model_call_count_bucket: LongSizeBucket
    platform: GatewayPlatform
    tool_call_count_bucket: LongSizeBucket
    turn_count_bucket: SizeBucket

    def milestones(self) -> tuple[Milestone, ...]:
        short = {"0", "1", "2", "3_to_5"}
        return () if self.turn_count_bucket in short else ("first_long_session",)


@dataclass(frozen=True, slots=True)
class ContextPeak(_Row):
    """A closed conversation's fullest context against its model's window."""

    NAME: ClassVar[str] = _name("context_peak.count")
    limit_hit: Literal["no", "yes"]
    model: Model
    peak_fill_bucket: FillBucket
    provider: Provider
    window_bucket: WindowBucket


@dataclass(frozen=True, slots=True)
class ToolOverhead(_Row):
    """What a closed conversation paid to carry tool definitions."""

    NAME: ClassVar[str] = _name("tool_overhead.count")
    enabled_tool_count_bucket: SizeBucket
    execution_surface: Surface
    tool_schema_tokens_bucket: SchemaTokensBucket


@dataclass(frozen=True, slots=True)
class ToolEnabledUnused(_Row):
    """One shipped toolset (else `custom`) a closed conversation carried, and whether a turn used it."""

    NAME: ClassVar[str] = _name("tool_enabled_unused.count")
    toolset: Shipped
    used: Literal["no", "yes"]


@dataclass(frozen=True, slots=True)
class ModelFriction(_Row):
    NAME: ClassVar[str] = _name("model_friction.count")
    model: Model
    provider: Provider
    signal: Literal["interrupt", "quick_abandon", "retry", "switch_away", "undo"]


@dataclass(frozen=True, slots=True)
class LoopGuard(_Row):
    """A turn's harness guard, at most once per turn per (signal, detector)."""

    NAME: ClassVar[str] = _name("loop_guard.count")
    detector: Literal["exact_failure", "idempotent_no_progress", "identical_call_streak", "identical_cycle",
                      "iteration_budget", "same_tool_failure", "subagent_cap", "web_search_cap"]
    model: Model
    provider: Provider
    signal: Literal["iteration_cap", "loop_detected", "repeated_tool_call"]


@dataclass(frozen=True, slots=True)
class InstallMilestone(_Row):
    NAME: ClassVar[str] = _name("install.milestone")
    LATCH: ClassVar[Latch] = Latch.ONCE_EVER
    install_age_bucket: AgeBucket
    milestone: Milestone


@dataclass(frozen=True, slots=True)
class SetupCompleted(_Row):
    NAME: ClassVar[str] = _name("setup.completed")
    provider: Provider
    surface: SetupSurface

    def milestones(self) -> tuple[Milestone, ...]:
        return ("setup_completed",)


@dataclass(frozen=True, slots=True)
class SlashCommand(_Row):
    NAME: ClassVar[str] = _name("slash_command.count")
    command: Shipped
    execution_surface: Surface


@dataclass(frozen=True, slots=True)
class ModelSwitch(_Row):
    NAME: ClassVar[str] = _name("model_switch.count")
    execution_surface: Surface
    from_provider: Provider
    to_provider: Provider


@dataclass(frozen=True, slots=True)
class Fallback(_Row):
    """The model layer moved a conversation to the next route of its fallback chain."""

    NAME: ClassVar[str] = _name("fallback.count")
    error_class: ModelErrorClass
    from_provider: Provider
    to_provider: Provider


@dataclass(frozen=True, slots=True)
class Compression(_Row):
    """One compaction attempt: what started it, how full the window was, and how it ended."""

    NAME: ClassVar[str] = _name("compression.count")
    context_fill_bucket: FillBucket
    failure_class: Annotated[str, OneOf(COMPRESSION_FAILURE_CLASSES)]
    outcome: Literal["failed", "skipped", "success"]
    trigger: Literal["auto", "manual", "other", "overflow"]


@dataclass(frozen=True, slots=True)
class StartupLatency(_Row):
    NAME: ClassVar[str] = _name("startup.latency")
    latency_bucket: StartupBucket
    surface: StartupSurface


# -- what the Desktop app reports about itself (`main`'s v5 desktop block) ----------------------------

DESKTOP_SETTINGS_AREAS: Final = frozenset({
    "settings_about", "settings_billing", "settings_config_advanced", "settings_config_appearance",
    "settings_config_browser", "settings_config_chat", "settings_config_memory", "settings_config_model",
    "settings_config_safety", "settings_config_voice", "settings_config_workspace", "settings_gateway",
    "settings_keybinds", "settings_keys", "settings_notifications", "settings_other", "settings_providers",
    "settings_sessions", "settings_vault"})
DESKTOP_FEATURE_AREAS: Final = DESKTOP_SETTINGS_AREAS | frozenset({
    "browser_pane", "file_pane", "review_pane", "terminal_pane", "command_palette", "find_in_page", "model_picker",
    "session_picker", "session_switcher", "appearance_art_custom", "appearance_art_default", "appearance_art_none",
    "appearance_mode_auto", "appearance_mode_dark", "appearance_mode_light", "interface_mode_advanced",
    "interface_mode_simple", "bot_mode", "classic_sidebar", "simplified_sidebar", "projects", "session_search",
    "skins", "sidebar_messaging_eligible", "sidebar_messaging_hidden", "sidebar_messaging_tooltip_shown",
    "voice_conversation", "voice_dictation", "voice_read_aloud_on", "voice_read_aloud_played",
    "voice_wake_word_fired", "voice_wake_word_on", "agents", "artifacts", "capabilities", "command_center", "cron",
    "extension_page", "kanban", "messaging", "profiles", "session_import", "starmap", "webhooks", "other"})
_NOTICE_IDS: Final = frozenset({
    "artifacts_partial_load", "background_queue_stuck", "backend_skew", "billing_banner", "billing_block",
    "build_discontinued", "client_behind", "composer_queue_stuck", "credits", "free_tier_notice", "gateway_error",
    "gui_skew", "install_method", "mcp_health", "model_warning", "onboarding_handoff", "restored_draft",
    "runtime_not_ready", "session_compress", "terminal_backend", "tip", "update_available",
    "voice_live_unavailable", "voice_stop_hint", "other"})
_ERROR_TOAST_CATEGORIES: Final = frozenset({
    "api_key_missing", "api_key_rejected", "disk_full", "gateway_auth_failed", "method_not_allowed",
    "microphone_permission", "pool_slot_timeout", "restart_required", "rpc_out_of_sync", "storage_failure",
    "timeout", "unclassified", "other"})
_SLOW_FRAME_BUCKETS: Final = frozenset({"100ms_to_250ms", "250ms_to_1s", "1s_to_5s", "gte_5s"})
# Each friction kind's details: a detail outside its own kind's set reads `other` (`slow_frame` has none).
DESKTOP_FRICTION_DETAILS: Final[Mapping[str, frozenset[str]]] = {
    "backend_disconnect": frozenset({"backend_exit", "network", "timeout", "other"}),
    "error_toast": _ERROR_TOAST_CATEGORIES,
    "limit_card_shown": frozenset({"free_plan_limit", "other"}),
    "notice_dismissed": _NOTICE_IDS,
    "renderer_crash": frozenset({"crash", "killed", "oom", "other"}),   # Electron's render-process-gone reasons
    "slow_frame": _SLOW_FRAME_BUCKETS,
}
DESKTOP_ONBOARDING_STEPS: Final = frozenset({
    "choose_later", "consent", "first_message", "free_tier_ready", "guide", "guide_skip", "model_pick",
    "provider_api_key", "provider_local", "provider_oauth", "provider_setup", "sign_in"})
DESKTOP_LONG_FRAME_BUCKETS: Final = frozenset({"50ms_to_100ms", *_SLOW_FRAME_BUCKETS})
_ACTIVE_MS = ((300_000, "lt_5m"), (1_800_000, "5m_to_30m"), (7_200_000, "30m_to_2h"), (21_600_000, "2h_to_6h"))
DesktopMinutesBucket = Annotated[str, OneOf(frozenset({"0", *labels(_ACTIVE_MS, "gte_6h")}))]


def desktop_minutes_bucket(ms: int) -> str:
    """A day's time in one Desktop state; nothing measurable reads `0` (`main`'s `desktop_active_minutes_bucket`)."""
    return "0" if ms <= 0 else bucket(ms, _ACTIVE_MS, "gte_6h")


def desktop_area(raw: str) -> str:
    """An area the renderer named, collapsed onto `main`'s set (an unknown settings view reads `settings_other`)."""
    word = raw.strip().lower()
    if word in DESKTOP_FEATURE_AREAS:
        return word
    return "settings_other" if word.startswith("settings_") else "other"


@dataclass(frozen=True, slots=True)
class DesktopFeatureUse(_Row):
    """A Desktop area the person opened, once per profile, UTC day and area."""

    NAME: ClassVar[str] = _name("desktop.feature_use")
    LATCH: ClassVar[Latch] = Latch.DAILY_ONCE
    area: Annotated[str, OneOf(DESKTOP_FEATURE_AREAS)]


@dataclass(frozen=True, slots=True)
class DesktopFriction(_Row):
    """Something got in the way (capped per profile, UTC day and pair by the recorder)."""

    NAME: ClassVar[str] = _name("desktop.friction")
    detail: Annotated[str, OneOf(frozenset().union(*DESKTOP_FRICTION_DETAILS.values()))]
    kind: Annotated[str, OneOf(frozenset(DESKTOP_FRICTION_DETAILS))]

    @classmethod
    def of(cls, kind: str, detail: str) -> DesktopFriction | None:
        """The pair with *detail* checked against its own kind's set; an unknown kind is no row."""
        details = DESKTOP_FRICTION_DETAILS.get(kind.strip().lower())
        if details is None:
            return None
        word = detail.strip().lower()
        return cls(word if word in details else "other", kind.strip().lower())


@dataclass(frozen=True, slots=True)
class DesktopOnboarding(_Row):
    """A first-run step transition, once per profile ever (forgotten when collection is turned off)."""

    NAME: ClassVar[str] = _name("desktop.onboarding")
    LATCH: ClassVar[Latch] = Latch.ONCE_EVER
    event: Literal["abandoned", "completed", "reached"]
    step: Annotated[str, OneOf(DESKTOP_ONBOARDING_STEPS)]


@dataclass(frozen=True, slots=True)
class DesktopLongFrames(_Row):
    """One finished day's long frames in one duration bucket (a sum), with that day's visible time;
    a visible day without one long frame is one `none` row, so clean days count in the rate."""

    NAME: ClassVar[str] = _name("desktop.long_frames.sum")
    LATCH: ClassVar[Latch] = Latch.DAILY_ONCE
    frame_bucket: Annotated[str, OneOf(DESKTOP_LONG_FRAME_BUCKETS | {"none"})]
    visible_minutes_bucket: DesktopMinutesBucket
    amount: int = 1

    @property
    def count(self) -> int:
        return self.amount

    @classmethod
    def day(cls, frames: Mapping[str, int], visible_ms: int) -> tuple[DesktopLongFrames, ...]:
        """A finished day's rows (`main`'s `long_frame_rows`): one per bucket with frames, unknown
        buckets and non-positive counts dropped; nothing for a day the window was never visible."""
        visible = desktop_minutes_bucket(visible_ms)
        counted = {b: n for b, n in frames.items() if b in DESKTOP_LONG_FRAME_BUCKETS and n > 0}
        if not counted and visible != "0":
            counted = {"none": 1}
        return tuple(cls(b, visible, n) for b, n in sorted(counted.items()))


@dataclass(frozen=True, slots=True)
class ConfigOffDefault(_Row):
    """A shipped setting the profile's config.yaml sets away from its default (key path only)."""

    NAME: ClassVar[str] = _name("config.off_default")
    LATCH: ClassVar[Latch] = Latch.DAILY_ONCE
    origin: Literal["custom", "former_default"]
    setting: Shipped


@dataclass(frozen=True, slots=True)
class GroupChats:
    """Bucketed counts of the group chats a profile's gateway hosts: live, active in 7 days, created in
    7 days, with a member served by another gateway."""

    count: SizeBucket
    active_7d: SizeBucket
    created_7d: SizeBucket
    peer: SizeBucket

    NAMES: ClassVar[Mapping[str, str]] = {
        "count": "group_chat_count_bucket", "active_7d": "group_chat_active_7d_count_bucket",
        "created_7d": "group_chat_created_7d_count_bucket", "peer": "group_chat_peer_count_bucket"}

    def dimensions(self) -> dict[str, str]:
        return {"group_chat_count_bucket": self.count, "group_chat_active_7d_count_bucket": self.active_7d,
                "group_chat_created_7d_count_bucket": self.created_7d, "group_chat_peer_count_bucket": self.peer}


@dataclass(frozen=True, slots=True)
class InstallSnapshot(_Row):
    """How the profile is configured, at most once per install per rolling 24 hours."""

    NAME: ClassVar[str] = _name("install.snapshot")
    LATCH: ClassVar[Latch] = Latch.ROLLING_DAY
    OPTIONAL: ClassVar[Mapping[str, Rule]] = dict.fromkeys(GroupChats.NAMES.values(), OneOf(labels(_SIZE, "gte_251")))
    behind_bucket: RetryBucket
    compression_prepare_ahead: Literal["off", "on"]
    cron_job_count_bucket: SizeBucket
    display_language: Shipped
    gpu_class: Annotated[str, OneOf(GPU_CLASSES)]
    hosting: Literal["nous_cloud", "self_hosted"]
    install_age_bucket: AgeBucket
    local_model_provider_used: Literal["no", "yes"]
    main_provider: Provider
    mcp_server_count_bucket: SizeBucket
    memory_provider: Shipped
    messaging_platform_count_bucket: SizeBucket
    plugin_count_bucket: SizeBucket
    profile_count_bucket: SizeBucket
    ram_bucket: RamBucket
    release_channel: Annotated[str, OneOf(RELEASE_CHANNELS)]
    skill_count_bucket: SizeBucket
    terminal_backend: Annotated[str, OneOf(TERMINAL_BACKENDS)]
    version_age_bucket: VersionAgeBucket
    groups: GroupChats | None = None   # None when a store cannot be read: the fields are left out, as `main`

    def dimensions(self) -> dict[str, str]:
        fields = {f.name: v for f, v in zip(dataclasses.fields(self), dataclasses.astuple(self), strict=True)
                  if f.name != "groups"}
        return fields | self.groups.dimensions() if self.groups is not None else fields


type Metric = (ClientActive | TaskStarted | TaskFinished | TaskDuration | ModelRoute | ModelTokens | ModelReplyIssue
               | ModelToolQuality | ToolBatch | ToolCallCount | ToolLatency | ToolUsage | ToolOutputTruncation
               | TaskCost | SessionCount | ContextPeak | ToolOverhead | ToolEnabledUnused | ModelFriction | LoopGuard
               | InstallMilestone | SetupCompleted | SlashCommand | ModelSwitch | Fallback | Compression | ToolApproval
               | ToolUnavailable | ToolRecovery | DelegationRun
               | StartupLatency | ConfigOffDefault | InstallSnapshot
               | DesktopFeatureUse | DesktopFriction | DesktopOnboarding | DesktopLongFrames)

ROWS: Final[Mapping[str, type[_Row]]] = {kind.NAME: kind for kind in typing.get_args(Metric.__value__)}


def stored_dimensions(name: str, dims: object) -> dict[str, str] | None:
    """A stored counter's dimensions when its metric is one this build knows and they conform to
    `main`'s contract; None otherwise (an unknown metric or field set, or a value that drifted out of
    the contract), and such a counter is never packaged."""
    kind = ROWS.get(name)
    if kind is None or not isinstance(dims, dict) or not kind.admits(dims):
        return None
    return {str(k): str(v) for k, v in dims.items()}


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
    "GATEWAY_PLATFORMS",
    "NO_THANKS",
    "OFFER_CHOICES",
    "OFFER_TEXT",
    "OFFER_TITLE",
    "OFFER_VERSION",
    "REASK_NOTE",
    "ROWS",
    "SCHEMA_VERSION",
    "ClientActive",
    "Compression",
    "ConfigOffDefault",
    "Consent",
    "ContextPeak",
    "DelegationRun",
    "Discard",
    "Fallback",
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
    "ToolApproval",
    "ToolBatch",
    "ToolCallCount",
    "ToolEnabledUnused",
    "ToolLatency",
    "ToolOutputTruncation",
    "ToolOverhead",
    "ToolRecovery",
    "ToolUnavailable",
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
    "model_error_class",
    "name_token",
    "off_default",
    "output_size_bucket",
    "resource",
    "schema_tokens_bucket",
    "session_duration_bucket",
    "size_bucket",
    "startup_bucket",
    "stored_dimensions",
    "task_failure_class",
    "tokens_bucket",
    "ttft_bucket",
    "window_bucket",
]
