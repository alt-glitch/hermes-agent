"""The web vendors: one row each (name, display name, credential, capabilities, how it is reached)
and their search and extract calls, each speaking the vendor's own HTTP API.

A vendor's failure is a value (`{"success": False, "error"}` for search, per-page `error` entries for
extract), never an exception the caller has to read, with the wording `main` uses.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from hermes.tools.net import Http, HttpError
from hermes.tools.web import _ddgs, _firecrawl, _xai
from hermes.tools.web import _shapes as shp
from hermes.tools.web._keyless import Keyless
from hermes.tools.web._settings import NOUS, WebSettings, selection_error

logger = logging.getLogger("hermes.tools.web")

EXA = "https://api.exa.ai"
PARALLEL = "https://api.parallel.ai"
TAVILY = "https://api.tavily.com"
KEENABLE = "https://api.keenable.ai"
PERPLEXITY = "https://api.perplexity.ai"
BRAVE = "https://api.search.brave.com/res/v1/web/search"
ORIGINS = (EXA, PARALLEL, TAVILY, KEENABLE, PERPLEXITY, "https://api.search.brave.com", "https://mcp.exa.ai",
           "https://search.parallel.ai", _firecrawl.CLOUD, _xai.DEFAULT_BASE)
SEARCH_CAP = 20
_PPLX_HEADERS = {"HTTP-Referer": "https://hermes-agent.nousresearch.com", "X-Title": "Hermes Agent",
                 "User-Agent": "HermesAgent/0.0.0", "X-Pplx-Integration": "hermes-agent"}
_MISSING = {"exa": "EXA_API_KEY environment variable not set. Get your API key at https://exa.ai",
            "parallel": "PARALLEL_API_KEY environment variable not set. Get your API key at https://parallel.ai"}
_OPENAI_NATIVE = ("openai-native declares OpenAI's server-side web_search tool; it cannot run as a client-side search "
                  "and requires the Codex Responses transport (provider openai-codex). For client-side search use "
                  "firecrawl (default) or another backend.")


@dataclass(frozen=True, slots=True)
class Call:
    """What one vendor call reaches: settings, a vendor HTTP client (no URL policy: fixed hosts), the
    free ring, and the extract pipeline's gate for pages a vendor reports under a new URL."""

    s: WebSettings
    http: Http
    keyless: Keyless
    gate: _firecrawl.Gate

    def url(self, url: str) -> str:
        return self.s.endpoints.url(url)

    def post(self, url: str, body: Any, headers: dict[str, str], timeout: float = 60.0) -> Any:
        return self.http.post(self.url(url), json_body=body, headers=headers, timeout=timeout).json()


@dataclass(frozen=True, slots=True)
class Vendor:
    name: str
    display: str
    key_env: str = ""
    extracts: bool = False
    in_ring: bool = False                          # a member of the keyless ring
    search: Callable[[Call, str, int], shp.SearchReply] | None = None
    extract: Callable[[Call, list[str], str | None], list[shp.Page]] | None = None

    def key(self, s: WebSettings) -> str:
        return s.env(self.key_env) if self.key_env else ""


def _guard_search(vendor: str, body: Callable[[], shp.SearchReply], *, verbatim: bool = True) -> shp.SearchReply:
    try:
        return body()
    except Exception as error:
        return shp.search_fail(_failure(vendor, "search", error, verbatim))


def _guard_extract(vendor: str, urls: list[str], body: Callable[[], list[shp.Page]], *,
                   verbatim: bool = True) -> list[shp.Page]:
    try:
        return body()
    except Exception as error:
        return shp.all_failed(urls, _failure(vendor, "extract", error, verbatim))


def _failure(vendor: str, kind: str, error: Exception, verbatim: bool) -> str:
    if verbatim and isinstance(error, ValueError):
        return str(error)
    if isinstance(error, HttpError):
        error = ValueError(error.text().strip() or f"HTTP {error.status}")
    logger.warning("%s %s error: %s", vendor, kind, error)
    return f"{vendor} {kind} failed: {error}"


def _http_detail(error: HttpError) -> str:
    return error.text().strip() or f"HTTP {error.status}"


