"""Durable subagent records (``resumable_subagents``): the delegation ledger's record of each delegated child a parent can continue after a restart or crash, and the worktree pin the startup sweep honours.

One row per subagent id. The columns are typed (:class:`SubagentRecord`); the run record itself (goal, route request, owners, cwd, worktree baselines, the automatic-resume bookkeeping) stays the caller's decoded JSON document, and every change main makes inside it is a typed verb here: the checkpoint's cwd, the claim's attempt and parent, a note, a cancel, a hand-back, a refusal settlement, a give-up. Policy a verb needs comes in as parameters the caller reads (:class:`SubagentLimits` from ``delegation.resumable_ttl_hours`` and ``delegation.max_resumable``).

Writes the caller computes from a record it read (a run's start or stop record, a dismissal) are compare-and-swap: they apply only while the stored row still equals the ``expected`` record, so a decision taken on a read never lands over a row that moved; a lost write returns False and the caller re-reads. Decisions that depend on another table (whether the parent conversation still wants the child) are evaluated by the verb inside its own transaction. Composites main runs in one write stay one verb: the boot recovery with the ledger's own recovery (:meth:`SQLiteCoordinationRepository.recover_abandoned_delegations`), the automatic claim, the give-up with its completion row, the supersession of a session's children.

Every write is for an existing profile store: a write whose profile was removed must not create its store again; the store reports it as a write that did nothing.

"Owed" (:attr:`SubagentRecord.owed`) is a record whose stop promised an automatic resume (``auto_promised``) and whose one give-up failure has not been delivered (``auto_gave_up`` unset): its parent is owed exactly one report.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Optional, Protocol

from ..core.identity import DelegationId, JsonValue, SessionId

__all__ = [
    "AUTO_RESUME_CANCELLED",
    "AUTO_RESUME_MAX_ATTEMPTS",
    "GATEWAY_SHUTDOWN",
    "SUBAGENT_EXPIRED_RETENTION_SECONDS",
    "AutoRefusal",
    "AutoResumeClaim",
    "AutoStart",
    "DelegationRoute",
    "GaveUpCompletion",
    "GiveUpOutcome",
    "SubagentLimits",
    "SubagentRecord",
    "SubagentRecovery",
    "SubagentState",
    "SubagentWrite",
    "parent_superseded_note",
]

#: Automatic attempts a record may spend.
AUTO_RESUME_MAX_ATTEMPTS = 2
#: An expired record not owed a report is deleted this long (plus the TTL) after its last update.
SUBAGENT_EXPIRED_RETENTION_SECONDS = 7 * 24 * 3600.0
#: The stop cause a gateway shutdown marks on its running records.
GATEWAY_SHUTDOWN = "gateway_shutdown"
#: The refusal text of an automatic start the parent cancelled.
AUTO_RESUME_CANCELLED = "Not continued: its parent cancelled the automatic resume"


class SubagentState(StrEnum):
    """A record's ``state``: ``running`` live, ``claimed`` while a continue starts, ``resumable`` (pinned), ``completed``, ``stopped`` (a person or the parent stopped it), ``superseded`` (its parent moved on), ``expired`` (TTL passed)."""

    RUNNING = "running"
    CLAIMED = "claimed"
    RESUMABLE = "resumable"
    COMPLETED = "completed"
    STOPPED = "stopped"
    SUPERSEDED = "superseded"
    EXPIRED = "expired"



@dataclass(frozen=True, slots=True)
class SubagentRecord:
    """One stored row: the columns typed, ``document`` the decoded run record (never carrying ``state``, ``stop_cause``; ``auto_claim`` and ``auto_cancel`` only while a claim holds the row)."""

    subagent_id: str
    state: SubagentState
    pinned: bool
    stop_cause: Optional[str]
    owner_pid: Optional[int]
    owner_started_at: Optional[int]
    document: Mapping[str, JsonValue]
    created_at: float
    updated_at: float
    expires_at: Optional[float]

    @property
    def owed(self) -> bool:
        """Promised an automatic resume and no give-up delivered yet."""
        return bool(self.document.get("auto_promised")) and self.document.get("auto_gave_up") is None


