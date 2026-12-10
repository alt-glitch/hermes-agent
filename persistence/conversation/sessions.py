"""Session rows: lifecycle, titles, model config, flags, deletion and listings.

Every verb is one synchronous call on the store of the handle's profile; no verb takes a scope. Times are epoch-second floats as the store keeps them. Expected negatives stay typed returns (a missing row reads ``None``, empty or ``False``); ``ValueError`` is for input shape only. Deletion is retirement: a deleted id is never creatable again (``create`` raises :class:`persistence.RetiredSessionError`), and the delete verbs refuse a target with live ledger work (``AuthorityRefusal('session_busy')``) or unknown work (:class:`persistence.UnknownExecution`).

The delete and archive verbs return the ids they removed or newly archived; the caller runs the post-commit work (the ``on_session_delete`` hook, retired media, transcript files) through ``session_retention``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping, Optional, Protocol, Sequence, TypeAlias, runtime_checkable

from ..authority.vocabulary import OwnerRule
from ..core.errors import Conflict, TransientStoreError
from ..core.identity import JsonValue, SessionId

__all__ = [
    "ACTIVITY_DESCRIPTION_MAX",
    "ACTIVITY_PROVENANCES",
    "ACTIVITY_PROVENANCE_UNKNOWN",
    "AUTOMATIC_END_REASONS",
    "AUTO_LOAD_SCAFFOLD_PREFIX",
    "BOUNDARY_END_REASONS",
    "CANONICAL_BOT_CHAT_TITLE",
    "COMPACT_EXCLUDED_COLUMNS",
    "END_REASON_ADOPTED",
    "END_REASON_COMPRESSION",
    "END_REASON_ORPHANED_COMPRESSION",
    "END_REASON_SESSION_RESET",
    "ERROR_FINISH_REASONS",
    "INTERNAL_LISTING_SOURCES",
    "LOCAL_CHAT_PREFIX",
    "MAX_TITLE_LENGTH",
    "ONBOARDING_RUN_KEY",
    "RECENT_BROWSE_CANDIDATE_CAP",
    "RECENT_BROWSE_LINEAGE_CAP",
    "RECOVERABLE_END_REASONS",
    "RETAG_GATE_PREFIX",
    "RETAG_SOURCE_FROM",
    "RETAG_SOURCE_TO",
    "RUNTIME_LOCK_KEY",
    "SESSION_ROW_COLUMNS",
    "SKILL_SCAFFOLD_PREFIX",
    "YOLO_KEY",
    "ArchiveChange",
    "CanonicalTitleLocked",
    "CronRunEntry",
    "CronRunIdentity",
    "DeclaredScopeIdentity",
    "DeleteManyOutcome",
    "LiveListingFacts",
    "LiveListingRow",
    "NewSession",
    "OnboardingAdvance",
    "OnboardingEvent",
    "OnboardingStep",
    "PendingAdmissionRef",
    "PickerFacts",
    "PickerRoot",
    "PickerSegment",
    "RecentBrowseQuery",
    "RecentBrowseTimeout",
    "RecentSessionEntry",
    "ReplaceSessionConfig",
    "RosterSession",
    "RosterSessions",
    "RosterWorker",
    "RuntimeLock",
    "SessionCountQuery",
    "SessionCwdUsage",
    "SessionEdge",
    "SessionExists",
    "SessionFacetEntry",
    "SessionLifecycleStatus",
    "SessionLineageKind",
    "SessionListEntry",
    "SessionListRow",
    "SessionOrder",
    "SessionQuery",
    "SessionRecencyEntry",
    "SessionRecord",
    "SessionWindow",
    "SkillScaffoldedSession",
    "TitleConflict",
    "TitleSource",
    "bound_activity_description",
    "is_automatic_end_reason",
    "is_corrupt_model_config",
    "is_explicit_close_reason",
    "normalize_activity_provenance",
    "parse_model_config",
    "sanitize_title",
    "session_yolo_enabled",
    "workspace_key",
]

# ── vocabulary ─────────────────────────────────────────────────────────────

#: Accidental end reasons recovery treats as resumable; an intentional reset may overwrite them.
RECOVERABLE_END_REASONS: frozenset[str] = frozenset(
    {"agent_close", "ws_orphan_reap", "superseded_by_resume", "startup_orphan_reap"}
)

#: End stamps written by automatic cleanup; a writer that proves liveness may clear them.
AUTOMATIC_END_REASONS: frozenset[str] = RECOVERABLE_END_REASONS | frozenset(
    {"tui_shutdown", "ws_disconnect", "idle_timeout", "lru_evict"}
)

#: The end reason that makes a later child a compression continuation.
END_REASON_COMPRESSION = "compression"

#: The reason ``promote_to_reset`` stamps by default.
END_REASON_SESSION_RESET = "session_reset"

#: The reason a donor segment of a lineage adoption is ended with (outside the recoverable set).
END_REASON_ADOPTED = "adopted_by_profile"

#: The reason the orphaned-continuation repair ends a row with.
END_REASON_ORPHANED_COMPRESSION = "orphaned_compression"

#: Reset boundaries plus CLI ``new_session``: deliberate conversation boundaries no reopen clears.
BOUNDARY_END_REASONS: frozenset[str] = frozenset(
    {END_REASON_SESSION_RESET, "session_switch", "idle", "daily", "suspended", "resume_pending_expired", "new_session"}
)

#: Sources every human session picker leaves out (workers, tool integrations, one-shot runs).
INTERNAL_LISTING_SOURCES = ("kanban", "tool", "oneshot")

#: Maximum sanitized title length; a longer title is a ``ValueError``.
MAX_TITLE_LENGTH = 100

#: Bot Mode's canonical chat title: a hidden row holding it keeps it (its title is its identity).
CANONICAL_BOT_CHAT_TITLE = "Bot Chat"

#: The chat-id prefix of a locally created session.
LOCAL_CHAT_PREFIX = "local-"

#: State-meta key prefix of the once-per-root gate ``retag_worker_sessions`` records (prefix plus the normalized root).
RETAG_GATE_PREFIX = "kanban_worker_source_retagged:"
RETAG_SOURCE_FROM = "cli"
RETAG_SOURCE_TO = "kanban"

#: The ``model_config`` key ``set_runtime_lock`` writes and ``update_model`` drops.
RUNTIME_LOCK_KEY = "browser_model_lock"

#: The ``sessions`` columns in table order: the leading keys of every session row dict the store serves.
SESSION_ROW_COLUMNS: tuple[str, ...] = (
    "id", "runtime_revision", "runtime_generation", "source", "created_source", "user_id", "session_key", "chat_id",
    "chat_type", "thread_id", "display_name", "origin_json", "expiry_finalized", "model", "model_config",
    "system_prompt", "system_prompt_hash", "parent_session_id", "started_at", "ended_at", "end_reason",
    "message_count", "tool_call_count", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
    "reasoning_tokens", "cwd", "git_branch", "git_repo_root", "git_metadata_generation", "billing_provider",
    "billing_base_url", "billing_mode", "estimated_cost_usd", "actual_cost_usd", "cost_status", "cost_source",
    "pricing_version", "title", "title_source", "last_activity_at", "last_activity_description",
    "last_activity_provenance", "api_call_count", "handoff_state", "handoff_platform", "handoff_error",
    "compression_failure_cooldown_until", "compression_failure_error", "compression_fallback_streak",
    "compression_ineffective_count", "compression_recovery_deadline", "compression_overload_streak", "profile_name",
    "transport_profile", "rewind_count", "archived", "auto_archived", "pinned", "hidden", "last_read_at",
    "tool_names", "transcript_revision", "prompt_cache_clock", "project_id",
)

#: The columns a ``compact_rows`` listing does not read.
COMPACT_EXCLUDED_COLUMNS: frozenset[str] = frozenset({"system_prompt", "system_prompt_hash", "git_metadata_generation"})

#: The ``model_config`` key of the YOLO flag.
YOLO_KEY = "yolo_mode"

#: The ``model_config`` key holding a chat's first-run onboarding run (``session_rules.onboarding_flow``'s record).
ONBOARDING_RUN_KEY = "onboarding_run"

#: Finish reasons of a last transcript row that classify the session ``ERROR``.
ERROR_FINISH_REASONS: frozenset[str] = frozenset({"error", "agent_error", "content_filter"})

#: Heads of a first user turn that was a ``/skill`` expansion or a gateway skill auto-load.
SKILL_SCAFFOLD_PREFIX = "[IMPORTANT: The user has invoked the "
AUTO_LOAD_SCAFFOLD_PREFIX = '[IMPORTANT: The "'

#: Ceilings of the bounded recent browse.
RECENT_BROWSE_CANDIDATE_CAP = 2048
RECENT_BROWSE_LINEAGE_CAP = 8192

#: Activity labels: the description cap and the provenance vocabulary (anything else stores as unknown).
ACTIVITY_DESCRIPTION_MAX = 120
ACTIVITY_PROVENANCE_UNKNOWN = "unknown"
ACTIVITY_PROVENANCES: frozenset[str] = frozenset(
    {
        ACTIVITY_PROVENANCE_UNKNOWN,
        "agent.compression",
        "agent.compression_timeout",
        "agent.compression_cooldown",
        "agent.compression_turnhold",
    }
)


def is_automatic_end_reason(reason: object) -> bool:
    """Whether ``reason`` is an automatic-cleanup end stamp."""
    return isinstance(reason, str) and reason in AUTOMATIC_END_REASONS


def is_explicit_close_reason(reason: Optional[str]) -> bool:
    """Whether the end stamp of an ended row is one ``reopen_if_explicitly_closed`` clears: not automatic, not compression, not a boundary (a ``None`` reason counts as explicit)."""
    return not is_automatic_end_reason(reason) and reason != END_REASON_COMPRESSION and reason not in BOUNDARY_END_REASONS


def bound_activity_description(description: Optional[str]) -> str:
    """The stored activity description: stripped and clamped to :data:`ACTIVITY_DESCRIPTION_MAX` with an ellipsis."""
    text = (description or "").strip()
    if len(text) <= ACTIVITY_DESCRIPTION_MAX:
        return text
    return text[: ACTIVITY_DESCRIPTION_MAX - 1] + "…"


def normalize_activity_provenance(provenance: Optional[str]) -> str:
    """The stored provenance: a member of :data:`ACTIVITY_PROVENANCES`, else unknown."""
    value = (provenance or "").strip()
    return value if value in ACTIVITY_PROVENANCES else ACTIVITY_PROVENANCE_UNKNOWN


def workspace_key(row: Mapping[str, Any]) -> Optional[str]:
    """Workspace grouping key of a session row: the git repo root, else the cwd, else ``None``."""
    return (row.get("git_repo_root") or "").strip() or (row.get("cwd") or "").strip() or None


def parse_model_config(raw: Any) -> dict[str, Any]:
    """Tolerant ``model_config`` decode: JSON text or a mapping becomes a dict copy; anything else ``{}``."""
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return {}
    return dict(raw) if isinstance(raw, Mapping) else {}


def is_corrupt_model_config(raw: Any) -> bool:
    """Whether a stored ``model_config`` cell is non-blank text that does not decode as JSON (a strict reader refuses it); ``None``, blank text and JSON that is not an object are not corrupt."""
    if not isinstance(raw, str) or not raw.strip():
        return False
    try:
        json.loads(raw)
    except (ValueError, RecursionError):
        return True
    return False


def session_yolo_enabled(model_config: Any) -> bool:
    """The persisted YOLO flag of a session's ``model_config``; ``False`` on any parse failure."""
    return bool(parse_model_config(model_config).get(YOLO_KEY))