# --- Exa ---------------------------------------------------------------------------------------------

def _exa_headers(key: str) -> dict[str, str]:
    return {"x-api-key": key, "User-Agent": "exa-py/2.26.0", "Content-Type": "application/json",
            "x-exa-integration": "hermes-agent"}


def _exa_search(c: Call, query: str, limit: int) -> shp.SearchReply:
    def body() -> shp.SearchReply:
        key = c.s.env("EXA_API_KEY")
        if c.s.use_keyless("exa", key):
            return c.keyless.search("exa", query, limit)
        if not key:
            raise ValueError(_MISSING["exa"])
        data = c.post(EXA + "/search", {"query": query, "numResults": limit, "contents": {"highlights": True}},
                      _exa_headers(key))
        return shp.search_ok([shp.hit(r.get("url") or "", r.get("title") or "", " ".join(r.get("highlights") or []),
                                      i + 1) for i, r in enumerate(data.get("results") or [])])
    return _guard_search("Exa", body)


def _exa_extract(c: Call, urls: list[str], fmt: str | None) -> list[shp.Page]:
    def body() -> list[shp.Page]:
        key = c.s.env("EXA_API_KEY")
        if c.s.use_keyless("exa", key):
            return c.keyless.extract("exa", urls)
        if not key:
            raise ValueError(_MISSING["exa"])
        data = c.post(EXA + "/contents", {"urls": urls, "text": True}, _exa_headers(key))
        pages = [shp.document(r.get("url") or "", r.get("title") or "", r.get("text") or "")
                 for r in data.get("results") or []]
        for status in data.get("statuses") or []:
            if status.get("status") == "error":
                error = status.get("error") or {}
                code = error.get("httpStatusCode") or shp.exa_crawl_status(error.get("tag"))
                pages.append(shp.vendor_error_entry(status.get("id") or "", status=code, reason=error.get("tag")))
        return pages
    return _guard_extract("Exa", urls, body)


# --- Parallel ----------------------------------------------------------------------------------------

def _parallel_base(c: Call) -> str:
    return c.s.env("PARALLEL_BASE_URL").rstrip("/") or PARALLEL


def _parallel_headers(key: str) -> dict[str, str]:
    return {"x-api-key": key, "parallel-beta": "search-extract-2025-10-10", "Content-Type": "application/json",
            "Accept": "application/json"}


def _parallel_search(c: Call, query: str, limit: int) -> shp.SearchReply:
    def body() -> shp.SearchReply:
        key = c.s.env("PARALLEL_API_KEY")
        if c.s.use_keyless("parallel", key):
            return c.keyless.search("parallel", query, limit)
        if not key:
            raise ValueError(_MISSING["parallel"])
        mode = c.s.env("PARALLEL_SEARCH_MODE").lower() or "agentic"
        mode = mode if mode in ("fast", "one-shot", "agentic") else "agentic"
        data = c.post(_parallel_base(c) + "/v1beta/search", {
            "max_results": min(limit, SEARCH_CAP), "mode": mode, "objective": query, "search_queries": [query]},
            _parallel_headers(key))
        return shp.search_ok([shp.hit(r.get("url") or "", r.get("title") or "", " ".join(r.get("excerpts") or []),
                                      i + 1) for i, r in enumerate(data.get("results") or [])])
    return _guard_search("Parallel", body)


def _parallel_extract(c: Call, urls: list[str], fmt: str | None) -> list[shp.Page]:
    def body() -> list[shp.Page]:
        key = c.s.env("PARALLEL_API_KEY")
        if c.s.use_keyless("parallel", key):
            return c.keyless.extract("parallel", urls)
        if not key:
            raise ValueError(_MISSING["parallel"])
        data = c.post(_parallel_base(c) + "/v1beta/extract", {"urls": urls, "full_content": True},
                      _parallel_headers(key))
        pages = [shp.document(r.get("url") or "", r.get("title") or "",
                              r.get("full_content") or "\n\n".join(r.get("excerpts") or []))
                 for r in data.get("results") or []]
        return pages + [shp.vendor_error_entry(e.get("url") or "", status=e.get("http_status_code"),
                                               reason=e.get("error_type"), body=e.get("content"))
                        for e in data.get("errors") or []]
    return _guard_extract("Parallel", urls, body)


