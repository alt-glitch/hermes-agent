"""Calling a model.

- `providers.toml` + `_catalog`: the provider table, parsed once into frozen `Provider` rows.
- `resolve`: `resolve(RouteRequest, environ) -> Route`, the one resolver (main model, side tasks,
  fallback, subagents).
- `_reasoning`: `Reasoning`, its parsing and clamping, and each chat-completions reasoning dialect.
- `_cache`: prompt-cache marker placement per layout.
- `wire/`: per wire, a pure request builder and a stream accumulator; `build_request` dispatches.
- `client`: `complete(route, request, environ)`, one streaming HTTP call.
- `recovery`: `Caller`, one conversation's routes and the ladder steps that are the model layer's
  (wait, refresh, rotate, fall back); `Notice`s say what it did.
- `failures` + `failures.toml`: `failure_text`, what the user is told when a call is given up.
- `credentials/`: `auth.json` (`AuthStore`), the credential pool, OAuth refresh, `credential_for`.
- `errors` + `errors.toml`: why a call failed (`Reason`) and the recovery ladder (`Action`s), one table.
- `fallback`: fallback chains and side-task routes read from config into `RouteRequest`s.
- `metadata` + `models.toml`: context windows as data.
- `cancel`: `Cancel`, the stop signal a caller sets from any thread.
- `types`: `Route`, `ChatRequest`, `HttpRequest`, `AssistantTurn`, `ToolCall`, `Usage`, deltas.
"""

from hermes.model._catalog import Provider, providers
from hermes.model._reasoning import Reasoning, parse_reasoning
from hermes.model.cancel import Cancel, Cancelled
from hermes.model.client import complete
from hermes.model.credentials import AuthSnapshot, AuthStore, Credential
from hermes.model.errors import Action, Classified, ModelError, Reason, classify
from hermes.model.failures import failure_text
from hermes.model.fallback import auxiliary_request, dropped_entries, fallback_chain, scoped_chain
from hermes.model.metadata import context_window
from hermes.model.recovery import (
    Caller,
    FellBack,
    Notice,
    Refreshed,
    Restored,
    RetryPolicy,
    Rotated,
    Waiting,
)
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
    "Action",
    "Caller",
    "FellBack",
    "Notice",
    "Refreshed",
    "Restored",
    "RetryPolicy",
    "Rotated",
    "Waiting",
    "failure_text",
    "ApiMode",
    "AssistantTurn",
    "AuthSnapshot",
    "AuthStore",
    "Cancel",
    "Cancelled",
    "ChatRequest",
    "Classified",
    "Credential",
    "Delta",
    "Finish",
    "HttpRequest",
    "ModelError",
    "Provider",
    "Purpose",
    "Reason",
    "Reasoning",
    "ReasoningDelta",
    "Route",
    "RouteError",
    "RouteProblem",
    "RouteRequest",
    "Secret",
    "TextDelta",
    "Timeouts",
    "ToolCall",
    "Usage",
    "auxiliary_request",
    "build_request",
    "canonical_arguments",
    "classify",
    "complete",
    "context_window",
    "dropped_entries",
    "fallback_chain",
    "parse_reasoning",
    "providers",
    "resolve",
    "scoped_chain",
]
