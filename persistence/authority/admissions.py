"""The admission ledger: every session input as one durable row, admitted once per (principal, session, request), claimed in FIFO order, settled with terminal evidence.

``SQLiteAdmissionRepository`` offers the admission operations and the admission reads the gateway makes. Records keep the ``session_admissions`` row keys and these string vocabularies: statuses ``queued``, ``started``, ``unknown``, ``terminal``; outcomes ``completed``, ``interrupted``, ``rejected``, ``failed``, ``cancelled``, ``steering``, ``steered``. Refusals are ``AuthorityRefusal`` with a reason code (``FenceStale``, ``UnknownExecution``, ``ProofRejected`` for the fixed ones).

Owner-memory checks arrive as data: ``gate`` is the ``GateRefusal`` the caller decided, ``None``, or a zero-argument callable over owner memory that answers one of those at a fixed point inside the write, on every attempt, so a drain that begins while the write waits still refuses it; the verb raises the refusal at that point (``admit`` after the queue cap, ``claim`` right after the epoch fence), and exact replays bypass it. The SQL-bearing hooks callers pass into ``admit`` are typed parameters (``replaces``, ``supersedes``, ``api_target``, ``rewrite``, ``hosted``) run inside the same write after the gate, before the row is inserted.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import TYPE_CHECKING, Any, Literal, NewType, Protocol, runtime_checkable

from ..core.errors import AuthorityRefusal, Conflict
from .vocabulary import STEERING

if TYPE_CHECKING:
    from ..gateway.hosted_rooms import HostedMemberGuard

__all__ = [
    "ANY_HEAD",
    "ActiveReplace",
    "AdmissionGate",
    "AdmissionId",
    "AdmissionIntent",
    "AdmissionOutcome",
    "AdmissionRecord",
    "AdmissionResult",
    "AdmissionStatus",
    "AnyHead",
    "ApiTargetClaim",
    "CapturedResult",
    "CarrierRewind",
    "ClaimedAdmission",
    "GateRefusal",
    "QueuedFold",
    "QueuedReplacement",
    "RetryRewriteRefused",
    "TranscriptRewrite",
    "TurnBoundary",
    "UnheldMedia",
    "raise_gate",
    "steer_replayed",
]

#: Opaque identity of one admission row (the SQLite backend mints ``uuid4().hex``).
AdmissionId = NewType("AdmissionId", str)


class AdmissionIntent(StrEnum):
    """The stored ``intent`` strings; ``AdmissionRecord.intent`` carries the member."""

    QUEUE = "queue"
    STEER = "steer"
    REDIRECT = "redirect"


class AdmissionStatus(StrEnum):
    """The stored ``status`` strings; ``AdmissionRecord.status`` carries the member."""

    QUEUED = "queued"
    STARTED = "started"
    UNKNOWN = "unknown"
    TERMINAL = "terminal"


class AdmissionOutcome(StrEnum):
    """The ``outcome`` strings the store writes; records carry the stored string (``None`` until terminal), which compares equal to its member."""

    COMPLETED = "completed"
    INTERRUPTED = "interrupted"
    REJECTED = "rejected"
    FAILED = "failed"
    CANCELLED = "cancelled"
    STEERING = "steering"
    STEERED = "steered"


class AnyHead(Enum):
    """The type of :data:`ANY_HEAD`."""

    ANY_HEAD = "any_head"


#: ``claim(head=ANY_HEAD)`` claims whatever row heads the FIFO.
ANY_HEAD = AnyHead.ANY_HEAD


@dataclass(frozen=True, slots=True)
class AdmissionRecord:
    """One admission row: the ``session_admissions`` columns without ``payload_json``, ``payload_digest`` and ``lineage_json``, with ``payload`` decoded. A retired row is its terminal tombstone, read the same way."""

    seq: int
    admission_id: str
    request_id: str
    principal_id: str
    target_session_id: str
    payload: Mapping[str, Any]
    intent: AdmissionIntent
    status: AdmissionStatus
    outcome: str | None
    owner_epoch: int | None
    generation: int | None

    def __post_init__(self) -> None:
        # The stored intent and status are CHECK-constrained sets: built from a row they become their enums (equal to the
        # strings), and a value outside them is refused here. ``outcome`` has no CHECK, so it stays the stored string.
        object.__setattr__(self, "intent", AdmissionIntent(self.intent))
        object.__setattr__(self, "status", AdmissionStatus(self.status))


@dataclass(frozen=True, slots=True)
class ClaimedAdmission(AdmissionRecord):
    """The row ``claim`` started: ``transcript_mark`` is the highest ``messages.id`` at the claim, ``queued_owner_epoch`` the ``owner_epoch`` the row held while queued, which ``return_claim`` restores."""

    transcript_mark: int
    queued_owner_epoch: int | None


@dataclass(frozen=True, slots=True)
class AdmissionResult:
    """An admission and the stored result of its settlement, read together (``settled_result``)."""

    record: AdmissionRecord
    result: Mapping[str, Any] | None


@dataclass(frozen=True, slots=True)
class GateRefusal:
    """An owner check the caller decided before the call: the verb that takes it raises its refusal at the point it checks the gate."""

    reason: str
    field: str | None = None
    detail: str | None = None

    def refusal(self) -> AuthorityRefusal:
        """The refusal the verb raises: ``AuthorityRefusal(reason, field=field, detail=detail)``."""
        return AuthorityRefusal(self.reason, field=self.field, detail=self.detail)


#: A verb's ``gate``: the refusal the caller decided, ``None`` (open), or a zero-argument callable answering either at the
#: gate's point inside the write, on every attempt, so a drain that began while the write waited still refuses it. The
#: callable reads owner memory only: it never touches the store or its connection.
AdmissionGate = GateRefusal | Callable[[], GateRefusal | None] | None


def raise_gate(gate: AdmissionGate) -> None:
    """Raise ``gate``'s refusal when it is one, or when the callable answers one now; return when open."""
    if isinstance(gate, GateRefusal):
        decided: GateRefusal | None = gate
    elif callable(gate):
        decided = gate()
    else:
        decided = None
    if decided is not None:
        raise decided.refusal()


