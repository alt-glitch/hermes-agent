"""The web_search and web_extract handlers.

web_extract's gates, in order, none skipped by a cache hit: a URL carrying a credential refuses the
whole call; each URL is judged by the SSRF guard, then the vendor is resolved (strict selection),
then the website blocklist; the disk cache; the vendor call (with the one-shot keyless rescue);
every page a vendor reports under a URL it was not asked for is judged again before its text is
used or cached.
"""

import concurrent.futures
import json
import logging
from collections.abc import Mapping
from typing import Any

from hermes.model import Cancel
from hermes.model.cancel import Stop, StopIssuer
from hermes.tools.net import Http, UrlPolicy, WebsitePolicy, exact_redactor, normalize_url, url_carries_secret
from hermes.tools.registry.types import ToolContext
from hermes.tools.web import firecrawl, selection
from hermes.tools.web import pages as _pages
from hermes.tools.web import shapes as shp
from hermes.tools.web.cache import ExtractCache, SearchMemo, bucket, fold
from hermes.tools.web.keyless import Keyless, Ring
from hermes.tools.web.settings import Endpoints, WebSettings
from hermes.tools.web.vendors import Call, Vendor

logger = logging.getLogger("hermes.tools.web")

PRIVATE = "Blocked: URL targets a private or internal network address"
_NO_RESULT = "Extract backend returned no result for this URL"
_INVALID_ITEM = ("Invalid URL item at index {}: expected a URL string or an object with a string 'url' or 'href' "
                 "field")
_SECRET_URL = "Blocked: URL contains what appears to be an API key or token. Secrets must not be sent in URLs."
_STATE = "web"
_DEFAULT = Endpoints()


class _State:
    """What the web tools keep per conversation: the search memo and the keyless ring position."""

    def __init__(self) -> None:
        self.memo = SearchMemo()
        self.ring = Ring.fresh()


def _state(ctx: ToolContext) -> _State:
    state = ctx.state.extra.get(_STATE)
    if not isinstance(state, _State):
        state = ctx.state.extra[_STATE] = _State()
    return state


def _error(message: str, **extra: Any) -> str:
    return json.dumps({"error": message, **extra}, ensure_ascii=False)


def _call(ctx: ToolContext, s: WebSettings, state: _State, gate: firecrawl.Gate | None = None) -> Call:
    """Vendor requests get their own stop signal: a timed-out extract cuts them without stopping the turn;
    the caller links the turn's signal to it."""
    http = Http(ctx.environ, cancel=Cancel(), timeout=60.0)
    return Call(s, http, Keyless(s, http, state.ring), gate or (lambda url, title: None))


def _stop(c: Call) -> None:
    c.http.cancel.set()


# --- web_search --------------------------------------------------------------------------------------

def web_search(args: Mapping[str, Any], ctx: ToolContext) -> str:
    return search_with(args, ctx)


def search_with(args: Mapping[str, Any], ctx: ToolContext, endpoints: Endpoints = _DEFAULT) -> str:
    query = args.get("query", "")
    try:
        limit = min(max(int(args.get("limit", 5)), 1), 100)
    except (TypeError, ValueError):
        limit = 5
    if not isinstance(query, str) or not query.strip():
        return _error("web_search needs a non-empty 'query' string.", success=False)
    if ctx.cancel.is_set:
        return _error("Interrupted", success=False)
    s, state = WebSettings.read(ctx, endpoints), _state(ctx)
    try:
        vendor = selection.search_vendor(s, state.ring)
        if isinstance(vendor, str):
            return json.dumps({"success": False, "error": vendor}, indent=2, ensure_ascii=False)
        logger.info("Web search via %s: '%s' (limit: %d)", vendor.name, query, limit)
        reply = _memoized(ctx, s, state, vendor, query, limit)
    except Exception as error:
        return _error(f"Error searching web: {error!s}")
    return json.dumps(reply, indent=2, ensure_ascii=False)


def _memoized(ctx: ToolContext, s: WebSettings, state: _State, vendor: Vendor, query: str,
              limit: int) -> dict[str, Any]:
    key = (vendor.name, fold(query), bucket(limit))
    reply = state.memo.lookup(key) if s.cache_enabled else None
    if reply is None:
        with state.memo.flight(key):
            reply = state.memo.lookup(key) if s.cache_enabled else None
            if reply is None:
                c = _call(ctx, s, state)
                with ctx.cancel.on_cancel(lambda: _stop(c)):
                    reply, rescued = _paid_search(c, vendor, query, bucket(limit))
                if not rescued and s.cache_enabled:
                    state.memo.store(key, reply, s.cache_ttl)
    web = reply.get("data", {}).get("web") if isinstance(reply.get("data"), dict) else None
    if isinstance(web, list) and len(web) > limit:
        reply = {**reply, "data": {**reply["data"], "web": web[:limit]}}
    return reply


