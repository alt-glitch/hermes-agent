"""Give a new profile the model its launcher selected, without contacting a provider.

Only routing fields are expanded for lookup. The chosen entry is copied from the
raw config so URL and credential references bind to the new profile's environment.
"""

from collections.abc import Callable, Mapping
from pathlib import Path

from hermes.core import fs
from hermes.core.config import layers, schema
from hermes.core.config.store import ConfigStore
from hermes.core.endpoint import Endpoint
from hermes.core.home import Home
from hermes.core.profiles import clone
from hermes.core.profiles.ownership import marker
from hermes.model import custom_endpoints
from hermes.model.provider_table import catalog
from hermes.model.routing import NO_KEY, wire_model

_ROUTING = frozenset({"provider_key", "name", "api", "url", "base_url", "baseUrl", "enabled"})


def _route(entry: object, lookup: layers.Lookup) -> dict[str, object]:
    if not isinstance(entry, Mapping):
        return {}
    return {key: layers.expand(val, lookup) for key, val in entry.items() if key in _ROUTING}


def _aliases(raw: object, key: str, lookup: layers.Lookup) -> frozenset[str]:
    fields = _route(raw, lookup)
    key = key or str(fields.get("provider_key") or "")
    return custom_endpoints.aliases(str(fields.get("name") or key), key)


def _endpoint(source: Mapping[str, object], provider: str, lookup: layers.Lookup, *,
              inherit: bool = False) -> tuple[dict[str, object], frozenset[str]]:
    keyed = source.get("providers")
    listed = source.get("custom_providers")
    keyed = keyed if isinstance(keyed, dict) else {}
    listed = listed if isinstance(listed, list) else []
    view = {"providers": {k: _route(v, lookup) for k, v in keyed.items()},
            "custom_providers": [_route(v, lookup) for v in listed]}
    builtins = frozenset(catalog().providers)
    found = custom_endpoints.select(view, provider, builtins)
    if found:
        key, fields, _ = found
        raw = keyed[key] if isinstance(key, str) else listed[key]
        if inherit:
            # A clone keeps another profile's .env. Freeze selectors in the launch scope.
            raw = {**raw, **{k: v for k, v in fields.items() if k in ("name", "provider_key", "enabled")}}
        if isinstance(key, str):
            return {"providers": {key: raw}}, _aliases(raw, key, lookup)
        return {"custom_providers": [raw]}, _aliases(raw, "", lookup)
    # Built-in providers and a bare custom route can have exact-key tuning without an endpoint URL.
    name = custom_endpoints.slug(provider)
    if (name == "custom" or name in builtins) and name != "auto" and isinstance(keyed.get(provider), dict):
        return {"providers": {provider: keyed[provider]}}, frozenset()
    return {}, frozenset()


def _launch_lookup(home: Home, environ: Mapping[str, str]) -> layers.Lookup:
    if marker(home):
        return environ.get
    return {**environ, **ConfigStore(home.path).env().resolve(environ)}.get


def fresh(home: Home, source: Mapping[str, object], environ: Mapping[str, str]) -> dict[str, object]:
    seed = clone.seed_sections(source)
    model = seed.get("model")
    if isinstance(model, dict) and model.get("provider") and ("providers" in source or "custom_providers" in source):
        lookup = _launch_lookup(home, environ)
        provider = layers.expand(model["provider"], lookup)
        if isinstance(provider, str):
            selected, _ = _endpoint(source, provider, lookup)
            seed.update(selected)
    return seed


_CREDENTIALS = frozenset({"api_key", "apiKey", "key_env", "keyEnv", "api_key_env", "apiKeyEnv",
                          "key_cmd", "keyCmd", "headers", "extra_headers", "default_headers",
                          "extra_body", "extraHeaders", "defaultHeaders", "extraBody"})
_BOUND = _CREDENTIALS | {"api", "context_length"}


def _origin(address: str, lookup: layers.Lookup) -> tuple[str, str, int] | None:
    value = layers.expand(address, lookup)
    if not isinstance(value, str) or "{" in value:
        return None
    try:
        return Endpoint.parse(value).origin
    except ValueError:
        return None