@dataclass(frozen=True, slots=True)
class TurnBoundary:
    """The discarded-turn closer ``settle`` runs: ``notice`` is the boundary copy, ``replace_after`` the claim's transcript mark, ``display_metadata`` the error card the boundary carries."""

    notice: str
    replace_after: int | None = None
    display_metadata: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class CapturedResult:
    """The result this owner captured before its settlement write failed; ``resolve_unknown`` commits it."""

    outcome: Literal["completed", "interrupted", "failed"]
    result: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class QueuedReplacement:
    """``admit`` replaces the still-queued ``admission_id``."""

    admission_id: str


@dataclass(frozen=True, slots=True)
class QueuedFold:
    """``admit`` folds the still-queued completion ``admission_id`` into this batch: it must be the FIFO tail but for ``skip_ids`` (the finishing process's ticks, withdrawn right after)."""

    admission_id: str
    skip_ids: frozenset[str]


@dataclass(frozen=True, slots=True)
class ApiTargetClaim:
    """An API turn's target claim: one target per API request id, and the session's API settings written with the admitted turn. ``client_key`` is whether the request id came from the client, so a retired tombstone also spends it."""

    settings: Mapping[str, Any]
    client_key: bool


@dataclass(frozen=True, slots=True)
class CarrierRewind:
    """The ``/retry`` rewind of a composite compaction carrier: rewind ``target_row_id`` keeping the handoff, when the active ids are still ``expected_active_ids`` and the target content is still ``expected_target_content``."""

    session_id: str
    target_row_id: int
    expected_active_ids: tuple[int, ...]
    expected_target_content: Any


@dataclass(frozen=True, slots=True)
class ActiveReplace:
    """The ``/retry`` replacement of the active transcript: the active rows become ``messages``, when the active ids are still ``expected_active_ids``."""

    session_id: str
    messages: tuple[Mapping[str, Any], ...]
    expected_active_ids: tuple[int, ...]


#: The ``/retry`` transcript rewrite ``admit`` runs inside the admission write.
TranscriptRewrite = CarrierRewind | ActiveReplace


@dataclass(frozen=True, slots=True)
class UnheldMedia:
    """``unheld_media``'s answer: the given references nothing holds (``candidates``) and every held path (``held``)."""

    candidates: tuple[Mapping[str, Any], ...]
    held: frozenset[str]


class RetryRewriteRefused(Conflict, RuntimeError):
    """The planned ``/retry`` rewrite no longer applies (the transcript changed since the read, a turn lease is live, the session closed): the re-send was refused with it and nothing was written."""

    def __init__(self, session_id: str, message: str) -> None:
        super().__init__("transcript", session_id)
        self.args = (message,)

    def __str__(self) -> str:
        return str(self.args[0])


def steer_replayed(row: AdmissionRecord | Mapping[str, Any]) -> bool:
    """``row`` is a committed transfer (still in flight, or settled ``steered``): an exact retry of ``prompt.steer_queued`` replays it."""
    status = row["status"] if isinstance(row, Mapping) else row.status
    outcome = row["outcome"] if isinstance(row, Mapping) else row.outcome
    return status == "terminal" and outcome in (STEERING, "steered")


