"""Calling a model.

- `providers.toml` + `_catalog`: the provider table, parsed once into frozen `Provider` rows.
- `resolve`: `resolve(RouteRequest, environ) -> Route`, the one resolver (main model, side tasks,
  fallback, subagents).
- `_reasoning`: `Reasoning`, its parsing and clamping, and each chat-completions reasoning dialect.
- `_cache`: prompt-cache marker placement per layout.
- `wire/`: per wire, a pure request builder and a stream accumulator; `build_request` dispatches.
- `client`: `complete(route, request, environ)`, one streaming HTTP call.
- `errors`: why a call failed (`Reason`) and the first recovery step (`Action`), one table.
- `cancel`: `Cancel`, the stop signal a caller sets from any thread.
- `types`: `Route`, `ChatRequest`, `HttpRequest`, `AssistantTurn`, `ToolCall`, `Usage`, deltas.
"""

from hermes.model._catalog import Provider, providers
from hermes.model._reasoning import Reasoning, parse_reasoning
from hermes.model.cancel import Cancel, Cancelled
from hermes.model.client import complete
from hermes.model.errors import Action, Classified, ModelError, Reason, classify
from hermes.model.resolve import RouteError, RouteProblem, RouteRequest, resolve
from hermes.model.types import (
    ApiMode,
    AssistantTurn,
    ChatRequest,
    Delta,
    Finish,
    HttpRequest,
    Purpose,
    ReasoningDelta,
    Route,
    Secret,
    TextDelta,
    Timeouts,
    ToolCall,
    Usage,
)
from hermes.model.wire import build_request
from hermes.model.wire.chat import canonical_arguments

__all__ = [
    "Action", "ApiMode", "AssistantTurn", "Cancel", "Cancelled", "ChatRequest", "Classified", "Delta", "Finish",
    "HttpRequest", "ModelError", "Provider", "Purpose", "Reason", "Reasoning", "ReasoningDelta", "Route",
    "RouteError", "RouteProblem", "RouteRequest", "Secret", "TextDelta", "Timeouts", "ToolCall", "Usage",
    "build_request", "canonical_arguments", "classify", "complete", "parse_reasoning", "providers", "resolve",
]
