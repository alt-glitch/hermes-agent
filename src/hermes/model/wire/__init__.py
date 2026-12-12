"""One module per wire, each pure: build the request, fold the stream.

- `chat`: OpenAI-compatible chat completions.
- `anthropic`: Anthropic Messages (Anthropic, MiniMax, Kimi Code, Bedrock Claude, relays).
- `responses`: OpenAI Responses and the Codex backend (OpenAI, Codex, xAI, Ramp Router, Meta): the request.
- `responses_stream`: the Responses stream accumulator.
- `bedrock`: Bedrock Converse (every Bedrock model but Claude, which speaks Messages there).
- `gemini`: Gemini's native REST API (AI Studio, Vertex express).
- `eventstream`: the AWS event stream framing (server-sent events are httpx-sse's, in `model.client`).
- `retry_repair`: `repair`, what the retry after a refused request sends (the REPAIR step).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from hermes.model.types import ApiMode, AssistantTurn, ChatRequest, Delta, HttpRequest, Route
from hermes.model.wire.retry_repair import Repaired, repair

__all__ = ["Accumulator", "ReasoningParts", "Repaired", "accumulator", "build_request", "repair"]


@dataclass(frozen=True, slots=True)
class ReasoningParts:
    """Two readable streams in one chunk. Each can be a sparse mirror of the other."""

    plain: str
    details: str


class Accumulator(Protocol):
    """Folds one wire's stream events into a turn."""

    def feed(self, event: Mapping[str, Any], /) -> Sequence[Delta | ReasoningParts]: ...

    def finish_turn(self) -> AssistantTurn: ...

    def tool_names(self) -> tuple[str, ...]:
        """The calls the stream has begun so far (named in a drop's warning)."""
        ...


def build_request(route: Route, request: ChatRequest, *, stream: bool = True) -> HttpRequest:
    """The HTTP request *route* sends for *request*."""
    if route.api_mode is ApiMode.CHAT:
        from hermes.model.wire import chat

        return chat.build(route, request, stream=stream)
    if route.api_mode is ApiMode.ANTHROPIC:
        from hermes.model.wire import anthropic

        return anthropic.build(route, request, stream=stream)
    if route.api_mode is ApiMode.RESPONSES:
        from hermes.model.wire import responses

        return responses.build(route, request, stream=stream)
    if route.api_mode is ApiMode.BEDROCK:
        from hermes.model.wire import bedrock

        return bedrock.build(route, request, stream=stream)
    if route.api_mode is ApiMode.GEMINI:
        from hermes.model.wire import gemini

        return gemini.build(route, request, stream=stream)
    raise NotImplementedError(f"the {route.api_mode} wire is not built yet")


def accumulator(route: Route, request: ChatRequest) -> Accumulator:
    """A fresh stream accumulator for *route*'s wire."""
    if route.api_mode is ApiMode.CHAT:
        from hermes.model.wire import chat

        return chat.Accumulator()
    if route.api_mode is ApiMode.ANTHROPIC:
        from hermes.model.wire import anthropic

        names = anthropic.oauth_tool_names(request.tools) if anthropic.oauth(route) else {}
        return anthropic.Accumulator(names=names)
    if route.api_mode is ApiMode.RESPONSES:
        from hermes.model.wire import responses_stream

        return responses_stream.Accumulator.for_route(route, request)
    if route.api_mode is ApiMode.BEDROCK:
        from hermes.model.wire import bedrock

        return bedrock.Accumulator(model=route.model)
    if route.api_mode is ApiMode.GEMINI:
        from hermes.model.wire import gemini

        return gemini.Accumulator()
    raise NotImplementedError(f"the {route.api_mode} wire is not built yet")

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["anthropic", "bedrock", "chat", "gemini", "responses", "responses_stream"]
