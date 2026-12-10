"""Context-window resolution: one ordered table of sources, the first answer wins.

Config first and never the network: ``model.context_length``, a MoA preset's aggregator, an explicit
``model_overrides`` window, a ``custom_providers`` row. Then, for the normalized id (registry provider
prefix and OpenRouter routing variant stripped), :data:`_SOURCES` in order: windows scoped to one
endpoint, the provider profile's own bound, the persisted cache, Bedrock, Novita, a custom endpoint's
own answer (terminal: the server, else the table, else the warned default), Anthropic's ``/v1/models``,
provider-aware catalogs (profile live catalog, Nous portal, Codex OAuth, GMI/CommandCode ``/models``,
hosted Ollama, OpenRouter, models.dev), OpenRouter for an unknown provider, a local server, the table.

Every network step goes through :mod:`providers.metadata.probe`, so repeated resolutions of one model
send each probe at most once per process; a configured window, a table or catalog hit, or a persisted
row answers without any request.
"""

from __future__ import annotations

import contextlib
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from providers.endpoint import Endpoint, is_local_url
from providers.metadata import codex, probe, store, transport
from providers.metadata.table import (
    DEFAULT_CONTEXT_LENGTHS, DEFAULT_FALLBACK_CONTEXT, MINIMUM_CONTEXT_LENGTH, endpoint_scoped_context,
    host_matches, host_of, infer_provider_from_url, stale_pre_catalog_entry, strip_provider_prefix,
    suggests_kimi, suggests_minimax_m3, suggests_stale_32k_underreport, table_lookup,
)

logger = logging.getLogger(__name__)

_SKIP_PERSISTED = frozenset({"lmstudio", "openai-codex"})  # transient loaded window / entitlement-specific window
_OPENROUTER_ROUTING_VARIANTS = frozenset({"nitro", "floor", "exacto", "online"})  # request-time, never catalog SKUs
_BEDROCK_FAILURE_TTL_S = 300.0  # a failed Bedrock probe (1.3M/2.2M-token prompts) is retried after 5 minutes
_bedrock_failures: dict[tuple, float] = {}
_fallback_warned: set[tuple[str, str]] = set()


@dataclass(frozen=True, slots=True)
class _Query:
    """One resolution's inputs, parsed once."""

    model: str  # registry provider prefix and OpenRouter routing variant stripped
    base_url: str
    endpoint: Endpoint | None
    api_key: Any
    provider: str  # stripped, lowercased
    raw_provider: str
    custom_providers: list | None
    bedrock: bool
    codex_route: bool

    @property
    def effective_provider(self) -> str:
        """The provider, or the one the URL names when none (or a generic one) was given."""
        if self.base_url and (not self.raw_provider or self.raw_provider in {"openrouter", "custom"}):
            return infer_provider_from_url(self.base_url) or self.raw_provider
        return self.raw_provider


def _usable_base_url(base_url: str) -> str:
    """*base_url*, or "" when it cannot be parsed (an unmatched IPv6 bracket, a bad port)."""
    try:
        _ = urlsplit((base_url or "").strip().rstrip("/")).port
    except ValueError:
        return ""
    return base_url or ""


def _is_bedrock(base_url: str, provider: str) -> bool:
    return provider == "bedrock" or (host_of(base_url).startswith("bedrock-runtime.") and host_matches(base_url, "amazonaws.com"))


def _is_codex_route(provider: str, base_url: str, custom_providers: list | None) -> bool:
    """The Codex Responses wire decides the window, not the host: the native provider (also behind a
    proxy URL) or a custom entry declaring ``api_mode: codex_responses`` (#116191)."""
    if provider == "openai-codex":
        return True
    if not base_url:
        return False
    with contextlib.suppress(Exception):  # config unreadable: not a known Codex route
        from hermes_cli.config import get_custom_provider_api_mode

        return get_custom_provider_api_mode(base_url, custom_providers) == "codex_responses"
    return False


def _parse_query(model: str, base_url: str, api_key: Any, provider: str, custom_providers: list | None) -> _Query:
    prov = (provider or "").strip().lower()
    model = strip_provider_prefix(model)
    if prov == "openrouter" or (base_url and infer_provider_from_url(base_url) == "openrouter"):
        head, sep, variant = model.rpartition(":")
        if sep and head and variant.lower() in _OPENROUTER_ROUTING_VARIANTS:
            model = head  # the routed id stays on the wire; its window is the base's
    return _Query(model, base_url, Endpoint.parse(base_url), api_key, prov, provider or "", custom_providers,
                  _is_bedrock(base_url, prov), _is_codex_route(prov, base_url, custom_providers))


