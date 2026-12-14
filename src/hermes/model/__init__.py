"""Calling a model.

- `providers.toml` + `provider_table`: the provider table, parsed once into frozen `Provider` rows.
- `routing`: `resolve(RouteRequest, environ) -> Route`, the one resolver (main model, side tasks,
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
- `views` + `catalog.toml`: the read-only view status, doctor and the pickers show (`inventory`).
- `credentials.signin`: sign-in as functions every client calls (`sign_in` on a terminal, `begin_sign_in` ->
  `SignInAttempt` polled, answered and cancelled from any thread), and a plugin provider's own sign-in.
- `metadata` + `models.toml`: context windows as data; `context_probe`: one cached catalog request per
  endpoint, run after the first reply, kept in `context_length_cache.yaml`.
- `cache_tier`: the prompt-cache tier (5m / 1h under `auto`), the marker TTL per route, the keep-alive plan.
- `cancel`: `Cancel`, the stop signal a caller sets from any thread.
- `vision` + `vision.toml`: `supports_vision`, whether a model takes images (config, then the catalog);
  `tool_result_images`, whether a route takes them inside a tool result.
- `runtimes`: who runs a turn (`TurnRuntime`); `left_out_notice` for `main`'s Codex app-server runtime, which
  this version does not have.
- `types`: `Route`, `ChatRequest`, `HttpRequest`, `AssistantTurn`, `ToolCall`, `Usage`, deltas.
"""

# The root imports nothing until a name is used (PEP 562): `from hermes.model import Cancel` loads only
# `hermes.model.cancel`, so the tools and the CLI do not pay for the provider table and the wires.
from typing import TYPE_CHECKING

if TYPE_CHECKING:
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
    from hermes.model.cancel import Cancel, Cancelled, Stop, StopIssuer
    from hermes.model.client import complete
    from hermes.model.context_probe import cached_windows, probe_context, remember_window
    from hermes.model.credentials import AuthSnapshot, AuthStore, Credential
    from hermes.model.credentials.login.flow import Tls as SignInTls
    from hermes.model.credentials.seed import Sources as SignInSources
    from hermes.model.credentials.signin import Attempt as SignInAttempt
    from hermes.model.credentials.signin import (
        AwaitingAnswer,
        AwaitingBrowser,
        Polling,
        SharedLogin,
        SignedIn,
        SignInOptions,
        SignInUI,
        failure_of,
        plugin_flow,
        sign_in,
    )
    from hermes.model.credentials.signin import Cancelled as SignInCancelled
    from hermes.model.credentials.signin import Denied as SignInDenied
    from hermes.model.credentials.signin import Done as SignInDone
    from hermes.model.credentials.signin import Expired as SignInExpired
    from hermes.model.credentials.signin import Failed as SignInFailed
    from hermes.model.credentials.signin import Failure as SignInFailure
    from hermes.model.credentials.signin import Flow as SignInFlow
    from hermes.model.credentials.signin import Progress as SignInProgress
    from hermes.model.credentials.signin import State as SignInState
    from hermes.model.credentials.signin import Working as SignInWorking
    from hermes.model.credentials.signin import begin as begin_sign_in
    from hermes.model.credentials.signin import providers as sign_in_providers
    from hermes.model.credentials.store import RowId, row_id
    from hermes.model.efforts import supported_efforts
    from hermes.model.errors import CALLER_STEPS, Action, Classified, ModelError, Reason, classify
    from hermes.model.fallback import auxiliary_request, dropped_entries, fallback_chain, scoped_chain
    from hermes.model.metadata import context_window
    from hermes.model.provider_table import Catalog, Provider, Transport, catalog, providers
    from hermes.model.reasoning import Reasoning, parse_reasoning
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
    from hermes.model.routing import RouteError, RouteProblem, RouteRequest, resolve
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
    from hermes.model.views import (
        CredentialState,
        Inventory,
        ProviderView,
        borrowed,
        inventory,
        models,
        turn_request,
    )
    from hermes.model.vision import supports_vision, tool_result_images
    from hermes.model.wire import Repaired, build_request, repair
    from hermes.model.wire.chat import canonical_arguments