_TITLE_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")
_TITLE_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TITLE_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff\ufffc\ufff9-\ufffb]")


def sanitize_title(title: Optional[str]) -> Optional[str]:
    """The stored form of a title, or ``None`` when nothing printable remains.

    Lone surrogates become U+FFFD; ASCII controls (except tab, newline, return) and zero-width, bidi, object-replacement and interlinear code points are removed; whitespace runs collapse and the ends strip. A cleaned title longer than :data:`MAX_TITLE_LENGTH` raises ``ValueError``.
    """
    if not title:
        return None
    cleaned = _TITLE_INVISIBLE_RE.sub("", _TITLE_CONTROL_RE.sub("", _TITLE_SURROGATE_RE.sub("\ufffd", title)))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_TITLE_LENGTH:
        raise ValueError(f"Title too long ({len(cleaned)} chars, max {MAX_TITLE_LENGTH})")
    return cleaned


# ── errors ─────────────────────────────────────────────────────────────────


class TitleConflict(Conflict, ValueError):
    """Another session holds the title; nothing written. ``holder`` is that session."""

    def __init__(self, title: str, holder: SessionId) -> None:
        self.title = title
        self.holder = holder
        super().__init__("session_title", title)
        self.args = (f"Title '{title}' is already in use by session {holder}",)


