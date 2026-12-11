"""Calling a model.

- `providers.toml` + `provider_table`: the provider table, parsed once into frozen `Provider` rows.
- `resolve`: `resolve(RouteRequest, environ) -> Route`, the one resolver (main model, side tasks,
  fallback, subagents).
- `reasoning`: `Reasoning`, its parsing and clamping, and each chat-completions reasoning dialect.
- `cache_markers`: prompt-cache marker placement per layout.
- `wire/`: per wire, a pure request builder and a stream accumulator; `build_request` dispatches;
  `repair` reshapes a refused request the way `main` retries it.
- `client`: `complete(route, request, environ)`, one streaming HTTP call.
- `recovery`: `Caller`, one conversation's routes and the ladder steps that are the model layer's
  (wait, refresh, rotate, fall back); `Notice`s say what it did.
- `credentials/`: `auth.json` (`AuthStore`), the credential pool, OAuth refresh, `credential_for`.
- `errors` + `errors.toml`: why a call failed (`Reason`) and the recovery ladder (`Action`s), one table.
- `fallback`: fallback chains and side-task routes read from config into `RouteRequest`s.
- `metadata` + `models.toml`: context windows as data.
- `inventory` + `catalog.toml`: the read-only view status, doctor and the pickers show (`inventory`).
- `metadata` + `models.toml`: context windows as data; `context_probe`: one cached catalog request per
  endpoint, run after the first reply, kept in `context_length_cache.yaml`.
- `cache_tier`: the prompt-cache tier (5m / 1h under `auto`), the marker TTL per route, the keep-alive plan.
- `cancel`: `Cancel`, the stop signal a caller sets from any thread.
- `vision` + `vision.toml`: `supports_vision`, whether a model takes images (config, then the catalog).
- `types`: `Route`, `ChatRequest`, `HttpRequest`, `AssistantTurn`, `ToolCall`, `Usage`, deltas.
"""

from hermes.model.provider_table import Catalog, Provider, Transport, catalog, providers
from hermes.model.reasoning import Reasoning, parse_reasoning
from hermes.model.cache_tier import (
    CacheTier,
    KeepAlive,
    keepalive_delay,
    keepalive_request,
    marker_ttl,
    next_tier,
    start_tier,
    touched,
)
from hermes.model.cancel import Cancel, Cancelled
from hermes.model.client import complete
from hermes.model.context_probe import cached_windows, probe_context, remember_window
from hermes.model.credentials import AuthSnapshot, AuthStore, Credential
from hermes.model.errors import CALLER_STEPS, Action, Classified, ModelError, Reason, classify
from hermes.model.fallback import auxiliary_request, dropped_entries, fallback_chain, scoped_chain
from hermes.model.inventory import CredentialState, Inventory, ProviderView, borrowed, inventory, models, turn_request
from hermes.model.metadata import context_window
from hermes.model.recovery import (
    Caller,
    Dropped,
    FellBack,
    Notice,
    Rebuilt,
    Refreshed,
    Reshaped,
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
from hermes.model.vision import supports_vision
from hermes.model.wire import Repaired, build_request, repair
from hermes.model.wire.chat import canonical_arguments

__all__ = [
    "CALLER_STEPS",
    "Action",
    "ApiMode",
    "AssistantTurn",
    "AuthSnapshot",
    "AuthStore",
    "CacheTier",
    "Caller",
    "Cancel",
    "Cancelled",
    "Catalog",
    "ChatRequest",
    "Classified",
    "Credential",
    "CredentialState",
    "Delta",
    "Dropped",
    "FellBack",
    "Finish",
    "HttpRequest",
    "Inventory",
    "KeepAlive",
    "ModelError",
    "Notice",
    "Provider",
    "ProviderView",
    "Purpose",
    "Reason",
    "Reasoning",
    "ReasoningDelta",
    "Rebuilt",
    "Refreshed",
    "Repaired",
    "Reshaped",
    "Restored",
    "RetryPolicy",
    "Rotated",
    "Route",
    "RouteError",
    "RouteProblem",
    "RouteRequest",
    "Secret",
    "TextDelta",
    "Timeouts",
    "ToolCall",
    "Transport",
    "Usage",
    "Waiting",
    "auxiliary_request",
    "borrowed",
    "build_request",
    "cached_windows",
    "canonical_arguments",
    "catalog",
    "classify",
    "complete",
    "context_window",
    "dropped_entries",
    "fallback_chain",
    "inventory",
    "keepalive_delay",
    "keepalive_request",
    "marker_ttl",
    "models",
    "next_tier",
    "parse_reasoning",
    "probe_context",
    "providers",
    "remember_window",
    "repair",
    "resolve",
    "scoped_chain",
    "start_tier",
    "supports_vision",
    "touched",
    "turn_request",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += [
    "cache_tier",
    "cancel",
    "client",
    "context_probe",
    "credentials",
    "errors",
    "fallback",
    "metadata",
    "recovery",
    "types",
    "vision",
    "wire",
]
