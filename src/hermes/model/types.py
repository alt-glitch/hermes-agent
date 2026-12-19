"""The model layer's data. A `Route` says where and how to call; a wire module turns a `ChatRequest`
into an `HttpRequest` and a stream into one `AssistantTurn`.
"""

import dataclasses
import enum
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from hermes.core.endpoint import Endpoint
from hermes.core.secret import Secret  # the kernel's: never printed, logged or pickled; `reveal()` on the wire
from hermes.core.units import Seconds, seconds

if TYPE_CHECKING:
    from hermes.model.credentials import Credential
    from hermes.model.provider_table import Provider
    from hermes.model.reasoning import Reasoning


class ApiMode(enum.StrEnum):
    CHAT = "chat_completions"
    ANTHROPIC = "anthropic_messages"
    RESPONSES = "codex_responses"
    BEDROCK = "bedrock_converse"
    GEMINI = "gemini_native"


class Purpose(enum.StrEnum):
    """Who asks: the conversation, a side task (title, summary, vision...), or a subagent."""

    MAIN = "main"
    AUXILIARY = "auxiliary"


_CONNECT, _READ, _TOTAL = seconds(30.0), seconds(120.0), seconds(1800.0)


ENTRA_SCOPE: Final = "https://ai.azure.com/.default"   # Foundry's inference scope for every endpoint shape


@dataclass(frozen=True, slots=True)
class Minted:
    """A credential minted for every request in place of a stored key: `vertex` (google-auth,
    `hermes.model.vertex_auth`) or `entra_id` (azure-identity for *scope*, `hermes.model.azure_entra`). `mint`
    is that module's `token(environ, scope)`, bound when the route was resolved (only then is the library
    imported); it raises `ModelError`."""

    kind: str
    mint: Callable[[Mapping[str, str], str], str] = field(repr=False, compare=False)
    scope: str = ""

    def token(self, environ: Mapping[str, str]) -> str:
        return self.mint(environ, self.scope)


@dataclass(frozen=True, slots=True)
class Timeouts:
    """Seconds: to connect, between two bytes of a reply, and for a whole request."""

    connect: Seconds = _CONNECT
    read: Seconds = _READ
    total: Seconds = _TOTAL


@dataclass(frozen=True, slots=True)
class Route:
    """One resolved way to call a model. A switch (fallback, /model) replaces the whole value."""

    provider: str                      # canonical provider id; "" for an endpoint known only by URL
    model: str                         # the id the wire sends
    endpoint: Endpoint
    api_mode: ApiMode
    api_key: Secret
    reasoning: Reasoning | None        # after the provider's default for an unset setting
    quirks: Provider                   # the provider row for this model
    purpose: Purpose = Purpose.MAIN
    task: str = ""                     # the side task (`auxiliary.<task>`) when purpose is auxiliary, else ""
    headers: tuple[tuple[str, str], ...] = ()
    timeouts: Timeouts = Timeouts()
    stream_usage: bool = True          # False once the endpoint refused `stream_options`
    local_runtime: bool = False        # the llama-server Hermes manages
    credential: Credential | None = field(default=None, repr=False)  # where api_key came from (pool row, login)
    client_version: str = "0.0.0"
    named_provider: str = ""         # the named endpoint (`providers.<name>`) chosen, else ""

    @property
    def session_provider(self) -> str:
        """The choice to reopen. Multiple named endpoints share the same custom wire."""
        return self.named_provider or self.provider

    def bearer(self) -> tuple[tuple[str, str], ...]:
        """The key as a Bearer header. A route with no key sends no header: an empty value is not a legal
        header (h11 under httpx refuses `Bearer ` with nothing after it)."""
        key = self.api_key.reveal() if self.api_key else ""
        return (("Authorization", f"Bearer {key}"),) if key else ()

    def without_stream_usage(self) -> Route:
        return dataclasses.replace(self, stream_usage=False)


@dataclass(frozen=True, slots=True)
class ChatRequest:
    """What the agent asks for: the wire messages (system first, the transcript's chat-completions
    shape), the pinned tools[], and per-call settings. `session_id` names the conversation for
    sticky routing and cache keys."""

    messages: tuple[Mapping[str, Any], ...]
    tools: tuple[Mapping[str, Any], ...]
    session_id: str | None = None
    max_tokens: int | None = None
    temperature: float | None = None
    timeout: Seconds | None = None
    extra_body: Mapping[str, Any] | None = None
    system_prefix: str | None = None   # the session-stable head of the system prompt (its own cache breakpoint)
    # OpenAI's structured-output object (`{"type": "json_schema", "json_schema": {...}}` or `json_object`);
    # each wire spells it its own way or drops it where the provider has no such field.
    response_format: Mapping[str, Any] | None = None
    # The prompt-cache marker lifetime, "5m" or "1h" (`hermes.model.cache_tier.marker_ttl` decides it).
    cache_ttl: str = "5m"
    # Names in `tools` the provider runs itself where the route hosts them (`ToolSurface.hosted`: `web_search` on
    # Codex); a wire that hosts one sends its built-in in its place, every other wire sends the client tool.
    hosted: frozenset[str] = frozenset()


def join(endpoint: Endpoint, suffix: str) -> str:
    """The URL of *suffix* under *endpoint*, its query kept last."""
    base, mark, query = endpoint.request_url.partition("?")
    return f"{base}{suffix}{mark}{query}"


@dataclass(frozen=True, slots=True)
class HttpRequest:
    """One request as it goes over the network."""

    method: str
    url: str
    headers: tuple[tuple[str, str], ...]
    body: Mapping[str, Any]
    timeout: Timeouts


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
    REPETITION = "repetition"  # client cut a runaway stream before the provider stopped
    CONTENT_FILTER = "content_filter"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class Usage:
    """One reply's tokens. `prompt_tokens` counts the whole prompt, the cache's part included (each wire's
    parse adds what its provider reports apart); `input_tokens` is the part neither read from nor written to
    the cache, what `main` stores as `input_tokens` (`agent/usage_pricing.py` `normalize_usage`)."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_read_tokens: int = 0
    reasoning_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def input_tokens(self) -> int:
        return max(0, self.prompt_tokens - self.cache_read_tokens - self.cache_write_tokens)


@dataclass(frozen=True, slots=True)
class TruncatedCall:
    """Identity for recovery, without incomplete arguments that could be executed."""

    id: str
    name: str


@dataclass(frozen=True, slots=True)
class AssistantTurn:
    """One model reply. `tool_calls` holds only complete calls (their JSON closed); a call the
    stream cut off is named in `truncated` and is never dispatched."""

    text: str
    tool_calls: tuple[ToolCall, ...]
    finish: Finish
    usage: Usage | None = None
    reasoning: str | None = None
    truncated: tuple[TruncatedCall, ...] = ()
    # Opaque reasoning the provider wants back on the next request (Anthropic signed thinking blocks,
    # Responses encrypted reasoning items). Stored on the assistant row as `reasoning_details`.
    reasoning_details: tuple[Mapping[str, Any], ...] = ()
    # The stream ended before the reply did (`main`'s partial-stream stub): `text` is what arrived,
    # `finish` is LENGTH so the turn continues from it, and no call it was writing is dispatched.
    partial: bool = False
    # The chat endpoint can report a snapshot or a different deployment than the model requested.
    reported_model: str = field(default="", repr=False)