class CanonicalTitleLocked(Conflict, ValueError):
    """A user rename of the hidden canonical Bot Chat; nothing written."""

    def __init__(self, session_id: SessionId) -> None:
        self.session_id = session_id
        super().__init__("session", str(session_id))
        self.args = (
            "This is the bot's canonical Bot Chat — its name is its identity, and renaming it would orphan "
            "the conversation. To start fresh, create a new bot instead.",
        )


class SessionExists(Conflict):
    """``create_exclusive`` addressed an id that already has a row; nothing written. ``existing`` is that row."""

    code = "session_exists"

    def __init__(self, existing: SessionRecord) -> None:
        self.existing = existing
        super().__init__("session", str(existing.session_id))
        self.args = ("Session already exists",)


class RecentBrowseTimeout(TransientStoreError, TimeoutError):
    """``list_recent_sessions`` ran past its deadline; nothing returned. Classified by its text, like the store's ``TimeoutError``."""

    cause = "unknown"


# ── records ────────────────────────────────────────────────────────────────


class SessionLineageKind(Enum):
    """The fork marker a child carries in ``model_config`` (``_delegate_from``, ``_branched_from``, ``_reset_from``)."""

    NONE = "none"
    DELEGATE = "delegate"
    BRANCH = "branch"
    RESET = "reset"