# --- Tavily ------------------------------------------------------------------------------------------

def _tavily_auth(c: Call, action: str) -> tuple[str | None, str | None]:
    key = c.s.env("TAVILY_API_KEY")
    forced = c.s.use_keyless("tavily", key)
    if not forced and not key:
        return None, (f"TAVILY_API_KEY is not set. Get a key at https://app.tavily.com/home or select Tavily in "
                      f"`hermes tools` for opt-in keyless {action}.")
    return ("" if forced else key), None


def _tavily(c: Call, endpoint: str, payload: dict[str, Any], key: str) -> Any:
    headers = {"X-Client-Name": "hermes-agent", "Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    else:
        headers["X-Tavily-Access-Mode"] = "keyless"
    base = c.s.env("TAVILY_BASE_URL") or TAVILY
    try:
        return c.post(f"{base}/{endpoint}", payload, headers)
    except HttpError as error:
        raise ValueError(_http_detail(error)) from error


def _tavily_search(c: Call, query: str, limit: int) -> shp.SearchReply:
    def body() -> shp.SearchReply:
        key, missing = _tavily_auth(c, "search")
        if key is None:
            return shp.search_fail(missing or "")
        data = _tavily(c, "search", {"query": query, "max_results": min(limit, SEARCH_CAP),
                                     "include_raw_content": False, "include_images": False}, key)
        return shp.search_ok([shp.titled_hit(r.get("title", ""), r.get("url", ""), r.get("content", ""), i + 1)
                              for i, r in enumerate(data.get("results", []))])
    return _guard_search("Tavily", body)


def _tavily_failed(url: str, error: str) -> shp.Page:
    return {"url": url, "title": "", "content": "", "raw_content": "", "error": error, "metadata": {"sourceURL": url}}


def _tavily_extract(c: Call, urls: list[str], fmt: str | None) -> list[shp.Page]:
    def body() -> list[shp.Page]:
        key, missing = _tavily_auth(c, "extract")
        if key is None:
            return shp.all_failed(urls, missing or "")
        data = _tavily(c, "extract", {"urls": urls, "include_images": False}, key)
        pages = [shp.document(r.get("url", ""), r.get("title", ""), r.get("raw_content", "") or r.get("content", ""))
                 for r in data.get("results", [])]
        pages += [_tavily_failed(f.get("url", ""), f.get("error", "extraction failed"))
                  for f in data.get("failed_results", [])]
        return pages + [_tavily_failed(str(u), "extraction failed") for u in data.get("failed_urls", [])]
    return _guard_extract("Tavily", urls, body)


# --- Keenable ----------------------------------------------------------------------------------------

def _keenable_headers(key: str, json_body: bool) -> dict[str, str]:
    headers = {"X-Keenable-Title": "hermes-agent", **({"Content-Type": "application/json"} if json_body else {})}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


def _keenable_search(c: Call, query: str, limit: int) -> shp.SearchReply:
    def body() -> shp.SearchReply:
        key = c.s.env("KEENABLE_API_KEY")
        if c.s.use_keyless("keenable", key):
            return c.keyless.search("keenable", query, limit)
        try:
            data = c.post(KEENABLE + "/v1/search", {"query": query, "max_results": min(max(1, limit), SEARCH_CAP)},
                          _keenable_headers(key, True), 30.0)
        except HttpError as error:
            return shp.search_fail(f"Keenable search failed: {_http_detail(error)}")
        return shp.search_ok([shp.hit(r.get("url") or "", r.get("title") or "",
                                      r.get("snippet") or r.get("description") or "", i + 1)
                              for i, r in enumerate(data.get("results") or [])])
    return _guard_search("Keenable", body, verbatim=False)


def _keenable_page(c: Call, key: str, url: str) -> shp.Page:
    try:
        reply = c.http.get(c.url(KEENABLE + "/v1/fetch"), params={"url": url}, headers=_keenable_headers(key, False),
                           timeout=30.0)
        data = reply.json()
    except HttpError as error:
        if origin := shp.keenable_origin_error(error.status, error.text()):
            return shp.page_error(url, origin)
        return shp.page_error(url, f"Keenable extract failed: {_http_detail(error)}")
    except Exception as error:
        return shp.page_error(url, f"Keenable extract failed: {error}")
    return shp.document(data.get("url") or url, data.get("title") or "", data.get("content") or "", source_url=url)


def _keenable_extract(c: Call, urls: list[str], fmt: str | None) -> list[shp.Page]:
    def body() -> list[shp.Page]:
        key = c.s.env("KEENABLE_API_KEY")
        if c.s.use_keyless("keenable", key):
            return c.keyless.extract("keenable", urls)
        return [_keenable_page(c, key, url) for url in urls]
    return _guard_extract("Keenable", urls, body, verbatim=False)


# --- Perplexity --------------------------------------------------------------------------------------

def _perplexity(c: Call, endpoint: str, payload: dict[str, Any], managed: bool) -> Any:
    key = c.s.env("PERPLEXITY_API_KEY")
    headers = dict(_PPLX_HEADERS)
    if managed:
        base, key, headers = c.s.gateway_url("perplexity"), c.s.gateway_token(), {"User-Agent": headers["User-Agent"]}
    elif key:
        base = (c.s.env("PERPLEXITY_BASE_URL") or PERPLEXITY).rstrip("/")
    else:
        raise ValueError("PERPLEXITY_API_KEY is not set. Get a key at https://www.perplexity.ai/account/api")
    try:
        return c.post(f"{base}/{endpoint}", payload,
                      {"Authorization": f"Bearer {key}", "Content-Type": "application/json", **headers})
    except HttpError as error:
        raise ValueError(_http_detail(error)) from error


def _perplexity_search(c: Call, query: str, limit: int) -> shp.SearchReply:
    def body() -> shp.SearchReply:
        from hermes.tools.web._select import managed_search
        managed = not c.s.env("PERPLEXITY_API_KEY") and managed_search(c.s)
        if managed and not c.s.gateway_token():
            raise ValueError(selection_error(NOUS, "there is no usable Nous identity (sign in with `/login`)"))
        payload: dict[str, Any] = {"query": query, "max_results": max(1, min(limit, SEARCH_CAP)),
                                   "search_context_size": "low"}
        if managed:
            payload["search_type"] = "fast"
        data = _perplexity(c, "search", payload, managed)
        return shp.search_ok([{"title": r.get("title", "") or "", "url": r.get("url", "") or "",
                               "description": r.get("snippet", "") or "", "position": i + 1}
                              for i, r in enumerate(data.get("results") or [])])
    return _guard_search("Perplexity", body)


def _query_for(urls: list[str]) -> str:
    words: list[str] = []
    for url in urls:
        parsed = urlparse(url)
        for token in parsed.path.replace("-", " ").replace("_", " ").replace("/", " ").split():
            if token.lower() not in words and not token.isdigit():
                words.append(token.lower())
        if not parsed.path.strip("/"):
            words.append(parsed.netloc)
    return " ".join(words)[:500] or " ".join(urls)[:500]


def _perplexity_extract(c: Call, urls: list[str], fmt: str | None) -> list[shp.Page]:
    def body() -> list[shp.Page]:
        data = _perplexity(c, "sdk/content/snippets", {"query": _query_for(urls), "urls": list(urls),
                                                       "max_tokens": 16384, "max_tokens_per_page": 4096}, False)
        by_url = {r.get("url", ""): r for r in data.get("results") or [] if isinstance(r, dict)}
        pages = []
        for url in urls:
            found = by_url.get(url, {})
            text = found.get("text") or ""
            page: shp.Page = {"url": url, "title": "", "content": text, "raw_content": text,
                              "metadata": {"sourceURL": url}}
            if found.get("error") or not text:
                page["error"] = str(found["error"]) if found.get("error") else "no content returned"
            pages.append(page)
        return pages
    try:
        return body()
    except ValueError as error:
        return [{"url": u, "title": "", "content": "", "error": str(error)} for u in urls]
    except Exception as error:
        return [{"url": u, "title": "", "content": "", "error": f"Perplexity extract failed: {error}"} for u in urls]


# --- Brave, SearXNG, ddgs, xAI, openai-native ------------------------------------------------------

def _get_json(c: Call, label: str, url: str, params: dict[str, Any], headers: dict[str, str],
              reach: str = "") -> tuple[Any, shp.SearchReply | None]:
    try:
        reply = c.http.get(url, params=params, headers=headers, timeout=15.0)
    except HttpError as error:
        return None, shp.search_fail(f"{label} returned HTTP {error.status}")
    except OSError as error:
        return None, shp.search_fail(f"Could not reach {reach or label}: {error}")
    try:
        return reply.json(), None
    except ValueError:
        return None, shp.search_fail(f"Could not parse {label} response as JSON")


def _titled(rows: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    return [shp.titled_hit(str(r.get("title", "")), str(r.get("url", "")), str(r.get(key, "")), i + 1)
            for i, r in enumerate(rows)]


def _brave_search(c: Call, query: str, limit: int) -> shp.SearchReply:
    key = c.s.env("BRAVE_SEARCH_API_KEY")
    if not key:
        return shp.search_fail("BRAVE_SEARCH_API_KEY is not set")
    data, failure = _get_json(c, "Brave Search", c.url(BRAVE), {"q": query, "count": max(1, min(int(limit), 20))},
                              {"X-Subscription-Token": key, "Accept": "application/json"})
    if failure is not None:
        return failure
    return shp.search_ok(_titled(((data.get("web") or {}).get("results", []) or [])[:limit], "description"))


def _searxng_search(c: Call, query: str, limit: int) -> shp.SearchReply:
    base = c.s.env("SEARXNG_URL").rstrip("/")
    if not base:
        return shp.search_fail("SEARXNG_URL is not set")
    data, failure = _get_json(c, "SearXNG", f"{base}/search", {"q": query, "format": "json", "pageno": 1},
                              {"Accept": "application/json"}, f"SearXNG at {base}")
    if failure is not None:
        return failure
    rows = sorted(data.get("results", []), key=lambda r: float(r.get("score", 0)), reverse=True)[:limit]
    return shp.search_ok(_titled(rows, "content"))


VENDORS: dict[str, Vendor] = {v.name: v for v in (
    Vendor("exa", "Exa", "EXA_API_KEY", True, True, _exa_search, _exa_extract),
    Vendor("parallel", "Parallel", "PARALLEL_API_KEY", True, True, _parallel_search, _parallel_extract),
    Vendor("tavily", "Tavily", "TAVILY_API_KEY", True, False, _tavily_search, _tavily_extract),
    Vendor("keenable", "Keenable", "KEENABLE_API_KEY", True, True, _keenable_search, _keenable_extract),
    Vendor("firecrawl", "Firecrawl", "", True, True,
           lambda c, q, n: c.keyless.search("firecrawl", q, n) if _firecrawl.uses_ring(c.s, "search")
           else _firecrawl.search(c.s, c.http, q, n),
           lambda c, urls, fmt: c.keyless.extract("firecrawl", urls) if _firecrawl.uses_ring(c.s, "extract")
           else [_firecrawl.scrape(c.s, c.http, u, fmt, c.gate) for u in urls]),
    Vendor("perplexity", "Perplexity", "PERPLEXITY_API_KEY", True, False, _perplexity_search, _perplexity_extract),
    Vendor("searxng", "SearXNG", "SEARXNG_URL", False, False, _searxng_search),
    Vendor("brave-free", "Brave Search (Free)", "BRAVE_SEARCH_API_KEY", False, False, _brave_search),
    Vendor("ddgs", "DuckDuckGo (ddgs)", "", False, False, lambda c, q, n: _ddgs.search(c.s, q, n)),
    Vendor("xai", "xAI Web Search (Grok)", "", False, False, lambda c, q, n: _xai.search(c.s, c.http, q, n)),
    Vendor("openai-native", "OpenAI Native Web Search (Codex Responses)", "", False, False,
           lambda c, q, n: shp.search_fail(_OPENAI_NATIVE)),
)}