# ── defaults and their record ──────────────────────────────────────────────────────────────────────
def _mark(kind: str) -> None:
    from agent import context_default_record as record

    {"defaulted": record.mark_context_defaulted, "unconfirmed": record.mark_context_unconfirmed}[kind]()


def _warn_fallback(model: str, base_url: str) -> int:
    """The 256K default, marked as a default and warned once per model+endpoint (small-context models
    must not silently get 256K and fail at the API)."""
    _mark("defaulted")
    key = (model, base_url or "")
    if not transport.is_offline() and key not in _fallback_warned:
        _fallback_warned.add(key)
        logger.warning("Could not determine context length for model %r (base_url=%s) — falling back to %s tokens. "
                       "Set model.context_length in config.yaml to override.", model, base_url or "default",
                       f"{DEFAULT_FALLBACK_CONTEXT:,}")
    return DEFAULT_FALLBACK_CONTEXT


def _table_or_fallback(model: str, base_url: str) -> int:
    """A custom endpoint that reported nothing: the table by name (never saved as the endpoint's own
    window), else the warned default."""
    hit = table_lookup(model)
    if hit is None:
        return _warn_fallback(model, base_url)
    _mark("unconfirmed")
    if transport.is_offline():
        _mark("defaulted")
    (logger.debug if transport.is_offline() else logger.info)(
        "Using hardcoded context length %s for model %r (custom endpoint, catalog match on %r)", f"{hit[1]:,}", model, hit[0])
    return hit[1]


# ── persistence ────────────────────────────────────────────────────────────────────────────────────
def save_provider_context_length(model: str, base_url: str, length: int, provider: str = "") -> None:
    """Persist a provider-confirmed window (Bedrock rows carry their provenance)."""
    if _is_bedrock(base_url, provider):
        store.save_context_length(model, base_url or "bedrock://", length, source="bedrock-confirmed-v1")
    else:
        store.save_context_length(model, base_url, length)


def invalidate_cached_context_length(model: str, base_url: str) -> None:
    """Drop a stale persisted row and the Bedrock failure memo that kept its probe from being asked."""
    if transport.is_offline():
        return
    from hermes_constants import hermes_home_key

    stripped, bare = (base_url or "").rstrip("/"), strip_provider_prefix(model)
    for key in list(_bedrock_failures):
        if key[:2] == (hermes_home_key(), stripped) and key[2] in (model, bare):
            _bedrock_failures.pop(key, None)
    store.drop_context_length(model, base_url)


def _save_server_window(q: _Query, ctx: int) -> None:
    """A window the server itself reported (typed probe): persisted unless the provider opts out; a local
    window below the minimum is returned (agent init rejects it) but never blessed into the cache."""
    if q.provider not in _SKIP_PERSISTED and (ctx >= MINIMUM_CONTEXT_LENGTH or not is_local_url(q.base_url)):
        store.save_context_length(q.model, q.base_url, ctx)


# ── sources ────────────────────────────────────────────────────────────────────────────────────────
def _endpoint_scoped(q: _Query) -> int | None:
    return endpoint_scoped_context(q.model, q.endpoint)


def _profile_bound(q: _Query) -> int | None:
    from providers import get_provider_profile

    profile = get_provider_profile(q.raw_provider)
    ctx = profile.get_model_context_length(q.model) if profile else None
    return ctx if type(ctx) is int and ctx > 0 else None


def _persisted(q: _Query) -> int | None:
    if not q.base_url or q.bedrock or q.codex_route or q.provider in _SKIP_PERSISTED:
        return None
    cached = store.get_cached_context_length(q.model, q.base_url)
    return _validated(q, cached) if cached is not None else None


_DROP_RULES: tuple[tuple[Callable[[_Query, int], bool], str], ...] = (
    (lambda q, c: c <= 0, "non-positive"),
    (lambda q, c: c <= 32768 and suggests_stale_32k_underreport(q.model), "known 32K underreport"),
    (lambda q, c: stale_pre_catalog_entry(q.model, c), "pre-catalog leftover"),
    (lambda q, c: c == 2_000_000 and host_matches(q.base_url, "api.x.ai") and table_lookup(q.model) == ("grok-4.20", 1_000_000),
     "xAI's old 2M Grok 4.20"),
)


