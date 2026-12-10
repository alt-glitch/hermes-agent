"""Session maintenance contract: prune, orphan and ghost sweeps, idle archive, logical export and import, foreign import, backend heartbeats and the worktree retention reads.

Every verb is one transaction (the worktree and change-watcher probes are read-only). Composite chores are not verbs: ``session_retention``'s ``run_auto_prune_and_vacuum``, ``run_auto_archive`` and ``archive_sessions``, ``hermes_cli.session_export.assert_exports_safe`` and lineage adoption are helpers outside the store that call these verbs; the plugin hook, retired-media collection and transcript-file removal after a delete run in ``after_sessions_removed`` over the ids a verb returns.

Prune selection: ``older_than_days`` becomes ``last_active_before = now - days * 86400`` unless the criteria set ``last_active_before`` or ``started_before``; a negative value is a ``ValueError``. Only ended rows match unless ``include_open``. Recency (``last_active``) is the freshest of ``last_activity_at`` and the newest stored message timestamp, and ``started_at`` only when the row has neither. ``last_active_before`` also requires an orphan-swept row (``end_reason == ORPHAN_REAP_END_REASON``) to have ended before the cutoff. ``*_like`` filters are case-insensitive substrings, ``provider`` is compared lower-cased, ``cwd_prefix`` is the exact cwd or a path below it, the message bounds read the stored ``message_count``, the token bounds input plus output tokens, the cost bounds the actual cost else the estimate else 0, the tool-call bounds the stored ``tool_call_count``; numeric bounds are inclusive and an empty text filter is unset. ``archived`` is tri-state. Pinned rows, and the unpinned continuations of a pinned segment, are excluded unless ``include_pinned``. ``lineage_tips_only`` drops compression-ended rows and rows titled :data:`~persistence.conversation.sessions.CANONICAL_BOT_CHAT_TITLE`.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import timedelta
from typing import Mapping, Optional, Protocol, Sequence, runtime_checkable

from ..conversation.messages import TranscriptRow
from ..core.identity import JsonValue, SessionId

__all__ = [
    "AUTO_PRUNE_STALE_OPEN_SOURCES",
    "GHOST_SESSION_MIN_AGE",
    "GHOST_SESSION_SOURCE",
    "IMPORT_MAX_MESSAGES_PER_SESSION",
    "IMPORT_MAX_SESSIONS",
    "IMPORT_MAX_SESSION_BYTES",
    "IMPORT_MAX_TOTAL_BYTES",
    "IMPORT_MAX_TOTAL_MESSAGES",
    "ORPHAN_REAP_END_REASON",
    "PRUNE_FILTER_NAMES",
    "SESSION_PROJECTION_FIELDS",
    "ExportedMessage",
    "ForeignImportResult",
    "ForeignOrigin",
    "ForeignTurn",
    "ImportResult",
    "PruneCandidate",
    "PruneCriteria",
    "PruneReclaimEstimate",
    "PruneResult",
    "SessionExport",
    "SessionExportRow",
    "SessionLineageExport",
    "TreeServeFacts",
]

#: ``end_reason`` stamped on rows the orphan sweep ends.
ORPHAN_REAP_END_REASON = "startup_orphan_reap"

#: The ghost prune's source: lazy TUI creation leaves untitled empty rows.
GHOST_SESSION_SOURCE = "tui"

#: A ghost row must have started at least this long ago.
GHOST_SESSION_MIN_AGE = timedelta(hours=24)

#: An open row of a state-owned source must have started at least this long ago for the stale
#: open-empty prune: an empty row holds nothing to resume, so it does not need the orphan sweep's
#: full retention window (a crashed fire's row would otherwise sit open, saturating live-session
#: iteration, for ``retention_days`` before the sweep even closes it).
STALE_OPEN_EMPTY_MIN_AGE = timedelta(hours=24)

#: The sources the stale open-empty prune reaps: the fire-driven lifecycles whose process can die
#: before the first turn. ``cli``, ``api_server`` and ``acp`` are excluded on purpose: a LIVE
#: process there owns an open empty row between turns (an eager ``/new``, a provisioned API
#: session) with no lease, lock or ledger to fence with, and retiring the id would break that
#: session's persistence. Those sources keep the orphan sweep's close-after-retention semantics.
STALE_OPEN_EMPTY_SOURCES: tuple[str, ...] = ("cron", "kanban", "subagent", "tool", "recovered")

#: Sources whose stale open rows the automatic prune reaps.
AUTO_PRUNE_STALE_OPEN_SOURCES: tuple[str, ...] = ("cli", "cron", "kanban", "acp", "api_server", "subagent", "tool", "recovered")

#: Keyword names the prune filters accept.
PRUNE_FILTER_NAMES = frozenset({
    "last_active_before", "last_active_after", "started_before", "started_after", "source", "title_like", "end_reason", "cwd_prefix",
    "min_messages", "max_messages", "model_like", "provider", "user_id", "chat_id", "chat_type", "branch_like", "min_tokens", "max_tokens",
    "min_cost", "max_cost", "min_tool_calls", "max_tool_calls", "archived", "include_pinned", "lineage_tips_only",
})

#: Import payload limits.
IMPORT_MAX_SESSIONS = 500
IMPORT_MAX_MESSAGES_PER_SESSION = 10_000
IMPORT_MAX_TOTAL_MESSAGES = 50_000
IMPORT_MAX_SESSION_BYTES = 5 * 1024 * 1024
IMPORT_MAX_TOTAL_BYTES = 25 * 1024 * 1024

#: The ``sessions`` columns ``session_projection_digest`` hashes, in order (tui_gateway/change_watcher.py:193-198); the activity columns are left out because the heartbeat restamps them.
SESSION_PROJECTION_FIELDS: tuple[str, ...] = (
    "id", "source", "session_key", "display_name", "model", "parent_session_id", "started_at", "ended_at", "end_reason", "message_count",
    "tool_call_count", "cwd", "git_branch", "git_repo_root", "title", "title_source", "profile_name", "archived", "pinned", "hidden",
    "last_read_at", "handoff_state", "project_id",
)

#: One exported transcript row: the stored row ``SQLiteMessageRepository.read_transcript`` serves; ``as_wire_row()`` is its exported wire dict.
ExportedMessage = TranscriptRow


@dataclass(frozen=True, slots=True)
class PruneCriteria:
    """The prune filters, in evaluation order; ``source`` is the verbs' positional argument. Times are epoch seconds; an empty text filter is unset. ``include_open`` lifts the ended-session guard (archive only; ``prune_sessions`` refuses it)."""

    last_active_before: Optional[float] = None
    last_active_after: Optional[float] = None
    started_before: Optional[float] = None
    started_after: Optional[float] = None
    title_like: Optional[str] = None
    end_reason: Optional[str] = None
    cwd_prefix: Optional[str] = None
    min_messages: Optional[int] = None
    max_messages: Optional[int] = None
    model_like: Optional[str] = None
    provider: Optional[str] = None
    user_id: Optional[str] = None
    chat_id: Optional[str] = None
    chat_type: Optional[str] = None
    branch_like: Optional[str] = None
    min_tokens: Optional[int] = None
    max_tokens: Optional[int] = None
    min_cost: Optional[float] = None
    max_cost: Optional[float] = None
    min_tool_calls: Optional[int] = None
    max_tool_calls: Optional[int] = None
    archived: Optional[bool] = None
    include_pinned: bool = False
    lineage_tips_only: bool = False
    include_open: bool = False