class TitleSource(Enum):
    """Title provenance, lowest to highest authority."""

    DERIVED = "derived"
    LLM = "llm"
    USER = "user"


class SessionOrder(Enum):
    """Listing order: ``started_at`` or the lineage's last activity, newest first."""

    STARTED_AT = "started_at"
    LAST_ACTIVE = "last_active"


class SessionLifecycleStatus(Enum):
    """What a session's last transcript row says about its turn."""

    EMPTY = "empty"
    COMPLETE = "complete"
    INTERRUPTED = "interrupted"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class NewSession:
    """Creation command. ``lineage_kind`` writes its fork marker naming ``parent_session_id``; ``origin`` is the stored ``origin_json``; ``profile_name`` stamps the owner (``None`` stamps the store's own profile). There is no ``git_branch``: a row gets one only by inheriting its parent's, or later through ``update_cwd`` / ``publish_git_metadata``."""

    session_id: SessionId
    source: str
    model: Optional[str] = None
    cwd: Optional[str] = None
    parent_session_id: Optional[SessionId] = None
    lineage_kind: SessionLineageKind = SessionLineageKind.NONE
    session_key: Optional[str] = None
    chat_id: Optional[str] = None
    chat_type: Optional[str] = None
    thread_id: Optional[str] = None
    user_id: Optional[str] = None
    git_repo_root: Optional[str] = None
    model_config: Optional[Mapping[str, JsonValue]] = None
    system_prompt: Optional[str] = None
    display_name: Optional[str] = None
    origin: Optional[Mapping[str, JsonValue]] = None
    transport_profile: Optional[str] = None
    profile_name: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.session_id:
            raise ValueError("NewSession.session_id must be non-empty")
        if not self.source:
            raise ValueError("NewSession.source must be non-empty")
        if self.lineage_kind is not SessionLineageKind.NONE and not self.parent_session_id:
            raise ValueError(f"lineage_kind {self.lineage_kind.value!r} requires parent_session_id")


