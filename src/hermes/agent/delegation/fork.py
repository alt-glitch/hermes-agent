"""The side-question fork (`/btw`): one answer about the conversation that changes nothing in it.

The fork's first request is the parent's next request byte for byte (system message, tools[], body)
with the history trimmed back to the last finished answer and the fork prompt with the question as
one new user message, so the provider's prompt cache serves it. Tools stay advertised (the prefix
must not change) but every call is denied; at most three requests. Nothing is stored. When the fork
fails or answers nothing, one tool-less request over a rendered transcript answers instead.
"""

import json
from collections.abc import Mapping, Sequence
from typing import Any

from hermes.agent.delegation.texts import text
from hermes.model import Cancel, ChatRequest, ModelError, Route, canonical_arguments, complete
from hermes.tools import ToolSurface

MAX_REQUESTS = 3
_PER_MESSAGE, _BUDGET = 2000, 24000
_LABELS = {"user": "USER", "assistant": "ASSISTANT", "tool": "TOOL RESULT"}


def side_question(route: Route, surface: ToolSurface, wire: Sequence[Mapping[str, Any]], environ: Mapping[str, str],
                  question: str, cancel: Cancel | None = None) -> str:
    """*wire* is the parent's next request's messages (system first). Raises `ModelError` when the
    fallback fails too, `ValueError` for an empty question."""
    question = question.strip()
    if not question:
        raise ValueError("a side question needs text")
    system, history = wire[0], trimmed(wire[1:])
    try:
        answer = _fork(route, surface, [system, *history], environ, question, cancel)
    except ModelError:
        answer = ""
    if answer:
        return answer
    prompt = text("fork", "oneshot_input").format(transcript=render(history), question=question)
    request = ChatRequest(({"role": "system", "content": text("fork", "oneshot_instructions")},
                           {"role": "user", "content": prompt}), ())
    return complete(route, request, environ, cancel=cancel).text.strip()


def trimmed(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Back to the last assistant answer without tool calls: a mid-turn tail breaks alternation."""
    rows = list(rows)
    while rows and not (rows[-1].get("role") == "assistant" and not rows[-1].get("tool_calls")):
        rows.pop()
    return rows


def _fork(route: Route, surface: ToolSurface, messages: list[Mapping[str, Any]], environ: Mapping[str, str],
          question: str, cancel: Cancel | None) -> str:
    messages = [*messages, {"role": "user", "content": text("fork", "prompt") + text("fork", "question").format(
        question=question)}]
    for _ in range(MAX_REQUESTS):
        reply = complete(route, ChatRequest(tuple(messages), surface.tools, hosted=surface.hosted), environ,
                         cancel=cancel)
        if not reply.tool_calls:
            return reply.text.strip()
        calls = [{"id": c.id, "type": "function",
                  "function": {"name": c.name, "arguments": canonical_arguments(c.arguments) or c.arguments}}
                 for c in reply.tool_calls]
        messages.append({"role": "assistant", "content": reply.text, "tool_calls": calls})
        messages += [{"role": "tool", "content": json.dumps({"error": text("fork", "denied").format(tool=c.name)},
                                                             ensure_ascii=False), "tool_call_id": c.id}
                     for c in reply.tool_calls]
    return ""


def render(rows: Sequence[Mapping[str, Any]]) -> str:
    """The fallback's transcript: newest-first fit to the budget, tool calls by name."""
    lines: list[str] = []
    for row in rows:
        role, body = row.get("role"), _text(row.get("content"))
        if role == "assistant" and row.get("tool_calls"):
            names = [(c.get("function") or {}).get("name", "?") for c in row["tool_calls"]]
            lines.append(f"ASSISTANT [called tools: {', '.join(names)}]")
        if (label := _LABELS.get(str(role))) and body:
            lines.append(f"{label}: {body[:_PER_MESSAGE]}")
    kept: list[str] = []
    used = 0
    for line in reversed(lines):
        if used + len(line) + 1 > _BUDGET and kept:
            break
        kept.append(line)
        used += len(line) + 1
    if not kept:
        return text("fork", "empty")
    return (text("fork", "omitted") if len(kept) < len(lines) else "") + "\n".join(reversed(kept))


def _text(content: object) -> str:
    """A message's text: a multimodal message's text parts joined (an image's text is none)."""
    if isinstance(content, list):
        content = " ".join(part.get("text", "") for part in content if isinstance(part, Mapping))
    return content.strip() if isinstance(content, str) else ""
