"""Codex OAuth context windows: the account catalog, its offline fallback, and the ``-900k`` opt-in.

Codex enforces its own ``context_window`` per slug, lower than the direct API's for the same slug. The
account catalog (``/backend-api/codex/models``) is authoritative; the table below is the fallback when
it cannot be read. A ``-900k`` picker variant opts a session into the catalog's larger window
(``max_context_window``), capped at 900K; offline only an allowlisted slug qualifies.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from collections.abc import Callable
from typing import Any

from providers.metadata import transport
from providers.metadata.model_id import ContextTable
from providers.metadata.table import host_matches, strip_provider_prefix

logger = logging.getLogger(__name__)

# Codex OAuth ``context_window`` values (lower than the direct API); gpt-5.3-codex-spark listed so
# "gpt-5.3-codex" doesn't win.
_CODEX_OAUTH_CONTEXT_FALLBACK: dict[str, int] = {
    "gpt-6.2-astra": 272_000, "gpt-6.2-sol": 500_000, "gpt-6-astra": 272_000, "gpt-6.1-sol": 500_000, "gpt-6.1-terra": 500_000,
    "gpt-6-sol": 272_000, "gpt-6-luna": 272_000,
    "gpt-5.1-codex-max": 272_000, "gpt-5.1-codex-mini": 272_000, "gpt-5.3-codex": 272_000,
    "gpt-5.3-codex-spark": 128_000, "gpt-5.2-codex": 272_000, "gpt-5.4-mini": 272_000,
    "gpt-5.6-sol": 272_000, "gpt-5.6-terra": 272_000, "gpt-5.6-luna": 272_000, "gpt-daybreak-blue-latest": 272_000,
    "gpt-5.5": 272_000, "gpt-5.4": 272_000, "gpt-5.2": 272_000, "gpt-5": 272_000,
}
# A slug whose catalog row publishes ``max_context_window`` > ``context_window`` gets min(900K, max)
# (#157241); the allowlist is only the OFFLINE fallback so saved ``-900k`` picks still resolve, and there
# only a stale-band advertisement (>= 272K, below the cap) is bumped. Live: 6-astra 920,043 OK /
# 1,000,043 rejected; 6.1-terra, 6.2-sol/astra 860,021 OK, catalog max 872K; gpt-5.5 and 5.4-mini reject >272K.
CODEX_EXTENDED_CONTEXT_CAP = 900_000
_STALE_ADVERTISED_FLOOR = 272_000
CODEX_CONTEXT_VARIANT_SUFFIX = "-900k"  # picker-only opt-in suffix; never sent on the wire
_900K_SNAPSHOT_BASES = ("gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna", "gpt-6-sol", "gpt-6-luna")
_900K_ELIGIBLE_BASES = frozenset({*_900K_SNAPSHOT_BASES, "gpt-5.4", "gpt-daybreak-blue-latest", "gpt-6-astra",
                                  "gpt-6.1-sol", "gpt-6.1-terra", "gpt-6.2-sol", "gpt-6.2-astra"})
_SNAPSHOT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# The endpoint reads ``client_version`` as a Codex CLI version and hides models whose
# ``minimal_client_version`` is newer: ask as the newest client first, keep "0.0.0" as the fallback (#119412).
CODEX_MODELS_CATALOG_ENDPOINT = "https://chatgpt.com/backend-api/codex/models"
CODEX_NEWEST_CLIENT_VERSION = "99.0.0"
CODEX_UNGATED_CLIENT_VERSION = "0.0.0"
_CACHE_TTL_S = 3600
_NEGATIVE_TTL_S = 300  # a probe that found no catalog is retried after 5 minutes; must stay < TTL
_CACHE_MAX = 128  # per-token entries; minted tokens rotate, so old keys are never read again
# Every writer of the paired memos (context + max-context) holds this from eviction to publish.
_MEMO_LOCK = threading.Lock()
_codex_oauth_context_cache: dict[str, tuple[dict[str, int], float]] = {}
_codex_oauth_max_context_cache: dict[str, dict[str, int]] = {}


def _bare_codex_slug(model: str | None) -> str:
    """Lowercased slug without ``vendor/`` (display/auxiliary callers pass ``openai/gpt-5.6-sol-900k``)."""
    return (model or "").strip().lower().rsplit("/", 1)[-1]


def _allowlisted_900k_base(slug: str) -> bool:
    return slug in _900K_ELIGIBLE_BASES or any(
        slug.startswith(base + "-") and _SNAPSHOT_RE.match(slug[len(base) + 1:]) for base in _900K_SNAPSHOT_BASES)


def codex_extended_window(slug: str | None, ctx: Any = None, max_ctx: Any = None) -> int | None:
    """THE ``-900k`` rule (picker and budget both use it): with both catalog windows, min(cap, max) when
    that exceeds *ctx*, else None; otherwise only the allowlist qualifies."""
    if type(ctx) is int and type(max_ctx) is int and ctx > 0 and max_ctx > 0:
        window = min(CODEX_EXTENDED_CONTEXT_CAP, max_ctx)
        return window if window > ctx else None
    if not _allowlisted_900k_base(_bare_codex_slug(slug)):
        return None
    stale = type(ctx) is not int or _STALE_ADVERTISED_FLOOR <= ctx < CODEX_EXTENDED_CONTEXT_CAP
    return CODEX_EXTENDED_CONTEXT_CAP if stale else None


def is_codex_900k_base(model: str | None) -> bool:
    """Whether *model* is on the offline allowlist (the token-free answer)."""
    slug = _bare_codex_slug(model)
    return bool(slug) and not slug.endswith(CODEX_CONTEXT_VARIANT_SUFFIX) and _allowlisted_900k_base(slug)


def _codex_variant_base(model: str | None) -> str | None:
    slug = _bare_codex_slug(model)
    base = slug[: -len(CODEX_CONTEXT_VARIANT_SUFFIX)] if slug.endswith(CODEX_CONTEXT_VARIANT_SUFFIX) else None
    return base if base is not None and is_codex_900k_base(base) else None


def is_codex_context_variant(model: str | None) -> bool:
    """Suffix AND allowlisted base: ``gpt-5.5-900k`` is an invalid alias, not a variant."""
    return _codex_variant_base(model) is not None


def strip_codex_context_variant_suffix(model: str | None) -> str:
    """The base model a ``-900k`` id means (vendor prefix kept) for everything but the context budget."""
    raw = (model or "").strip()
    return raw[: -len(CODEX_CONTEXT_VARIANT_SUFFIX)] if raw.lower().endswith(CODEX_CONTEXT_VARIANT_SUFFIX) else raw


def _codex_catalog_urls(base_url: str = "") -> tuple[str, ...]:
    """Catalog URLs against *base_url* when it names a Codex-compatible gateway (its credential belongs to
    that service, #121486), else the hard-coded endpoint."""
    base = (base_url or "").strip().rstrip("/")
    endpoint = f"{base}/models" if base else CODEX_MODELS_CATALOG_ENDPOINT
    return tuple(f"{endpoint}?client_version={v}" for v in (CODEX_NEWEST_CLIENT_VERSION, CODEX_UNGATED_CLIENT_VERSION))


def _codex_catalog_probe_allowed(access_token: str, base_url: str = "") -> bool:
    """chatgpt.com only accepts ChatGPT OAuth access tokens (JWTs): a non-JWT aimed there is a gateway
    key composed with the wrong host, so it is refused. A custom gateway is asked with its own key."""
    if not access_token:
        return False
    if not host_matches((base_url or "").strip() or CODEX_MODELS_CATALOG_ENDPOINT, "chatgpt.com"):
        return True
    from hermes_cli.auth_constants import _decode_jwt_claims

    return bool(_decode_jwt_claims(access_token))


def fetch_codex_catalog_entries(get: Callable[[str], Any], base_url: str = "") -> tuple[list[Any], int | None]:
    """``(models, last_status)`` from the first catalog URL answering 200 with a non-empty ``models`` list."""
    status: int | None = None
    for url in _codex_catalog_urls(base_url):
        resp = get(url)
        status = resp.status_code
        if status != 200:
            continue
        data = resp.json()
        entries = data.get("models") if isinstance(data, dict) else None
        if isinstance(entries, list) and entries:
            return entries, status
    return [], status


def _codex_oauth_token_fingerprint(access_token: str, base_url: str = "") -> str:
    """Non-secret cache key for a token plus the base it was probed against."""
    return hashlib.sha256(f"{access_token}\n{(base_url or '').strip().rstrip('/')}".encode()).hexdigest()[:16]


def _evict_for(cache_key: str) -> None:
    """Before storing *cache_key*, drop the stalest token entry from both memos (caller holds the lock)."""
    if cache_key not in _codex_oauth_context_cache and len(_codex_oauth_context_cache) >= _CACHE_MAX:
        oldest = min(_codex_oauth_context_cache, key=lambda key: _codex_oauth_context_cache[key][1])
        _codex_oauth_context_cache.pop(oldest, None)
        _codex_oauth_max_context_cache.pop(oldest, None)


def _remember_no_codex_catalog(cache_key: str) -> dict[str, int]:
    """Remember briefly that no catalog was found (each miss can block ~30s on init, /status, aux). The
    last positive catalog stays, only its retry is throttled; a fresh one a concurrent probe stored wins."""
    with _MEMO_LOCK:
        now = time.time()
        current = _codex_oauth_context_cache.get(cache_key)
        if current is not None and current[0] and now - current[1] < _CACHE_TTL_S:
            return current[0]
        _evict_for(cache_key)
        last = current[0] if current is not None else {}
        _codex_oauth_context_cache[cache_key] = (last, now - _CACHE_TTL_S + _NEGATIVE_TTL_S)
    return last


def _fetch_codex_oauth_context_lengths_with_source(access_token: str, base_url: str = "") -> tuple[dict[str, int], bool]:
    """Account catalog windows and whether they came from a fresh HTTP read (only those may be persisted)."""
    if transport.is_offline() or not _codex_catalog_probe_allowed(access_token, base_url):
        return {}, False
    now = time.time()
    cache_key = _codex_oauth_token_fingerprint(access_token, base_url)
    cached = _codex_oauth_context_cache.get(cache_key)
    if cached is not None and now - cached[1] < _CACHE_TTL_S:
        return cached[0], False
    # Without ChatGPT-Account-ID the endpoint answers {"models": []}; residency workspaces 401 without theirs.
    from agent.codex_headers import codex_account_headers

    headers = {"Authorization": f"Bearer {access_token}", **codex_account_headers(access_token)}
    try:
        entries, status = fetch_codex_catalog_entries(
            lambda url: transport.get(url, headers=headers, timeout=(5, 10), verify=transport.resolve_verify()),
            base_url=base_url)
    except Exception as exc:  # health: allow BLE001 -- a failed probe is a negative answer
        logger.debug("Codex /models probe failed: %s", exc)
        return _remember_no_codex_catalog(cache_key), False
    if status != 200:
        logger.debug("Codex /models probe returned HTTP %s; falling back to hardcoded defaults", status)
        return _remember_no_codex_catalog(cache_key), False
    from agent.codex_service_tiers import remember_catalog

    remember_catalog(cache_key, entries)
    result: dict[str, int] = {}
    max_result: dict[str, int] = {}
    for item in entries:
        slug, ctx, max_ctx = (item.get("slug"), item.get("context_window"), item.get("max_context_window")) if isinstance(item, dict) else (None, None, None)
        if isinstance(slug, str) and isinstance(ctx, int) and ctx > 0:
            result[slug.strip()] = ctx
            if isinstance(max_ctx, int) and max_ctx > 0:
                max_result[slug.strip()] = max_ctx
    if not result:
        return _remember_no_codex_catalog(cache_key), False
    with _MEMO_LOCK:  # max first: a reader that sees the fresh context entry also sees its cap
        _evict_for(cache_key)
        _codex_oauth_max_context_cache[cache_key] = max_result
        _codex_oauth_context_cache[cache_key] = (result, now)
    return result, True


def _codex_catalog_key(keys: Any, slug: str) -> str | None:
    return slug if slug in keys else next((k for k in keys if k.lower() == slug.lower()), None)


def cached_codex_catalog_max(access_token: str, base_url: str, slug: str) -> int | None:
    """``max_context_window`` the catalog behind ``(access_token, base_url)`` last published for *slug*."""
    published = _codex_oauth_max_context_cache.get(_codex_oauth_token_fingerprint(access_token, base_url), {})
    return published.get(_codex_catalog_key(published, slug) or "")


def _resolve_codex_oauth_context_length_with_source(model: str, access_token: str = "", base_url: str = "") -> tuple[int | None, str]:
    """``(window, source)``: "live" (fresh authenticated probe, the only one worth persisting), "memory"
    (same-token in-process hit), "fallback" (static table), or "" when unresolved."""
    model_bare = strip_provider_prefix(model).strip()
    if not model_bare:
        return None, ""
    opted_in = _bare_codex_slug(model_bare).endswith(CODEX_CONTEXT_VARIANT_SUFFIX)
    lookup_bare = _bare_codex_slug(model_bare).removesuffix(CODEX_CONTEXT_VARIANT_SUFFIX)

    def bumped(ctx: int, source: str, catalog_max: int | None) -> tuple[int, str]:
        return (codex_extended_window(lookup_bare, ctx, catalog_max) if opted_in else None) or ctx, source

    catalog_max = None
    if access_token:
        live, fresh = _fetch_codex_oauth_context_lengths_with_source(access_token, base_url=base_url)
        catalog_max = cached_codex_catalog_max(access_token, base_url, lookup_bare)
        slug = _codex_catalog_key(live, lookup_bare)
        if slug is not None:
            return bumped(live[slug], "live" if fresh else "memory", catalog_max)
    hit = ContextTable.of(_CODEX_OAUTH_CONTEXT_FALLBACK).lookup(lookup_bare)
    return bumped(hit[1], "fallback", catalog_max) if hit else (None, "")
