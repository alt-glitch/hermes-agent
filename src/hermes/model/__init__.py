"""Calling a model.

- `types`: `Route` (where and how to call), `ChatRequest`, `AssistantTurn`, `ToolCall`, `Usage`,
  the streamed `TextDelta` and `ReasoningDelta`.
- `resolve`: config to `Route`, the one resolver.
- `wire/`: per wire, a pure request builder and a stream accumulator (chat completions today).
- `client`: `complete(route, request, environ)`, one streaming HTTP call.
- `errors`: why a call failed (`Reason`) and the first recovery step (`Action`), one table.
- `cancel`: `Cancel`, the stop signal a caller sets from any thread.
"""

from hermes.model.cancel import Cancel, Cancelled
from hermes.model.client import complete
from hermes.model.errors import Action, Classified, ModelError, Reason, classify
from hermes.model.resolve import RouteError, RouteProblem, resolve
from hermes.model.types import (
    ApiMode,
    AssistantTurn,
    ChatRequest,
    Delta,
    Finish,
    ReasoningDelta,
    Route,
    Secret,
    TextDelta,
    ToolCall,
    Usage,
)
from hermes.model.wire.chat import canonical_arguments

__all__ = [
    "Action", "ApiMode", "AssistantTurn", "Cancel", "Cancelled", "ChatRequest", "Classified", "Delta", "Finish",
    "ModelError", "Reason", "ReasoningDelta", "Route", "RouteError", "RouteProblem", "Secret", "TextDelta",
    "ToolCall", "Usage", "canonical_arguments", "classify", "complete", "resolve",
]