@dataclass(frozen=True, slots=True)
class SessionRecord:
    """One full ``sessions`` row. ``system_prompt`` and ``tool_pin`` are the resolved snapshots, except that ``tool_pin`` is resolved only in ``get``: listing, cron and title reads carry its unresolved content hash, so ``tool_pin`` is ``None`` there; ``origin`` is the parsed ``origin_json``; ``lineage_kind``, ``reset_from`` and ``branched_from`` are read from the ``model_config`` markers; a stored ``model_config`` cell that does not decode reads ``{}`` with ``model_config_corrupt`` set. Counter columns (``int`` as every verb writes them) carry the stored cell as read, never coerced: a damaged row's text or real cell reads as stored. ``model_config_json``, ``origin_json`` and ``tool_names`` are the stored cells as the read returned them (``tool_names`` is the resolved pin text on ``get``, the content hash elsewhere).

    ``as_session_row()`` emits the store's session row dict: every column of :data:`SESSION_ROW_COLUMNS` in order with its stored cell (flags as ``0``/``1``, ``title_source`` as its stored string), then ``_reset_from`` and ``_branched_from`` when the config names them.
    """

    session_id: SessionId
    source: str
    created_source: Optional[str]
    user_id: Optional[str]
    session_key: Optional[str]
    chat_id: Optional[str]
    chat_type: Optional[str]
    thread_id: Optional[str]
    display_name: Optional[str]
    origin: Optional[Mapping[str, JsonValue]]
    expiry_finalized: bool
    model: Optional[str]
    model_config: Mapping[str, JsonValue]
    system_prompt: Optional[str]
    system_prompt_hash: Optional[str]
    parent_session_id: Optional[SessionId]
    lineage_kind: SessionLineageKind
    reset_from: Optional[SessionId]
    branched_from: Optional[SessionId]
    started_at: float
    ended_at: Optional[float]
    end_reason: Optional[str]
    message_count: int
    tool_call_count: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    reasoning_tokens: int
    api_call_count: int
    estimated_cost_usd: Optional[float]
    actual_cost_usd: Optional[float]
    billing_provider: Optional[str]
    billing_base_url: Optional[str]
    billing_mode: Optional[str]
    cost_status: Optional[str]
    cost_source: Optional[str]
    pricing_version: Optional[str]
    cwd: Optional[str]
    git_branch: Optional[str]
    git_repo_root: Optional[str]
    git_metadata_generation: int
    title: Optional[str]
    title_source: Optional[TitleSource]
    last_activity_at: Optional[float]
    last_activity_description: Optional[str]
    last_activity_provenance: Optional[str]
    handoff_state: Optional[str]
    handoff_platform: Optional[str]
    handoff_error: Optional[str]
    compression_failure_cooldown_until: Optional[float]
    compression_failure_error: Optional[str]
    compression_fallback_streak: int
    compression_ineffective_count: int
    compression_recovery_deadline: Optional[float]
    compression_overload_streak: int
    profile_name: Optional[str]
    transport_profile: Optional[str]
    rewind_count: int
    archived: bool
    auto_archived: bool
    pinned: bool
    hidden: bool
    last_read_at: Optional[float]
    tool_pin: Optional[JsonValue]
    transcript_revision: int
    runtime_revision: int
    runtime_generation: int
    #: The session the fork marker names (``None`` for ``SessionLineageKind.NONE``); a continuation that inherited a marker names the original origin.
    lineage_origin_id: Optional[SessionId] = None
    model_config_corrupt: bool = False
    model_config_json: Optional[str] = None
    origin_json: Optional[str] = None
    tool_names: Optional[str] = None
    #: The stored prompt-cache clock, the JSON text of the last applied usage delta that carried one (``None`` when none did).
    prompt_cache_clock: Optional[str] = None
    #: Explicit tri-state project membership: ``None`` (folder-infer), ``""`` (explicitly detached), or a project id.
    project_id: Optional[str] = None
    #: Durable message row id of the last inherited message copied when this branch was created (0 if empty).
    fork_after_row_id: Optional[int] = None

    def as_session_row(self) -> dict[str, JsonValue]:
        return {**self._row_cells(), **self._marker_cells()}

    def _row_cells(self, *, compact: bool = False) -> dict[str, JsonValue]:
        """The stored cells in table order; ``compact`` leaves out :data:`COMPACT_EXCLUDED_COLUMNS`."""
        cells: dict[str, JsonValue] = {
            "id": str(self.session_id),
            "origin_json": self.origin_json,
            "expiry_finalized": int(self.expiry_finalized),
            "model_config": self.model_config_json,
            "title_source": None if self.title_source is None else self.title_source.value,
            "archived": int(self.archived),
            "auto_archived": int(self.auto_archived),
            "pinned": int(self.pinned),
            "hidden": int(self.hidden),
            "tool_names": self.tool_names,
        }
        return {
            column: cells[column] if column in cells else getattr(self, column)
            for column in SESSION_ROW_COLUMNS
            if not (compact and column in COMPACT_EXCLUDED_COLUMNS)
        }

    def _marker_cells(self) -> dict[str, JsonValue]:
        markers: dict[str, JsonValue] = {
            key: value for key, value in (("_reset_from", self.reset_from), ("_branched_from", self.branched_from)) if value
        }
        if self.fork_after_row_id is not None:
            markers["fork_after_row_id"] = self.fork_after_row_id
        return markers


@dataclass(frozen=True, slots=True)
class SessionQuery:
    """Filters of ``list_sessions`` with the listing's defaults: children (except branch and reset children) excluded, archived and hidden excluded, compression roots projected to their tips. ``id_query`` and ``search_text`` apply in ``LAST_ACTIVE`` order only; ``local_created_sources`` restricts ``source='local'`` rows to those creating surfaces."""

    sources: Optional[tuple[str, ...]] = None
    exclude_sources: tuple[str, ...] = ()
    cwd_prefix: Optional[str] = None
    include_children: bool = False
    min_message_count: int = 0
    project_compression_tips: bool = True
    order: SessionOrder = SessionOrder.STARTED_AT
    include_archived: bool = False
    archived_only: bool = False
    id_query: Optional[str] = None
    search_text: Optional[str] = None
    include_pinned: bool = False
    session_key: Optional[str] = None
    include_hidden: bool = False
    include_subagents: bool = False
    local_created_sources: Optional[tuple[str, ...]] = None
    #: Only rows in this workspace (``hermes -c``'s rule): the git repo root equals it, or a row without one has its cwd at or under it.
    workspace_key: Optional[str] = None


