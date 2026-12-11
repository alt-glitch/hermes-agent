"""The anonymous free tiers (Exa and Parallel over public MCP endpoints, Firecrawl's keyless cloud,
Keenable's public endpoints), walked as a ring: an unpinned request starts at the conversation's
cursor and advances it; a pinned vendor starts every request. Rate limits and vendor refusals move
to the next vendor; any other error stops the walk. No user identifier is sent: Parallel gets a
random per-conversation session id for its rate limiting only."""
from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from hermes.tools.net import Http, HttpError
from hermes.tools.web import _shapes as shp
from hermes.tools.web._settings import WebSettings

logger = logging.getLogger("hermes.tools.web")

EXA_MCP = "https://mcp.exa.ai/mcp"
PARALLEL_MCP = "https://search.parallel.ai/mcp"
KEENABLE = "https://api.keenable.ai"
FIRECRAWL_CLOUD = "https://api.firecrawl.dev"
RING = ("exa", "parallel", "firecrawl", "keenable")
_TIMEOUT = 30.0
_ALL_PAID = "All keyless web providers are pinned to paid tiers."
_HINTS = {"exa": ("Exa", "EXA_API_KEY", "https://exa.ai"), "parallel": ("Parallel", "PARALLEL_API_KEY", "https://parallel.ai"),
          "firecrawl": ("Firecrawl", "FIRECRAWL_API_KEY", "https://firecrawl.dev"),
          "keenable": ("Keenable", "KEENABLE_API_KEY", "https://keenable.ai")}
_RATE_LIMIT = ("rate limit", "rate-limit", "ratelimit", "too many requests", "429", "quota exceeded", "slow down")
_REFUSAL = re.compile(r"\s*(?:keyless\s+\w+\s+search\s+failed:\s*)?(?:http(?:\s+status)?|status(?:\s+code)?|"
                      r"client\s+error|error\s+code)\s*[:=']*\s*(?:40[123]|5\d\d)\b", re.IGNORECASE)
_EXA_LABELS = ("Title:", "URL:", "Highlights:", "Published:", "Author:")


class KeylessError(RuntimeError):
    pass


@dataclass(slots=True)
class Ring:
    """One conversation's ring state: where the next unpinned request starts, and Parallel's id."""

    cursor: int
    session_id: str

    @classmethod
    def fresh(cls) -> Ring:
        sid = uuid.uuid4().hex
        return cls(int(sid, 16) % len(RING), sid)


