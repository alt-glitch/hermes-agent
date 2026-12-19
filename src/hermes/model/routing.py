"""`resolve(request, environ) -> Route`: the one resolver, for the main model, auxiliary tasks, fallback
entries and subagents alike. Each caller states what it asks for as a `RouteRequest`
(`RouteRequest.from_section` reads a config section of the usual shape); the provider table does
the rest. Nothing here touches the network.
"""

import dataclasses
import enum
import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any

from hermes.core import home, units
from hermes.core.endpoint import Endpoint, ProviderId
from hermes.model.credentials import AuthSnapshot, Binding, RowStatus, credential_for
from hermes.model.credentials.login import xai
from hermes.model.custom_endpoints import NamedEndpoint
from hermes.model.custom_endpoints import find as find_named
from hermes.model.errors import ModelError
from hermes.model.local.server import LLAMACPP_ALIASES, Runtime
from hermes.model.provider_table import Catalog, Provider, catalog
from hermes.model.reasoning import Reasoning, parse_reasoning
from hermes.model.types import ENTRA_SCOPE, ApiMode, Minted, Purpose, Route, Secret, Timeouts

NO_KEY = "no-key-required"
USER_AGENT = "HermesAgent"
OPENAI_API = "https://api.openai.com/v1"   # `provider: openai` with no URL of its own (`_direct_openai`)


class RouteProblem(enum.Enum):
    UNSUPPORTED = "unsupported"        # no row for this provider
    MISSING = "missing"                # the config lacks a value the provider needs
    INVALID = "invalid"                # a value the config gives cannot be used (a base_url that is no URL)


class RouteError(Exception):
    """Why a request does not resolve; `provider` names the provider asked for when that is the cause."""

    def __init__(self, problem: RouteProblem, message: str, *, provider: str = "", safe: bool = False) -> None:
        super().__init__(message)
        self.problem = problem
        self.provider = provider
        self.safe = safe   # the message names no value from the config: it may be shown as it is

    def guidance(self) -> str:
        """Safe to show before a chat opens. A malformed base URL may include credentials."""
        if self.safe:
            return str(self)
        return "The selected model is unavailable. Check the provider and endpoint in the profile settings."


@dataclass(frozen=True, slots=True)
class RouteRequest:
    """What a caller asks for. `provider` "" means an endpoint known only by its URL; "auto" picks
    from the configured endpoint and the keys present. `reasoning` None is "unset"."""

    provider: str = "auto"
    model: str = ""
    base_url: str = ""
    api_key: str = ""
    reasoning: Reasoning | None = None
    purpose: Purpose | str = Purpose.MAIN
    task: str | None = None
    config: Mapping[str, object] = field(default_factory=dict)
    client_version: str = "0.0.0"
    local_runtime: bool = False        # the endpoint is the llama-server Hermes manages
    headers: tuple[tuple[str, str], ...] = ()   # the user's own (`model.default_headers`, `extra_headers`)

    @classmethod
    def from_section(cls, section: Any, agent_section: Mapping[str, object] | None = None, **overrides: Any
                     ) -> RouteRequest:
        """Config `model` (a string names the model alone) or any section of the same shape
        (`auxiliary.<task>`, a fallback entry, `delegation`); the level comes from the section's own
        `reasoning_effort`, else `agent.reasoning_effort`."""
        values = section if isinstance(section, Mapping) else {"default": section}
        raw = values.get("reasoning_effort")
        if raw is None and agent_section is not None:
            raw = agent_section.get("reasoning_effort")
        fields: dict[str, Any] = {
            "provider": str(values.get("provider") or "auto"),
            "model": str(values.get("default") or values.get("model") or "").strip(),
            "base_url": str(values.get("base_url") or "").strip(),
            "api_key": str(values.get("api_key") or "").strip(),
            "reasoning": parse_reasoning(raw),
            "headers": _user_headers(values),
        }
        return cls(**{**fields, **overrides})


