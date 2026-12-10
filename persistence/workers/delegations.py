"""The worker's delegation ledger: the ``delegation.*`` operations of the worker receipt stream.

A compute worker that dispatches background delegations keeps their rows on its owner (``agent/subagents/worker_ledger.py``); the owner settles each operation through these verbs after its claim check (gateway/session_worker_delegation.py). Each receipted verb is one operation of the receipt transaction documented in :mod:`persistence.workers.executions`, on the ``async_delegations`` table :class:`SQLiteCoordinationRepository` also serves. Each record carries the wire payload key for key, so the digest matches the producer's. A caller holding the worker's payload as sent passes it as a :class:`WorkerDelegationPayload` in place of the record (or of ``delegation_id``), so a payload no record can hold (a missing or extra key) still meets the fences first; one that is not a mapping is ``invalid_params`` before them, as every receipt payload. Payload checks refuse with ``invalid_params`` after the receipt fences and the replay.

Every receipted verb takes the worker's verified process identity, ``worker_pid`` and ``worker_birth`` (the claim's ``pid`` and ``birth``), apart from the payload, and checks it first (gateway/session_worker_delegation.py:176-181): ``execution_id`` a non-empty string of at most 512 characters, ``worker_pid`` a positive int, ``worker_birth`` a finite non-negative int or float, each else ``invalid_params``, before the payload's mapping check, the receipt fences and the replay of a stored receipt.

Ownership, the first step of every verb but ``dispatch_delegation``: ``delegation_id`` a non-empty string of at most 512 characters (``invalid_params``); an unknown id ``not_found``; a delegation of another session or another execution ``permission_denied``. The delivery attempt cap is ``DELEGATION_MAX_DELIVERY_ATTEMPTS`` and the claim staleness ``DELEGATION_CLAIM_STALE_SECONDS`` (``persistence/authority/coordination.py``).
"""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass
from typing import TYPE_CHECKING, Any, Literal, Mapping, Protocol

from ..core.fences import AuthorityEpoch, ExecutionGeneration
from ..core.identity import JsonValue, SessionId

if TYPE_CHECKING:
    from .executions import WorkerExecutionId

__all__ = [
    "WorkerDelegationChild",
    "WorkerDelegationClaim",
    "WorkerDelegationCompletion",
    "WorkerDelegationDispatch",
    "WorkerDelegationPayload",
    "WorkerDelegationView",
    "delegation_payload",
]


@dataclass(frozen=True, slots=True)
class WorkerDelegationDispatch:
    """A ``delegation.dispatch`` payload: the delegation's id, task document, dispatch time and the four route keys a completion repeats."""

    delegation_id: str
    task: Mapping[str, JsonValue]
    dispatched_at: float
    session_key: str
    parent_session_id: str
    origin_ui_session_id: str
    origin_session_id: str


@dataclass(frozen=True, slots=True)
class WorkerDelegationCompletion:
    """A ``delegation.complete`` payload: the notification ``event`` (its ``delegation_id``, ``status``, ``completed_at`` and route keys are checked), the ``result`` document and the ``delivery`` the row takes: ``pending`` (offered to the parent), or ``delivered`` for a unit whose every child waits on a promised automatic resume, so nothing is published. The worker sends the ``delivery`` key only for ``delivered``, so a record with the default maps to the two-key payload."""

    event: Mapping[str, JsonValue]
    result: Mapping[str, JsonValue]
    delivery: Literal["pending", "delivered"] = "pending"


@dataclass(frozen=True, slots=True)
class WorkerDelegationChild:
    """A ``delegation.child`` payload: one child's partial result ``entry``, keyed by its ``task_index``."""

    delegation_id: str
    entry: Mapping[str, JsonValue]


@dataclass(frozen=True, slots=True)
class WorkerDelegationClaim:
    """A delivery claim token on one delegation (claim, ack, drop, defer, release)."""

    delegation_id: str
    claim_id: str


@dataclass(frozen=True, slots=True)
class WorkerDelegationPayload:
    """A ``delegation.*`` payload exactly as the worker sent it, well formed or not, in place of the operation's record."""

    payload: JsonValue


def delegation_payload(value: Any) -> Any:
    """The operation payload a verb argument stands for: a :class:`WorkerDelegationPayload`'s payload as sent, a record's fields key for key (a completion's ``pending`` delivery left out, as the worker sends it), a bare ``delegation_id`` as ``{"delegation_id": value}``."""
    if isinstance(value, WorkerDelegationPayload):
        return value.payload
    if isinstance(value, WorkerDelegationCompletion) and value.delivery == "pending":
        return {"event": value.event, "result": value.result}
    if is_dataclass(value):
        return {field.name: getattr(value, field.name) for field in fields(value)}
    return {"delegation_id": value}


@dataclass(frozen=True, slots=True)
class WorkerDelegationView:
    """The ``delegation.read`` answer: state, delivery bookkeeping and the decoded result document."""

    delegation_id: str
    origin_session: str
    state: str
    dispatched_at: float
    completed_at: float | None
    delivery_state: str
    delivery_attempts: int
    origin_session_id: str
    result: Mapping[str, JsonValue] | None


