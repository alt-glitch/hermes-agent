"""A child's result entry: the JSON object the parent model reads for one task, built from how the
child's turn ended, in `main`'s key order (optional keys only when they apply), and the summary
budget that keeps a batch of summaries from flooding the parent's window.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from hermes.agent.delegation._texts import text
from hermes.agent.events import EndReason, TurnResult
from hermes.core.redact import Mode, Redactor

DEFAULT_MAX_SUMMARY_CHARS = 24_000
_TARGET_KEYS = frozenset({"cwd", "destination_path", "directory", "dst", "endpoint", "file_path", "new_path",
                          "old_path", "path", "source_path", "src", "target_path", "url", "urls"})
_URL_KEYS = frozenset({"endpoint", "url", "urls"})
_ERROR_STATUSES = {"error", "failed", "failure", "timeout"}
_RESUME_MODES = {
    **dict.fromkeys(("rate_limit", "upstream_rate_limit", "timeout", "overloaded", "server_error"), "AUTO_AT"),
    "content_policy_blocked": "HANDOFF",
    **dict.fromkeys(("context_overflow", "payload_too_large", "image_too_large", "image_corrupt",
                     "thinking_signature", "invalid_encrypted_content"), "REPAIR_THEN_CONTINUE"),
}


@dataclass(slots=True)
class SchemaVerdict:
    schema: Mapping[str, Any] | None = None
    errors: list[str] = field(default_factory=list)
    retries: int = 0


@dataclass(slots=True)
class Outcome:
    """How one child's run ended, as the entry needs it."""

    index: int
    result: TurnResult
    rows: Sequence[Mapping[str, Any]]          # the child's transcript
    duration: float
    model: str
    tokens: tuple[int, int]
    failure_text: str = ""                     # the user-facing copy of a model failure
    verdict: SchemaVerdict = field(default_factory=SchemaVerdict)


def build(outcome: Outcome) -> dict[str, Any]:
    result = outcome.result
    summary, status, exit_reason, error = _ending(outcome)
    usable = bool(summary) and summary.strip() != "(empty)"
    api_calls = result.api_calls + (1 if result.reason is EndReason.MODEL_ERROR else 0)
    entry: dict[str, Any] = {
        "task_index": outcome.index, "status": status, "summary": summary, "api_calls": api_calls,
        "duration_seconds": round(outcome.duration, 2), "model": outcome.model, "exit_reason": exit_reason,
        "truncated": exit_reason == "max_iterations",
        "tokens": {"input": outcome.tokens[0], "output": outcome.tokens[1]},
        "tool_trace": tool_trace(outcome.rows), "cost_usd": 0.0, "cost_status": "unknown"}
    if status == "failed":
        entry["error"] = error or text("errors", "no_response")
        if result.failure is not None:
            entry["failure_reason"] = result.failure.reason.value
    elif error:
        entry["error"] = error
    verdict = outcome.verdict
    if verdict.schema is not None:
        entry["schema_valid"] = not verdict.errors
        if verdict.retries:
            entry["schema_retries"] = verdict.retries
        if verdict.errors:
            entry["schema_errors"] = verdict.errors
            if usable:
                retried = text("schema_note_retried") if verdict.retries else ""
                entry["schema_note"] = text("schema_note").format(retried=retried)
    if missed := "\n".join(result.unsent_steers).strip():
        entry["missed_steer"] = missed
        note = text("missed_steer").format(text=missed)
        entry["summary"] = f"{summary}\n\n{note}" if summary else note
    if mode := resume_mode(entry):
        entry["resume_mode"] = mode
    return entry