def _bind_endpoint(selected: Mapping[str, object], provider: str, launch: layers.Lookup, local: layers.Lookup,
                   keys: Mapping[str, str]) -> str | None:
    """The launch URL may reference a different host in the clone's environment.

    Keep only a key provided by the clone itself. Pin that reference or the
    keyless value ahead of any account an inherited credential pool might lend.
    """
    found = custom_endpoints.select(selected, provider, frozenset(catalog().providers))
    if not found:
        return None
    _, entry, address = found
    origin = _origin(address, launch)
    if origin is not None and origin == _origin(address, local):
        return None
    # The selected entry is our own copy made when freezing the routing fields.
    assert isinstance(entry, dict)
    credential = entry.get("api_key")
    credential = credential if isinstance(credential, str) else ""
    reference = next(layers.refs(credential), None) if layers.is_reference(credential) else None
    pointer = entry.get("key_env") or entry.get("api_key_env")
    for field in _CREDENTIALS:
        entry.pop(field, None)
    if reference and keys.get(reference):
        entry["api_key"] = credential
        return credential
    if isinstance(pointer, str) and keys.get(pointer):
        entry["key_env"] = pointer
        return "${" + pointer + "}"
    return NO_KEY


def _same_route(current: object, new: object, lookup: layers.Lookup) -> bool:
    old_url, new_url = layers.expand(current, lookup), layers.expand(new, lookup)
    if not isinstance(old_url, str) or not isinstance(new_url, str):
        return False
    try:
        return Endpoint.parse(old_url) == Endpoint.parse(new_url)
    except ValueError:
        return False


def _merge(destination: dict[str, object], selected: dict[str, object], claims: frozenset[str],
           lookup: layers.Lookup) -> None:
    # The first matching name wins. Even a currently disabled entry could shadow the
    # inherited route when enabled again, including across the two config formats.
    providers = destination.get("providers")
    added = selected.get("providers")
    if isinstance(providers, dict) or added:
        merged = dict(added) if isinstance(added, dict) else {}
        if isinstance(providers, dict):
            for key, raw in providers.items():
                if key not in merged and not claims.intersection(_aliases(raw, str(key), lookup)):
                    merged[key] = raw
        destination["providers"] = merged
    listed = destination.get("custom_providers")
    added = selected.get("custom_providers")
    if isinstance(listed, list) or added:
        entries = list(added) if isinstance(added, list) else []
        if isinstance(listed, list):
            entries.extend(raw for raw in listed if not claims.intersection(_aliases(raw, "", lookup)))
        destination["custom_providers"] = entries


def build_clone(staging: Path, prepared: clone.Prepared, environ: Mapping[str, str],
                comments: Callable[[], str] | None = None) -> tuple[bool, bool]:
    """Fill a missing model after cloning. Return whether launch keys and model were inherited."""
    copied = clone.build(staging, prepared, comments=comments)
    source = layers.canonical_model(dict(prepared.launch_config)).get("model")
    if not isinstance(source, dict) or not source.get("provider") or not source.get("default"):
        return copied, False
    store = ConfigStore(staging)
    doc = store.document()
    target = layers.canonical_model(dict(doc.data))
    current = target.get("model")
    if isinstance(current, str) or (isinstance(current, dict) and current.get("provider") and current.get("default")):
        return copied, False

    lookup = _launch_lookup(prepared.request.launch, environ)
    provider = str(layers.expand(source["provider"], lookup))
    model = str(layers.expand(source["default"], lookup))
    selected, claims = _endpoint(prepared.launch_config, provider, lookup, inherit=True)
    row = catalog().providers.get(provider)
    if row and not claims:
        model = wire_model(row.models, model, provider)

    # Explicit copies may carry another backend's bytes but the host must not
    # resolve those assignments to choose a route or bind a credential.
    dotenv = store.env() if copied or not prepared.source_identity.owner else None
    local = {**environ, **dotenv.resolve(environ)}.get if dotenv is not None else environ.get
    existing = dict(current) if isinstance(current, dict) else {}
    if not _same_route(existing.get("base_url"), source.get("base_url"), local):
        for key in _BOUND:
            existing.pop(key, None)
    for key in ("base_url", "api_mode"):
        if key not in source:
            existing.pop(key, None)
    existing.update(default=model, provider=provider)
    existing.update({k: v for k, v in source.items() if k not in _BOUND and k not in ("default", "provider")})
    if claims:
        # Process-only aliases can resolve differently when this profile starts on its own.
        keys = dotenv.local_values() if dotenv is not None else {}
        key = _bind_endpoint(selected, provider, lookup, keys.get, {} if copied else keys)
        if key is not None:
            existing["api_key"] = key
    if not target:
        target["_config_version"] = schema.CONFIG_VERSION
    _merge(target, selected, claims, local)
    target["model"] = existing
    empty = not doc.text.strip()
    doc.replace(target)
    if empty and comments is not None:
        doc.append_comments(comments())
    fs.write_secret(staging / "config.yaml", doc.text)
    prepared.check_source()
    return copied, True