def _validated(q: _Query, cached: int) -> int | None:
    """A persisted row, unless it is known stale (dropped), Nous's portal must answer instead, or a local
    server now reports a different window (operators restart vLLM/Ollama with a new limit)."""
    for stale, why in _DROP_RULES:
        if stale(q, cached):
            logger.info("Dropping cached context entry %s@%s -> %s (%s); re-resolving", q.model, q.base_url, cached, why)
            invalidate_cached_context_length(q.model, q.base_url)
            return None
    if infer_provider_from_url(q.base_url) == "nous" and not transport.is_offline():
        return None  # bypass, not drop: the portal reconciles OR-seeded rows without touching disk
    if not is_local_url(q.base_url):
        return cached
    live, _typed = probe.server_context(q.model, q.base_url, q.api_key, q.provider)
    if not live or live == cached:
        return cached
    logger.info("Reconciling cached local context %s@%s: %s -> %s (live probe)", q.model, q.base_url, f"{cached:,}", f"{live:,}")
    invalidate_cached_context_length(q.model, q.base_url)
    if live >= MINIMUM_CONTEXT_LENGTH:
        store.save_context_length(q.model, q.base_url, live)
    return live


def _bedrock(q: _Query) -> int | None:
    """Bedrock publishes no window through metadata APIs: a confirmed row, else one cached live probe,
    else its static table (answers this call only, never persisted). None when boto3 is absent."""
    if not q.bedrock:
        return None
    try:
        from agent.bedrock_adapter import (
            bedrock_table_context_length, get_bedrock_context_length, probe_bedrock_context_length, resolve_bedrock_region,
        )
    except ImportError:
        return None
    url = q.base_url or "bedrock://"
    cached = store.get_cached_context_length(q.model, url, bedrock_confirmed=True)
    if cached is not None and cached > 0:
        return cached
    if transport.is_offline():
        return bedrock_table_context_length(q.model)
    match = re.search(r"bedrock-runtime\.([a-z0-9-]+)\.", q.base_url) if q.base_url else None
    region = match.group(1) if match else ""
    if not region:
        with contextlib.suppress(Exception):
            region = resolve_bedrock_region()
    from hermes_constants import hermes_home_key

    key = (hermes_home_key(), url.rstrip("/"), q.model, region)
    now = time.monotonic()
    for old, failed_at in list(_bedrock_failures.items()):
        if now - failed_at >= _BEDROCK_FAILURE_TTL_S:
            _bedrock_failures.pop(old, None)
    if region and key not in _bedrock_failures:
        if probed := probe_bedrock_context_length(q.model, region):
            save_provider_context_length(q.model, url, probed, provider="bedrock")
            _bedrock_failures.pop(key, None)
            return probed
        _bedrock_failures[key] = now
    return get_bedrock_context_length(q.model, probe=False)


def _novita(q: _Query) -> int | None:
    if q.provider != "novita" and not host_matches(q.base_url, "api.novita.ai"):
        return None
    listing, _ = probe.models_listing(q.base_url or "https://api.novita.ai/openai/v1", q.api_key)
    ctx = probe.listing_context(listing, q.model)
    if ctx is not None and q.base_url:
        store.save_context_length(q.model, q.base_url, ctx)
    return ctx


def _custom_endpoint(q: _Query) -> int | None:
    """A truly custom endpoint (not OpenRouter, not a known provider host): what the server reports,
    else the table by name, else the default. Known providers skip this: their ``/models`` may report
    a provider-imposed limit rather than the window."""
    if (not q.base_url or host_matches(q.base_url, "openrouter.ai") or infer_provider_from_url(q.base_url) is not None
            or q.provider == "openai-codex"):
        return None
    if q.codex_route and (ctx := _codex_route(q)):
        return ctx
    ctx, typed = probe.server_context(q.model, q.base_url, q.api_key, q.provider)
    if ctx:
        if typed:
            _save_server_window(q, ctx)
        return ctx
    if not transport.is_offline():
        logger.info("Could not detect context length for model %r at %s — using the catalog or %s tokens. "
                    "Set model.context_length in config.yaml to override.", q.model, q.base_url, f"{DEFAULT_FALLBACK_CONTEXT:,}")
    return _table_or_fallback(q.model, q.base_url)


