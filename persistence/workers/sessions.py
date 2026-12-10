"""The worker's session writes: the ``session.*`` and ``transcript.append`` operations of the worker receipt stream.

A managed worker settles its own session's writes through the owner (``agent/runtime_session_lifecycle.py``, ``agent/runtime_session_store.py``); each verb is one operation of the receipt transaction documented in :mod:`persistence.workers.executions`, on the worker's own session. Each record carries the producer's wire payload key for key, so the receipt digest matches the producer's. Payload checks are the handler's and refuse with ``invalid_params``, after the receipt fences and the replay.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping, NotRequired, Optional, Protocol, Required, Sequence, TypedDict, Unpack

from ..conversation.messages import ToolCallUids
from ..conversation.sessions import SessionLifecycleStatus, TitleSource
from ..core.fences import AuthorityEpoch, ExecutionGeneration
from ..core.identity import JsonValue, MessageId, SessionId
from .vocabulary import ROW_ANNOTATION_KEYS

if TYPE_CHECKING:
    from .executions import WorkerExecutionId

__all__ = [
    "RowAnnotation",
    "ToolPin",
    "TranscriptAppendOptions",
    "WorkerActivity",
    "WorkerAppendResult",
    "WorkerBillingRoute",
    "WorkerMessage",
    "WorkerSessionCreate",
    "WorkerTitleResult",
]

#: A ``tools[]`` freeze pin: ``{"version", "tools"[, "delegation_backend"]}`` or a legacy list of tool names.
ToolPin = Mapping[str, JsonValue] | list[str]

#: One transcript row on the worker wire: a message dict whose keys lie in :data:`persistence.workers.vocabulary.HANDOFF_MESSAGE_FIELDS` (``_compressed_summary_has_user_turn`` only on compaction handoffs).
WorkerMessage = TypedDict("WorkerMessage", {
    "role": Required[str], "content": JsonValue, "tool_name": str | None, "tool_calls": list[JsonValue] | None,
    "tool_call_id": str | None, "token_count": int | None, "finish_reason": str | None, "reasoning": str | None,
    "reasoning_content": str | None, "reasoning_details": JsonValue, "codex_reasoning_items": JsonValue,
    "codex_message_items": JsonValue, "platform_message_id": str | None, "message_id": str | None, "observed": bool,
    "effect_disposition": str | None, "_compressed_summary": bool, "timestamp": float | None, "api_content": str | None,
    "display_kind": str | None, "display_metadata": dict[str, JsonValue] | None, "_row_id": int,
    "_canonical_content": JsonValue, "_db_row_snapshot": str, "_canonical_row": dict[str, JsonValue] | None,
    "data_use": list[str], "_submit_row_session_id": str, "_merged_turn_prefix": str, "message_uid": str,
    "_absorbed_message_uids": list[str], "_tool_call_uids": ToolCallUids, "_tool_call_uid": str,
    "_merged_durable_rows": int, "_unnamed_durable_rows": int, "_retired_durable_rows": JsonValue,
    "_absorbed_row_ids": list[int], "_compressed_summary_has_user_turn": bool,
}, total=False)


class TranscriptAppendOptions(TypedDict, total=False):
    """The optional keys of a ``transcript.append`` payload, present or absent as the worker sent them."""

    turn_lease_holder: str | None


class WorkerSessionCreate(TypedDict, total=False):
    """A ``session.create`` payload: ``source`` and any subset of the other keys."""

    source: Required[str]
    model: NotRequired[str | None]
    model_config: NotRequired[Mapping[str, JsonValue] | None]
    system_prompt: NotRequired[str | None]
    user_id: NotRequired[str | None]
    session_key: NotRequired[str | None]
    chat_id: NotRequired[str | None]
    chat_type: NotRequired[str | None]
    thread_id: NotRequired[str | None]
    parent_session_id: NotRequired[str | None]
    cwd: NotRequired[str | None]
    profile_name: NotRequired[str | None]
    git_repo_root: NotRequired[str | None]
    origin_json: NotRequired[str | None]
    display_name: NotRequired[str | None]


@dataclass(frozen=True, slots=True)
class WorkerTitleResult:
    """The ``session.title`` receipt: ``value`` the title store's answer; a title the store refused (taken by another session, the canonical Bot Chat, too long) is ``value`` False with ``error`` and the ``title_candidate`` that later authorizes ``next_session_title``."""

    value: bool
    error: str | None = None
    title_candidate: str | None = None


@dataclass(frozen=True, slots=True)
class WorkerActivity:
    """A ``session.activity`` payload: the epoch-second stamp (``None`` takes the store's clock) and the raw labels the store bounds and normalizes."""

    ts: float | None
    description: str | None
    provenance: str | None


@dataclass(frozen=True, slots=True)
class WorkerBillingRoute:
    """A ``session.billing_route`` payload: provider and base URL replace the stored ones; ``billing_mode`` ``None`` keeps the stored mode."""

    provider: str | None
    base_url: str | None
    billing_mode: str | None


@dataclass(frozen=True, slots=True)
class RowAnnotation:
    """The row state a transcript write stamped on one message (:data:`persistence.workers.vocabulary.ROW_ANNOTATION_KEYS`); ``None`` is absent."""

    row_id: int | None
    timestamp: float | None
    db_row_snapshot: str | None
    canonical_row: Mapping[str, JsonValue] | None
    message_uid: str | None
    tool_call_uids: ToolCallUids | None
    tool_call_uid: str | None

    @classmethod
    def from_wire(cls, annotation: Mapping[str, Any]) -> RowAnnotation:
        return cls(*(annotation.get(key) for key in ROW_ANNOTATION_KEYS))

    def as_wire(self) -> dict[str, Any]:
        return dict(zip(ROW_ANNOTATION_KEYS, (self.row_id, self.timestamp, self.db_row_snapshot, self.canonical_row, self.message_uid, self.tool_call_uids, self.tool_call_uid)))


@dataclass(frozen=True, slots=True)
class WorkerAppendResult:
    """A transcript append's receipt: the inserted row count and one annotation per sent message, in order."""

    count: int
    annotations: tuple[RowAnnotation, ...]


