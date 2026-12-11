"""Endpoints a user names in config: `providers.<key>` (v12) and the legacy `custom_providers:` list.

A user picks one by its key or name (`model.provider: custom:<key>`, as `main`'s picker writes it, or
the bare key), in the model section, a fallback entry, `delegation` or a side task. Each is one
OpenAI-compatible (or declared-wire) endpoint with its own credential; it resolves as `custom` at the
entry's URL. `main`'s rules (`hermes_cli/runtime_provider_custom.py`): `providers:` first (an entry
switched off with `enabled: false` or without a URL is not an endpoint), then the legacy list; a bare
name that IS a built-in provider's id means the user's `providers:` entry under exactly that key and
never a legacy entry (a tuning block without a URL keeps the built-in), while a name that is only an
alias of a built-in (`nemotron`, `kimi`) is the user's entry.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from hermes.core.endpoint import ProviderId
from hermes.core.json import JsonMapping
from hermes.model.types import ApiMode

CUSTOM = "custom:"
TRUE_OFF = (False, "false", "False", "no", "off", 0, "0")


@dataclass(frozen=True, slots=True)
class NamedEndpoint:
    """One named endpoint as config declares it. `pools`: the `auth.json` pools that hold its keys
    (`hermes auth add <key>`), in the order `main` tries them."""

    name: str
    base_url: str
    api_key: str = field(default="", repr=False)
    key_env: str = ""
    declares_key: bool = False
    wire: ApiMode | None = None
    model: str = ""
    body: JsonMapping = field(default_factory=dict)
    headers: tuple[tuple[str, str], ...] = ()
    pools: tuple[str, ...] = ()


def slug(value: str) -> str:
    return value.strip().lower().replace(" ", "-")


def aliases(name: str, key: str = "") -> frozenset[str]:
    """Every spelling `main` accepts for one entry (`custom_provider_aliases`)."""
    found: set[str] = set()
    for value in (name, key):
        raw = str(value or "").strip().lower()
        if not raw:
            continue
        normal = raw.replace(" ", "-")
        found |= {raw, normal, normal if normal.startswith(CUSTOM) else CUSTOM + normal}
        if normal.startswith(CUSTOM) and (suffix := normal.split(":", 1)[1]):
            found |= {suffix, CUSTOM + normal}
    return frozenset(found)


def _wire(raw: object) -> ApiMode | None:
    try:
        return ApiMode(str(raw).strip().lower()) if raw else None
    except ValueError:
        return None


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _headers(raw: object) -> tuple[tuple[str, str], ...]:
    pairs = raw.items() if isinstance(raw, Mapping) else ()
    return tuple((str(k).strip(), str(v)) for k, v in pairs if str(k).strip() and v is not None)


def _entry(name: str, url: str, entry: Mapping[str, object], pools: tuple[str, ...], model: str) -> NamedEndpoint:
    key_env = _text(entry.get("key_env") or entry.get("api_key_env"))
    body = entry.get("extra_body")
    return NamedEndpoint(
        name=name, base_url=url.strip().rstrip("/"), api_key=_text(entry.get("api_key")), key_env=key_env,
        declares_key=bool(key_env or _text(entry.get("api_key")) or _text(entry.get("key_cmd"))),
        wire=_wire(entry.get("api_mode") or entry.get("transport")), model=model,
        body=dict(body) if isinstance(body, Mapping) else {}, headers=_headers(entry.get("extra_headers")),
        pools=tuple(dict.fromkeys(pools)))


def _shadowed(name: str, builtins: frozenset[str]) -> bool:
    """The name is a built-in provider's own id (not merely one of its aliases)."""
    if name == "custom" or name.startswith(CUSTOM):
        return False
    try:
        return str(ProviderId.parse(name)) == name and name in builtins
    except ValueError:
        return False


def find(config: Mapping[str, object], requested: str, builtins: frozenset[str]) -> NamedEndpoint | None:
    """The entry *requested* names, or None (then it is a built-in, or unknown)."""
    wanted = slug(requested)
    if not wanted or wanted in ("auto", "custom"):
        return None
    shadowed = _shadowed(wanted, builtins)
    providers = config.get("providers")
    for key, entry in (providers.items() if isinstance(providers, Mapping) else ()):
        if not isinstance(entry, Mapping) or entry.get("enabled", True) in TRUE_OFF:
            continue
        hit = slug(str(key)) == wanted if shadowed else wanted in aliases(str(entry.get("name") or key), str(key))
        url = _text(entry.get("api") or entry.get("url") or entry.get("base_url"))
        if hit and url:
            name = str(entry.get("name") or key)
            return _entry(name, url, entry, (CUSTOM + slug(str(key)), CUSTOM + slug(name)),
                          _text(entry.get("default_model")))
    listed = config.get("custom_providers")
    if shadowed or not isinstance(listed, list):
        return None
    for entry in listed:
        name, url = (entry.get("name"), entry.get("base_url")) if isinstance(entry, Mapping) else (None, None)
        if isinstance(name, str) and isinstance(url, str) and wanted in aliases(name, _text(entry.get("provider_key"))):
            key = _text(entry.get("provider_key"))
            return _entry(name.strip(), url, entry, ((CUSTOM + slug(key),) if key else ()) + (CUSTOM + slug(name),),
                          _text(entry.get("model")))
    return None