def _codex_route(q: _Query) -> int | None:
    """A Codex proxy on a generic URL: the Codex OAuth table (with the opted-in ``-900k`` bump) answers,
    since the proxy's /models advertises the direct window Codex does not honour; only a ``-900k`` variant
    asks the route's own catalog (with its own key), and only for its ``max_context_window`` cap."""
    ctx, _source = codex._resolve_codex_oauth_context_length_with_source(q.model)
    if ctx and q.api_key and codex.is_codex_context_variant(q.model):
        codex._fetch_codex_oauth_context_lengths_with_source(q.api_key, q.base_url)
        cap = codex.cached_codex_catalog_max(q.api_key, q.base_url,
                                             codex._bare_codex_slug(codex.strip_codex_context_variant_suffix(q.model)))
        if cap and cap < ctx:
            logger.info("Route catalog at %s caps %r at max_context_window %s", q.base_url, q.model, f"{cap:,}")
            ctx = cap
    if ctx:
        logger.info("Using Codex OAuth context length %s for model %r (codex_responses route at %s)", f"{ctx:,}", q.model, q.base_url)
    return ctx


def _anthropic(q: _Query) -> int | None:
    if q.provider != "anthropic" and host_of(q.base_url) != "api.anthropic.com":
        return None
    return probe.anthropic_context(q.model, q.base_url or "https://api.anthropic.com", q.api_key)


def _nous(q: _Query) -> tuple[int | None, str]:
    """``(window, source)``: the portal's /v1/models is authoritative ("portal"); OpenRouter's catalog is
    the fallback ("openrouter", never persisted: a portal blip must not freeze the wrong value)."""
    if q.base_url:
        listing, _ = probe.models_listing(q.base_url, q.api_key)
        if (ctx := probe.listing_context(listing, q.model)) is not None:
            return ctx, "portal"
    metadata = probe.fetch_model_metadata()
    model_lower, dashed = q.model.lower(), q.model.replace(".", "-").lower()

    def pairs(or_id: str) -> tuple[tuple[str, str], tuple[str, str]]:
        bare = or_id.split("/", 1)[1] if "/" in or_id else or_id
        return (bare.lower(), model_lower), (bare.replace(".", "-").lower(), dashed)

    def prefix(or_id: str) -> bool:
        return any(c.startswith(w) and (len(c) == len(w) or c[len(w)] in "-:.") for c, w in pairs(or_id))

    # Direct id, then exact bare id, then a prefix on a separator: any exact hit beats every prefix hit.
    for matcher in (lambda or_id: or_id == q.model, lambda or_id: any(c == w for c, w in pairs(or_id)), prefix):
        for or_id, entry in metadata.items():
            ctx = entry.get("context_length") if matcher(or_id) else None
            if ctx is not None and not (ctx <= 32768 and suggests_stale_32k_underreport(or_id)):
                return ctx, "openrouter"
    return None, ""