@dataclass(frozen=True, slots=True)
class PruneCandidate:
    """One dry-run row: ``archived`` is the stored 0/1; ``ended_at`` is None only for an open row under ``include_open``."""

    session_id: SessionId
    source: str
    title: Optional[str]
    model: Optional[str]
    started_at: float
    last_active: Optional[float]
    ended_at: Optional[float]
    message_count: int
    archived: int


@dataclass(frozen=True, slots=True)
class PruneResult:
    """Outcome of ``prune_sessions``: the count and the deleted ids."""

    count: int
    deleted_ids: tuple[SessionId, ...] = ()


@dataclass(frozen=True, slots=True)
class PruneReclaimEstimate:
    """Outcome of ``prune_reclaim_estimate``: the rows the prune selects, every row, the stored bytes of the selected rows' messages and of every message row. ``prunable_bytes`` is 0 and ``total_bytes`` None when nothing is selected; ``total_bytes`` is None when not measured."""

    prunable: int
    total: int
    prunable_bytes: int
    total_bytes: Optional[int]


@dataclass(frozen=True, slots=True)
class SessionExportRow:
    """One exported ``sessions`` row: the 66 columns as stored, in table order (``model_config`` and ``origin_json`` are the stored text, flags the stored 0/1). ``system_prompt`` is resolved through the prompt store; ``tool_names`` is resolved by ``export_session`` and the stored hash in ``export_all``. ``last_active`` is set by ``export_all`` only; ``reset_from`` and ``branched_from`` are the ``_reset_from`` / ``_branched_from`` markers lifted out of ``model_config``. ``as_dict()`` is the row dict: an unset extra has no key."""

    id: SessionId
    runtime_revision: int
    runtime_generation: int
    source: str
    created_source: Optional[str]
    user_id: Optional[str]
    session_key: Optional[str]
    chat_id: Optional[str]
    chat_type: Optional[str]
    thread_id: Optional[str]
    display_name: Optional[str]
    origin_json: Optional[str]
    expiry_finalized: int
    model: Optional[str]
    model_config: Optional[str]
    system_prompt: Optional[str]
    system_prompt_hash: Optional[str]
    parent_session_id: Optional[SessionId]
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
    cwd: Optional[str]
    git_branch: Optional[str]
    git_repo_root: Optional[str]
    git_metadata_generation: int
    billing_provider: Optional[str]
    billing_base_url: Optional[str]
    billing_mode: Optional[str]
    estimated_cost_usd: Optional[float]
    actual_cost_usd: Optional[float]
    cost_status: Optional[str]
    cost_source: Optional[str]
    pricing_version: Optional[str]
    title: Optional[str]
    title_source: Optional[str]
    last_activity_at: Optional[float]
    last_activity_description: Optional[str]
    last_activity_provenance: Optional[str]
    api_call_count: int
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
    archived: int
    auto_archived: int
    pinned: int
    hidden: int
    last_read_at: Optional[float]
    tool_names: Optional[str]
    transcript_revision: int
    prompt_cache_clock: Optional[str]
    project_id: Optional[str]
    last_active: Optional[float] = None
    reset_from: Optional[SessionId] = None
    branched_from: Optional[SessionId] = None

    def as_dict(self) -> dict[str, JsonValue]:
        """The row dict: the columns, then ``last_active``, ``_reset_from`` and ``_branched_from`` when set."""
        out: dict[str, JsonValue] = {f.name: getattr(self, f.name) for f in fields(self)[:-3]}
        extras = (("last_active", self.last_active), ("_reset_from", self.reset_from), ("_branched_from", self.branched_from))
        out.update((key, value) for key, value in extras if value is not None)
        return out


