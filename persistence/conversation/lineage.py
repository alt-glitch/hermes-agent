"""Session lineage: compression chains, resume targets, the compression write side and the durable compressor counters.

Sessions form a tree through ``parent_session_id``. A compression continuation is a child of a session ended with ``end_reason == "compression"`` that is not a branch, delegate or reset fork and not ``tool``-sourced; it is recognized when read, never from a marker on the child. Every read answers for an unknown id the way the store does: the projection of an unrecorded session is the session itself. Times are epoch-second floats.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional, Protocol, Sequence, runtime_checkable

from ..core.identity import JsonValue, MessageId, SessionId
from .messages import ConversationMessage, NewMessage, RowStamp
from .sessions import SessionRecord

__all__ = [
    "CompressionChild",
    "LineageAdoption",
]


@dataclass(frozen=True, slots=True)
class CompressionChild:
    """What the compressor decides about the continuation it publishes: its id, source, model, model config, system prompt, cwd (the parent's when empty) and profile (the parent's, else the store owner's, when ``None``). Routing keys, user, git metadata, display name and origin are copied from the parent."""

    session_id: SessionId
    source: str
    model: Optional[str] = None
    model_config: Optional[Mapping[str, JsonValue]] = None
    system_prompt: Optional[str] = None
    cwd: Optional[str] = None
    profile_name: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.session_id:
            raise ValueError("CompressionChild.session_id must be non-empty")
        if not self.source:
            raise ValueError("CompressionChild.source must be non-empty")


@dataclass(frozen=True, slots=True)
class LineageAdoption:
    """Outcome of adopting a compression lineage from a donor store: whether the import ran (``ok``), whether every segment is now present (``adopted``), whether every donor segment was retired, the segments imported and skipped (root first), the imported children whose parent edge was dropped, the import errors, and the id the donor did not know."""

    ok: bool
    adopted: bool
    donor_retired: bool
    imported: tuple[SessionId, ...] = ()
    skipped: tuple[SessionId, ...] = ()
    detached: int = 0
    errors: tuple[str, ...] = ()
    missing: Optional[SessionId] = None


