"""x_search: xAI's server-side `x_search` tool on the Responses API, read-only discovery on public X.

The filters are checked here before a billable call (xAI accepts a malformed date and quietly returns
nothing). A result is `degraded` when a narrowing filter was set and neither citation channel came back:
the answer then came from the model's own knowledge, not the X index. Settings are the `x_search:`
section (`model`, `reasoning_effort`, `timeout_seconds`, `retries`); credentials are an explicit
`XAI_API_KEY`, else the xAI login (`xai.metered_credentials`).
"""

import json
import logging
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from importlib.metadata import PackageNotFoundError, version

from hermes.core.json import JsonObject, JsonValue, as_array, as_object, parse_json
from hermes.core.units import seconds
from hermes.tools.net import DIRECT, Endpoints, Http, HttpError, Response
from hermes.tools.registry.types import ToolContext
from hermes.tools.web import xai
from hermes.tools.web.settings import WebSettings

logger = logging.getLogger("hermes.tools.web")

DEFAULT_MODEL = "grok-4.5"
EFFORTS = ("low", "medium", "high", "xhigh")
MAX_HANDLES = 10
_NO_CREDS = ("No xAI credentials available. Run `hermes auth add xai-oauth` to sign in with your SuperGrok "
             "subscription, or set XAI_API_KEY.")


@dataclass(frozen=True, slots=True)
class Settings:
    """The `x_search:` section, parsed once."""

    model: str
    effort: str | None
    timeout: int           # seconds, at least 30
    retries: int           # extra tries after a 5xx, a timeout or a dropped connection

    @classmethod
    def parse(cls, section: object) -> Settings:
        """A bad `reasoning_effort` is the model's to read (ValueError); other bad values fall back."""
        raw = section if isinstance(section, Mapping) else {}
        effort_value = raw.get("reasoning_effort")
        effort = str(effort_value).strip().lower() if effort_value is not None else ""
        if effort and effort not in EFFORTS:
            raise ValueError(f"x_search.reasoning_effort must be one of: {', '.join(EFFORTS)} (got {effort_value!r})")
        return cls(str(raw.get("model") or "").strip() or DEFAULT_MODEL, effort or None,
                   _int(raw.get("timeout_seconds", 180), 180, 30), _int(raw.get("retries", 2), 2, 0))


def _int(value: object, default: int, floor: int) -> int:
    if not isinstance(value, int | float | str):
        return default
    try:
        return max(floor, int(value))
    except (ValueError, OverflowError):
        return default


@dataclass(frozen=True, slots=True)
class Search:
    """The validated call: the `x_search` tool definition and the names of the narrowing filters set."""

    query: str
    tool: JsonObject
    filters: tuple[str, ...]

    @classmethod
    def parse(cls, args: Mapping[str, object], today: date) -> Search:
        allowed = _handles(args.get("allowed_x_handles"), "allowed_x_handles")
        excluded = _handles(args.get("excluded_x_handles"), "excluded_x_handles")
        if allowed and excluded:
            raise ValueError("allowed_x_handles and excluded_x_handles cannot be used together")
        start, end = str(args.get("from_date") or ""), str(args.get("to_date") or "")
        _window(_day(start, "from_date"), _day(end, "to_date"), today)
        tool: JsonObject = {"type": "x_search"}
        filters = []
        for key, value in (("allowed_x_handles", list[JsonValue](allowed)),
                           ("excluded_x_handles", list[JsonValue](excluded)),
                           ("from_date", start.strip()), ("to_date", end.strip())):
            if value:
                tool[key] = value
                filters.append(key)
        if args.get("enable_image_understanding"):
            tool["enable_image_understanding"] = True
        if args.get("enable_video_understanding"):
            tool["enable_video_understanding"] = True
        return cls(str(args.get("query") or "").strip(), tool, tuple(filters))


def _handles(value: object, name: str) -> list[str]:
    items = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    cleaned = [h for h in (str(item or "").strip().lstrip("@") for item in items) if h]
    if len(cleaned) > MAX_HANDLES:
        raise ValueError(f"{name} supports at most {MAX_HANDLES} handles")
    return cleaned


def _day(value: str, name: str) -> date | None:
    raw = value.strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError as error:
        raise ValueError(f"{name} must be YYYY-MM-DD (got {raw!r})") from error


def _window(start: date | None, end: date | None, today: date) -> None:
    if start and end and start > end:
        raise ValueError(f"from_date ({start.isoformat()}) must be on or before to_date ({end.isoformat()})")
    if start is not None and start > today:
        raise ValueError(f"from_date ({start.isoformat()}) is in the future; X Search only indexes past posts "
                         f"(today UTC is {today.isoformat()})")


def x_search(args: Mapping[str, object], ctx: ToolContext) -> str:
    return x_search_with(args, ctx, DIRECT)


