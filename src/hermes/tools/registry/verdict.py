"""Whether a tool's result says its call failed, read as `main` reads it (`agent/display._detect_tool_failure`,
the one reading behind its `is_error` everywhere: the tool line's mark, `tool.completed`, the gateway's
`tool.failed`, stream-json, ACP and the observer hooks' status).

A JSON object is judged by its top-level shape, never by data nested inside it (a page's own validation message in
a successful browser result is not a failure); a write that landed is never a failure, nor is a harness refusal of
a redundant call (`guardrail_refusal`); plain text fails when it says so near its start.
"""

import json
import re
from collections.abc import Mapping

# A quoted "error"/"failed" in the head marks a failure unless its value is empty: successful payloads carry
# `"error": null` per item and `"failed": 0` counts (main b5b4918771).
_MARKER = re.compile(r'"(?:error|failed)"(?!\s*:\s*(?:null|false|0|""|\[\]|\{\})\s*(?:[,}\]]|$))', re.IGNORECASE)
_RATE_LIMIT = re.compile(r"rate[\s_-]?limit|too many requests|\b429\b", re.IGNORECASE)
_RETRY_AFTER_KEYS = ("retry_after", "retryAfter", "retry_after_seconds", "retry_after_ms")
_FAILED_STATUSES = frozenset({"failed", "error"})  # not "timeout": process(wait) says it for a job still running


def reads_failed(tool: str, result: str) -> bool:
    """True when *result*, what *tool*'s handler returned, says the call failed."""
    data = _parsed(result)
    if _landed(tool, data):
        return False
    if isinstance(data, dict) and data.get("guardrail_refusal") is True:
        return False
    if isinstance(data, dict) and data.get("user_summary"):
        return True
    if tool == "terminal":
        code = data.get("exit_code") if isinstance(data, dict) else None
        return code is not None and code != 0
    if isinstance(data, dict):
        error = data.get("error") or data.get("message")
        if error and (data.get("success") is False or "error" in data):
            return True
        return _shape_failed(data)
    return any(m.start() < 500 for m in _MARKER.finditer(result[:600])) or result.startswith("Error")


def write_landed(tool: str, result: str) -> bool:
    """A file mutation whose result proves the write landed (`main`'s file_mutation_result_landed)."""
    return _landed(tool, _parsed(result))


def throttled(result: str) -> bool:
    """A failed result that says the backend throttled the call: a retry-after field, a 429 status, or rate-limit
    words in its error (`main`'s is_rate_limited; only meaningful for a result already judged failed)."""
    data = _parsed(result.strip())
    if data is None:
        return bool(_RATE_LIMIT.search(result[:500]))
    if not isinstance(data, dict):
        return False
    if any(data.get(k) for k in _RETRY_AFTER_KEYS) or 429 in (data.get("status"), data.get("status_code"),
                                                              data.get("code")):
        return True
    error = data.get("error")
    text = error.get("message") or error.get("code") if isinstance(error, dict) else error
    return isinstance(text, str) and bool(_RATE_LIMIT.search(text))


def _parsed(result: str) -> object:
    try:
        return json.loads(result)
    except (ValueError, RecursionError):
        return None


def _landed(tool: str, data: object) -> bool:
    """A file mutation whose result proves the write landed (main da0ddbf88a: diagnostics beside it are no failure)."""
    if tool not in ("write_file", "patch") or not isinstance(data, dict) or data.get("error"):
        return False
    return "bytes_written" in data if tool == "write_file" else data.get("success") is True


def _shape_failed(data: Mapping[str, object]) -> bool:
    """A failure by shape rather than by a top-level error (main 28734be0e5): a failed/error `status`, or a
    `results` batch where every item carries an error (delegate_task with every child interrupted)."""
    if str(data.get("status", "")).lower() in _FAILED_STATUSES:
        return True
    items = data.get("results")
    return isinstance(items, list) and bool(items) and all(isinstance(i, dict) and i.get("error") for i in items)
