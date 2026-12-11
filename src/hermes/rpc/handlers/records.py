"""Stored rows (`hermes.store.catalog`) as wire records. The one place a row becomes a `Message`."""

from typing import TYPE_CHECKING, Any

from hermes.rpc.types import (
    AttachmentId,
    AttachmentPart,
    Message,
    MessageId,
    Part,
    ReasoningPart,
    Session,
    SessionId,
    TextPart,
    ToolCallId,
    ToolCallPart,
    ToolResultPart,
    Usage,
)

if TYPE_CHECKING:
    from hermes.store.catalog import SessionRow, StoredMessage


def session_ref(text: str) -> SessionId:
    """A session id the store gave (the file is the authority for its ids), as the wire names it."""
    return SessionId(text)


def message_ref(stored: str) -> MessageId:
    """A stored message's uid, as the wire names the message."""
    return MessageId(stored)


def session_of(row: SessionRow) -> Session:
    return Session(
        id=session_ref(row.id), title=row.title, source=row.source, model=row.model, provider=row.provider,
        started_at=row.started_at, last_active_at=row.last_active_at, message_count=row.message_count,
        preview=row.preview, pinned=row.pinned, archived=row.archived,
        parent=session_ref(row.parent) if row.parent else None, cwd=row.cwd, ended=row.ended,
        system_prompt_chars=row.system_prompt_chars,
        usage=Usage(input_tokens=row.input_tokens, output_tokens=row.output_tokens,
                    cache_read_tokens=row.cache_read_tokens, reasoning_tokens=row.reasoning_tokens,
                    api_calls=row.api_calls, cost_usd=row.cost_usd))


def message_of(row: StoredMessage) -> Message:
    role = row.role if row.role in ("user", "assistant", "tool", "system") else "system"
    return Message(id=message_ref(row.uid), role=role, parts=parts_of(row), created_at=row.timestamp,
                   display_kind=row.display_kind)


def parts_of(row: StoredMessage) -> tuple[Part, ...]:
    if row.role == "tool":
        return (ToolResultPart(call=ToolCallId(row.tool_call_id or ""), name=row.tool_name or "",
                               content=row.content or ""),)
    parts: list[Part] = []
    if row.reasoning:
        parts.append(ReasoningPart(text=row.reasoning))
    if row.content:
        parts.append(TextPart(text=row.content))
    for index, _image in enumerate(row.images):
        parts.append(AttachmentPart(attachment=AttachmentId(f"{row.uid}:{index}"), name=f"image {index + 1}",
                                    mime="image/*"))
    parts.extend(_call_part(call) for call in row.tool_calls)
    return tuple(parts)


def _call_part(call: Any) -> ToolCallPart:
    function = call.get("function") or {}
    return ToolCallPart(call=ToolCallId(str(call.get("id", ""))), name=str(function.get("name", "")),
                        arguments=str(function.get("arguments", "")))
