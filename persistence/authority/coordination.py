"""Cross-process coordination contract: the compression lock, the turn lease, the hygiene streak, session handoffs, the delegation ledger and the delivery-obligation ledger.

What each group of verbs does:

1. Compression lock (``compression_locks``, keyed by the session id): acquisition returns ``bool`` (there is no lease token); a row expired strictly before now, or held by a ``pid=<n>`` holder whose local process is provably dead, is reclaimed inside the same write; a live holder re-acquiring gets True without the expiry moving; refresh decides by holder alone, so a holder revives its own expired, unclaimed row; release is holder-qualified and idempotent. A store failure reads as False (acquire, refresh) or is logged (release); the holder read raises it.
2. Turn lease (``session_turn_leases``, keyed by the conversation: the lineage root reached by walking compression parents while the row is a plain continuation): one write sweeps rows expired more than a day ago, resolves the key, reclaims an expired (``expires_at <= now``) or dead-holder row and inserts; the TTL is clamped to at least 0.1 s; an empty id or holder is False with no write. :func:`acquire_turn_lease_waiting` is a wait loop over the single attempt, polling only on :class:`persistence.StoreContention`.
3. Hygiene streak: an atomic ``+1`` returning the new value; reset deletes the row; an empty key answers 1 (or does nothing) without a write.
4. Handoffs (the ``handoff_*`` columns of the session row): request arms from no state, ``completed`` or ``failed``, and with ``require_settled`` refuses first, in the same write, while durable work owns the session (:class:`persistence.core.errors.HandoffUnsettled`); the watcher re-checks that condition before it repoints; claim moves ``pending`` to ``running`` once; fail stores the error cut to 500 characters, optionally only from ``only_states``; the stale-running reclaim fails every ``running`` row in one write and never raises.
5. Delegation ledger (``async_delegations``): dispatch is an insert-or-replace of a ``running`` row with a ``pending`` delivery; the delivery claim admits one consumer, spends one attempt, and is settled by complete, release (dropped once the budget is spent), defer (refunds the attempt) or drop; a claim on an id with no row is True with no write. The sweeps take the caller's owner probe and the copies it lost as data (``dead_owners``, ``lost_ids``) and offer nothing themselves: the helpers in agent/subagents/background.py offer the returned rows after the commit. The ledger also keeps the durable subagent records (``resumable_subagents``, :mod:`persistence.authority.subagents`); the boot recovery writes both in one transaction.
6. Delivery obligations (``delivery_obligations``): record is an insert-or-replace of a ``pending`` row followed by the retention prune in the same write; the sweeps take the owner probe as data and claim each row guarded on its previous owner stamp.
"""

from __future__ import annotations

import logging
import random
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Callable, Literal, Optional, Protocol, runtime_checkable

from ..core.errors import StoreContention
from ..core.identity import DelegationId, JsonValue, SessionId
from .subagents import SubagentLimits, SubagentRecovery

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from persistence.sqlite.authority.coordination import SQLiteCoordinationRepository

__all__ = [
    "COMPLETION_DELIVERIES",
    "DELEGATION_CLAIM_STALE_SECONDS",
    "DELEGATION_COMPLETION_STATUSES",
    "DELEGATION_EVENT_KEYS",
    "DELEGATION_FAILURE_WINDOW_SECONDS",
    "DELEGATION_MAX_DELIVERY_ATTEMPTS",
    "DELEGATION_MAX_DURABLE_PENDING",
    "DELEGATION_MAX_RETAINED_TERMINAL",
    "DELEGATION_ORIGIN_SOURCES",
    "DELEGATION_ORPHAN_STALE_SECONDS",
    "DELEGATION_REPLAY_MAX_AGE_SECONDS",
    "DELEGATION_RETENTION_SECONDS",
    "DELEGATION_ROUTE_KEYS",
    "DELEGATION_TASK_KEYS",
    "OBLIGATION_FLOOD_MARKER",
    "OBLIGATION_MAX_ATTEMPTS",
    "OBLIGATION_MAX_ROWS",
    "OBLIGATION_RECONNECTED_MARKER",
    "OBLIGATION_RETENTION_SECONDS",
    "OBLIGATION_STALE_AFTER_SECONDS",
    "TURN_LEASE_SWEEP_GRACE_SECONDS",
    "ClaimedObligation",
    "DelegationRecord",
    "DelegationRecovery",
    "DelegationState",
    "DeliveryState",
    "FailedObligationRow",
    "FinishedDelegationRow",
    "HandoffState",
    "HandoffStatus",
    "InflightDelegation",
    "OrphanCompletion",
    "OwnerStamp",
    "PendingCompletion",
    "PendingHandoff",
    "RecordedOwner",
    "RetryCandidate",
    "RetryDue",
    "acquire_turn_lease_waiting",
    "flood_not_before",
    "is_flood_error",
    "turn_lease_holder_pid",
]

