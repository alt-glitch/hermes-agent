"""What main's Google plugin imported from Hermes' core (`agent.reasoning_effort`, `agent.retry_utils`,
`agent.bounded_response`), kept with the plugin: a plugin reaches Hermes only through `hermes_plugin`."""

import time
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

EFFORT_LADDER: tuple[str, ...] = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
"""Hermes' reasoning efforts, weakest first (main's `EFFORT_LADDER`)."""

ERROR_BODY_MAX_BYTES = 64 * 1024


def bare_gemini_model_id(model: str | None) -> str:
    """Strip Gemini's own provider prefix (`google/`, `gemini/`) from an aggregator-style model id: the id the
    request sends, which per-model rules key on."""
    name = (model or "").strip()
    for prefix in ("google/", "gemini/"):
        if name.lower().startswith(prefix):
            return name[len(prefix):].strip() or name
    return name


def parse_retry_after_seconds(value_or_headers: Any) -> float | None:
    """A `Retry-After` value (seconds or an HTTP date) or a headers mapping as seconds, at least 0; None when
    absent or unreadable."""
    raw = value_or_headers
    if raw is not None and not isinstance(raw, (str, int, float)):
        getter = getattr(raw, "get", None)
        if not callable(getter):
            return None
        raw = getter("Retry-After") or getter("retry-after")
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return max(0.0, float(raw))
    text = str(raw).strip()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    return max(0.0, when.timestamp() - time.time())


def read_streaming_error_body(response: httpx.Response, *, max_bytes: int = ERROR_BODY_MAX_BYTES) -> str:
    """A non-OK streaming body as text, at most *max_bytes* (the client's read timeout bounds the wait). Never
    raises: a read error yields what arrived, so it cannot mask the failure being reported."""
    chunks: list[bytes] = []
    total = 0
    try:
        for chunk in response.iter_bytes():
            chunks.append(chunk[: max_bytes - total])
            total += len(chunks[-1])
            if total >= max_bytes:
                break
    except httpx.HTTPError:
        pass
    return b"".join(chunks).decode("utf-8", errors="replace")
