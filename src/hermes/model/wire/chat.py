"""The OpenAI-compatible chat-completions wire: a pure request builder and a stream accumulator.

The transcript already holds messages in this wire's shape (it is the persisted format), so
`body` only adds the route's parameters. `Accumulator` folds SSE chunks into one
`AssistantTurn`; a tool call whose JSON never closed is reported, never run.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from hermes.model.types import (
    AssistantTurn,
    ChatRequest,
    Delta,
    Finish,
    ReasoningDelta,
    Route,
    TextDelta,
    ToolCall,
    Usage,
)


def body(route: Route, request: ChatRequest) -> dict[str, Any]:
    payload: dict[str, Any] = {"model": route.model, "messages": list(request.messages)}
    if request.tools:
        payload["tools"] = list(request.tools)
    if route.reasoning_effort is not None:
        payload["reasoning_effort"] = route.reasoning_effort
    payload["stream"] = True
    payload["stream_options"] = {"include_usage": True}
    return payload


def canonical_arguments(text: str) -> str | None:
    """The wire form every request repeats: sorted keys, no spaces, ASCII escapes. None when the
    text is not one JSON object (a cut or malformed call)."""
    try:
        value = json.loads(text) if text.strip() else {}
        if not isinstance(value, dict):
            return None
        # A number past float range (1e400) parses as inf, which has no JSON spelling: keep the text.
        return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False)
    except ValueError:
        return None


@dataclass(slots=True)
class _Call:
    id: str = ""
    name: str = ""
    arguments: list[str] = field(default_factory=list)


_FINISH = {"stop": Finish.STOP, "tool_calls": Finish.TOOL_CALLS, "function_call": Finish.TOOL_CALLS,
           "length": Finish.LENGTH, "content_filter": Finish.CONTENT_FILTER}


@dataclass(slots=True)
class Accumulator:
    text: list[str] = field(default_factory=list)
    reasoning: list[str] = field(default_factory=list)
    calls: dict[int, _Call] = field(default_factory=dict)
    finish: str | None = None
    usage: Usage | None = None

    def feed(self, chunk: Mapping[str, Any]) -> list[Delta]:
        """Fold one chunk in; returns the text and reasoning it carried, for a live display."""
        if isinstance(chunk.get("usage"), dict):
            self.usage = _usage(chunk["usage"])
        deltas: list[Delta] = []
        for choice in chunk.get("choices") or ():
            delta = choice.get("delta") or {}
            if text := delta.get("content"):
                self.text.append(text)
                deltas.append(TextDelta(text))
            if reasoning := delta.get("reasoning_content") or delta.get("reasoning"):
                self.reasoning.append(reasoning)
                deltas.append(ReasoningDelta(reasoning))
            for part in delta.get("tool_calls") or ():
                self._feed_call(part)
            if choice.get("finish_reason"):
                self.finish = choice["finish_reason"]
        return deltas

    def _feed_call(self, part: Mapping[str, Any]) -> None:
        call = self.calls.setdefault(int(part.get("index", len(self.calls))), _Call())
        call.id = part.get("id") or call.id
        function = part.get("function") or {}
        call.name = function.get("name") or call.name
        if function.get("arguments"):
            call.arguments.append(function["arguments"])

    def finish_turn(self) -> AssistantTurn:
        finish = _FINISH.get(self.finish or "", Finish.OTHER)
        complete: list[ToolCall] = []
        truncated: list[str] = []
        for index in sorted(self.calls):
            call = self.calls[index]
            text = "".join(call.arguments)
            canonical = canonical_arguments(text)
            # Cut off by the length limit before its JSON closed (or began): never run.
            if finish is Finish.LENGTH and (canonical is None or not text.strip()):
                truncated.append(call.id)
                continue
            # A valid call keeps the model's own text (key order is content: a schema it wrote is quoted
            # back as written); whoever replays it resends `canonical_arguments` of it.
            complete.append(ToolCall(call.id, call.name, (text if text.strip() else "{}") if canonical is not None
                                     else text))
        return AssistantTurn(text="".join(self.text), tool_calls=tuple(complete), finish=finish, usage=self.usage,
                             reasoning="".join(self.reasoning) or None, truncated=tuple(truncated))


def _usage(raw: Mapping[str, Any]) -> Usage:
    details = raw.get("prompt_tokens_details") or {}
    completion = raw.get("completion_tokens_details") or {}
    return Usage(prompt_tokens=int(raw.get("prompt_tokens") or 0),
                 completion_tokens=int(raw.get("completion_tokens") or 0),
                 total_tokens=int(raw.get("total_tokens") or 0),
                 cache_read_tokens=int(details.get("cached_tokens") or 0),
                 reasoning_tokens=int(completion.get("reasoning_tokens") or 0))