#: A turn-lease row expired longer than this is swept by the next acquisition.
TURN_LEASE_SWEEP_GRACE_SECONDS = 86400.0

#: Delivery claims a completion may spend before it converges to ``dropped``.
DELEGATION_MAX_DELIVERY_ATTEMPTS = 8
#: A delivery claim older than this no longer blocks another claimant.
DELEGATION_CLAIM_STALE_SECONDS = 300.0
#: A pending completion older than this (completion time, else dispatch time) is dropped instead of replayed.
DELEGATION_REPLAY_MAX_AGE_SECONDS = 48 * 3600.0
#: Idle time before the orphan sweep considers a pending row.
DELEGATION_ORPHAN_STALE_SECONDS = 60.0
#: Delivered rows older than this are pruned.
DELEGATION_RETENTION_SECONDS = 7 * 24 * 60 * 60
#: Terminal rows kept by the prune, delivered ones deleted first.
DELEGATION_MAX_RETAINED_TERMINAL = 50
#: Terminal rows with a pending delivery kept by the prune.
DELEGATION_MAX_DURABLE_PENDING = 1000
#: How far back ``list_finished_delegations`` reads.
DELEGATION_FAILURE_WINDOW_SECONDS = 24 * 3600.0
#: Session sources whose workers may dispatch delegations.
DELEGATION_ORIGIN_SOURCES = ("cli", "tui", "gui", "tool", "oneshot")
#: The terminal statuses a completion may carry; the stored state becomes this value.
DELEGATION_COMPLETION_STATUSES = ("completed", "error", "interrupted", "stalled", "unknown")
#: The delivery a completion is recorded with: ``pending`` is offered to the parent; ``delivered`` is never offered (every child of the unit waits on a promised automatic resume, which reports on its own).
COMPLETION_DELIVERIES = ("pending", "delivered")
#: The task payload keys a worker dispatch carries.
DELEGATION_TASK_KEYS = frozenset({"goal", "goals", "context", "toolsets", "role", "model", "is_batch", "task_indexes"})
#: Event route key -> ledger column.
DELEGATION_ROUTE_KEYS: Mapping[str, str] = {
    "session_key": "origin_session", "parent_session_id": "parent_session_id",
    "origin_ui_session_id": "origin_ui_session_id", "origin_session_id": "origin_session_id",
}
#: The keys a worker completion event may carry.
DELEGATION_EVENT_KEYS = DELEGATION_TASK_KEYS | frozenset(DELEGATION_ROUTE_KEYS) | frozenset({
    "type", "delegation_id", "status", "completed_at", "dispatched_at", "summary", "error",
    "api_calls", "duration_seconds", "total_duration_seconds", "results", "live_transcripts",
    "group", "exit_reason", "stalled_after_quiet_seconds", "stall_threshold_seconds",
    "stall_phase", "stall_grace_seconds"})