def _provider_aware(q: _Query) -> int | None:
    """Provider-specific sources, before the generic OpenRouter catalog: one model has different limits
    on different providers."""
    provider = q.effective_provider
    from providers import get_provider_profile

    profile = get_provider_profile(provider) if provider else None
    if profile is not None and not transport.is_offline():
        with contextlib.suppress(Exception):  # fall through to models.dev
            if ctx := profile.live_context_length(q.model, api_key=q.api_key or "", base_url=q.base_url or ""):
                return ctx
    # Nous portal and Codex OAuth: persist only the authoritative source, or step 1 freezes a blip.
    sourced = {
        "nous": lambda: (*_nous(q), "portal"),
        "openai-codex": lambda: (*codex._resolve_codex_oauth_context_length_with_source(
            q.model, access_token=q.api_key or "", base_url=q.base_url or ""), "live"),
    }.get(provider)
    if sourced is not None:
        ctx, source, persist_on = sourced()
        if ctx:
            if q.base_url and source == persist_on:
                store.save_context_length(q.model, q.base_url, ctx)
            return ctx
    if provider in {"gmi", "commandcode", "commandcode-anthropic"} and q.base_url:
        # Authoritative /models (muse-spark 1M) but absent from models.dev, and skipped by the custom step.
        if (ctx := probe.listing_context(probe.models_listing(q.base_url, q.api_key)[0], q.model)) is not None:
            return ctx
    if q.base_url and probe.kind_hint(q.base_url, infer_provider_from_url(q.base_url) or "") is probe.ServerKind.OLLAMA:
        data = probe.ollama_show(q.base_url, q.model, q.api_key)
        if data and (ctx := probe.ollama_context(data, gguf_first=True, minimum=1024)):
            if q.provider not in _SKIP_PERSISTED:
                store.save_context_length(q.model, q.base_url, ctx)
            return ctx
    if provider == "openrouter":
        ctx = (probe.fetch_model_metadata().get(q.model) or {}).get("context_length")
        if isinstance(ctx, int) and ctx > 0 and not (ctx == 32768 and suggests_kimi(q.model)):
            return ctx
    if provider:
        from agent.models_dev import lookup_models_dev_context

        if ctx := lookup_models_dev_context(provider, q.model):
            catalog = DEFAULT_CONTEXT_LENGTHS["minimax-m3"] if suggests_minimax_m3(q.model) else None
            if catalog and ctx < catalog:  # models.dev reports 512K; MiniMax M3 is 1M
                logger.info("Rejecting models.dev context=%s for %r (MiniMax-M3 underreport); using %s", ctx, q.model, f"{catalog:,}")
                ctx = catalog
            return ctx
    return None


def _openrouter_unknown_provider(q: _Query) -> int | None:
    """OpenRouter's community catalog, only when no provider is known."""
    if q.effective_provider:
        return None
    entry = probe.fetch_model_metadata().get(q.model)
    if entry is None:
        return None
    ctx = entry.get("context_length", DEFAULT_FALLBACK_CONTEXT)
    return None if ctx == 32768 and suggests_stale_32k_underreport(q.model) else ctx


def _local_server(q: _Query) -> int | None:
    """A local server before the table: vLLM's ``--max-model-len`` beats the ``llama`` row."""
    from agent.process_transport import is_local_server

    if not is_local_server(q.base_url, q.provider):
        return None
    ctx, typed = probe.server_context(q.model, q.base_url, q.api_key, q.provider)
    if ctx and typed:
        _save_server_window(q, ctx)
    return ctx or None


def _table(q: _Query) -> int | None:
    hit = table_lookup(q.model)
    return hit[1] if hit else None


_SOURCES: tuple[Callable[[_Query], int | None], ...] = (
    _endpoint_scoped, _profile_bound, _persisted, _bedrock, _novita, _custom_endpoint, _anthropic,
    _provider_aware, _openrouter_unknown_provider, _local_server, _table,
)


# ── config-only steps ──────────────────────────────────────────────────────────────────────────────
def _moa(model: str, custom_providers: list | None) -> int | None:
    """A MoA preset name names no model: resolve its aggregator's real provider+model."""
    if transport.is_offline():  # resolving the aggregator's runtime reads (and may refresh) credentials
        return None
    try:
        from hermes_cli.config import get_compatible_custom_providers, load_config
        from hermes_cli.moa_config import resolve_moa_preset
        from hermes_cli.runtime_provider import resolve_runtime_provider

        config = load_config()
        custom_providers = get_compatible_custom_providers(config) if custom_providers is None else custom_providers
        agg = resolve_moa_preset(config.get("moa") or {}, model).get("aggregator") or {}
        agg_provider, agg_model = str(agg.get("provider") or "").strip(), str(agg.get("model") or "").strip()
        if agg_model and agg_provider and agg_provider.lower() != "moa":
            rt = resolve_runtime_provider(requested=agg_provider, target_model=agg_model)
            return get_model_context_length(agg_model, base_url=rt.get("base_url", "") or "", api_key=rt.get("api_key", "") or "",
                                            provider=rt.get("provider") or agg_provider, custom_providers=custom_providers)
    except Exception:  # health: allow BLE001 -- an unresolvable preset falls through
        logger.debug("MoA aggregator context-length resolution failed", exc_info=True)
    return None


