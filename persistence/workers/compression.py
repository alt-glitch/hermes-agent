"""The worker's compression state: the ``compression.*`` lock, cooldown, counter, watermark, reopen and boundary operations of the worker receipt stream.

A managed worker drives its compressor's durable state through the owner (``agent/runtime_session_compression.py``); each verb is one operation of the receipt transaction documented in :mod:`persistence.workers.executions`. Each writes the state the owner's own verbs read: the compression lock and turn lease of :class:`SQLiteCoordinationRepository`, the cooldown and counters on the session row, the transcript's active rows. Values are kept as sent (epoch-second floats), so the digest matches the producer's. Payload checks refuse with ``invalid_params`` after the receipt fences and the replay.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from ..conversation.messages import ConversationPeer
from ..core.fences import AuthorityEpoch, ExecutionGeneration
from ..core.identity import SessionId

if TYPE_CHECKING:
    from .executions import WorkerExecutionId, WorkerTurnLease

__all__ = ["WorkerCooldown", "WorkerCooldownSnapshot"]


@dataclass(frozen=True, slots=True)
class WorkerCooldown:
    """A ``compression.cooldown.record`` payload ``{"cooldown_until", "error"}``: a finite epoch-second deadline and the latest diagnostic."""

    cooldown_until: float
    error: str | None = None


@dataclass(frozen=True, slots=True)
class WorkerCooldownSnapshot:
    """The cooldown a worker captured before an attempt (``{"session_exists", "cooldown_until", "error"}``), restored after a failed one."""

    session_exists: bool
    cooldown_until: float | None = None
    error: str | None = None


