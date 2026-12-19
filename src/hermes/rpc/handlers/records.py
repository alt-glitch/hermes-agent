"""Stored rows (`hermes.store.catalog`) as wire records. The one place a row becomes a `Message`."""

from dataclasses import replace
from typing import TYPE_CHECKING, Any, assert_never

from hermes.agent import Typed
from hermes.agent.conversation import codec
from hermes.core.ids import InvalidId, stored_session_id, tool_call_id
from hermes.core.program import Program
from hermes.model import supported_efforts
from hermes.rpc.types import (
    AttachmentId,
    AttachmentPart,
    Message,
    MessageId,
    Part,
    ProgramPart,
    ReasoningPart,
    RefusedBy,
    Session,
    SessionId,
    TextPart,
    ToolCallId,
    ToolCallPart,
    ToolEnd,
    ToolEnding,
    ToolOutputCut,
    ToolResultPart,
    Usage,
)
from hermes.tools import DeniedBy, Status

if TYPE_CHECKING:
    from hermes.store.catalog import SessionRow, StoredMessage


def session_ref(text: str) -> SessionId:
    """A session id the store gave (the file is the authority for its ids), as the wire names it."""
    return SessionId(text)


def message_ref(stored: str) -> MessageId:
    """A stored message's uid, as the wire names the message."""
    return MessageId(stored)


def session_of(row: SessionRow) -> Session:
    level = row.reasoning
    if level and level not in supported_efforts(row.provider or "", row.model or ""):
        level = None
    return Session(
        id=session_ref(row.id), title=row.title, source=row.source, model=row.model, provider=row.provider,
        started_at=row.started_at, last_active_at=row.last_active_at, message_count=row.message_count,
        preview=row.preview, pinned=row.pinned, archived=row.archived,
        unread=row.unread, project=row.project,
        parent=session_ref(row.branch_parent) if row.branch_parent else None, cwd=row.cwd, ended=row.ended,
        system_prompt_chars=row.system_prompt_chars, reasoning=level,
        title_source=row.title_source, first_branch_message=row.first_branch_message,
        usage=Usage(input_tokens=row.input_tokens, output_tokens=row.output_tokens,
                    cache_read_tokens=row.cache_read_tokens, reasoning_tokens=row.reasoning_tokens,
                    api_calls=row.api_calls, cost_usd=row.cost_usd))


def transcript_message(row: StoredMessage) -> Message:
    """Only a conversation view shows the original prompt. Exports, reuse and indexing use message_of."""
    if row.role == "user" and row.content == codec.WITHHELD and row.display_metadata:
        original = row.display_metadata.get("withheld_prompt")
        if isinstance(original, str) and original:
            return Message(id=message_ref(row.uid), role="user", parts=(TextPart(text=original),),
                           created_at=row.timestamp, display_kind=row.display_kind)
    return message_of(row)


def message_of(row: StoredMessage) -> Message:
    role = row.role if row.role in ("user", "assistant", "tool", "system") else "system"
    parts, widget = _stored_parts(row)
    return Message(id=message_ref(row.uid), role=role, parts=parts, created_at=row.timestamp,
                   display_kind=row.display_kind, widget=widget)


def _stored_parts(row: StoredMessage) -> tuple[tuple[Part, ...], str | None]:
    if row.role == "user" and row.display_metadata:
        # Read only verified client file tokens. A pathname typed into the prompt must never
        # become an attachment, and a later edit must not resurrect a stale set of files.
        try:
            message = codec.decode(row.display_metadata, row.content, row.api_content)
        except codec.Undecodable:
            message = None
        if message is not None:
            files = tuple(AttachmentPart(attachment=AttachmentId(file.id), name=file.name, mime=file.mime)
                          for typed in message.parts if isinstance(typed, Typed) for file in typed.uploads)
            widget = next((part.widget for part in message.parts if isinstance(part, Typed) and part.widget), None)
            if files or widget:
                return ((TextPart(text=message.words), *files) if message.words else files), widget
    return parts_of(row), None


def tool_end(status: Status, *, stopped: bool = False) -> ToolEnd:
    """One translation for both the live event and a later reading of its result; a call that returned because its
    turn was stopped ended `interrupted`, whatever its result read as."""
    if stopped:
        return "interrupted"
    match status:
        case Status.OK:
            return "succeeded"
        case Status.ERROR | Status.TIMED_OUT:
            return "failed"
        case Status.INVALID | Status.UNKNOWN_TOOL | Status.DENIED:
            return "refused"
        case Status.NOT_RUN:
            return "not_run"
        case Status.OUTCOME_UNKNOWN:
            return "interrupted"
        case _:
            assert_never(status)


def refused_by(status: Status, denied_by: DeniedBy | None) -> RefusedBy | None:
    """Why a refused call did not run (None for a call that was not refused). A denial recorded without its author
    is the policy's."""
    match status:
        case Status.INVALID:
            return "arguments"
        case Status.UNKNOWN_TOOL:
            return "unknown_tool"
        case Status.DENIED:
            return denied_by or "policy"
        case _:
            return None


def _program(program: Program | None, row: StoredMessage) -> Program | None:
    """A stored program under the row's own call and session (a row copied into another session reads as its)."""
    if program is None:
        return None
    try:
        return replace(program, call=tool_call_id(row.tool_call_id), session=stored_session_id(row.session_id))
    except InvalidId:
        return program


def parts_of(row: StoredMessage) -> tuple[Part, ...]:
    if row.role == "tool":
        ended = codec.decode_tool(row.display_metadata, row.content or "").ended
        status = ended.status if ended is not None else None
        end = tool_end(status, stopped=ended.stopped) if ended is not None and status is not None else None
        failed = end not in (None, "succeeded")
        name, content = row.tool_name or "", row.content or ""
        changes = codec.file_edits(name, content, row.display_metadata, status)
        ending = None if ended is None else ToolEnding(end=tool_end(ended.status, stopped=ended.stopped),
                                                       duration_s=ended.took,
                                                       refused_by=refused_by(ended.status, ended.denied_by))
        call = ToolCallId(row.tool_call_id or "")
        # Everything here reads the whole output; a page that asked for previews sends the cut one.
        shown = content if row.preview is None else row.preview.text
        result = ToolResultPart(call=call, name=name, content=shown, end=end, is_error=failed, edits=changes,
                                ending=ending)
        cut = () if row.preview is None else (
            ToolOutputCut(call=call, chars=row.preview.cut.chars, bytes=row.preview.cut.bytes),)
        program = _program(codec.program_of(name, content, row.display_metadata), row)
        return (result, *cut) if program is None else (result, *cut, ProgramPart(program=program))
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