@dataclass(frozen=True, slots=True)
class SessionCountQuery:
    """Filters of ``count_sessions``; children are counted unless ``exclude_children``."""

    sources: Optional[tuple[str, ...]] = None
    exclude_sources: tuple[str, ...] = ()
    cwd_prefix: Optional[str] = None
    min_message_count: int = 0
    include_archived: bool = False
    archived_only: bool = False
    exclude_children: bool = False
    include_subagents: bool = False
    local_created_sources: Optional[tuple[str, ...]] = None


@dataclass(frozen=True, slots=True)
class SessionWindow:
    """``LIMIT``/``OFFSET`` of a listing; both non-negative, ``limit=None`` for every row from ``offset`` on."""

    limit: Optional[int]
    offset: int = 0

    def __post_init__(self) -> None:
        if (self.limit is not None and self.limit < 0) or self.offset < 0:
            raise ValueError(f"SessionWindow needs limit >= 0 and offset >= 0, got {self.limit}, {self.offset}")


@dataclass(frozen=True, slots=True)
class SessionListEntry:
    """One listing row: the row (a projected compression root carries its tip's surfaced fields), its first-user-turn ``preview`` (``""`` when none), ``unread``, ``last_active`` (``None`` when no stamp is trusted, as for :class:`SessionRecencyEntry`), and for a projected root ``lineage_root_id``, the chain ``lineage_ids`` and ``continuation_kind="compression"``. ``compact`` marks a ``compact_rows`` row, whose ``system_prompt``, ``system_prompt_hash`` and ``git_metadata_generation`` are not read.

    ``as_list_row()`` emits the listing's row dict: the row's cells (a compact row without :data:`COMPACT_EXCLUDED_COLUMNS`), ``last_active``, the config markers, ``preview``, then for a projected root ``_lineage_root_id``, ``_lineage_ids`` and ``continuation_kind``, else a local lineage's ``_lineage_ids``, and ``unread`` last.
    """

    session: SessionRecord
    preview: str
    unread: bool
    last_active: Optional[float]
    lineage_root_id: Optional[SessionId] = None
    lineage_ids: tuple[SessionId, ...] = ()
    continuation_kind: Optional[str] = None
    compact: bool = False
    first_branch_message: Optional[str] = None

    def as_list_row(self) -> dict[str, JsonValue]:
        row = self._head_cells()
        if self.lineage_root_id is not None:
            row["_lineage_root_id"] = str(self.lineage_root_id)
            row["_lineage_ids"] = [str(sid) for sid in self.lineage_ids]
            row["continuation_kind"] = self.continuation_kind
        elif self.lineage_ids:
            row["_lineage_ids"] = [str(sid) for sid in self.lineage_ids]
        row["unread"] = self.unread
        return row

    def _head_cells(self, *extra: tuple[str, JsonValue]) -> dict[str, JsonValue]:
        """The cells, any ``extra`` cells, ``last_active``, the markers and ``preview``: the shape every listing read shares."""
        row = {
            **self.session._row_cells(compact=self.compact), **dict(extra), "last_active": self.last_active,
            **self.session._marker_cells(), "preview": self.preview,
        }
        if self.first_branch_message:
            row["first_branch_message"] = self.first_branch_message
        return row


@dataclass(frozen=True, slots=True)
class SessionListRow:
    """The picker columns of one row."""

    session_id: SessionId
    source: str
    title: Optional[str]
    started_at: float
    ended_at: Optional[float]
    message_count: int
    model: Optional[str]
    hidden: bool
    archived: bool


@dataclass(frozen=True, slots=True)
class SessionRecencyEntry:
    """One row with its ``last_active``: the newest of the activity stamp and the transcript's rows, else ``started_at``, each counted only inside the trusted epoch window; ``None`` when no cell is trusted."""

    session: SessionRecord
    last_active: Optional[float]


