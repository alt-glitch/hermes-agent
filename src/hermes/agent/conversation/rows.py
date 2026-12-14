"""The store's boundary: a stored row becomes a typed message, once, when a conversation is read.

A row this build wrote carries its parts where it has any to keep (`codec`: a user row's parts, a
carrier's summary, a stub); any other row (`main`'s, an earlier build's, a row `main` edited since, parts of
another version) is read from its text by `legacy`, the one place the text forms are known. A reply's words,
reasoning and calls and a tool row's output are `main`'s own columns, read as they are.
"""

import logging
from collections.abc import Mapping
from typing import Any

from hermes.agent.conversation import codec, legacy, wire
from hermes.agent.conversation.parts import (
    AssistantMessage,
    AssistantPart,
    Call,
    Message,
    Output,
    Said,
    Summary,
    Thought,
    ToolResult,
    UserMessage,
)
from hermes.core.json import JsonObject
from hermes.model import Finish
from hermes.store import MessageRecord

logger = logging.getLogger(__name__)


def decode(record: MessageRecord) -> Message | None:
    """*record* as a typed message (None for a role a conversation does not hold)."""
    match record.role:
        case "user":
            return user(record)
        case "assistant":
            return reply(record)
        case "tool":
            return result(record)
        case _:
            return None


def user(record: MessageRecord) -> UserMessage:
    """*record* (a user row) as typed parts."""
    content = record.content or ""
    if record.display_metadata is not None:
        try:
            kept = codec.decode(record.display_metadata, record.content, record.api_content)
            # The parts must give back the row's own text: a serializer changed since cannot alter
            # what a resumed request repeats.
            if kept is not None and (row := wire.stored(kept)).content == content \
                    and row.api_content == record.api_content:
                return kept
        except codec.Undecodable as error:
            logger.info("a stored row's parts cannot be read (%s); reading its text", error)
        # An edited, unlabelled user row must not gain a summary, attachment or notice
        # merely by spelling one. Old homes without parts still use the legacy decoder.
        if codec.KEY in record.display_metadata and not record.summary and not record.display_kind:
            return UserMessage.literal(content, record.api_content)
    return legacy.decode(content, record.api_content)


def reply(record: MessageRecord) -> AssistantMessage:
    """*record* (an assistant row): its words, reasoning and calls from `main`'s columns; the summary
    of a carrier from its parts, else (a row stored without them) from its text."""
    content = record.content or ""
    summary: Summary | None = None
    if record.display_metadata is not None:
        try:
            summary = codec.decode_summary(record.display_metadata, record.content)
            if summary is not None and wire.carrier(summary) != content:
                summary = None
        except codec.Undecodable as error:
            logger.info("a stored reply's summary cannot be read (%s); reading its text", error)
    if summary is None:
        summary = legacy.carrier(content, "assistant", calls=bool(record.tool_calls))
    parts: list[AssistantPart] = [summary] if summary is not None else [Said(content)] if content else []
    if record.reasoning:
        parts.append(Thought(record.reasoning))
    for call in record.tool_calls:
        function = call.get("function")
        name = function.get("name") if isinstance(function, dict) else None
        arguments = function.get("arguments") if isinstance(function, dict) else None
        parts.append(Call(str(call.get("id") or ""), str(name or ""), str(arguments or "")))
    try:
        finish = Finish(record.finish_reason) if record.finish_reason else None
    except ValueError:
        finish = None
    return AssistantMessage(tuple(parts), finish)


def result(record: MessageRecord) -> ToolResult:
    """*record* (a tool row): its output, or the stub a compaction shortened it to (from its parts,
    else from its text)."""
    content = record.content or ""
    kept = codec.decode_tool(record.display_metadata, content)
    stub = kept.stub
    if kept.ended is None and stub is None:
        stub = legacy.stub(content)
    name = record.tool_name or ""
    state = kept.ended.status if kept.ended is not None else None
    return ToolResult(record.tool_call_id or "", name, stub or Output(content), kept.ended,
                      codec.file_edits(name, content, record.display_metadata, state),
                      codec.program_of(name, content, record.display_metadata))


def reply_of(row: Mapping[str, Any]) -> AssistantMessage:
    """A wire assistant row nothing typed (a test's rows, a caller's own): its text read by `legacy` once."""
    content = row.get("content")
    text = content if isinstance(content, str) else ""
    calls = [c for c in row.get("tool_calls") or () if isinstance(c, Mapping)]
    summary = legacy.carrier(text, "assistant", calls=bool(calls))
    parts: list[AssistantPart] = [summary] if summary is not None else [Said(text)] if text else []
    if isinstance(reasoning := row.get("reasoning"), str) and reasoning:
        parts.append(Thought(reasoning))
    for call in calls:
        function = call.get("function")
        function = function if isinstance(function, Mapping) else {}
        parts.append(Call(str(call.get("id") or ""), str(function.get("name") or ""),
                          str(function.get("arguments") or "")))
    return AssistantMessage(tuple(parts))


def result_of(row: Mapping[str, Any], name: str) -> ToolResult:
    """A wire tool row nothing typed: its output, or a stub `legacy` recognises in its text."""
    content = row.get("content")
    body: str | tuple[JsonObject, ...] = content if isinstance(content, str) else \
        tuple(dict(p) for p in content if isinstance(p, Mapping)) if isinstance(content, list) else ""
    stub = legacy.stub(body)
    return ToolResult(str(row.get("tool_call_id") or ""), name, stub if stub is not None else Output(body))
