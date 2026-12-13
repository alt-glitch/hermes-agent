"""Which model a child talks to: `delegation.model` / `provider` / `base_url` / `api_key`, its
reasoning level and its fallback chain, resolved once per call by `hermes.model`'s resolver.

`main`'s three branches: `base_url` set is a direct endpoint (no `api_key` means the parent's key; a
named provider without a key resolves its own key for that URL); `provider` set is the provider's
own route (its endpoint, its key); neither inherits the parent's route, `delegation.model` changing
only the model. A child pinned by any of the three never borrows the parent's fallback chain unless
`delegation.fallback_providers` declares its own; an unpinned child inherits it.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from hermes.agent.delegation.texts import text
from hermes.core.config.store import Config
from hermes.model import (
    AuthStore,
    Catalog,
    Reasoning,
    Route,
    RouteError,
    RouteRequest,
    fallback_chain,
    parse_reasoning,
    resolve,
    scoped_chain,
)

_UNNAMED = ("", "custom", "auto")


@dataclass(frozen=True, slots=True)
class ChildRoute:
    route: Route | None                # None: the child resolves the parent's route from config
    model: str | None                  # `delegation.model` (inherit: the child's model override)
    reasoning: Reasoning | None        # None: the parent's level
    chain: tuple[RouteRequest, ...]


class Unroutable(Exception):
    """The configured child route cannot be resolved; the message is the model-facing error."""


def section(config: Config) -> Mapping[str, Any]:
    """config.yaml's `delegation` section ({} when it is missing or not a mapping)."""
    value = config.get("delegation")
    return value if isinstance(value, dict) else {}


def _value(section: Mapping[str, Any], key: str) -> str:
    return str(section.get(key) or "").strip()


def child_route(section: Mapping[str, Any], parent: Route, config: Mapping[str, Any], environ: Mapping[str, str],
                home: Any, table: Catalog | None = None) -> ChildRoute:
    """*table*: the parent's provider table (with its plugins' providers). Raises `Unroutable`."""
    model, provider = _value(section, "model"), _value(section, "provider")
    base_url, api_key = _value(section, "base_url"), _value(section, "api_key")
    reasoning = parse_reasoning(section.get("reasoning_effort"))
    pinned = bool(provider or base_url or model)
    chain = scoped_chain(fallback_chain(config, environ), section.get("fallback_providers"), pinned=pinned,
                         environ=environ)
    if not (provider or base_url):
        return ChildRoute(None, model or None, reasoning, chain)
    wanted = model or parent.model
    level = reasoning if reasoning is not None else parent.reasoning
    auth = AuthStore.at(home.path).read()
    if base_url and (provider.lower() in _UNNAMED or api_key):
        request = RouteRequest(provider="custom", model=wanted, base_url=base_url,
                               api_key=api_key or parent.api_key.reveal(), reasoning=level)
        return ChildRoute(_resolved(request, environ, auth, provider, table), model or None, reasoning, chain)
    request = RouteRequest(provider=provider, model=wanted, base_url=base_url, reasoning=level)
    route = _resolved(request, environ, auth, provider, table)
    if not route.api_key and route.quirks.transport is None:  # a plugin's transport signs in its own way
        hint = text("routing", "endpoint_hint").format(url=base_url) if base_url else ""
        raise Unroutable(text("routing", "no_key").format(provider=provider, hint=hint))
    return ChildRoute(route, model or None, reasoning, chain)


def _resolved(request: RouteRequest, environ: Mapping[str, str], auth: Any, provider: str,
              table: Catalog | None) -> Route:
    try:
        return resolve(request, environ, auth=auth, table=table)
    except RouteError as error:
        raise Unroutable(text("routing", "unresolved").format(provider=provider or "custom", error=error)) from None