@dataclass(frozen=True, slots=True)
class CronRunEntry:
    """One run session of a cron job with its job and execution (``None`` for a pre-unified run). ``as_cron_row()`` emits the job-runs row dict: the row's cells, ``cron_execution_id``, ``last_active``, the config markers, ``preview`` and ``cron_job_id``."""

    entry: SessionListEntry
    cron_job_id: str
    cron_execution_id: Optional[str]

    def as_cron_row(self) -> dict[str, JsonValue]:
        return {**self.entry._head_cells(("cron_execution_id", self.cron_execution_id)), "cron_job_id": self.cron_job_id}


@dataclass(frozen=True, slots=True)
class CronRunIdentity:
    """The cron job and execution a run session belongs to."""

    cron_job_id: str
    cron_execution_id: Optional[str]


@dataclass(frozen=True, slots=True)
class DeclaredScopeIdentity:
    """Whether a session is a branch, delegate or tool child of its parent, and its stripped source."""

    is_fork_child: bool
    source: str


@dataclass(frozen=True, slots=True)
class DeleteManyOutcome:
    """``deleted`` counts the requested ids that existed and went; ``skipped_guarded`` the requested ids kept by a live lease (sorted); ``removed_ids`` every row removed."""

    deleted: int
    skipped_guarded: tuple[SessionId, ...]
    removed_ids: tuple[SessionId, ...]


@dataclass(frozen=True, slots=True)
class ArchiveChange:
    """``changed`` is True when the lineage had rows; ``archived_ids`` is non-empty only for a real flip to archived with ``notify``."""

    changed: bool
    archived_ids: tuple[SessionId, ...] = ()


@dataclass(frozen=True, slots=True)
class SessionEdge:
    """One row of a continuation walk."""

    session_id: SessionId
    parent_session_id: Optional[SessionId]
    started_at: float


@dataclass(frozen=True, slots=True)
class RosterSession:
    """A roster conversation: the row, its compression tip (``resolved_id``), the tip's title, the root's title, the tip's latest dialogue line (80 characters then ``...``), and the tip's stamps and message count."""

    id: SessionId
    resolved_id: SessionId
    title: str
    root_title: str
    preview: str
    started_at: float
    last_active: float
    message_count: int


@dataclass(frozen=True, slots=True)
class RosterWorker:
    """The freshest worker session of the profile."""

    id: SessionId
    source: str
    title: str
    last_active: float


@dataclass(frozen=True, slots=True)
class RosterSessions:
    """The Bots roster's session fields."""

    canonical_session: Optional[RosterSession]
    last_session: Optional[RosterSession]
    worker_session: Optional[RosterWorker]


@dataclass(frozen=True, slots=True)
class RecentSessionEntry:
    """One conversation of the recent browse, projected to its live tip: the tip's id and columns, ``COALESCE(tip.title, root.title)``, the root's ``started_at``, ``lineage_root_id`` when the tip is not the root."""

    session_id: SessionId
    source: str
    model: Optional[str]
    title: Optional[str]
    started_at: float
    ended_at: Optional[float]
    end_reason: Optional[str]
    message_count: int
    tool_call_count: int
    last_active: Optional[float]
    preview: str
    lineage_root_id: Optional[SessionId]
    unread: bool


@dataclass(frozen=True, slots=True)
class RecentBrowseQuery:
    """Bounds of ``list_recent_sessions``, clamped at construction as the store clamps them: ``limit`` at least 1, ``timeout_seconds`` at least 0, ``candidate_limit`` defaulting to ``max(128, limit * 8)`` within ``[limit, 2048]``, ``lineage_limit`` defaulting to ``min(8192, candidate_limit * 8)`` within ``[candidate_limit, 8192]``."""

    limit: int = 20
    exclude_sources: tuple[str, ...] = ()
    timeout_seconds: float = 3.0
    candidate_limit: Optional[int] = None
    lineage_limit: Optional[int] = None

    def __post_init__(self) -> None:
        limit = max(1, int(self.limit))
        candidate = self.candidate_limit if self.candidate_limit is not None else max(128, limit * 8)
        candidate = max(limit, min(int(candidate), RECENT_BROWSE_CANDIDATE_CAP))
        lineage = self.lineage_limit if self.lineage_limit is not None else min(RECENT_BROWSE_LINEAGE_CAP, candidate * 8)
        lineage = max(candidate, min(int(lineage), RECENT_BROWSE_LINEAGE_CAP))
        object.__setattr__(self, "limit", limit)
        object.__setattr__(self, "timeout_seconds", max(0.0, float(self.timeout_seconds)))
        object.__setattr__(self, "candidate_limit", candidate)
        object.__setattr__(self, "lineage_limit", lineage)


