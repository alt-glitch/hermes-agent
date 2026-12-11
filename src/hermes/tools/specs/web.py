"""web_search, web_extract, and x_search (its own `x_search` toolset, on xAI's Responses API)."""

from typing import Any

from hermes.core.scalars import parse_bool
from hermes.tools.net import logins
from hermes.tools.registry.types import SurfaceContext, ToolSpec
from hermes.tools.specs import availability

_M = "hermes.tools.specs.web"
_KEYED = {
    "exa": ("EXA_API_KEY",), "parallel": ("PARALLEL_API_KEY",), "keenable": ("KEENABLE_API_KEY",),
    "firecrawl": ("FIRECRAWL_API_KEY", "FIRECRAWL_API_URL"), "tavily": ("TAVILY_API_KEY",),
    "perplexity": ("PERPLEXITY_API_KEY",), "searxng": ("SEARXNG_URL",), "brave-free": ("BRAVE_SEARCH_API_KEY",),
}
# The free tier walks these vendors when no key is set (plugins/web/keyless_mcp.py ring).
_KEYLESS_RING = ("exa", "parallel", "firecrawl", "keenable")
_BACKEND_KEYS = ("backend", "search_backend", "extract_backend")


def _backend_available(ctx: SurfaceContext, name: str, web: dict[str, Any]) -> bool:
    if name == "ddgs":
        return availability.extra_available(ctx, "ddgs")
    if name == "tavily" and any(str(web.get(k) or "").strip().lower() == "tavily" for k in _BACKEND_KEYS):
        return True
    return any(availability.env(ctx, key) for key in _KEYED.get(name, ()))


def _keyless_ready(ctx: SurfaceContext, web: dict[str, Any]) -> bool:
    if not parse_bool(web.get("keyless_fallback", True), True):
        return False
    tiers = web.get("provider_tier")
    tiers = tiers if isinstance(tiers, dict) else {}
    return any(str(tiers.get(name) or "").strip().lower() != "paid" for name in _KEYLESS_RING)


def web_available(ctx: SurfaceContext) -> bool:
    """Any web backend can serve: a configured or keyed built-in backend, the ddgs package, else the
    keyless free tier (on unless `web.keyless_fallback: false`). The managed Nous gateway and
    plugin-registered providers are not modelled: they need an OAuth token or a plugin load."""
    web = availability.section(ctx, "web")
    names = [*_KEYED, "ddgs"]
    configured = str(web.get("backend") or "").strip().lower()
    if configured and configured not in names:
        names.insert(0, configured)
    return any(_backend_available(ctx, name, web) for name in names) or _keyless_ready(ctx, web)


def x_search_available(ctx: SurfaceContext) -> bool:
    """An xAI bearer is at hand: `XAI_API_KEY`, or the xAI login (or a pooled one) in `auth.json`. An expired
    login still counts: the call names the 401."""
    if availability.env(ctx, "XAI_API_KEY"):
        return True
    home = availability.home_path(ctx)
    return bool(logins.access_token(logins.login(home, "xai-oauth"))) or any(
        logins.access_token(row) for row in logins.pool(home, "xai-oauth"))


def specs(s: dict[str, Any]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("web_search", "web", s["web_search"], handler="hermes.tools.web:web_search",
                 available=f"{_M}:web_available", parallel_safe=True,
                 max_result_chars=100_000),
        ToolSpec("web_extract", "web", s["web_extract"], handler="hermes.tools.web:web_extract",
                 available=f"{_M}:web_available", parallel_safe=True,
                 max_result_chars=100_000),
        ToolSpec("x_search", "x_search", s["x_search"], handler="hermes.tools.web:x_search",
                 available=f"{_M}:x_search_available", parallel_safe=True),
    )