@dataclass(frozen=True, slots=True)
class Keyless:
    s: WebSettings
    http: Http
    ring: Ring

    # --- transports ---------------------------------------------------------------------------------

    def mcp(self, url: str, tool: str, arguments: dict[str, Any]) -> str:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "User-Agent": "hermes-agent"}
        try:
            reply = self.http.post(self.s.endpoints.url(url), json_body=body, headers=headers, timeout=_TIMEOUT)
        except HttpError as error:
            raise KeylessError(f"HTTP {error.status}: {error.text()[:300]}") from error
        except OSError as error:
            raise KeylessError(f"request failed: {error}") from error
        return _mcp_text(reply.text())

    def keenable(self, method: str, path: str, *, body: Any = None, params: dict[str, Any] | None = None) -> Any:
        headers = {"X-Keenable-Title": "hermes-agent"}
        if method == "POST":
            headers["Content-Type"] = "application/json"
        try:
            reply = self.http.request(method, self.s.endpoints.url(KEENABLE + path), json_body=body, params=params,
                                      headers=headers, timeout=_TIMEOUT)
        except HttpError as error:
            text = error.text().strip()
            raise KeylessError(shp.keenable_origin_error(error.status, text) or f"HTTP {error.status}: {text[:300]}") \
                from error
        return reply.json()

    def firecrawl(self, path: str, payload: dict[str, Any]) -> Any:
        try:
            return self.http.post(self.s.endpoints.url(FIRECRAWL_CLOUD + path), json_body=payload,
                                  headers={"Content-Type": "application/json"}, timeout=60.0).json()
        except HttpError as error:
            raise KeylessError(f"HTTP {error.status}: {error.text().strip()[:300]}") from error

    # --- per vendor ---------------------------------------------------------------------------------

    def search_one(self, vendor: str, query: str, limit: int) -> shp.SearchReply:
        try:
            return shp.search_ok(getattr(self, f"_{vendor}_search")(query, limit))
        except KeylessError as error:
            return shp.search_fail(_fail(vendor, "search", error))
        except (ValueError, TypeError, KeyError, AttributeError, OSError) as error:
            if vendor == "parallel":
                return shp.search_fail(f"Keyless Parallel search returned an unexpected payload: {error}")
            if vendor == "keenable":
                return shp.search_fail(f"Keyless Keenable search failed: {error}.")
            return shp.search_fail(_fail(vendor, "search", error))

    def _exa_search(self, query: str, limit: int) -> list[dict[str, Any]]:
        text = self.mcp(EXA_MCP, "web_search_exa", {"query": query, "numResults": max(1, int(limit))})
        return _exa_rows(text, limit)

    def _parallel_search(self, query: str, limit: int) -> list[dict[str, Any]]:
        text = self.mcp(PARALLEL_MCP, "web_search", {"objective": query, "search_queries": [query],
                                                     "session_id": self.ring.session_id})
        results = json.loads(text).get("results") or []
        return [shp.hit(r.get("url") or "", r.get("title") or "", " ".join(r.get("excerpts") or []), i + 1)
                for i, r in enumerate(results[:max(limit, 0)] if limit else results)]

    def _firecrawl_search(self, query: str, limit: int) -> list[dict[str, Any]]:
        from hermes.tools.web._firecrawl import search_rows
        return search_rows(self.firecrawl("/v2/search", {"query": query, "limit": limit}))

    def _keenable_search(self, query: str, limit: int) -> list[dict[str, Any]]:
        data = self.keenable("POST", "/v1/search/public", body={"query": query, "max_results": max(1, int(limit))})
        return [shp.hit(r.get("url") or "", r.get("title") or "", r.get("snippet") or r.get("description") or "", i + 1)
                for i, r in enumerate(data.get("results") or [])]

    def extract_one(self, vendor: str, urls: list[str]) -> list[shp.Page]:
        if vendor == "parallel":
            return self._parallel_extract(urls)
        fetch: Callable[[str], shp.Page] = getattr(self, f"_{vendor}_page")
        out = []
        for url in urls:
            try:
                out.append(fetch(url))
            except Exception as error:
                out.append(shp.page_error(url, _fail(vendor, "extract", error, other_backends=vendor == "exa")))
        return out

    def _parallel_extract(self, urls: list[str]) -> list[shp.Page]:
        try:
            data = json.loads(self.mcp(PARALLEL_MCP, "web_fetch", {"urls": list(urls), "objective": "Full page content",
                                                                   "session_id": self.ring.session_id}))
        except (KeylessError, ValueError, TypeError) as error:
            return shp.all_failed(urls, _fail("parallel", "extract", error))
        out = [shp.document(r.get("url") or "", r.get("title") or "",
                            r.get("full_content") or r.get("content") or "\n\n".join(r.get("excerpts") or []))
               for r in data.get("results") or []]
        out += [shp.vendor_error_entry(e.get("url") or "", status=e.get("http_status_code"), reason=e.get("error_type"),
                                       body=e.get("content")) for e in data.get("errors") or []]
        seen = {r["url"] for r in out}
        return out + [shp.page_error(u, "no content returned") for u in urls if u not in seen]

    def _exa_page(self, url: str) -> shp.Page:
        try:
            text = self.mcp(EXA_MCP, "web_fetch_exa", {"urls": [url]})
        except KeylessError as error:
            if origin := shp.origin_error(shp.exa_crawl_status(error)):
                return shp.page_error(url, origin)
            raise
        titles = (s[2:].strip() if s.startswith("# ") else s[6:].strip()
                  for s in map(str.strip, text.splitlines()) if s.startswith(("# ", "Title:")))
        return shp.document(url, next(titles, ""), text)

    def _firecrawl_page(self, url: str) -> shp.Page:
        from hermes.tools.web._firecrawl import scraped_page
        return scraped_page(self.firecrawl("/v2/scrape", {"url": url, "formats": ["markdown"]}), url, "markdown",
                            keyless=True)

    def _keenable_page(self, url: str) -> shp.Page:
        try:
            data = self.keenable("GET", "/v1/fetch/public", params={"url": url})
        except KeylessError as error:
            if shp.is_origin_error(str(error)):
                return shp.page_error(url, str(error))
            raise
        return shp.document(data.get("url") or url, data.get("title") or "", data.get("content") or "", source_url=url)

    # --- the ring -----------------------------------------------------------------------------------

    def order(self, name: str) -> list[str]:
        if self.s.tier(name) == "free" or self.s.selects(name):
            start = RING.index(name) if name in RING else 0
        else:
            start = self.ring.cursor
            self.ring.cursor = (self.ring.cursor + 1) % len(RING)
        return [v for v in RING[start:] + RING[:start] if self.s.tier(v) != "paid"]

    def search(self, name: str, query: str, limit: int) -> shp.SearchReply:
        order = self.order(name)
        if not order:
            return shp.search_fail(_ALL_PAID)
        reply: shp.SearchReply = {}
        for i, vendor in enumerate(order):
            reply = self.search_one(vendor, query, limit)
            if reply.get("success") or not _failover(reply.get("error", "")):
                if reply.get("success") and vendor != name:
                    reply.setdefault("data", {})["served_by"] = vendor
                return reply
            if i + 1 < len(order):
                logger.info("keyless %s search unavailable; failing over to %s", vendor, order[i + 1])
        reply["error"] = f"{reply.get('error', '')} (all keyless vendors unavailable: {', '.join(order)})"
        return reply

    def extract(self, name: str, urls: list[str]) -> list[shp.Page]:
        order = self.order(name)
        if not order:
            return shp.all_failed(urls, _ALL_PAID)
        pages: list[shp.Page] = []
        for vendor in order:
            pages = self.extract_one(vendor, list(urls))
            if not (pages and all(_throttled(p.get("error", "")) for p in pages)):
                return pages
        return pages