_WHERE = {
    "SignInOptions": "hermes.model.credentials.signin",
    "SignedIn": "hermes.model.credentials.signin",
    "SignInAttempt": "hermes.model.credentials.signin:Attempt",
    "SignInProgress": "hermes.model.credentials.signin:Progress",
    "SignInState": "hermes.model.credentials.signin:State",
    "SignInFailure": "hermes.model.credentials.signin:Failure",
    "SignInTls": "hermes.model.credentials.login.flow:Tls",
    "SignInFlow": "hermes.model.credentials.signin:Flow",
    "SignInUI": "hermes.model.credentials.signin",
    "SignInWorking": "hermes.model.credentials.signin:Working",
    "AwaitingBrowser": "hermes.model.credentials.signin",
    "AwaitingAnswer": "hermes.model.credentials.signin",
    "Polling": "hermes.model.credentials.signin",
    "SignInDone": "hermes.model.credentials.signin:Done",
    "SignInDenied": "hermes.model.credentials.signin:Denied",
    "SignInExpired": "hermes.model.credentials.signin:Expired",
    "SignInFailed": "hermes.model.credentials.signin:Failed",
    "SignInCancelled": "hermes.model.credentials.signin:Cancelled",
    "SharedLogin": "hermes.model.credentials.signin",
    "RowId": "hermes.model.credentials.store",
    "row_id": "hermes.model.credentials.store",
    "plugin_flow": "hermes.model.credentials.signin",
    "begin_sign_in": "hermes.model.credentials.signin:begin",
    "sign_in": "hermes.model.credentials.signin",
    "failure_of": "hermes.model.credentials.signin",
    "sign_in_providers": "hermes.model.credentials.signin:providers",
    "SignInSources": "hermes.model.credentials.seed:Sources",
    "CALLER_STEPS": "hermes.model.errors",
    "Action": "hermes.model.errors",
    "ApiMode": "hermes.model.types",
    "AssistantTurn": "hermes.model.types",
    "AuthSnapshot": "hermes.model.credentials",
    "AuthStore": "hermes.model.credentials",
    "CacheTier": "hermes.model.cache_tier",
    "Caller": "hermes.model.recovery",
    "Cancel": "hermes.model.cancel",
    "Cancelled": "hermes.model.cancel",
    "Stop": "hermes.model.cancel",
    "StopIssuer": "hermes.model.cancel",
    "ChatRequest": "hermes.model.types",
    "Classified": "hermes.model.errors",
    "Credential": "hermes.model.credentials",
    "CredentialState": "hermes.model.views",
    "Delta": "hermes.model.types",
    "Dropped": "hermes.model.recovery",
    "FellBack": "hermes.model.recovery",
    "Finish": "hermes.model.types",
    "HttpRequest": "hermes.model.types",
    "Inventory": "hermes.model.views",
    "KeepAlive": "hermes.model.cache_tier",
    "ModelError": "hermes.model.errors",
    "Notice": "hermes.model.recovery",
    "Provider": "hermes.model.provider_table",
    "Catalog": "hermes.model.provider_table",
    "Transport": "hermes.model.provider_table",
    "catalog": "hermes.model.provider_table",
    "ProviderView": "hermes.model.views",
    "Purpose": "hermes.model.types",
    "Reason": "hermes.model.errors",
    "Reasoning": "hermes.model.reasoning",
    "ReasoningDelta": "hermes.model.types",
    "Rebuilt": "hermes.model.recovery",
    "Refreshed": "hermes.model.recovery",
    "Repaired": "hermes.model.wire",
    "Reshaped": "hermes.model.recovery",
    "Restored": "hermes.model.recovery",
    "RetryPolicy": "hermes.model.recovery",
    "Rotated": "hermes.model.recovery",
    "Route": "hermes.model.types",
    "RouteError": "hermes.model.routing",
    "RouteProblem": "hermes.model.routing",
    "RouteRequest": "hermes.model.routing",
    "Secret": "hermes.model.types",
    "TextDelta": "hermes.model.types",
    "Timeouts": "hermes.model.types",
    "ToolCall": "hermes.model.types",
    "Usage": "hermes.model.types",
    "Waiting": "hermes.model.recovery",
    "auxiliary_request": "hermes.model.fallback",
    "borrowed": "hermes.model.views",
    "build_request": "hermes.model.wire",
    "cached_windows": "hermes.model.context_probe",
    "canonical_arguments": "hermes.model.wire.chat",
    "classify": "hermes.model.errors",
    "complete": "hermes.model.client",
    "context_window": "hermes.model.metadata",
    "dropped_entries": "hermes.model.fallback",
    "fallback_chain": "hermes.model.fallback",
    "inventory": "hermes.model.views",
    "keepalive_delay": "hermes.model.cache_tier",
    "keepalive_request": "hermes.model.cache_tier",
    "marker_ttl": "hermes.model.cache_tier",
    "models": "hermes.model.views",
    "next_tier": "hermes.model.cache_tier",
    "parse_reasoning": "hermes.model.reasoning",
    "probe_context": "hermes.model.context_probe",
    "providers": "hermes.model.provider_table",
    "remember_window": "hermes.model.context_probe",
    "repair": "hermes.model.wire",
    "resolve": "hermes.model.routing",
    "supported_efforts": "hermes.model.efforts",
    "scoped_chain": "hermes.model.fallback",
    "start_tier": "hermes.model.cache_tier",
    "supports_vision": "hermes.model.vision",
    "tool_result_images": "hermes.model.vision",
    "touched": "hermes.model.cache_tier",
    "turn_request": "hermes.model.views",
}

