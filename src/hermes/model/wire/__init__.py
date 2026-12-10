"""One module per wire, each pure: build the request, fold the stream.

- `chat`: OpenAI-compatible chat completions.
"""
from __future__ import annotations

from hermes.model.types import ApiMode, ChatRequest, HttpRequest, Route


def build_request(route: Route, request: ChatRequest, *, stream: bool = True) -> HttpRequest:
    """The HTTP request *route* sends for *request*."""
    if route.api_mode is ApiMode.CHAT:
        from hermes.model.wire import chat

        return chat.build(route, request, stream=stream)
    raise NotImplementedError(f"the {route.api_mode} wire is not built yet")