def _paid_search(c: Call, vendor: Vendor, query: str, limit: int) -> tuple[dict[str, Any], bool]:
    assert vendor.search is not None
    try:
        reply = vendor.search(c, query, limit)
    except Exception as error:
        served = _after_failure(c, vendor, str(error), query, limit)
        if served is None:
            raise
        return served, True
    if not reply.get("success"):
        served = _after_failure(c, vendor, str(reply.get("error", "")), query, limit)
        if served is not None:
            return served, True
    return reply, False


def _after_failure(c: Call, vendor: Vendor, error: str, query: str, limit: int) -> dict[str, Any] | None:
    """Managed Firecrawl for a failed managed Perplexity call, else the one-shot keyless rescue."""
    if (vendor.name == "perplexity" and not c.s.env("PERPLEXITY_API_KEY") and selection.managed_search(c.s)
            and firecrawl.gateway_ready(c.s)):
        logger.warning("web_search managed Perplexity failed (%s); serving this call from managed Firecrawl",
                       error[:200])
        reply = firecrawl.search(c.s, c.http, query, limit)
        if reply.get("success"):
            data = reply.setdefault("data", {})
            data.update(fallback_from="managed_primary", backend_error=(
                f"Primary managed search failed this call ({(error or 'unknown error')[:300]}); result served by the "
                "managed fallback. The next call will use the primary again."))
            return reply
    if not selection.rescue_eligible(c.s, vendor, "search"):
        return None
    logger.warning("web_search backend '%s' failed (%s); one-shot keyless rescue", vendor.name, error[:200])
    rescued = c.keyless.search(vendor.name, query, limit)
    if rescued.get("success"):
        rescued.setdefault("data", {}).update(rescued_from=vendor.name, backend_error=(
            f"Configured backend '{vendor.name}' failed this call ({(error or 'unknown error')[:300]}); result served "
            f"by the keyless free tier. The next call will use '{vendor.name}' again."))
        return rescued
    return {"success": False, "error": f"{error or 'search failed'} (keyless rescue also failed: "
                                       f"{rescued.get('error', 'unknown')})"}


# --- web_extract -------------------------------------------------------------------------------------

def web_extract(args: Mapping[str, Any], ctx: ToolContext) -> str:
    return extract_with(args, ctx)


def _item_url(item: Any) -> str | None:
    if isinstance(item, dict):
        item = item.get("url") or item.get("href")
    return (item.strip() or None) if isinstance(item, str) else None


def extract_with(args: Mapping[str, Any], ctx: ToolContext, endpoints: Endpoints = _DEFAULT) -> str:
    raw = args.get("urls")
    items = raw[:5] if isinstance(raw, list) else []
    fixed: dict[int, shp.Page] = {}
    wanted: list[tuple[int, str]] = []
    for index, item in enumerate(items):
        url = _item_url(item)
        if url is None:
            fixed[index] = _entry("", _INVALID_ITEM.format(index))
            continue
        normalized = normalize_url(url)
        if url_carries_secret(url) or url_carries_secret(normalized):
            return json.dumps({"success": False, "error": _SECRET_URL})
        wanted.append((index, normalized))
    s, state = WebSettings.read(ctx, endpoints), _state(ctx)
    policy = UrlPolicy.from_settings(ctx.config, ctx.environ)
    website = WebsitePolicy.load(ctx.config.user, ctx.home.path)
    try:
        safe = []
        for index, url in wanted:
            if policy.refusal(url) is None:
                safe.append((index, url))
            else:
                fixed[index] = _entry(url, PRIVATE)
        pages: list[shp.Page] = []
        if safe:
            vendor = selection.extract_vendor(s, state.ring)
            if isinstance(vendor, str):
                return json.dumps({"success": False, "error": vendor}, ensure_ascii=False)
            c = _call(ctx, s, state, _gate(policy, website))
            with ctx.cancel.on_cancel(lambda: _stop(c)):
                pages = _extract_safe(c, vendor, [u for _, u in safe], website)
        merged = _merge(len(items), fixed, [i for i, _ in safe], [u for _, u in safe], pages)
        shown = _pages.present(merged, s.char_limit(args.get("char_limit")), s.home / "cache" / "web",
                               exact_redactor(ctx.environ))
        if not shown:
            return _error("Content was inaccessible or not found")
        return _pages.images_to_links(json.dumps({"results": shown}, indent=2, ensure_ascii=False))
    except Exception as error:
        logger.debug("web_extract failed", exc_info=True)
        return _error(f"Error extracting content: {error!s}")


def _entry(url: str, error: str | None) -> shp.Page:
    return {"url": url, "title": "", "content": "", "error": error}


def _merge(total: int, fixed: dict[int, shp.Page], positions: list[int], urls: list[str],
           pages: list[shp.Page]) -> list[shp.Page]:
    merged = dict(fixed)
    for i, position in enumerate(positions):
        merged[position] = pages[i] if i < len(pages) else _entry(urls[i], _NO_RESULT)
    return [merged[i] for i in range(total) if i in merged]


