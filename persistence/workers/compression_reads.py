"""The worker's receipted reads: ``compression.context``, ``compression.lineage`` and ``compression.history``.

A managed worker reads its session row, lineage and transcript through the owner (``agent/runtime_session_compression.py``); each verb is one operation of the receipt transaction documented in :mod:`persistence.workers.executions`. The payload names a ``target`` the worker must be able to read: a session on the worker session's lineage root to tip, or on its compression chain (``permission_denied`` otherwise, ``invalid_params`` for a target outside the text bound). A read changes no row, so it leaves the runtime revision alone; its receipt replays the answer recorded at the time until the execution ends, when the context and history receipts are compacted and a late replay is ``stale_generation``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Mapping, Protocol

from ..core.fences import AuthorityEpoch, ExecutionGeneration
from ..core.identity import JsonValue, SessionId

if TYPE_CHECKING:
    from .executions import WorkerExecutionId

__all__ = ["WorkerLineageView"]


@dataclass(frozen=True, slots=True)
class WorkerLineageView:
    """The ``compression.lineage`` answer: ``readable_ids`` the sessions the worker may read (computed for its own session, repeats possible), and for the target its compression ``lineage``, conversation ``root``, compression ``tip``, ``resume`` target, ``identity`` ``(is_fork_child, source)`` and ``tool_root`` (``SQLiteLineageRepository.tool_rotation_root``)."""

    readable_ids: tuple[SessionId, ...]
    lineage: tuple[SessionId, ...]
    root: SessionId
    tip: SessionId
    resume: SessionId
    identity: tuple[bool, str]
    tool_root: SessionId