__all__ = [
    "CALLER_STEPS",
    "Action",
    "ApiMode",
    "AssistantTurn",
    "AuthSnapshot",
    "AuthStore",
    "AwaitingAnswer",
    "AwaitingBrowser",
    "CacheTier",
    "Caller",
    "Cancel",
    "Cancelled",
    "Stop",
    "StopIssuer",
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
    "Polling",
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
    "RowId",
    "Secret",
    "SharedLogin",
    "SignInAttempt",
    "SignInCancelled",
    "SignInDenied",
    "SignInDone",
    "SignInExpired",
    "SignInFailed",
    "SignInFailure",
    "SignInFlow",
    "SignInOptions",
    "SignInProgress",
    "SignInSources",
    "SignInState",
    "SignInTls",
    "SignInUI",
    "SignInWorking",
    "SignedIn",
    "TextDelta",
    "Timeouts",
    "ToolCall",
    "Transport",
    "Usage",
    "Waiting",
    "auxiliary_request",
    "begin_sign_in",
    "borrowed",
    "build_request",
    "cached_windows",
    "canonical_arguments",
    "catalog",
    "classify",
    "complete",
    "context_window",
    "dropped_entries",
    "failure_of",
    "fallback_chain",
    "inventory",
    "keepalive_delay",
    "keepalive_request",
    "marker_ttl",
    "models",
    "next_tier",
    "parse_reasoning",
    "plugin_flow",
    "probe_context",
    "providers",
    "remember_window",
    "repair",
    "resolve",
    "row_id",
    "scoped_chain",
    "sign_in",
    "sign_in_providers",
    "start_tier",
    "supported_efforts",
    "supports_vision",
    "tool_result_images",
    "touched",
    "turn_request",
]


def __getattr__(name: str) -> object:
    module = _WHERE.get(name)
    if module is None:
        raise AttributeError(f"module 'hermes.model' has no attribute {name!r}")
    import importlib

    path, _, attr = module.partition(":")
    value = getattr(importlib.import_module(path), attr or name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(__all__)

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += [
    "auxiliary",
    "cache_tier",
    "cancel",
    "client",
    "context_probe",
    "credentials",
    "custom_endpoints",
    "errors",
    "fallback",
    "local",
    "metadata",
    "pixels",
    "profile_seed",
    "recovery",
    "repetition",
    "routing",
    "runtimes",
    "types",
    "views",
    "vision",
    "wire",
]
