"""Worker execution contract: registration, adoption, reservations, the strict receipt stream and the execution reads.

A background worker (``agent/managed_worker.py``) owns one execution row fenced by the authority epoch and the session's runtime generation; every durable write it makes is one ``worker.persist`` operation the owner settles through these verbs (``gateway/session_worker.py``). Every verb that takes ``sequence`` runs the worker receipt transaction, shared by all seven worker protocols:

- before the store: a ``sequence`` that is not an int of at least 1, or a payload whose JSON encodes to more than :data:`persistence.workers.vocabulary.RECEIPT_PAYLOAD_MAX_BYTES`, is ``invalid_params``;
- in one transaction, in this order: the epoch fence (``stale_epoch``); the assignment (no such execution ``not_found``, an execution of another session ``permission_denied``, a generation other than the row's or the session's runtime generation ``stale_generation``; an identical committed publication still addressed to the parent it left resolves to the worker's current session); a worker owned by another epoch (``stale_epoch``); a committed receipt for the sequence returns its stored result when the payload digest matches, ``admission_conflict`` when it differs, ``stale_generation`` when it was compacted after the execution ended; a worker that is not ``registered`` or ``running`` (``stale_generation``); a sequence other than ``last_sequence + 1`` (``invalid_params``); then the operation, which validates its payload (``invalid_params``) and refuses with its own reasons; then the receipt, ``last_sequence`` and status ``running`` (``terminal`` for ``finish``), and ``runtime_revision`` + 1 when the operation wrote durable state (always for ``finish``).

The receipt digest is ``admission_fingerprint(canonical_target=session_id, payload={"operation", "payload"})`` over the producer's wire payload, which each record carries key for key (``TypedDict`` where key presence matters), so a receipt committed from the raw request replays through the verb and the reverse. A refusal raises :class:`persistence.AuthorityRefusal` with the reason named above (``FenceStale``, ``ProofRejected`` and ``UnknownExecution`` for their reasons) and commits nothing. Receipt and record times are epoch-second floats.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Mapping, NewType, Protocol, TypedDict, Unpack, runtime_checkable

from ..authority.admissions import AdmissionId
from ..authority.vocabulary import OwnerRule
from ..core.fences import AuthorityEpoch, ExecutionGeneration
from ..core.identity import JsonValue, SessionId
from .delegations import WorkerDelegationPayload

__all__ = [
    "AdmissionWorkerScope",
    "ChildExecution",
    "ChildReservation",
    "WorkerAuxiliaryUsage",
    "WorkerExecutionId",
    "WorkerExecutionRecord",
    "WorkerKind",
    "WorkerMainUsage",
    "WorkerStatus",
    "WorkerTurnLease",
]

#: Caller-minted identity of one worker execution (``worker_executions.execution_id``).
WorkerExecutionId = NewType("WorkerExecutionId", str)


class WorkerKind(StrEnum):
    """The stored producer kinds (``worker_executions.kind``)."""

    CRON = "cron"
    CHILD = "child"
    COMPUTE = "compute"
    KANBAN = "kanban"


class WorkerStatus(StrEnum):
    """The stored execution statuses: ``registered`` on insert, ``running`` once adopted or writing, ``unknown`` after an owner restart, ``terminal`` for good."""

    REGISTERED = "registered"
    RUNNING = "running"
    UNKNOWN = "unknown"
    TERMINAL = "terminal"


@dataclass(frozen=True, slots=True)
class WorkerExecutionRecord:
    """One ``worker_executions`` row without its adoption digest."""

    execution_id: WorkerExecutionId
    session_id: SessionId
    kind: WorkerKind
    owner_epoch: AuthorityEpoch
    generation: ExecutionGeneration
    status: WorkerStatus
    last_sequence: int

    def __post_init__(self) -> None:
        if self.last_sequence < 0:
            raise ValueError("WorkerExecutionRecord.last_sequence must be >= 0")


@dataclass(frozen=True, slots=True)
class AdmissionWorkerScope:
    """The private bootstrap scope of an admission-reserved worker (gateway/session_worker_reservation.py:285-291): the claim fields and the reserving epoch. ``secret`` is the worker's secret; never publish it."""

    profile_id: str
    session_id: SessionId
    execution_id: WorkerExecutionId
    generation: ExecutionGeneration
    pid: int
    birth: float
    secret: str
    epoch: AuthorityEpoch


@dataclass(frozen=True, slots=True)
class ChildExecution:
    """A reserved delegated child: its session, execution id and generation (always 0)."""

    session_id: SessionId
    execution_id: WorkerExecutionId
    generation: ExecutionGeneration


@dataclass(frozen=True, slots=True)
class ChildReservation:
    """The ``child.reserve`` receipt: the reserved ``child``, or the ``refused`` code (``delegation_depth_exceeded``, ``delegation_capacity`` or the caller's refusal)."""

    refused: str | None = None
    child: ChildExecution | None = None


class WorkerMainUsage(TypedDict, total=False):
    """A ``usage.main`` payload as the worker sends it (agent/turn_usage.py:264, agent/codex_runtime.py:144): any subset of these keys, each absent key absent from the digest."""

    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    reasoning_tokens: int
    api_call_count: int
    estimated_cost_usd: float | None
    actual_cost_usd: float | None
    cost_status: str | None
    cost_source: str | None
    pricing_version: str | None
    model: str | None
    billing_provider: str | None
    billing_base_url: str | None
    billing_mode: str | None
    absolute: bool
    task: str
    source: str | None
    prompt_cache_clock: str | None


class WorkerAuxiliaryUsage(TypedDict, total=False):
    """A ``usage.auxiliary`` payload without its ``task``: any subset of these keys."""

    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    reasoning_tokens: int
    api_call_count: int
    estimated_cost_usd: float | None
    model: str | None
    billing_provider: str | None
    billing_base_url: str | None


@dataclass(frozen=True, slots=True)
class WorkerTurnLease:
    """One lease request (turn lease or compression lock): the payload ``{"holder", "ttl_seconds"}``. The verb checks it: ``holder`` a non-empty string of at most 1024 characters, ``ttl_seconds`` a finite number in ``[0.1, 3600]``."""

    holder: str
    ttl_seconds: float = 300.0