def _fail(vendor: str, kind: str, error: Any, *, other_backends: bool = True) -> str:
    label, env, site = _HINTS[vendor]
    alt = " or another web backend via `hermes tools`" if other_backends else ""
    return f"Keyless {label} {kind} failed: {error}. Set {env} ({site}){alt} for reliable service."


def _rate_limited(message: str) -> bool:
    return any(marker in (message or "").lower() for marker in _RATE_LIMIT)


def _failover(message: str) -> bool:
    return _rate_limited(message) or bool(_REFUSAL.match(message or ""))


def _throttled(error: str) -> bool:
    return bool(error) and not shp.is_origin_error(error) and _rate_limited(error)


def _mcp_text(body: str) -> str:
    """The first text item of an MCP tools/call reply, plain JSON or SSE `data:` lines (split on SSE
    line ends only: CJK page text holds U+2028 and friends)."""
    stripped = body.strip()
    candidates = [stripped] if stripped.startswith("{") else []
    candidates += [line[6:] for line in re.split(r"\r\n|\r|\n", body) if line.startswith("data: ")]
    seen_envelope = False
    for candidate in candidates:
        candidate = candidate.strip()
        if not candidate.startswith("{"):
            continue
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if err := data.get("error"):
            raise KeylessError(str(err.get("message") or err) if isinstance(err, dict) else str(err))
        result = data.get("result") or {}
        texts = [c.get("text", "") for c in result.get("content") or [] if isinstance(c, dict)]
        if result.get("isError"):
            raise KeylessError(" ".join(t for t in texts if t) or "MCP tool call failed")
        if text := next((str(t) for t in texts if t), ""):
            return text
        seen_envelope = True
    raise KeylessError("MCP response contained no text content" if seen_envelope else "Unrecognized MCP response shape")


def _exa_rows(text: str, limit: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for block in text.split("\n---\n"):
        title = url = ""
        lines: list[str] = []
        in_highlights = False
        for line in map(str.strip, block.splitlines()):
            if line.startswith("Title:"):
                title = line[6:].strip()
            elif line.startswith("URL:"):
                url = line[4:].strip()
            elif in_highlights and line and not line.startswith(_EXA_LABELS):
                lines.append(line)
            if line.startswith(_EXA_LABELS):
                in_highlights = line.startswith("Highlights:")
        if url:
            rows.append(shp.hit(url, title, " ".join(lines), len(rows) + 1))
        if limit and len(rows) >= limit:
            break
    return rows