def _config_override(model: str, base_url: str, provider: str, custom_providers: list | None) -> int | None:
    """An EXPLICIT ``model_overrides`` window (the self-unblock path, #84482; ``_default`` fills gaps only
    inside the models.dev lookup), then a ``custom_providers`` per-model ``context_length`` (#15779)."""
    if provider and model:
        with contextlib.suppress(Exception):
            from agent.models_dev import _override_context_window

            if (ctx := _override_context_window(provider, model)) is not None and ctx > 0:
                return ctx
    if base_url and model:
        with contextlib.suppress(Exception):
            from hermes_cli.config import get_custom_provider_context_length

            if ctx := get_custom_provider_context_length(model=model, base_url=base_url, custom_providers=custom_providers):
                return ctx
    return None


def _resolve(model: str, base_url: str = "", api_key: str = "", config_context_length: int | None = None,
             provider: str = "", custom_providers: list | None = None) -> int:
    if isinstance(config_context_length, int) and config_context_length > 0:
        return config_context_length
    if (provider or "").strip().lower() == "moa" and (ctx := _moa(model, custom_providers)) is not None:
        return ctx
    if (ctx := _config_override(model, base_url, provider, custom_providers)) is not None:
        return ctx
    if not str(model or "").strip():  # "" would match an arbitrary key and persist under "@<base_url>"
        logger.info("No model id provided for context length resolution — defaulting to %s tokens.", f"{DEFAULT_FALLBACK_CONTEXT:,}")
        return DEFAULT_FALLBACK_CONTEXT
    q = _parse_query(model, _usable_base_url(base_url), api_key, provider, custom_providers)
    for source in _SOURCES:
        if (ctx := source(q)) is not None:
            return ctx
    return _warn_fallback(q.model, q.base_url)


_recorded: Callable[..., int] | None = None


def get_model_context_length(model: str, base_url: str = "", api_key: str = "", config_context_length: int | None = None,
                             provider: str = "", custom_providers: list | None = None) -> int:
    """The context window for *model* on *base_url*; never raises, never 0. Records whether the answer
    was a default (``agent.context_default_record``), which the compressor's "fallback" label reads."""
    global _recorded
    if _recorded is None:
        from agent.context_default_record import records_context_defaults

        _recorded = records_context_defaults(_resolve)
    return _recorded(model, base_url=base_url, api_key=api_key, config_context_length=config_context_length,
                     provider=provider, custom_providers=custom_providers)


async def get_model_context_length_async(model: str, base_url: str = "", api_key: str = "", config_context_length: int | None = None,
                                         provider: str = "", custom_providers: list | None = None) -> int:
    """:func:`get_model_context_length` on a worker thread (its blocking HTTP would stall the loop)."""
    import asyncio

    return await asyncio.to_thread(get_model_context_length, model, base_url=base_url, api_key=api_key,
                                   config_context_length=config_context_length, provider=provider,
                                   custom_providers=custom_providers)


def query_ollama_num_ctx(model: str, base_url: str, api_key: str = "") -> int | None:
    """The num_ctx to send to Ollama (Modelfile num_ctx, else the GGUF max); None when not Ollama."""
    bare = strip_provider_prefix(model)
    if probe.server_kind(base_url, api_key) is not probe.ServerKind.OLLAMA:
        return None
    data = probe.ollama_show(base_url, bare, api_key)
    return probe.ollama_context(data, gguf_first=False) if data else None


def query_ollama_supports_vision(model: str, base_url: str, api_key: str = "") -> bool | None:
    """Ollama's ``/api/show`` vision answer (``capabilities`` on 0.6.0+, else a vision block); None when
    unreachable, not Ollama, or the model is unknown."""
    bare = strip_provider_prefix(model)
    if not bare or not base_url or probe.server_kind(base_url, api_key) is not probe.ServerKind.OLLAMA:
        return None
    data = probe.ollama_show(base_url, bare, api_key)
    if data is None:
        return None
    caps = data.get("capabilities")
    if isinstance(caps, list) and caps:
        return any(str(cap).lower() == "vision" for cap in caps)
    info = data.get("model_info")
    return True if isinstance(info, dict) and any("vision.block_count" in str(k).lower() for k in info) else None


def detect_local_server_type(base_url: str, api_key: object = "") -> str | None:
    """"ollama", "lm-studio", "vllm", "llamacpp", or None; hosted providers (except Ollama Cloud) are None."""
    if infer_provider_from_url(base_url) not in (None, "ollama-cloud"):
        return None
    kind = probe.server_kind(base_url, api_key)
    return kind.value if kind else None