def _user_headers(section: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    """`default_headers`, then its alias `extra_headers` over it (the user's win over the provider's)."""
    merged: dict[str, tuple[str, str]] = {}
    for key in ("default_headers", "extra_headers"):
        value = section.get(key)
        for name, text in (value.items() if isinstance(value, Mapping) else ()):
            if str(name).strip() and text is not None:
                merged[str(name).strip().lower()] = (str(name).strip(), str(text))
    return tuple(merged.values())


def resolve(request: RouteRequest, environ: Mapping[str, str], *, table: Catalog | None = None,
            auth: AuthSnapshot | None = None) -> Route:
    """The route for *request*; `environ` is the process environment with the home's `.env` applied,
    `auth` the home's `auth.json` as read (pooled keys, logins). Raises `RouteError` before any request
    when the provider is unknown or underspecified."""
    table = table or catalog()
    request = _managed_local(request)
    # A URL on the bare custom route is an explicit destination. A provider
    # whose name happens to be "custom" must not redirect that request.
    direct = request.provider.strip().lower() == "custom" and bool(request.base_url)
    named = None if direct else find_named(request.config, request.provider, frozenset(table.providers))
    if named is not None:
        request, named = _as_custom(request, named, environ, auth)
    else:
        request = _direct_openai(request, environ)
    row, base_url = _provider(request, environ, table, auth)
    if not base_url:
        raise RouteError(RouteProblem.MISSING, f"provider {row.id!r} needs model.base_url")
    try:
        endpoint = Endpoint.parse(base_url)
    except ValueError as error:
        raise RouteError(RouteProblem.INVALID, f"base_url {base_url!r}: {error}") from error
    if not row.id:
        row = table.endpoint_for(endpoint.host) or Provider(id="", wire=ApiMode.CHAT)
    found = None
    if auth is not None and row.id not in ("", "custom") and not request.api_key:
        found = credential_for(auth, row.id, endpoint, environ, table=table,
                               model=wire_model(row.models, request.model, row.id))
        if (row.id == "nous" and not found and not request.base_url and not request.headers
                and not environ.get("NOUS_INFERENCE_BASE_URL") and auth.provider_state("nous")):
            from hermes.model.credentials import welcome

            if found := welcome.credential(auth, request.config):
                endpoint = welcome.ENDPOINT
                request = dataclasses.replace(request, model=welcome.MODEL)
    if not request.model:
        raise RouteError(RouteProblem.MISSING, f"provider {row.id or endpoint.host!r} needs model.default")
    model = wire_model(row.models, request.model, row.id)
    quirks = row.for_model(model)
    if named is not None:
        quirks = dataclasses.replace(quirks, body={**quirks.body, **named.body}, wire=named.wire or quirks.wire,
                                     rule_wire=named.wire is not None or quirks.rule_wire)
    quirks = dataclasses.replace(quirks, wire=_wire(quirks, endpoint, model))
    if (quirks.prepare_messages is not None
            and not quirks.prepare_messages.accepts(request.provider, quirks.wire, endpoint)):
        raise RouteError(RouteProblem.INVALID, "Select this chat provider and its declared endpoint explicitly.")
    purpose = Purpose(request.purpose)
    reasoning = request.reasoning
    if reasoning is None and purpose is Purpose.AUXILIARY and request.task:
        reasoning = parse_reasoning(_section(request.config, "auxiliary", request.task).get("reasoning_effort"))
    if reasoning is None and purpose is Purpose.MAIN and quirks.default_effort:
        reasoning = Reasoning(True, quirks.default_effort)
    user_agent = f"{USER_AGENT}/{request.client_version}"
    own = {name.lower() for name, _ in request.headers}
    headers = tuple((name, value.replace("{user_agent}", user_agent)) for name, value in quirks.headers.items()
                    if name.lower() not in own) + request.headers
    if endpoint.host == "openrouter.ai":
        headers += response_cache_headers(_section(request.config, "openrouter"), environ)
    # xAI's Grok Build proxy refuses a client without its headers (`main` de18c4b415); the user's own win.
    taken = {name.lower() for name, _ in headers}
    headers += tuple((name, value) for name, value in xai.grok_build_headers(endpoint.url).items()
                     if name.lower() not in taken)
    if row.id == "bedrock" and purpose is Purpose.MAIN:  # main's side tasks on Bedrock send none
        quirks, headers = _guardrail(quirks, headers, request.config)
    local = is_local(endpoint)
    key = request.api_key or (found.secret.reveal() if found else "")
    minted = None if request.api_key else _minted(row, request)
    if minted is not None:
        quirks, key = dataclasses.replace(quirks, mint=minted), ""   # the token is minted per request
    elif not key and (auth is None or _own_endpoint(row, endpoint)):
        # credential_for already checked the provider's own environment variables. A second
        # lookup here would resurrect a removed or throttled key, bypassing its pool row.
        key = _env_key(row, endpoint, environ, checked=auth is not None)
    return Route(provider=row.id, model=model, endpoint=endpoint, api_mode=quirks.wire, api_key=Secret(key),
                 named_provider=named.pools[0] if named else "",
                 credential=None if request.api_key else found, reasoning=reasoning,
                 quirks=quirks, purpose=purpose, task=request.task or "", headers=headers,
                 timeouts=Timeouts(read=units.seconds(1800.0 if local else 120.0)),
                 client_version=request.client_version,
                 local_runtime=request.local_runtime)


def _minted(row: Provider, request: RouteRequest) -> Minted | None:
    """Vertex always; Azure Foundry with `model.auth_mode: entra_id` (keyless Microsoft Entra ID, scope
    `model.entra.scope`, else Foundry's inference scope), `main`'s `_resolve_azure_foundry_runtime`."""
    if row.auth == "vertex":
        return Minted("vertex", _vertex().token)
    section = _section(request.config, "model")
    if row.id != "azure-foundry" or str(section.get("auth_mode") or "").strip().lower() != "entra_id":
        return None
    try:
        from hermes.model import azure_entra  # azure-identity loads only for such a route
    except ImportError as error:
        raise RouteError(RouteProblem.MISSING, "The 'azure-identity' package is required for Azure AI Foundry "
                         "Entra ID authentication. Run: pip install 'hermes-agent[azure-identity]'",
                         provider=row.id, safe=True) from error
    entra = section.get("entra")
    scope = str(entra.get("scope") or "").strip() if isinstance(entra, Mapping) else ""
    return Minted("entra_id", azure_entra.token, scope or ENTRA_SCOPE)


def _vertex() -> ModuleType:
    try:
        from hermes.model import vertex_auth  # google-auth loads only for a Vertex route
    except ImportError as error:
        raise RouteError(RouteProblem.MISSING, "Vertex AI needs the vertex extra (google-auth is not installed): "
                         "pip install 'hermes-agent[vertex]'", provider="vertex", safe=True) from error
    return vertex_auth


def _as_custom(request: RouteRequest, named: NamedEndpoint, environ: Mapping[str, str],
               auth: AuthSnapshot | None) -> tuple[RouteRequest, NamedEndpoint | None]:
    """A named endpoint as the `custom` request it stands for. Its key, in `main`'s order: one given
    with the request, a row of the entry's own pool, its `api_key`, its `key_env` variable; an entry
    that declares a credential which resolves to nothing sends the keyless placeholder, never a key
    the environment holds for that host (another account's)."""
    from hermes.model.credentials.pool import serves
    from hermes.model.credentials.singletons import usable_secret

    try:
        origin = Endpoint.parse(named.base_url).origin
        target = Endpoint.parse(request.base_url or named.base_url)
    except ValueError as error:
        raise RouteError(RouteProblem.INVALID, str(error)) from error
    binding = Binding(frozenset({origin}))
    rows = (row for pool in named.pools for row in (auth.rows(pool) if auth is not None else ())
            if row.status is not RowStatus.DEAD and serves(row, target, binding))
    pooled = next((row.secret.reveal() for row in rows if usable_secret(row.secret.reveal())), "")
    candidates = [request.api_key, pooled]
    headers = request.headers
    if target.origin == origin:
        candidates.extend((named.api_key, environ.get(named.key_env, "") if named.key_env else ""))
        own = {name.lower() for name, _ in headers}
        headers = tuple(h for h in named.headers if h[0].lower() not in own) + headers
    key = next((c.strip() for c in candidates if usable_secret(c)), "") or (NO_KEY if named.declares_key else "")
    routed = dataclasses.replace(request, provider="custom", base_url=request.base_url or named.base_url, api_key=key,
                                 model=request.model or named.model, headers=headers)
    # Extra request fields can contain credentials just like the endpoint's headers.
    return routed, named if target.origin == origin else None


def _direct_openai(request: RouteRequest, environ: Mapping[str, str]) -> RouteRequest:
    """`provider: openai` (`main` #116055, `expand_direct_api_alias`): the custom route at the user's OpenAI
    endpoint: a URL of the request's own (a fallback or auxiliary entry's), else `OPENAI_BASE_URL` (a proxy the
    key was issued for), else api.openai.com. `model.base_url` is not one: `main` passes only an explicit URL
    on, so its main model goes to OpenAI with the OpenAI key. A `providers.openai` entry is a named endpoint
    and was taken before this."""
    if request.provider.strip().casefold() != "openai":
        return request
    own = request.base_url.strip()
    if own and own == str(_section(request.config, "model").get("base_url") or "").strip():
        own = ""
    base = own or environ.get("OPENAI_BASE_URL", "").strip().rstrip("/") or OPENAI_API
    return dataclasses.replace(request, provider="custom", base_url=base)


def _managed_local(request: RouteRequest) -> RouteRequest:
    """`provider: llamacpp` with no URL is the llama-server Hermes manages, found through its `server.json`
    (`main`'s `local_runtime/endpoint.py`); with none running the request is left as it is."""
    if request.base_url or request.provider.strip().lower() not in LLAMACPP_ALIASES:
        return request
    managed = Runtime(home.current().root).live()
    if managed is None:
        return request
    return dataclasses.replace(request, base_url=managed.base_url, api_key=managed.api_key, local_runtime=True)


def _provider(request: RouteRequest, environ: Mapping[str, str], table: Catalog,
              auth: AuthSnapshot | None) -> tuple[Provider, str]:
    name = request.provider.strip()
    if not name:
        return Provider(id="", wire=ApiMode.CHAT), request.base_url
    provider = table.canonical(str(ProviderId.parse(name)))
    if provider == "auto":
        provider = "custom" if request.base_url else _auto(environ, table, auth, request.config)
    row = table.providers.get(provider)
    if row is None:
        raise RouteError(RouteProblem.UNSUPPORTED, f"provider {provider!r} is not served by this build",
                         provider=provider)
    if row.transport is not None and not row.base_url_env:  # code: `main` stored `process://<id>` as its base_url
        return row, row.base_url
    base_url = request.base_url or (environ.get(row.base_url_env, "").strip() if row.base_url_env else "") \
        or row.base_url
    if not base_url and row.auth == "vertex":   # the project's and region's, from its credentials (no token yet)
        try:
            base_url = _vertex().endpoint_url(environ, request.config)
        except ModelError as error:
            raise RouteError(RouteProblem.MISSING, str(error), provider=provider, safe=True) from None
    if not base_url and provider == "custom" and Purpose(request.purpose) is Purpose.AUXILIARY:
        main = _section(request.config, "model")
        if str(main.get("provider") or "").strip() in ("custom", ""):
            base_url = str(main.get("base_url") or "").strip()  # a side task follows the main custom endpoint
    return row, base_url


def _guardrail(quirks: Provider, headers: tuple[tuple[str, str], ...], config: Mapping[str, object]
               ) -> tuple[Provider, tuple[tuple[str, str], ...]]:
    """`bedrock.guardrail`: a `guardrailConfig` body field on Converse, headers on Claude's Messages."""
    from hermes.model.wire.bedrock import guardrail_config, guardrail_headers

    if quirks.wire is ApiMode.ANTHROPIC:
        return quirks, headers + guardrail_headers(config)
    guard = guardrail_config(config)
    return (dataclasses.replace(quirks, body={**quirks.body, "guardrailConfig": guard}) if guard else quirks), headers


def response_cache_headers(section: Mapping[str, object], environ: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    """OpenRouter's response cache (identical requests answered free), on by default: config
    `openrouter.response_cache` / `response_cache_ttl` (1-86400 s), overridden by
    `HERMES_OPENROUTER_CACHE` / `HERMES_OPENROUTER_CACHE_TTL`."""
    flag = environ.get("HERMES_OPENROUTER_CACHE", "").strip().lower()
    if not (flag in ("1", "true", "yes", "on") if flag else section.get("response_cache", True)):
        return ()
    headers = [("X-OpenRouter-Cache", "true")]
    env_ttl = environ.get("HERMES_OPENROUTER_CACHE_TTL", "").strip()
    ttl: Any = int(env_ttl) if env_ttl.isdigit() else None if env_ttl else section.get("response_cache_ttl", 300)
    if isinstance(ttl, int | float) and not isinstance(ttl, bool) and 1 <= ttl <= 86400:
        headers.append(("X-OpenRouter-Cache-TTL", str(int(ttl))))
    return tuple(headers)


def _section(config: Mapping[str, object], *path: str) -> Mapping[str, object]:
    for key in path:
        value = config.get(key) if isinstance(config, Mapping) else None
        config = value if isinstance(value, Mapping) else {}
    return config


_RESPONSES_HOSTS = ("api.x.ai", "cli-chat-proxy.grok.com", "api.meta.ai", "api.router.com")


def _wire(quirks: Provider, endpoint: Endpoint, model: str) -> ApiMode:
    """A wire a model rule names, else the one the endpoint mandates, else the provider's own (its
    Anthropic wire only on its own endpoint: another path of the same vendor is OpenAI-compatible)."""
    host, path = endpoint.host, endpoint.path.lower()
    if host == "api.actual.inc" or quirks.id == "actual":
        return ApiMode.CHAT
    if quirks.rule_wire:
        return quirks.wire
    if quirks.wire is ApiMode.GEMINI and not _native_gemini(endpoint):
        return ApiMode.CHAT  # AI Studio's `/openai` surface and proxies speak chat completions
    if (host == "api.kimi.com" and "/coding" in path) or host == "api.anthropic.com" or path.endswith(
            ("/anthropic", "/anthropic/v1")):
        return ApiMode.ANTHROPIC
    if host == "api.openai.com" or host.endswith(".api.openai.com") or host in _RESPONSES_HOSTS:
        return ApiMode.RESPONSES
    if host.startswith("bedrock-runtime.") and _host_matches(endpoint, "amazonaws.com"):
        return ApiMode.BEDROCK
    if quirks.id and quirks.wire is ApiMode.ANTHROPIC and not _own_endpoint(quirks, endpoint):
        return ApiMode.CHAT
    if not quirks.id and quirks.wire is ApiMode.CHAT and not host.endswith(".openai.azure.com") \
            and model.lower().rsplit("/", 1)[-1].startswith("gpt-5"):
        return ApiMode.RESPONSES  # GPT-5 refuses chat completions; a named provider decides for itself
    return quirks.wire


def _native_gemini(endpoint: Endpoint) -> bool:
    """AI Studio off its `/openai` path, or a Vertex express base (the OAuth `/endpoints/` one is not)."""
    path = endpoint.path.rstrip("/").lower()
    if endpoint.host == "generativelanguage.googleapis.com":
        return not path.endswith("/openai")
    return endpoint.host == "aiplatform.googleapis.com" and "/endpoints/" not in path


def _own_endpoint(quirks: Provider, endpoint: Endpoint) -> bool:
    """The provider's default host, on its default path (or none, or a deeper one)."""
    try:
        default = Endpoint.parse(quirks.base_url)
    except ValueError:
        return True
    base = default.path.removesuffix("/v1")
    if not base:
        return True
    if not _host_matches(endpoint, default.host):
        return False
    return endpoint.path in ("", base) or endpoint.path.startswith(base + "/")


def _default_credential(auth: AuthSnapshot, environ: Mapping[str, str], provider: str, table: Catalog | None) -> bool:
    table = table or catalog()
    row = table.providers.get(provider)
    if not row:
        return False
    try:
        endpoint = Endpoint.parse(row.base_url)
    except ValueError:
        return False
    return credential_for(auth, row.id, endpoint, environ, table=table) is not None


def openrouter_pool_available(auth: AuthSnapshot, environ: Mapping[str, str], *, table: Catalog | None = None) -> bool:
    """An `auth add openrouter` key can be the only credential, with no key variable or provider pin."""
    return bool(auth.rows("openrouter")) and _default_credential(auth, environ, "openrouter", table)


def active_login(auth: AuthSnapshot, environ: Mapping[str, str], *, table: Catalog | None = None) -> str | None:
    """An old guest marked active still needs the welcome check. A separate paid key remains usable."""
    active = auth.active_provider
    if active != "nous" or (auth.provider_state(active) or {}).get("auth_method") != "anonymous":
        return active
    return active if _default_credential(auth, environ, active, table) else None


def _auto(environ: Mapping[str, str], table: Catalog, auth: AuthSnapshot | None,
          config: Mapping[str, object]) -> str:
    """No provider named: OpenRouter when its key is set or pooled, else the first provider whose key is, else the
    login `auth.json` marks active (a stale login never overrides a key the user exported)."""
    if environ.get("OPENROUTER_API_KEY", "").strip() or (
            (router := table.providers.get("openrouter")) is not None and _shaped_key(router, environ)):
        return "openrouter"
    if auth is not None and openrouter_pool_available(auth, environ, table=table):
        return "openrouter"
    for row in table.providers.values():
        if row.prepare_messages is None and row.auth == "api_key" and any(
                environ.get(name, "").strip() for name in row.keys):
            return row.id
    if (auth is not None and (active := active_login(auth, environ, table=table)) and active in table.providers
            and table.providers[active].prepare_messages is None):
        return active
    if auth is not None and auth.provider_state("nous") and "nous" in table.providers:
        from hermes.model.credentials import welcome

        if welcome.credential(auth, config) is not None:
            return "nous"
    raise RouteError(RouteProblem.MISSING, "no provider is configured: run `hermes model`")


def fallback_ready(route: Route) -> bool:
    """Use the same credential decision for a provider switch and its preflight diagnostic.

    OAuth-only providers have no API-key variables, but still need a login. Explicit custom
    endpoints can serve keyless requests. AWS and plugin transports manage their own auth.
    """
    return (bool(route.api_key) or route.local_runtime or is_local(route.endpoint)
            or route.provider in ("custom", "bedrock") or route.api_mode is ApiMode.BEDROCK
            or route.quirks.transport is not None)


_CONTAINER_HOST_SUFFIXES = (".docker.internal", ".containers.internal", ".lima.internal")
_TAILSCALE = ipaddress.IPv4Network("100.64.0.0/10")


def is_local(endpoint: Endpoint) -> bool:
    """A server on this machine or its network (`main`'s `is_local_endpoint`): the reply may take minutes
    to begin on local hardware. Loopback, `0.0.0.0`, a private, link-local or Tailscale (100.64.0.0/10)
    address, a container's name for the host (`host.docker.internal`, main 8c3935ebe8), an mDNS `.local`
    name and an unqualified name (a Compose service such as `ollama`, an /etc/hosts entry); main
    6513138f26 counts Tailscale so an Ollama box reached over it gets the local timeout too."""
    host = endpoint.host.strip("[]")
    if endpoint.is_loopback or host in ("localhost", "0.0.0.0"):
        return True
    if host.endswith((*_CONTAINER_HOST_SUFFIXES, ".local")) or ("." not in host and ":" not in host):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_private or address.is_link_local or address in _TAILSCALE


# Model ids -------------------------------------------------------------------------------------

_VENDORS = {"claude": "anthropic", "gpt": "openai", "o1": "openai", "o3": "openai", "o4": "openai",
            "gemini": "google", "gemma": "google", "deepseek": "deepseek", "glm": "z-ai", "kimi": "moonshotai",
            "minimax": "minimax", "grok": "x-ai", "qwen": "qwen", "mimo": "xiaomi", "trinity": "arcee-ai",
            "nemotron": "nvidia", "llama": "meta-llama", "step": "stepfun"}
_RETIRED_DEEPSEEK = {"deepseek-chat": "deepseek-flash", "deepseek-reasoner": "deepseek-flash"}


def _vendor(model: str) -> str | None:
    lowered = model.lower()
    first = lowered.split("-")[0]
    if first in _VENDORS:
        return _VENDORS[first]
    return next((vendor for prefix, vendor in _VENDORS.items() if lowered.startswith(prefix)), None)


def _strip_own(model: str, provider: str) -> str:
    """Drop a `provider/` or `provider:` prefix naming this provider (copied from an aggregator id or
    Hermes' own `provider:model` syntax); an Ollama tag (`qwen3:8b`) is never split."""
    cuts = [i for i in (model.find("/"), model.find(":")) if i >= 0]
    if not cuts:
        return model
    cut = min(cuts)
    prefix, rest = model[:cut].strip(), model[cut + 1:].strip()
    if not prefix or not rest:
        return model
    if provider == "custom":
        return rest if prefix.lower() == "custom" else model
    try:
        named = str(ProviderId.parse(prefix))
    except ValueError:
        return model
    return rest if named == provider else model


def wire_model(style: str, model: str, provider: str) -> str:
    """The id *provider*'s API expects for a configured *model* (bare, `vendor/` or `provider:`)."""
    name = model.strip()
    if style == "aggregator":
        vendor = None if "/" in name else _vendor(name)
        return f"{vendor}/{name}" if vendor else name
    if style in ("flat", "flat_dashed_claude"):
        flat = name.split("/", 1)[1].strip() or name if "/" in name else name
        return flat.replace(".", "-") if style == "flat_dashed_claude" and flat.lower().startswith("claude-") else flat
    if style == "dashed":
        bare = _strip_own(name, provider)
        return bare if "/" in bare else bare.replace(".", "-")
    if style == "strip_vendor":
        bare = _strip_own(name, provider)
        return name[len("openai/"):] if bare == name and name.startswith(("openai/", "openai:")) else bare
    if style == "deepseek":
        bare = _strip_own(name, provider)
        return bare if "/" in bare else _RETIRED_DEEPSEEK.get(bare.lower(), bare.lower())
    if style in ("strip_own", "strip_own_lower"):
        bare = _strip_own(name, provider)
        return bare.lower() if style == "strip_own_lower" else bare
    return name


# Keys ------------------------------------------------------------------------------------------


def _host_matches(endpoint: Endpoint, domain: str) -> bool:
    return endpoint.host == domain or endpoint.host.endswith("." + domain)


def _env_key(row: Provider, endpoint: Endpoint, environ: Mapping[str, str], *, checked: bool) -> str:
    """The provider's own key variables, in order. An endpoint with no named provider only gets a
    key issued for its host (GHSA-76xc-57q6-vm5m): never a vendor key sent to a lookalike."""
    if row.id and row.id != "custom":
        for name in (() if checked else row.keys):
            if value := environ.get(name, "").strip():
                return value
        paired = environ.get("OPENAI_BASE_URL", "").strip()
        if row.shaped_keys and (not paired or _same_endpoint(paired, endpoint)):
            return _shaped_key(row, environ)
        return ""
    paired = environ.get("OPENAI_BASE_URL", "").strip()
    openai_ok = (_host_matches(endpoint, "openai.com") or _host_matches(endpoint, "openai.azure.com")
                 or (bool(paired) and _same_endpoint(paired, endpoint)))
    for candidate in (environ.get("OPENAI_API_KEY", "") if openai_ok else "",
                      environ.get("OPENROUTER_API_KEY", "") if _host_matches(endpoint, "openrouter.ai") else "",
                      _host_vendor_key(endpoint, environ)):
        if candidate.strip():
            return candidate.strip()
    return NO_KEY


def _shaped_key(row: Provider, environ: Mapping[str, str]) -> str:
    """A key of *row*'s shape left in another provider's variable (`main` b085de8e3c: an OpenRouter key in
    `OPENAI_API_KEY` is OpenRouter's; a real OpenAI key never goes to openrouter.ai)."""
    for name, prefix in row.shaped_keys.items():
        value = environ.get(name, "").strip()
        if value.startswith(prefix):
            return value
    return ""


def _same_endpoint(text: str, endpoint: Endpoint) -> bool:
    try:
        return Endpoint.parse(text) == endpoint
    except ValueError:
        return False


def _host_vendor_key(endpoint: Endpoint, environ: Mapping[str, str]) -> str:
    """`<VENDOR>_API_KEY` from the registrable label (`api.deepseek.com` -> DEEPSEEK). Lookalike
    hosts yield the attacker's label, so a real vendor key never leaves for them."""
    host = endpoint.host
    try:
        ipaddress.ip_address(host.strip("[]"))
        return ""
    except ValueError:
        pass
    labels = [label for label in host.split(".") if label]
    while labels and labels[0] in ("api", "www"):
        labels.pop(0)
    if len(labels) < 2 or host == "localhost":
        return ""
    vendor = "".join(ch if ch.isalnum() else "_" for ch in labels[-2]).upper()
    if not vendor[:1].isalpha() or vendor in ("OPENAI", "OPENROUTER", "OLLAMA"):
        return ""
    return environ.get(f"{vendor}_API_KEY", "").strip()