def _ending(outcome: Outcome) -> tuple[str, str, str, str]:
    """`(summary, status, exit_reason, error)`."""
    result = outcome.result
    match result.reason:
        case EndReason.INTERRUPTED:
            partial = last_assistant_text(outcome.rows)
            return partial or text("errors", "interrupted"), "interrupted", "interrupted", ""
        case EndReason.MODEL_ERROR | EndReason.TRUNCATED:
            failure = result.failure
            error = (f"HTTP {failure.status}: {failure.message}" if failure is not None and failure.status
                     else (failure.message if failure is not None else result.error))
            return outcome.failure_text or result.error, "failed", "error", error
        case EndReason.BUDGET:
            usable = bool(result.text) and result.text.strip() != "(empty)"
            return result.text, "completed" if usable else "failed", "max_iterations", ""
        case _:
            usable = bool(result.text) and result.text.strip() != "(empty)"
            return result.text, "completed" if usable else "failed", "completed", ""


def resume_mode(entry: Mapping[str, Any]) -> str | None:
    """How a stopped child may be resumed (`resumable_subagents`); None when it completed or was stopped."""
    status = entry.get("status")
    if status == "completed" and entry.get("exit_reason") == "completed":
        return None
    if status == "interrupted":
        return None
    if status == "unknown":
        return "AUTO_ON_BOOT"
    return _RESUME_MODES.get(str(entry.get("failure_reason") or ""), "ON_FIX")


def last_assistant_text(rows: Sequence[Mapping[str, Any]]) -> str:
    for row in reversed(rows):
        if row.get("role") == "assistant" and isinstance(row.get("content"), str) and row["content"].strip():
            return row["content"].strip()
    return ""


@dataclass(frozen=True, slots=True)
class Timeout:
    """A child whose wait ended without its result: its quiet window passed, or it froze past the
    stale threshold (`stale`)."""

    index: int
    calls: int                                 # requests started
    duration: float
    after: float                               # the window or the stale threshold
    stale: bool
    last_event_age: float
    diagnostic: str | None = None              # written when it never reached a request
    missed_steer: str = ""


def timed_out(t: Timeout) -> dict[str, Any]:
    """`main`'s timeout entry, in its key order."""
    if t.stale:
        error = text("timeout", "stale_abandoned").format(calls=t.calls, after=t.after)
    elif t.calls == 0:
        error = text("timeout", "before_first_call").format(after=t.after)
    else:
        error = text("timeout", "after_calls").format(after=t.after, calls=t.calls)
    if t.diagnostic:
        error += text("timeout", "diagnostic").format(path=t.diagnostic)
    entry: dict[str, Any] = {
        "task_index": t.index, "status": "timeout", "summary": None, "error": error, "exit_reason": "timeout",
        "api_calls": t.calls, "duration_seconds": round(t.duration, 2), "timeout_seconds": t.after,
        "timed_out_after_seconds": round(t.duration, 2),
        "timeout_phase": "before_first_llm_call" if t.calls == 0 else "after_llm_calls",
        "last_event_age": t.last_event_age, "diagnostic_path": t.diagnostic}
    if t.missed_steer:
        entry["missed_steer"] = t.missed_steer
        entry["error"] += text("timeout", "missed_steer").format(text=t.missed_steer)
    if mode := resume_mode(entry):
        entry["resume_mode"] = mode
    return entry


def fabricated(index: int, status: str, error: str) -> dict[str, Any]:
    """The entry of a child that never finished (the parent was interrupted) or raised."""
    return {"task_index": index, "status": status, "summary": None, "error": error, "api_calls": 0,
            "duration_seconds": 0}


# --- tool trace ---------------------------------------------------------------------------------