#: Redelivery attempts an obligation may spend.
OBLIGATION_MAX_ATTEMPTS = 3
#: An obligation older than this is abandoned by the sweeps.
OBLIGATION_STALE_AFTER_SECONDS = 24 * 60 * 60
#: Delivered and abandoned obligations older than this are pruned.
OBLIGATION_RETENTION_SECONDS = 7 * 24 * 60 * 60
#: Rows the obligation prune keeps.
OBLIGATION_MAX_ROWS = 500
#: The marker a claimed reconnect replay carries.
OBLIGATION_RECONNECTED_MARKER = ("♻️ Recovered reply — the messaging platform reconnected after the original "
                                 "delivery failed, so this may be a duplicate:\n\n")
#: The marker a claimed flood-refused row carries.
OBLIGATION_FLOOD_MARKER = ("♻️ Recovered reply — the messaging platform's rate limit refused the original, so part of "
                           "it may already have arrived above:\n\n")

_FLOOD_ERROR_PREFIX = "flood_control:"
_FLOOD_RETRY_DEFAULT_SECONDS = 60.0
_RAW_FLOOD_RE = re.compile(r"flood control exceeded.*?retry in\s+(\d+(?:\.\d+)?)", re.IGNORECASE)
_HOLDER_PID = re.compile(r"(?:^|:)pid=(\d+)(?::|$)")


def turn_lease_holder_pid(holder: str) -> Optional[int]:
    """The local process id a structured lease holder names in its ``pid=<n>`` segment (``pid=123:turn=abc``), or ``None`` for an unstructured holder: the holder format the dead-holder reclaim keys on."""
    match = _HOLDER_PID.search(holder or "")
    if match is None:
        return None
    pid = int(match.group(1))
    return pid if pid > 0 else None


def _raw_flood_wait(text: str) -> Optional[float]:
    match = _RAW_FLOOD_RE.search(text or "")
    if not match:
        return None
    try:
        return float(match.group(1))
    except (TypeError, ValueError):
        return None


def is_flood_error(error: Any) -> bool:
    """A flood refusal: the adapters' ``flood_control:<seconds>`` result, or the platform's own flood wording."""
    text = str(error or "").strip().lower()
    return text.startswith(_FLOOD_ERROR_PREFIX) or _raw_flood_wait(text) is not None


def _flood_wait_seconds(error: Any) -> float:
    text = str(error or "").strip().lower()
    wait = _FLOOD_RETRY_DEFAULT_SECONDS
    if text.startswith(_FLOOD_ERROR_PREFIX):
        try:
            wait = float(text[len(_FLOOD_ERROR_PREFIX):].strip())
        except ValueError:
            wait = _FLOOD_RETRY_DEFAULT_SECONDS
    else:
        raw = _raw_flood_wait(text)
        if raw is not None:
            wait = raw
    return wait if wait > 0 else _FLOOD_RETRY_DEFAULT_SECONDS


def flood_not_before(updated_at: Any, last_error: Any) -> float:
    """The earliest resend of a flood-refused row: its ``updated_at`` plus the platform's wait."""
    try:
        stamp = float(updated_at or 0.0)
    except (TypeError, ValueError):
        stamp = 0.0
    return stamp + _flood_wait_seconds(last_error)


def _notify(callback: Optional[Callable[..., Any]], *args: Any) -> None:
    if callback is None:
        return
    try:
        callback(*args)
    except Exception:
        logger.debug("turn lease wait callback failed", exc_info=True)


