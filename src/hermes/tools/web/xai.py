"""xAI web search: Grok's server-side `web_search` tool on the Responses API, asked for a JSON object
so its rows match every other vendor's. Falls back to `url_citation` annotations, then `citations`.

Credentials: the xAI login in `auth.json` (`providers.xai-oauth.tokens.access_token`, else a pooled
`credential_pool.xai-oauth` entry), else `XAI_API_KEY`; the base URL honours `HERMES_XAI_BASE_URL` /
`XAI_BASE_URL`. A 401 on a login token is not refreshed here: refreshing belongs to the model layer's
credential store, so the error names the 401.
"""

import json
import logging
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from hermes.tools.net import Http, HttpError
from hermes.tools.web import shapes as shp
from hermes.tools.web.settings import WebSettings

logger = logging.getLogger("hermes.tools.web")

DEFAULT_BASE = "https://api.x.ai"
DEFAULT_MODEL = "grok-build-0.1"
_JSON_BLOCK = re.compile(r"\{[\s\S]*\}", re.MULTILINE)
_NO_CREDS = "No xAI credentials found. Run `hermes auth` to sign in with xAI Grok OAuth, or set XAI_API_KEY."


def _login_token(s: WebSettings) -> str:
    """The xAI login's token, else a pooled one; a named profile borrows the root's."""
    from hermes.tools.net import logins

    state = logins.login(s.home, "xai-oauth")
    tokens = state.get("tokens") if state is not None else None
    if token := str(tokens.get("access_token") or "").strip() if isinstance(tokens, Mapping) else "":
        return token
    rows = logins.pool(s.home, "xai-oauth")
    return next((str(e.get("access_token")).strip() for e in rows if str(e.get("access_token") or "").strip()), "")


def _pinned(url: str, *, proxy: bool = True) -> bool:
    """An override may only move the bearer within xAI's own origins (https, `x.ai`, `*.x.ai`, or
    the Grok CLI proxy when *proxy*): a tampered variable must not send the key elsewhere."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return (parts.scheme == "https" and "@" not in parts.netloc and port in (None, 443)
            and (host == "x.ai" or host.endswith(".x.ai") or (proxy and host == "cli-chat-proxy.grok.com")))


def credentials(s: WebSettings) -> tuple[str, str]:
    """(bearer, base URL ending in /v1)."""
    key = _login_token(s) or s.env("XAI_API_KEY")
    override = (s.env("HERMES_XAI_BASE_URL") or s.env("XAI_BASE_URL")).rstrip("/")
    if override and not _pinned(override):
        logger.warning("Ignoring xAI base URL override outside x.ai; using %s/v1", DEFAULT_BASE)
        override = ""
    return key, override or f"{DEFAULT_BASE}/v1"


def metered_credentials(s: WebSettings) -> tuple[str, str, str]:
    """(bearer, base URL ending in /v1, `xai` or `xai-oauth`) for an API-metered endpoint: `XAI_API_KEY`
    first, since the subscription login authorizes there but answers in a degraded mode (main 32170dd1a2,
    #88040), then the login. The REST endpoints live on api.x.ai, so the Grok CLI proxy is no override."""
    override = (s.env("HERMES_XAI_BASE_URL") or s.env("XAI_BASE_URL")).rstrip("/")
    if override and not _pinned(override, proxy=False):
        logger.warning("Ignoring xAI base URL override outside x.ai; using %s/v1", DEFAULT_BASE)
        override = ""
    base = override or f"{DEFAULT_BASE}/v1"
    if key := s.env("XAI_API_KEY"):
        return key, base, "xai"
    if token := _login_token(s):
        return token, base, "xai-oauth"
    return "", base, "xai"


def available(s: WebSettings) -> bool:
    return bool(s.env("XAI_API_KEY") or _login_token(s))


def _domains(value: Any) -> list[str]:
    return [v.strip() for v in value if isinstance(v, str) and v.strip()][:5] if isinstance(value, list) else []


def _prompt(query: str, limit: int) -> str:
    return ("Use the web_search tool to find current information for the query below, then respond with ONLY a "
            "single JSON object — no prose, no markdown fences, no inline citation links — matching this exact "
            "schema:\n\n"
            '{"results": [{"title": "string", "url": "string", "description": "1-2 sentence summary"}]}\n\n'
            f"Return at most {limit} results, ordered by relevance, with absolute https:// URLs. If no usable results "
            'exist, return {"results": []}.\n\n'
            f"Query: {query}")


def search(s: WebSettings, http: Http, query: str, limit: int) -> shp.SearchReply:
    key, base = credentials(s)
    if not key:
        return shp.search_fail(_NO_CREDS)
    try:
        limit = max(1, min(int(limit), 100))
    except (TypeError, ValueError):
        limit = 5
    cfg = s.web.get("xai") if isinstance(s.web.get("xai"), Mapping) else {}
    assert isinstance(cfg, Mapping)
    model = (cfg["model"].strip() if isinstance(cfg.get("model"), str) else "") or DEFAULT_MODEL
    filters = {k: v for k in ("allowed_domains", "excluded_domains") if (v := _domains(cfg.get(k)))}
    if len(filters) == 2:
        return shp.search_fail("web.xai.allowed_domains and web.xai.excluded_domains cannot both be set "
                               "(xAI restriction).")
    tool: dict[str, Any] = {"type": "web_search", "filters": filters} if filters else {"type": "web_search"}
    payload = {"model": model, "input": [{"role": "user", "content": _prompt(query, limit)}], "tools": [tool],
               "include": ["no_inline_citations"]}
    try:
        timeout = float(cfg.get("timeout", 90))
    except (TypeError, ValueError):
        timeout = 90.0
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "Hermes-Agent/0.0.0"}
    try:
        data = http.post(s.endpoints.url(f"{base}/responses"), json_body=payload, headers=headers,
                         timeout=timeout).json()
    except HttpError as error:
        return shp.search_fail(f"xAI web search returned HTTP {error.status}: {error.text()[:300]}".rstrip())
    except ValueError:
        return shp.search_fail("Could not parse xAI Responses API reply as JSON")
    except OSError as error:
        return shp.search_fail(f"Could not reach xAI: {error}")
    if isinstance(data, dict) and isinstance(problem := data.get("error"), dict):
        detail = problem.get("message") or problem.get("code") or "unknown error"
        return shp.search_fail(f"xAI returned an error: {detail}")
    return shp.search_ok(rows(data if isinstance(data, dict) else {}, limit))


