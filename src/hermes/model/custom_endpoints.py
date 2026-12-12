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

from collections.abc import Mapping
from dataclasses import dataclass, field

from hermes.core.endpoint import ProviderId
from hermes.core.json import JsonMapping
from hermes.model.types import ApiMode

CUSTOM = "custom:"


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
    match = select(config, requested, builtins)
    if match is None:
        return None
    key, entry, url = match
    if isinstance(key, str):
        name = str(entry.get("name") or key)
        return _entry(name, url, entry, (CUSTOM + slug(key), CUSTOM + slug(name)), _text(entry.get("default_model")))
    name, legacy = _text(entry["name"]), _text(entry.get("provider_key"))
    return _entry(name, url, entry, ((CUSTOM + slug(legacy),) if legacy else ()) + (CUSTOM + slug(name),),
                  _text(entry.get("model")))


def select(config: Mapping[str, object], requested: str,
           builtins: frozenset[str]) -> tuple[str | int, Mapping[str, object], str] | None:
    """Return the providers key or legacy list index, matching entry and URL without reading credentials."""
    wanted = slug(requested)
    if not wanted or wanted == "auto":
        return None
    shadowed = _shadowed(wanted, builtins)
    providers = config.get("providers")
    for key, entry in (providers.items() if isinstance(providers, Mapping) else ()):
        if not isinstance(entry, Mapping):
            continue
        enabled = entry.get("enabled", True)
        if isinstance(enabled, str):
            enabled = enabled.strip().lower() not in {"false", "no", "off", "0"}
        if not enabled:
            continue
        hit = slug(str(key)) == wanted if shadowed else wanted in aliases(str(entry.get("name") or key), str(key))
        url = _text(entry.get("api") or entry.get("url") or entry.get("base_url") or entry.get("baseUrl"))
        if hit and url:
            return str(key), entry, url
    listed = config.get("custom_providers")
    if shadowed or not isinstance(listed, list):
        return None
    for index, entry in enumerate(listed):
        if not isinstance(entry, Mapping):
            continue
        name = entry.get("name")
        url = _text(entry.get("base_url") or entry.get("baseUrl") or entry.get("url") or entry.get("api"))
        if isinstance(name, str) and url and wanted in aliases(name, _text(entry.get("provider_key"))):
            return index, entry, url
    return None


def discover(base_url: str, key: str, mode: str, environ: Mapping[str, str], *,
             model: str = "") -> tuple[str, tuple[str, ...]]:
    """Check the typed base and its /v1 alternate. Only the supplied key goes to the server.
    A model list alone is insufficient when the selected generation route is missing.
    """
    import ipaddress

    import httpx

    from hermes.core import tls
    from hermes.core.endpoint import Endpoint
    from hermes.model.routing import RouteRequest, resolve

    endpoint = Endpoint.parse(base_url)
    if endpoint.scheme not in ("http", "https") or endpoint.userinfo or endpoint.query:
        raise ValueError("Use an HTTP or HTTPS base URL without credentials or query parameters.")
    if not key.isascii() or any(c.isspace() or not c.isprintable() for c in key):
        raise ValueError("The API key contains invalid characters.")
    try:
        address = ipaddress.ip_address(endpoint.host)
        local = address.is_private or address.is_link_local or address in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        local = endpoint.is_loopback or endpoint.host.endswith((".local", ".ts.net"))

    base = endpoint.url
    alternate = base[:-3] if base.lower().endswith("/v1") else base + "/v1"
    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    status = None
    with httpx.Client(timeout=8, trust_env=not local, verify=tls.context(environ), headers=headers) as client:
        for candidate in (base, alternate):
            try:
                reply = client.get(candidate + "/models")
            except httpx.HTTPError:
                continue
            if reply.is_success:
                break
            if status is None or reply.status_code in (401, 403) or status == 404:
                status = reply.status_code
        else:
            if status is None:
                raise ValueError("Could not reach the endpoint.")
            if status in (401, 403):
                raise ValueError("The endpoint rejected the API key.")
            raise ValueError(f"Model discovery returned HTTP {status}.")
        try:
            data = reply.json()
        except ValueError:
            raise ValueError("The endpoint returned a non-JSON response. Check the API base URL.") from None
        items = data.get("data") if isinstance(data, dict) else data
        ids = [entry.get("id") if isinstance(entry, dict) else entry
               for entry in (items if isinstance(items, list) else [])]
        models = tuple(dict.fromkeys(name.strip() for name in ids if isinstance(name, str) and name.strip()))
        if not models:
            raise ValueError("The endpoint advertised no models.")
        model = model.strip() or models[0]
        selected = ApiMode(mode) if mode else resolve(
            RouteRequest(provider="custom", model=model, base_url=candidate), {}).api_mode
        route = {ApiMode.CHAT: "/chat/completions", ApiMode.RESPONSES: "/responses",
                 ApiMode.ANTHROPIC: "/messages"}.get(selected)
        if route:
            payload = ({"model": model, "input": "hi", "max_output_tokens": 16} if selected is ApiMode.RESPONSES else
                       {"model": model, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1})
            extra = {}
            if selected is ApiMode.ANTHROPIC:
                extra = {"anthropic-version": "2023-06-01"}
                if key:
                    extra["x-api-key"] = key
            try:
                with client.stream("POST", candidate + route, json=payload, headers=extra) as response:
                    if response.status_code in (404, 405, 501):
                        raise ValueError(f"POST {route} returned HTTP {response.status_code}. Check the API mode.")
            except httpx.HTTPError:
                pass  # Network failure during model loading is inconclusive.
        return candidate, models
