"""The result shapes every vendor returns, key order included (it reaches the model as JSON), and the
reading of a target page's own HTTP status inside a vendor's successful reply."""
from __future__ import annotations

import json
import re
from typing import Any

Page = dict[str, Any]
SearchReply = dict[str, Any]

_ORIGIN_ERROR = re.compile(r"HTTP \d{3} from origin(?::|$)")
_EXA_CRAWL = re.compile(r"\bCRAWL_(?:HTTP_(\d{3})|(NOT_FOUND))\s*$")
_KEENABLE_ORIGIN = re.compile(r"the (?:target server|page does not exist)\b", re.IGNORECASE)


def search_ok(rows: list[dict[str, Any]]) -> SearchReply:
    return {"success": True, "data": {"web": rows}}


def search_fail(error: str) -> SearchReply:
    return {"success": False, "error": error}


def hit(url: str, title: str, description: str, position: int) -> dict[str, Any]:
    return {"url": url, "title": title, "description": description, "position": position}


def titled_hit(title: str, url: str, description: str, position: int) -> dict[str, Any]:
    """Title first: the wire order of brave, searxng, ddgs, tavily and xai rows."""
    return {"title": title, "url": url, "description": description, "position": position}


def document(url: str, title: str, content: str, *, source_url: str | None = None) -> Page:
    return {"url": url, "title": title, "content": content, "raw_content": content,
            "metadata": {"sourceURL": url if source_url is None else source_url, "title": title}}


def page_error(url: str, error: str) -> Page:
    return {"url": url, "title": "", "content": "", "error": error}


def all_failed(urls: list[str], error: str) -> list[Page]:
    return [page_error(u, error) for u in urls]


def interrupted(urls: list[str]) -> list[Page]:
    return [{"url": u, "error": "Interrupted", "title": ""} for u in urls]


def is_origin_error(error: Any) -> bool:
    return isinstance(error, str) and _ORIGIN_ERROR.match(error) is not None


def origin_error(status: Any, reason: Any = None) -> str | None:
    if isinstance(status, bool):
        return None
    try:
        code = int(status)
    except (TypeError, ValueError):
        return None
    if code < 400:
        return None
    detail = str(reason or "").strip()
    return f"HTTP {code} from origin: {detail}" if detail else f"HTTP {code} from origin"


def exa_crawl_status(text: Any) -> int | None:
    match = _EXA_CRAWL.search(str(text or ""))
    if match is None:
        return None
    return int(match.group(1)) if match.group(1) else 404


def keenable_origin_error(status: Any, body: str) -> str | None:
    try:
        data = json.loads(body or "")
    except ValueError:
        return None
    message = str(data.get("message") or "").strip() if isinstance(data, dict) else ""
    return origin_error(status, message) if _KEENABLE_ORIGIN.match(message) else None


def with_origin_status(entry: Page, status: Any, reason: Any = None) -> Page:
    if error := origin_error(status, reason):
        entry["error"] = error
    return entry


def vendor_error_entry(url: str, *, status: Any = None, reason: Any = None, body: Any = None) -> Page:
    if origin := origin_error(status):
        entry = {**page_error(url, origin), "content": str(body or "")}
    else:
        entry = page_error(url, str(body or reason or "extraction failed"))
    return {**entry, "metadata": {"sourceURL": url}}