@dataclass(frozen=True, slots=True)
class SessionCwdUsage:
    """One distinct working directory: how many rows recorded it, and the newest ``ended_at``-else-``started_at`` among them."""

    cwd: str
    sessions: int
    last_active: float


@dataclass(frozen=True, slots=True)
class SkillScaffoldedSession:
    """A titled session whose first user turn was a skill scaffold, with that turn's content."""

    session_id: SessionId
    title: str
    content: str


@dataclass(frozen=True, slots=True)
class SessionFacetEntry:
    """One facet-listing row with its ``last_active`` and first-user-turn ``preview``."""

    session: SessionRecord
    last_active: Optional[float]
    preview: str


@dataclass(frozen=True, slots=True)
class RuntimeLock:
    """A Browser or API-client runtime model lock; the stored payload adds ``updated_at``."""

    model: Optional[str] = None
    provider: Optional[str] = None
    model_options: Optional[Mapping[str, JsonValue]] = None
    route_source: Optional[str] = None
    confirmed: bool = False

    def as_mapping(self) -> dict[str, JsonValue]:
        """The stored lock payload without ``updated_at``."""
        return {
            "provider": self.provider or "",
            "model": self.model or "",
            "model_options": dict(self.model_options or {}),
            "route_source": self.route_source or "",
            "confirmed": bool(self.confirmed),
        }


@dataclass(frozen=True, slots=True)
class ReplaceSessionConfig:
    """``replace_session_config``'s command: the whole ``model_config`` and a model that, when given, overwrites the stored one."""

    model_config: Mapping[str, JsonValue]
    model: Optional[str] = None

    def __post_init__(self) -> None:
        if self.model is not None and not self.model:
            raise ValueError("ReplaceSessionConfig.model must be None or non-empty")


@dataclass(frozen=True, slots=True)
class LiveListingRow:
    """The live listing's columns of one row, with the ``ended_at`` of its local receipt's current target."""

    id: SessionId
    source: str
    title: Optional[str]
    started_at: float
    ended_at: Optional[float]
    message_count: int
    model: Optional[str]
    hidden: bool
    archived: bool
    runtime_revision: int
    runtime_generation: int
    target_ended_at: Optional[float]


@dataclass(frozen=True, slots=True)
class PendingAdmissionRef:
    """One queued, started or unknown admission of a session."""

    admission_id: str
    seq: int
    status: str


@dataclass(frozen=True, slots=True)
class LiveListingFacts:
    """``rows`` for the ids that exist; ``pending`` the non-terminal admissions per id, by ``seq``."""

    rows: Mapping[SessionId, LiveListingRow]
    pending: Mapping[SessionId, tuple[PendingAdmissionRef, ...]]


@dataclass(frozen=True, slots=True)
class PickerRoot:
    """Where a conversation's first row was opened: its ``cwd`` and ``git_repo_root``, as stored."""

    cwd: Optional[str]
    git_repo_root: Optional[str]


@dataclass(frozen=True, slots=True)
class PickerSegment:
    """A current segment's picker columns: its shaped first-prompt ``preview`` (``""`` when none), branch, pin and ``last_active`` (the listing's recency)."""

    preview: str
    git_branch: Optional[str]
    pinned: bool
    last_active: Optional[float]


@dataclass(frozen=True, slots=True)
class PickerFacts:
    """What ``picker_session_facts`` read in one store read: ``roots`` and ``segments`` for the ids that exist, and per segment asked its ``last_reply``: the newest assistant reply (live, or archived by an in-place compaction, never hidden or a failed turn's notice) that shows text as a display read projects it, shaped as a preview, else ``None``."""

    roots: Mapping[SessionId, PickerRoot]
    segments: Mapping[SessionId, PickerSegment]
    last_replies: Mapping[SessionId, Optional[str]]


#: One of ``session_rules.onboarding_flow``'s event classes; ``advance_onboarding_run`` hands it to that module's ``apply`` without reading it.
OnboardingEvent: TypeAlias = Any

#: The ``Step`` that ``session_rules.onboarding_flow.apply`` returns; ``OnboardingAdvance`` carries it back without reading it.
OnboardingStep: TypeAlias = Any


@dataclass(frozen=True, slots=True)
class OnboardingAdvance:
    """The outcome of ``advance_onboarding_run``: the compression tip it wrote (``None`` without a row), whether the stored run was in progress before the event, and the step ``session_rules.onboarding_flow.apply`` returned (``None`` when the tip holds no run record)."""

    session_id: Optional[SessionId]
    was_active: bool
    step: Optional[OnboardingStep]


# ── protocol ───────────────────────────────────────────────────────────────