@dataclass(frozen=True, slots=True)
class SubagentWrite:
    """A whole row as a run's start or stop (or a recovery) writes it; the verb drops ``state``, ``stop_cause``, ``auto_claim`` and ``auto_cancel`` from ``document`` and stamps ``updated_at`` (and ``created_at`` on insert)."""

    state: SubagentState
    pinned: bool
    stop_cause: Optional[str]
    owner_pid: Optional[int]
    owner_started_at: Optional[int]
    document: Mapping[str, JsonValue]
    expires_at: Optional[float]


@dataclass(frozen=True, slots=True)
class SubagentLimits:
    """The profile's ``delegation.resumable_ttl_hours`` and ``delegation.max_resumable`` as the caller read them."""

    ttl_hours: float
    max_resumable: int


@dataclass(frozen=True, slots=True)
class SubagentRecovery:
    """A boot recovery of one record whose owner died, built outside the store from the record it read: written only while the row is still ``running`` or ``claimed`` and stamped with ``owner`` (the dead owner)."""

    subagent_id: str
    owner_pid: Optional[int]
    owner_started_at: Optional[int]
    write: SubagentWrite


@dataclass(frozen=True, slots=True)
class AutoResumeClaim:
    """The automatic claim's answer: the claimed row, or the supersession note when the parent moved on (``record`` None), or both None when the row moved."""

    record: Optional[SubagentRecord]
    superseded: Optional[str]


@dataclass(frozen=True, slots=True)
class AutoStart:
    """An automatic run's start record: ``written``, or ``cancelled`` with the reason the parent's last word gives, or neither when the row moved since the caller read it."""

    written: bool
    cancelled: Optional[str]


class AutoRefusal(StrEnum):
    """How a refused automatic continue settles: ``cancelled`` (the parent's decision already wrote the row: only the attempt is refunded), ``transient`` (refunded, noted), ``permanent`` (automatic resumes of the record end)."""

    CANCELLED = "cancelled"
    TRANSIENT = "transient"
    PERMANENT = "permanent"


class GiveUpOutcome(StrEnum):
    """``not_owed`` (a cancel cleared the debt: nothing written), ``no_route`` (marked, no unit row to report on), ``route_moved`` (the unit row changed since the caller read it: nothing written), ``recorded`` (marked and its failed completion recorded pending)."""

    NOT_OWED = "not_owed"
    NO_ROUTE = "no_route"
    ROUTE_MOVED = "route_moved"
    RECORDED = "recorded"


@dataclass(frozen=True, slots=True)
class DelegationRoute:
    """The ledger row a child's unit reported on, as the scheduler reads it: its route columns, the decoded task and result, its dispatch time and ``updated_at``."""

    delegation_id: DelegationId
    origin_session: str
    origin_ui_session_id: str
    parent_session_id: Optional[SessionId]
    origin_session_id: str
    task: Optional[JsonValue]
    result: Optional[JsonValue]
    dispatched_at: float
    updated_at: float


@dataclass(frozen=True, slots=True)
class GaveUpCompletion:
    """The one failed completion a give-up records, built outside the store from the unit's :class:`DelegationRoute`: inserted (never replacing a row) only while the unit row still has ``unit_updated_at``. ``event`` and ``result`` are caller-redacted; the row's id is ``event["delegation_id"]``."""

    unit_id: DelegationId
    unit_updated_at: float
    event: Mapping[str, JsonValue]
    result: Mapping[str, JsonValue]
    owner_pid: int
    owner_started_at: Optional[int]


def parent_superseded_note(tip_end_reason: Optional[str], *, tip_exists: bool) -> Optional[str]:
    """Why the parent no longer wants its child resumed, from the live tip of its compression chain: gone, or ended for a deliberate (not automatic) reason; None while it still does. ``tip_end_reason`` is the tip's end reason when it ended, else None."""
    from ..conversation.sessions import is_automatic_end_reason

    if not tip_exists:
        return "its parent session no longer exists"
    if not tip_end_reason or is_automatic_end_reason(tip_end_reason):
        return None
    return f"its parent session ended ({tip_end_reason})"


