"""The model layer's data. A `Route` says where and how to call; a wire module turns a
`ChatRequest` into a request body and a stream into one `AssistantTurn`.

Other wires (Anthropic messages, Responses, Bedrock) plug in against these same types.
"""
from __future__ import annotations

import enum
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from hermes.core.endpoint import Endpoint


class ApiMode(enum.StrEnum):
    CHAT = "chat_completions"
    ANTHROPIC = "anthropic_messages"
    RESPONSES = "codex_responses"
    BEDROCK = "bedrock_converse"


@dataclass(frozen=True, slots=True)
class Secret:
    """A credential value that never prints."""

    value: str = field(repr=False)

    def __repr__(self) -> str:
        return "Secret(***)" if self.value else "Secret()"

    def __bool__(self) -> bool:
        return bool(self.value)


@dataclass(frozen=True, slots=True)
class Route:
    """One resolved way to call a model. A switch (fallback, /model) replaces the whole value."""

    provider: str                      # canonical provider id
    model: str
    endpoint: Endpoint
    api_mode: ApiMode
    api_key: Secret
    reasoning_effort: str | None       # the wire value; None sends no reasoning field
    headers: tuple[tuple[str, str], ...] = ()
    timeout: float = 600.0             # seconds without a byte before the stream is abandoned


@dataclass(frozen=True, slots=True)
class ChatRequest:
    """What the agent asks for: the wire messages (system first) and the pinned tools[]."""

    messages: tuple[Mapping[str, Any], ...]
    tools: tuple[Mapping[str, Any], ...]


@dataclass(frozen=True, slots=True)
class ToolCall:
    """One call the model made. `arguments` is the provider's JSON text (`{}` when it sent none);
    the agent's requests send it back in canonical form (`canonical_arguments`)."""

    id: str
    name: str
    arguments: str


@dataclass(frozen=True, slots=True)
class TextDelta:
    """A piece of the reply's visible text, as it streams."""

    text: str


@dataclass(frozen=True, slots=True)
class ReasoningDelta:
    """A piece of the model's reasoning, as it streams (never sent back to the model)."""

    text: str


Delta = TextDelta | ReasoningDelta


class Finish(enum.StrEnum):
    STOP = "stop"
    TOOL_CALLS = "tool_calls"
    LENGTH = "length"
    CONTENT_FILTER = "content_filter"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_read_tokens: int = 0
    reasoning_tokens: int = 0


@dataclass(frozen=True, slots=True)
class AssistantTurn:
    """One model reply. `tool_calls` holds only complete calls (their JSON closed); a call the
    stream cut off is named in `truncated` and is never dispatched."""

    text: str
    tool_calls: tuple[ToolCall, ...]
    finish: Finish
    usage: Usage | None = None
    reasoning: str | None = None
    truncated: tuple[str, ...] = ()