@dataclass(frozen=True, slots=True)
class SessionExport:
    """One exported session: its row and its messages in storage order. Its dict adds ``messages`` (wire rows) and ``timings`` (``export_timings`` over them) to the row."""

    session: SessionExportRow
    messages: tuple[ExportedMessage, ...] = ()


@dataclass(frozen=True, slots=True)
class SessionLineageExport:
    """One compression lineage exported as one logical session: the segments root to tip, their ids, and the merged messages and their count. Its dict is the tip's dict with ``segments``, ``lineage_session_ids``, ``message_count``, ``messages`` and ``timings`` replaced."""

    segments: tuple[SessionExport, ...]
    lineage_session_ids: tuple[SessionId, ...]
    message_count: int
    messages: tuple[ExportedMessage, ...]


@dataclass(frozen=True, slots=True)
class ForeignOrigin:
    """Provenance of a foreign coding-agent snapshot (hermes_cli/foreign_sessions_browser.py): the tool (also the imported session's source), the snapshot path, and the tool's own session id when it has one. Identity is ``foreign_session_id`` when set, else ``path``."""

    tool: str
    path: str
    foreign_session_id: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.tool:
            raise ValueError("ForeignOrigin.tool must be non-empty")
        if not self.path:
            raise ValueError("ForeignOrigin.path must be non-empty")

    def as_dict(self) -> dict[str, JsonValue]:
        """The ``imported_from`` payload stored in ``origin_json``."""
        return {"tool": self.tool, "path": self.path, "foreign_session_id": self.foreign_session_id}


@dataclass(frozen=True, slots=True)
class ForeignTurn:
    """One imported turn: the foreign parsers yield role-alternating user and assistant text."""

    role: str
    content: str

    def __post_init__(self) -> None:
        if not self.role:
            raise ValueError("ForeignTurn.role must be non-empty")


@dataclass(frozen=True, slots=True)
class ForeignImportResult:
    """Outcome of ``import_foreign_history``: the session id and whether it was already imported."""

    session_id: SessionId
    already_imported: bool


@dataclass(frozen=True, slots=True)
class ImportResult:
    """Outcome of ``import_sessions``. A refused payload is ``ok=False`` with nothing written: ``errors`` holds one ``{"index", "error"[, "session_id"]}`` mapping per rejected entry, or one text per already-deleted id."""

    ok: bool
    imported: int
    skipped: int
    detached: int
    imported_ids: tuple[SessionId, ...] = ()
    skipped_ids: tuple[SessionId, ...] = ()
    errors: tuple[JsonValue, ...] = ()


@dataclass(frozen=True, slots=True)
class TreeServeFacts:
    """What the store says about a retained worktree (hermes_cli/worktree_ops.py:810-835): ``served`` when a session inside it is open or holds an active loop, heartbeat or goal; otherwise the local chat ids of its sessions, for the caller's cron check."""

    served: bool
    chat_ids: frozenset[str] = frozenset()