def tool_trace(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    trace: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.get("role") == "assistant":
            for call in row.get("tool_calls") or ():
                fn = call.get("function") or {}
                arguments = fn.get("arguments") or ""
                item = {"tool": fn.get("name", "unknown"), "args_bytes": _sent_length(arguments),
                        "input_summary": _input_summary(arguments)}
                trace.append(item)
                if call.get("id"):
                    by_id[call["id"]] = item
        elif row.get("role") == "tool":
            content = row.get("content") if isinstance(row.get("content"), str) else json.dumps(row.get("content"))
            meta = {"result_bytes": len(content or ""), "status": "error" if _looks_like_error(content) else "ok"}
            target = by_id.get(row.get("tool_call_id") or "")
            if target is not None:
                target.update(meta)
            elif trace:
                trace[-1].update(meta)
    return trace


def _sent_length(arguments: str) -> int:
    """The arguments as the model sent them: the transcript keeps them in canonical compact form, so
    their length is measured in the default JSON spacing models emit."""
    try:
        return len(json.dumps(json.loads(arguments)))
    except ValueError:
        return len(arguments)


def _input_summary(arguments: str) -> dict[str, Any]:
    try:
        parsed = json.loads(arguments) if arguments else None
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        return {"argument_keys": [], "targets": {}}
    targets = {}
    for key, value in parsed.items():
        if str(key).lower() in _TARGET_KEYS and (clean := _target(str(key).lower(), value)) is not None:
            targets[str(key).lower()] = clean
    return {"argument_keys": [str(k)[:128] for k in sorted(str(k) for k in parsed)][:64], "targets": targets}


def _target(key: str, value: Any) -> Any:
    if isinstance(value, list):
        cleaned = [c for c in (_target(key, v) for v in value[:16]) if c is not None]
        return cleaned or None
    if not isinstance(value, str) or not value:
        return None
    bounded = str(Redactor().redact(value))[:1024]
    if key in _URL_KEYS:
        try:
            parts = urlsplit(bounded)
            if parts.scheme and parts.netloc:
                if not parts.hostname:
                    return None
                host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
                netloc = f"{host}:{parts.port}" if parts.port is not None else host
                return urlunsplit((parts.scheme, netloc, parts.path, "", ""))
        except ValueError:
            return None
    return bounded


def _looks_like_error(content: str | None) -> bool:
    if not content:
        return False
    if content.lstrip().startswith(("{", "[")):
        try:
            parsed = json.loads(content)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict) and (parsed.get("error") or str(parsed.get("status") or "").strip().lower()
                                         in _ERROR_STATUSES):
            return True
    lines = content.splitlines()
    first = lines[0].strip().lower() if lines else ""
    return first.startswith(("error:", "failed:", "traceback ", "exception:"))


# --- summary budget -----------------------------------------------------------------------------


def apply_summary_budget(entries: Sequence[dict[str, Any]], cap: int, spill_dir: Path) -> None:
    """Over-cap summaries become head + tail with a footer naming the spill file that holds the whole
    text. *cap* 0 disables the budget."""
    if cap <= 0:
        return
    for entry in entries:
        summary = entry.get("summary")
        if not isinstance(summary, str) or len(summary) <= cap:
            continue
        path = _spill(spill_dir, entry.get("task_index", -1), summary)
        entry["summary"] = _head_tail(summary, cap, path)
        entry["summary_truncated"] = True
        if path:
            entry["summary_full_path"] = path


def _spill(directory: Path, index: int, summary: str) -> str | None:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"subagent-summary-{index}-{datetime.now():%Y%m%d_%H%M%S_%f}.txt"
        with path.open("x", encoding="utf-8") as fh:
            fh.write(str(Redactor().redact(summary, Mode(force=True))))
        return str(path)
    except OSError:
        return None


def _head_tail(summary: str, cap: int, path: str | None) -> str:
    head_budget = int(cap * 0.75)
    tail_budget = cap - head_budget
    head, tail = summary[:head_budget], summary[-tail_budget:]
    if (nl := head.rfind("\n")) > head_budget * 0.5:
        head = head[:nl]
    if 0 <= (nl := tail.find("\n")) < tail_budget * 0.5:
        tail = tail[nl + 1:]
    t = "truncation"
    footer = ["", text(t, "title"), text(t, "showing").format(head=len(head), tail=len(tail), total=len(summary))]
    if path:
        footer += [text(t, "saved").format(path=path), text(t, "page").format(path=path, offset=head.count("\n") + 2)]
    else:
        footer.append(text(t, "unsaved"))
    footer.append(text(t, "rule"))
    return head + text(t, "marker") + tail + "\n".join(footer)
