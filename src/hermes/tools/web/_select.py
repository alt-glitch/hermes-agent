"""Which vendor serves a web call: the one ladder for search and extract.

- `web.search_backend` / `web.extract_backend` pin one capability (`nous` = the managed gateway:
  Perplexity for search, Firecrawl for extract); then `web.backend` for both.
- A stored selection is strict: an unknown name is an error naming it, never a silent switch.
- A never-configured install autodetects: tavily, perplexity, exa, parallel, keenable, firecrawl
  (own key or instance, then the managed gateway), searxng, brave-free, ddgs; then the keyless ring;
  else firecrawl (whose error then says how to configure it).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from hermes.tools.web import _ddgs, _firecrawl, _keyless, _xai
from hermes.tools.web._settings import NOUS, WebSettings, selection_error
from hermes.tools.web._vendors import VENDORS, Vendor

_EXTRACT_HINT = "firecrawl, tavily, keenable, exa, or parallel."


def _keyed(name: str) -> Callable[[WebSettings], bool]:
    return lambda s: bool(s.env(VENDORS[name].key_env))


@dataclass(frozen=True, slots=True)
class Rung:
    name: str
    available: Callable[[WebSettings], bool]


AUTODETECT = (
    Rung("tavily", _keyed("tavily")), Rung("perplexity", _keyed("perplexity")), Rung("exa", _keyed("exa")),
    Rung("parallel", _keyed("parallel")), Rung("keenable", _keyed("keenable")),
    Rung("firecrawl", lambda s: bool(s.env("FIRECRAWL_API_KEY") or s.env("FIRECRAWL_API_URL"))),
    Rung("firecrawl", _firecrawl.gateway_ready), Rung("searxng", _keyed("searxng")),
    Rung("brave-free", _keyed("brave-free")), Rung("ddgs", lambda s: _ddgs.available()),
)


def autodetect(s: WebSettings) -> str | None:
    return next((rung.name for rung in AUTODETECT if rung.available(s)), None)


def keyless_first(s: WebSettings, ring: _keyless.Ring) -> str | None:
    """The first ring vendor (from the conversation's cursor) the free tier admits."""
    if not s.keyless_enabled:
        return None
    start = ring.cursor
    order = _keyless.RING[start:] + _keyless.RING[:start]
    return next((name for name in order if s.tier(name) != "paid"), None)


def shared_backend(s: WebSettings, ring: _keyless.Ring) -> str:
    configured = s.key("backend")
    if configured:
        return "firecrawl" if configured == NOUS else configured
    if s.selection() is not None:
        return "firecrawl"
    return autodetect(s) or keyless_first(s, ring) or "firecrawl"


def managed_search(s: WebSettings) -> bool:
    """web_search is on the managed Nous route (Perplexity through the gateway)."""
    pin = s.key("search_backend")
    if pin:
        return pin == NOUS
    if (selected := s.selection()) is not None:
        return selected == NOUS
    backend = autodetect(s)
    if backend == "firecrawl":
        return not (s.env("FIRECRAWL_API_KEY") or s.env("FIRECRAWL_API_URL")) and _firecrawl.gateway_ready(s)
    return backend is None and bool(s.gateway_token())  # free fast search: any Nous identity


def search_vendor(s: WebSettings, ring: _keyless.Ring) -> Vendor | str:
    """The vendor for web_search, or the error text when a stored selection names none."""
    pin = s.key("search_backend")
    name = pin if pin and pin != NOUS else "perplexity" if managed_search(s) else shared_backend(s, ring)
    vendor = VENDORS.get(name)
    if vendor is None:
        return selection_error(f"'{name}'", "no registered web search provider has that name")
    return vendor


def extract_vendor(s: WebSettings, ring: _keyless.Ring) -> Vendor | str:
    pin = s.key("extract_backend")
    name = "firecrawl" if pin == NOUS else pin or shared_backend(s, ring)
    vendor = VENDORS.get(name)
    if vendor is None:
        if s.selection_exists():
            return selection_error(f"'{name}'", "no registered web extract provider has that name")
        return "No web extract provider configured. Set web.extract_backend to " + _EXTRACT_HINT
    if vendor.extract is None:
        return (f"{vendor.display} is a search-only backend and cannot extract URL content. "
                "Set web.extract_backend to " + _EXTRACT_HINT)
    return vendor


def through_ring(s: WebSettings, vendor: Vendor, capability: str) -> bool:
    """Did this call go through the anonymous ring? (Its failure means the ring already failed.)"""
    if vendor.name == "firecrawl":
        return _firecrawl.uses_ring(s, capability)
    return s.use_keyless(vendor.name, vendor.key(s))


def rescue_eligible(s: WebSettings, vendor: Vendor, capability: str) -> bool:
    if not s.rescue_enabled:
        return False
    return vendor.name not in _keyless.RING or not through_ring(s, vendor, capability)


def xai_available(s: WebSettings) -> bool:
    return _xai.available(s)
