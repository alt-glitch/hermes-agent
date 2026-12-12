"""Give a new profile the model its launcher selected, without contacting a provider.

Only routing fields are expanded for lookup. The chosen entry is copied from the
raw config so URL and credential references bind to the new profile's environment.
"""

from collections.abc import Mapping

from hermes.core.config import layers
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.core.profiles import clone
from hermes.model import custom_endpoints
from hermes.model.provider_table import catalog

_ROUTING = frozenset({"provider_key", "name", "api", "url", "base_url", "baseUrl", "enabled"})


def _route(entry: object, lookup: layers.Lookup) -> dict[str, object]:
    if not isinstance(entry, Mapping):
        return {}
    return {key: layers.expand(val, lookup) for key, val in entry.items() if key in _ROUTING}


def _endpoint(source: Mapping[str, object], provider: str, lookup: layers.Lookup) -> dict[str, object]:
    keyed = source.get("providers")
    listed = source.get("custom_providers")
    keyed = keyed if isinstance(keyed, dict) else {}
    listed = listed if isinstance(listed, list) else []
    view = {"providers": {k: _route(v, lookup) for k, v in keyed.items()},
            "custom_providers": [_route(v, lookup) for v in listed]}
    builtins = frozenset(catalog().providers)
    found = custom_endpoints.select(view, provider, builtins)
    if found:
        key = found[0]
        return {"providers": {key: keyed[key]}} if isinstance(key, str) else {"custom_providers": [listed[key]]}
    # Built-in providers and a bare custom route can have exact-key tuning without an endpoint URL.
    name = custom_endpoints.slug(provider)
    if (name == "custom" or name in builtins) and name != "auto" and isinstance(keyed.get(provider), dict):
        return {"providers": {provider: keyed[provider]}}
    return {}


def fresh(home: Home, source: Mapping[str, object], environ: Mapping[str, str]) -> dict[str, object]:
    seed = clone.seed_sections(source)
    model = seed.get("model")
    if isinstance(model, dict) and model.get("provider") and ("providers" in source or "custom_providers" in source):
        lookup = {**environ, **ConfigStore(home.path).env().resolve(environ)}.get
        provider = layers.expand(model["provider"], lookup)
        if isinstance(provider, str):
            seed.update(_endpoint(source, provider, lookup))
    return seed