def x_search_with(args: Mapping[str, object], ctx: ToolContext, endpoints: Endpoints) -> str:
    """*endpoints* moves xAI's origin (a test's stand-in)."""
    query = args.get("query", "")
    if not isinstance(query, str) or not query.strip():
        return _refusal("query is required for x_search")
    key, base, source = xai.metered_credentials(WebSettings.read(ctx))
    if not key:
        return _refusal(_NO_CREDS)
    try:
        search = Search.parse(args, datetime.now(UTC).date())
        settings = Settings.parse(ctx.config.get("x_search"))
    except ValueError as error:
        return _refusal(str(error))
    payload: JsonObject = {"model": settings.model, "input": [{"role": "user", "content": search.query}],
                           "tools": [search.tool], "store": False}
    if settings.effort:
        payload["reasoning"] = {"effort": settings.effort}
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": _user_agent()}
    try:
        data = parse_json(_post(ctx, endpoints.url(f"{base}/responses"), headers, payload, settings).body)
    except HttpError as error:
        logger.error("x_search failed: %s", error)
        return _failure(_vendor_message(error), "HTTPError")
    except TimeoutError:
        logger.error("x_search timed out after %s seconds", settings.timeout)
        return _failure(f"xAI x_search timed out after {settings.timeout} seconds", "ReadTimeout")
    except ValueError as error:
        return _failure(str(error), "JSONDecodeError")
    except OSError as error:
        logger.error("x_search failed: %s", error)
        return _failure(str(error), "ConnectionError")
    reply = as_object(data) or {}
    citations = as_array(reply.get("citations")) or []
    inline = _inline_citations(reply)
    degraded = bool(search.filters) and not citations and not inline
    return json.dumps({
        "success": True, "provider": "xai", "credential_source": source, "tool": "x_search",
        "model": settings.model, "query": search.query, "answer": _answer(reply), "citations": citations,
        "inline_citations": inline, "degraded": degraded,
        "degraded_reason": f"no citations returned despite filters: {', '.join(search.filters)}" if degraded else None,
    }, ensure_ascii=False)


def _post(ctx: ToolContext, url: str, headers: Mapping[str, str], payload: JsonObject,
          settings: Settings) -> Response:
    """POST, tried again after a 5xx, a timeout or a dropped connection; the last failure is raised."""
    http = Http(ctx.environ, cancel=ctx.cancel, timeout=seconds(settings.timeout))
    for attempt in range(settings.retries + 1):
        try:
            return http.post(url, headers=headers, json_body=payload)
        except HttpError as error:
            if error.status < 500 or attempt >= settings.retries:
                raise
            detail: object = _vendor_message(error)
        except (TimeoutError, ConnectionError) as error:
            if attempt >= settings.retries:
                raise
            detail = error
        logger.warning("x_search failure on attempt %s/%s: %s", attempt + 1, settings.retries + 1, detail)
        ctx.cancel.wait(seconds(min(5.0, 1.5 * (attempt + 1))))
        ctx.cancel.check()
    raise AssertionError("unreachable: the last attempt returns or raises")


def _user_agent() -> str:
    try:
        return f"Hermes-Agent/{version('hermes-agent')}"
    except PackageNotFoundError:
        return "Hermes-Agent"


def _vendor_message(error: HttpError) -> str:
    """xAI's `{code, error}` body as `code: message`, else the body's text, else the status line."""
    payload = error.json()
    if not isinstance(payload, dict):
        text = error.text().strip()
        if text:
            return text[:500]
        kind = "Client" if error.status < 500 else "Server"
        return f"{error.status} {kind} Error: {error.reason} for url: {error.url}"
    code = str(payload.get("code") or "").strip()
    message = str(payload.get("error") or "").strip() or str(payload)
    return f"{code}: {message}" if code and code not in message else message


def _refusal(message: str) -> str:
    return json.dumps({"error": message}, ensure_ascii=False)


def _failure(message: str, kind: str) -> str:
    return json.dumps({"success": False, "provider": "xai", "tool": "x_search", "error": message,
                       "error_type": kind}, ensure_ascii=False)


def _contents(reply: JsonObject) -> Iterator[JsonObject]:
    for item in as_array(reply.get("output")) or []:
        message = as_object(item)
        if message is not None and message.get("type") == "message":
            yield from (part for c in as_array(message.get("content")) or [] if (part := as_object(c)) is not None)


def _answer(reply: JsonObject) -> str:
    if text := str(reply.get("output_text") or "").strip():
        return text
    parts = (str(c.get("text") or "").strip() for c in _contents(reply) if c.get("type") in ("output_text", "text"))
    return "\n\n".join(p for p in parts if p).strip()


def _inline_citations(reply: JsonObject) -> list[JsonValue]:
    notes = (as_object(a) for c in _contents(reply) for a in as_array(c.get("annotations")) or [])
    return [{"url": a.get("url", ""), "title": a.get("title", ""), "start_index": a.get("start_index"),
             "end_index": a.get("end_index")} for a in notes if a is not None and a.get("type") == "url_citation"]