def _gate(policy: UrlPolicy, website: WebsitePolicy) -> firecrawl.Gate:
    """The refusal for a page reported under *url*: the blocklist, then the SSRF guard."""
    def judge(url: str, title: str) -> shp.Page | None:
        refusal = {"url": url, "title": title, "content": "", "raw_content": ""}
        if (block := website.check(url)) is not None:
            return {**refusal, "error": block.message,
                    "blocked_by_policy": {"host": block.host, "rule": block.rule, "source": block.source}}
        if policy.refusal(url) is not None:
            return {**refusal, "error": PRIVATE}
        return None
    return judge


def _extract_safe(c: Call, vendor: Vendor, urls: list[str], website: WebsitePolicy) -> list[shp.Page]:
    cache = ExtractCache.at(c.s)
    known: dict[int, shp.Page] = {}
    fetch: list[tuple[int, str]] = []
    for position, url in enumerate(urls):
        if (block := website.check(url)) is not None:
            known[position] = {**_entry(url, block.message), "blocked_by_policy": {
                "host": block.host, "rule": block.rule, "source": block.source}}
            continue
        hit = cache.get(url, "markdown", vendor.name)
        if hit is not None and (final := hit.pop("final_url", url)) != url and c.gate(final, "") is not None:
            hit = None
        if hit is not None:
            known[position] = hit
        else:
            fetch.append((position, url))
    if not fetch:
        return [known[i] for i in range(len(urls))]
    logger.info("Web extract via %s: %d URL(s)", vendor.name, len(fetch))
    got = _dispatch(c, vendor, [u for _, u in fetch], cache)
    return _merge(len(urls), known, [p for p, _ in fetch], [u for _, u in fetch], got)


def _dispatch(c: Call, vendor: Vendor, urls: list[str], cache: ExtractCache) -> list[shp.Page]:
    pages, rescued = _fetch(c, vendor, urls)
    requested = set(urls)
    gated = []
    for page in pages:
        url = page.get("url")
        if url and url not in requested and not page.get("error"):
            page = c.gate(url, page.get("title", "")) or page
        gated.append(page)
    if rescued:
        return gated
    for page in gated:
        meta = page.get("metadata")
        source = meta.get("sourceURL") if isinstance(meta, dict) else None
        key = next((u for u in (page.get("url"), source) if u in requested), None)
        content = page.get("raw_content", "") or page.get("content", "")
        if key and content and not page.get("error"):
            cache.put(key, content, page.get("title", ""), "markdown", vendor.name, page.get("url") or key)
    return gated


def _fetch(c: Call, vendor: Vendor, urls: list[str]) -> tuple[list[shp.Page], bool]:
    """The vendor's extract under `web.extract_timeout`, with the one-shot rescue on a raise, a
    timeout or a whole-batch failure that is not the pages' own HTTP answers."""
    assert vendor.extract is not None
    timeout = c.s.extract_timeout
    eligible = selection.rescue_eligible(c.s, vendor, "extract")
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        future = pool.submit(vendor.extract, c, urls, "markdown")
        pages = future.result(timeout=timeout if timeout > 0 else None)
    except concurrent.futures.TimeoutError:
        c.http.cancel.set(Stop.by(StopIssuer.TIMED_OUT, "web_extract timed out"))
        failed = [_entry(u, f"Extract timed out after {timeout:.0f}s via {vendor.name}") for u in urls]
        return (_rescue(c, vendor, urls, failed), True) if eligible else (failed, False)
    except Exception as error:
        if not eligible:
            raise
        return _rescue(c, vendor, urls, [_entry(u, str(error)) for u in urls]), True
    finally:
        pool.shutdown(wait=False)
    errors = [p.get("error") for p in pages]
    if errors and all(errors) and not any(shp.is_origin_error(e) for e in errors) and eligible:
        return _rescue(c, vendor, urls, pages), True
    return pages, False


def _policy_blocked(page: shp.Page) -> bool:
    return bool(page.get("blocked_by_policy")) or "blocked by website policy" in str(page.get("error") or "").lower()


def _rescue(c: Call, vendor: Vendor, urls: list[str], pages: list[shp.Page]) -> list[shp.Page]:
    parity = len(pages) == len(urls)
    redo = [i for i, p in enumerate(pages) if not parity or not _policy_blocked(p)]
    if not redo:
        return pages
    redo_urls = [urls[i] for i in redo] if parity else list(urls)
    original = next((pages[i].get("error") for i in redo if i < len(pages) and pages[i].get("error")), "extract failed")
    logger.warning("web_extract backend '%s' failed all %d URL(s) (%s); one-shot keyless rescue", vendor.name,
                   len(redo_urls), str(original)[:200])
    rescued = c.keyless.extract(vendor.name, redo_urls)
    if rescued and all(r.get("error", "") for r in rescued):
        return pages
    for page in rescued:
        if not page.get("error"):
            meta = page.setdefault("metadata", {})
            if isinstance(meta, dict):
                meta["rescued_from"], meta["backend_error"] = vendor.name, str(original or "")[:300]
    if parity and len(rescued) == len(redo):
        replace = dict(zip(redo, rescued, strict=True))
        return [replace.get(i, p) for i, p in enumerate(pages)]
    return rescued