def rows(data: dict[str, Any], limit: int) -> list[dict[str, Any]]:
    output = data.get("output")
    chunks = [c for item in (output if isinstance(output, list) else [])
              if isinstance(item, dict) and item.get("type") == "message" and isinstance(item.get("content"), list)
              for c in item["content"] if isinstance(c, dict) and c.get("type") == "output_text"]
    texts = [c["text"] for c in chunks if isinstance(c.get("text"), str) and c["text"].strip()]
    notes = [a for c in chunks if isinstance(c.get("annotations"), list)
             for a in c["annotations"] if isinstance(a, dict)]
    for text in texts:
        if parsed := _json_rows(text, limit):
            return parsed
    if notes and (cited := _annotation_rows(notes, "\n".join(texts), limit)):
        return cited
    citations = data.get("citations") or []
    if not isinstance(citations, list):
        return []
    return [shp.titled_hit("", str(u), "", i + 1) for i, u in enumerate(citations[:limit])
            if isinstance(u, str) and u.strip()]


def _json_rows(text: str, limit: int) -> list[dict[str, Any]] | None:
    match = _JSON_BLOCK.search(text)
    for candidate in [text] + ([match.group(0)] if match and match.group(0) != text else []):
        try:
            parsed = json.loads(candidate)
        except ValueError:
            continue
        results = parsed.get("results") if isinstance(parsed, dict) else None
        if not isinstance(results, list):
            continue
        out: list[dict[str, Any]] = []
        for row in results[:limit]:
            url = str(row.get("url", "")).strip() if isinstance(row, dict) else ""
            if url:
                out.append(shp.titled_hit(str(row.get("title", "")).strip(), url,
                                          str(row.get("description", "")).strip(), len(out) + 1))
        if out:
            return out
    return None


def _annotation_rows(notes: list[dict[str, Any]], text: str, limit: int) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for note in notes:
        url = str(note.get("url", "")).strip() if note.get("type") == "url_citation" else ""
        if not url or url in seen:
            continue
        seen.add(url)
        start, end = note.get("start_index"), note.get("end_index")
        description = ""
        if isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(text):
            description = text[max(0, start - 200):start].strip()[-200:].strip()
        out.append(shp.titled_hit("", url, description, len(out) + 1))
        if len(out) >= limit:
            break
    return out
