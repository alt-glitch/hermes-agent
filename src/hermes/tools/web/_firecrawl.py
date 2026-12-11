"""Firecrawl: a key or a self-hosted instance (`FIRECRAWL_API_KEY`, `FIRECRAWL_API_URL`), the keyless
public cloud when Firecrawl is selected without credentials, or the managed Nous Tool Gateway.

The v2 REST API is what the vendor SDK speaks (`POST /v2/search`, `POST /v2/scrape`, a bearer key
and the SDK's `origin` attribution in the body); it is called directly. Every scraped page is judged
again under the URL Firecrawl reports it fetched (a redirect target), before its text is used.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin

from hermes.tools.net import Http, HttpError
from hermes.tools.web import _shapes as shp
from hermes.tools.web._settings import NOUS, WebSettings, selection_error

logger = logging.getLogger("hermes.tools.web")

CLOUD = "https://api.firecrawl.dev"
SDK_ORIGIN = "python-sdk@4.53.2"
# The scrape options the SDK sends with every scrape (its defaults), in its order.
SCRAPE_DEFAULTS = {"onlyMainContent": True, "skipTlsVerification": True, "removeBase64Images": True,
                   "fastMode": False, "blockAds": True, "storeInCache": True, "maxAge": 14_400_000}
_TIMEOUT_MSG = "Scrape timed out after 60s — page may be too large or unresponsive. Try browser_exec instead."
_UNCONFIGURED = ("Web tools are not configured. Set FIRECRAWL_API_KEY for cloud Firecrawl or set FIRECRAWL_API_URL "
                 "for a self-hosted Firecrawl instance.")

# (url, title) -> refusal entry or None; the extract pipeline's policy and SSRF judgement.
Gate = Callable[[str, str], "shp.Page | None"]


@dataclass(frozen=True, slots=True)
class Route:
    base: str
    key: str            # "" sends no Authorization header
    keyless: bool       # the public cloud's anonymous mode: the minimal REST payload


def direct(s: WebSettings) -> Route | None:
    key, url = s.env("FIRECRAWL_API_KEY"), s.env("FIRECRAWL_API_URL").rstrip("/")
    if key or url:
        return Route(url or CLOUD, key, False)
    if s.selects("firecrawl"):
        return Route(CLOUD, "", True)
    return None


def gateway_ready(s: WebSettings) -> bool:
    return bool(s.entitled_gateway_token())


def available(s: WebSettings) -> bool:
    def usable(selected: str | None) -> bool:
        if selected == NOUS:
            return gateway_ready(s)
        return direct(s) is not None or (selected is None and gateway_ready(s))
    return any(usable(s.capability_selection(c)) for c in ("search", "extract"))


def uses_ring(s: WebSettings, capability: str) -> bool:
    """No direct credentials, the managed route not chosen for *capability*, and the free tier allows it."""
    if s.env("FIRECRAWL_API_KEY") or s.env("FIRECRAWL_API_URL"):
        return False
    if s.capability_selection(capability) == NOUS or (gateway_ready(s) and not s.selects("firecrawl")):
        return False
    return s.use_keyless("firecrawl", "")


def route(s: WebSettings, capability: str) -> Route:
    """Strict selection: `nous` is the gateway only; another stored backend is direct only; a
    never-configured install takes direct credentials, else the gateway. Raises ValueError."""
    selected = s.capability_selection(capability)
    managed = Route(s.gateway_url("firecrawl"), s.entitled_gateway_token(), False) if gateway_ready(s) else None
    if selected == NOUS:
        if managed is None:
            raise ValueError(selection_error(
                NOUS, "the Nous Tool Gateway is not available (not entitled or unreachable)"))
        return managed
    if selected is not None or s.selects("firecrawl"):
        if (found := direct(s)) is None:
            raise ValueError(selection_error(
                selected or "firecrawl", "neither FIRECRAWL_API_KEY nor FIRECRAWL_API_URL is set"))
        return found
    if (found := direct(s) or managed) is None:
        raise ValueError(_UNCONFIGURED + " Managed Firecrawl web tools need a Nous subscription and a Nous login: "
                         "run `hermes login` or set FIRECRAWL_API_KEY.")
    return found


def _post(s: WebSettings, http: Http, r: Route, path: str, body: dict[str, Any], timeout: float) -> Any:
    headers = {"Content-Type": "application/json"}
    if r.key:
        headers["Authorization"] = f"Bearer {r.key}"
    payload = body if r.keyless else {**body, "origin": SDK_ORIGIN}
    # The SDK joins an absolute path onto the base, so a self-hosted URL's own path is dropped.
    url = r.base + path if r.keyless else urljoin(r.base + "/", path)
    try:
        return http.post(s.endpoints.url(url), json_body=payload, headers=headers, timeout=timeout).json()
    except HttpError as error:
        if r.keyless:
            raise RuntimeError(f"HTTP {error.status}: {error.text().strip()[:300]}") from error
        detail = error.json()
        message = detail.get("error") if isinstance(detail, dict) else None
        raise RuntimeError(f"{message or error.text().strip() or error}") from error


def search_rows(reply: Any) -> list[dict[str, Any]]:
    """Search rows across the REST, SDK and gateway shapes (`data` as a list, or `data.web`)."""
    if not isinstance(reply, dict):
        return []
    data = reply.get("data")
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    candidates = [data.get("web"), data.get("results")] if isinstance(data, dict) else []
    for candidate in [*candidates, reply.get("web"), reply.get("results")]:
        if isinstance(candidate, list) and (rows := [r for r in candidate if isinstance(r, dict)]):
            return rows
    return []


def search(s: WebSettings, http: Http, query: str, limit: int) -> shp.SearchReply:
    r = route(s, "search")
    logger.info("Firecrawl search: '%s' (limit=%d)", query, limit)
    try:
        rows = search_rows(_post(s, http, r, "/v2/search", {"query": query, "limit": limit}, 60.0))
    except Exception as error:
        return shp.search_fail(f"Firecrawl search failed: {error}")
    if r.keyless:
        return shp.search_ok(rows)
    # The SDK reads each row into its web-result model: these five fields, in this order.
    return shp.search_ok([{k: row.get(k) for k in ("url", "title", "description", "position", "category")}
                          for row in rows])


def scraped_page(reply: Any, url: str, fmt: str | None, *, keyless: bool = False) -> shp.Page:
    data = reply.get("data") if isinstance(reply, dict) else None
    payload: dict[str, Any] = data if isinstance(data, dict) else reply if isinstance(reply, dict) else {}
    found = payload.get("metadata")
    metadata: dict[str, Any] = found if isinstance(found, dict) else {}
    final = metadata.get("url") or url
    markdown, html = payload.get("markdown"), payload.get("html")
    if keyless:
        page = shp.document(final, metadata.get("title") or "", markdown or html or "", source_url=url)
    else:
        metadata = {**metadata, "sourceURL": metadata.get("sourceURL") or metadata.get("source_url") or url}
        content = markdown if fmt == "markdown" or (fmt is None and markdown) else html or markdown or ""
        page = {"url": final, "title": metadata.get("title", ""), "content": content, "raw_content": content,
                "metadata": metadata}
    return shp.with_origin_status(page, metadata.get("statusCode", metadata.get("status_code")), metadata.get("error"))


def _error(url: str, error: str, *, title: str = "", raw: bool = False) -> shp.Page:
    return {"url": url, "title": title, "content": "", **({"raw_content": ""} if raw else {}), "error": error}


def scrape(s: WebSettings, http: Http, url: str, fmt: str | None, gate: Gate) -> shp.Page:
    """One page: policy first, the scrape (60 s on both sides), then the redirect target judged again."""
    if (refusal := gate(url, "")) is not None:
        return {key: value for key, value in refusal.items() if key != "raw_content"}
    formats = [fmt] if fmt in ("markdown", "html") else ["markdown", "html"]
    try:
        r = route(s, "extract")
        logger.info("Firecrawl scraping: %s", url)
        body = {"url": url, **SCRAPE_DEFAULTS, "formats": formats, "timeout": 60_000, "mobile": False}
        reply = _post(s, http, r, "/v2/scrape", body, 60.0)
    except TimeoutError:
        return _error(url, _TIMEOUT_MSG)
    except Exception as error:
        return _error(url, str(error), raw=True)
    page = scraped_page(reply, url, fmt)
    if page["url"] != url and (refusal := gate(page["url"], page["title"])) is not None:
        return refusal
    return page
