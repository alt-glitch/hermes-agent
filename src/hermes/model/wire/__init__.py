"""One module per wire, each pure: build the request, fold the stream.

- `chat`: OpenAI-compatible chat completions.
- `anthropic`: Anthropic Messages (Anthropic, MiniMax, Kimi Code, Bedrock Claude, relays).
- `responses`: OpenAI Responses and the Codex backend (OpenAI, Codex, xAI, Ramp Router, Meta).
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from hermes.model.types import ApiMode, AssistantTurn, ChatRequest, Delta, HttpRequest, Route


class Accumulator(Protocol):
    """Folds one wire's stream events into a turn."""

    def feed(self, event: Mapping[str, Any], /) -> list[Delta]: ...

    def finish_turn(self) -> AssistantTurn: ...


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
        from hermes.model.wire import responses

        return responses.Accumulator.for_route(route, request)
    raise NotImplementedError(f"the {route.api_mode} wire is not built yet")