def acquire_turn_lease_waiting(
    coordination: SQLiteCoordinationRepository,
    *,
    session_id: SessionId,
    holder: str,
    ttl_seconds: float = 300.0,
    wait_seconds: float = 1800.0,
    poll_interval_seconds: float = 1.0,
    on_wait: Optional[Callable[[float], None]] = None,
    wait_notice_interval_seconds: float = 15.0,
    should_abort: Optional[Callable[[], bool]] = None,
    acquire_patience_s: float = 0.5,
    on_contended: Optional[Callable[[], None]] = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Wait for the turn lease without holding the store.

    ``should_abort()`` is consulted before every attempt and True returns False; each attempt is :meth:`SQLiteCoordinationRepository.try_acquire_turn_lease` with ``patience_s``. A :class:`persistence.StoreContention` (the write patience ran out behind another writer) is not a holder: ``on_contended()`` fires, the next attempt waits ``acquire_patience_s`` plus the poll interval for the writer (never past the deadline) after one short jitter, and no ``on_wait`` notice is sent. Any other error propagates. A miss notices ``on_wait(elapsed)`` at most every ``wait_notice_interval_seconds`` (``0``: every miss) and sleeps the poll interval, clamped to the deadline; past the deadline the loop returns False. Callback errors are logged and swallowed. ``clock`` and ``sleep`` are injectable for tests.
    """
    deadline = clock() + max(0.0, float(wait_seconds))
    patience = acquire_patience_s
    wait_started: Optional[float] = None
    last_notice_at: Optional[float] = None
    notice_every = max(0.0, float(wait_notice_interval_seconds))
    while True:
        try:
            if should_abort is not None and should_abort():
                return False
        except Exception:
            logger.debug("turn lease should_abort callback failed", exc_info=True)
        try:
            if coordination.try_acquire_turn_lease(session_id=session_id, holder=holder, ttl_seconds=ttl_seconds, patience_s=patience):
                return True
        except StoreContention:
            _notify(on_contended)
            patience = min(acquire_patience_s + max(0.0, float(poll_interval_seconds)), max(acquire_patience_s, deadline - clock()))
            now = clock()
            if now >= deadline:
                return False
            sleep(min(random.uniform(0.020, 0.150), max(deadline - now, 0.001)))
            continue
        patience = acquire_patience_s
        now = clock()
        remaining = deadline - now
        if remaining <= 0:
            return False
        if wait_started is None:
            wait_started = now
        if on_wait is not None and (last_notice_at is None or notice_every == 0.0 or (now - last_notice_at) >= notice_every):
            _notify(on_wait, max(0.0, now - wait_started))
            last_notice_at = now
        sleep(min(max(0.01, float(poll_interval_seconds)), remaining))


class HandoffStatus(StrEnum):
    """A session's stored ``handoff_state``; ``completed`` and ``failed`` are re-requestable."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class HandoffState:
    """One session's handoff columns: state, target platform and the last error."""

    state: HandoffStatus
    platform: Optional[str]
    error: Optional[str]


@dataclass(frozen=True, slots=True)
class PendingHandoff:
    """One session in ``handoff_state='pending'``: what the gateway's dispatcher reads from the row (``id``, ``handoff_platform``, ``title``) and its ``started_at``, the listing order."""

    session_id: SessionId
    platform: Optional[str]
    title: Optional[str]
    started_at: float


@dataclass(frozen=True, slots=True)
class OwnerStamp:
    """The calling process as a ledger owner: its pid and its process start time (``None`` when unreadable), minted by the caller."""

    pid: int
    started_at: Optional[int]


@dataclass(frozen=True, slots=True)
class RecordedOwner:
    """An owner stamp as stored on a ledger row, NULLs kept; the verbs match it with ``IS``."""

    pid: Optional[int]
    started_at: Optional[int]


@dataclass(frozen=True, slots=True)
class OrphanCompletion:
    """One orphan-sweep candidate as the caller judges it: the row's id, its stored owner stamp and ``updated_at``."""

    delegation_id: DelegationId
    owner: RecordedOwner
    updated_at: float


class DelegationState(StrEnum):
    """The delegation states the ledger stores: the active and recovery states and the completion statuses."""

    RUNNING = "running"
    STALLING = "stalling"
    COMPLETED = "completed"
    ERROR = "error"
    FAILED = "failed"
    FAILURE = "failure"
    TIMEOUT = "timeout"
    INTERRUPTED = "interrupted"
    STALLED = "stalled"
    UNKNOWN = "unknown"


class DeliveryState(StrEnum):
    """A completion's delivery state: ``pending`` admits claims; ``delivered`` and ``dropped`` are terminal for claims."""

    PENDING = "pending"
    DELIVERED = "delivered"
    DROPPED = "dropped"


@dataclass(frozen=True, slots=True)
class DelegationRecord:
    """One ledger row; ``result`` is the stored payload, which the caller redacts, ``origin_session_id`` is ``""`` when unset."""

    delegation_id: DelegationId
    origin_session: str
    state: str
    dispatched_at: float
    completed_at: Optional[float]
    result: Optional[JsonValue]
    delivery_state: DeliveryState
    delivery_attempts: int
    origin_session_id: str

    def __post_init__(self) -> None:
        if not self.delegation_id:
            raise ValueError("DelegationRecord.delegation_id must be non-empty")
        if self.delivery_attempts < 0:
            raise ValueError("DelegationRecord.delivery_attempts must be >= 0")


@dataclass(frozen=True, slots=True)
class PendingCompletion:
    """A completion to offer: the stored event (parsed ``event_json``) with its completion and dispatch times."""

    delegation_id: DelegationId
    event: JsonValue
    completed_at: Optional[float]
    dispatched_at: float


@dataclass(frozen=True, slots=True)
class InflightDelegation:
    """A ``running`` row with what the recovery helper needs to build its event."""

    delegation_id: DelegationId
    origin_session: str
    origin_ui_session_id: str
    parent_session_id: Optional[SessionId]
    dispatched_at: float
    owner_pid: Optional[int]
    owner_started_at: Optional[int]
    task: JsonValue
    origin_session_id: str
    result: Optional[JsonValue]
    state: str
    updated_at: float


@dataclass(frozen=True, slots=True)
class DelegationRecovery:
    """One abandoned delegation to mark ``unknown``, built outside the store: written only while the row still has ``expected_state`` and ``expected_updated_at``. ``delivery`` is one of :data:`COMPLETION_DELIVERIES` (``delivered`` when every child of the unit waits on a promised automatic resume)."""

    delegation_id: DelegationId
    expected_state: str
    expected_updated_at: float
    completed_at: float
    event: JsonValue
    result: JsonValue
    delivery: Literal["pending", "delivered"] = "pending"

    def __post_init__(self) -> None:
        if self.delivery not in COMPLETION_DELIVERIES:
            raise ValueError(f"DelegationRecovery.delivery must be one of {COMPLETION_DELIVERIES}")


@dataclass(frozen=True, slots=True)
class FinishedDelegationRow:
    """A terminal row of ``list_finished_delegations``: ``task`` and ``result`` are the parsed payloads, ``{}`` when absent or not an object."""

    delegation_id: DelegationId
    state: str
    dispatched_at: float
    completed_at: Optional[float]
    task: JsonValue
    result: JsonValue


@dataclass(frozen=True, slots=True)
class ClaimedObligation:
    """An obligation a sweep claimed or adopted. Fields a row leaves unset (``marker``, ``runtime_recovery``, ``last_error``, ``adopted``, ``not_before``, and ``needs_marker`` on an adopted row) are ``None``/``False``. ``attempts`` is the count after the claim (unchanged on adoption)."""

    obligation_id: str
    session_key: str
    platform: str
    chat_id: str
    thread_id: Optional[str]
    content: str
    profile: str
    attempts: int
    needs_marker: bool = False
    marker: Optional[str] = None
    runtime_recovery: bool = False
    last_error: Optional[str] = None
    adopted: bool = False
    not_before: Optional[float] = None


@dataclass(frozen=True, slots=True)
class FailedObligationRow:
    """A ``failed`` obligation of this owner."""

    platform: str
    adapter_profile: Optional[str]
    updated_at: float
    last_error: Optional[str]
    attempts: int
    created_at: float


@dataclass(frozen=True, slots=True)
class RetryCandidate:
    """A ``failed`` row of this owner, platform and profile as the runtime sweep reads it."""

    obligation_id: str
    updated_at: float
    last_error: Optional[str]
    attempts: int


@dataclass(frozen=True, slots=True)
class RetryDue:
    """A candidate with the earliest resend the helper computed (``retry_not_before``); the claim re-checks the other fields unchanged."""

    obligation_id: str
    updated_at: float
    last_error: Optional[str]
    attempts: int
    not_before: float


