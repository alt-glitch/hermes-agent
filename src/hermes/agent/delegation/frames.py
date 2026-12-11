"""The notice a finished background unit re-enters the conversation as (`main`'s frame inside the
`delegation-complete` envelope), and the `unknown` result recorded for a unit whose owner died."""

import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hermes.agent.delegation.texts import text
from hermes.agent.notices import Kind, Notice, notice_ref
from hermes.core import units
from hermes.core.units import EpochSeconds, Seconds
from hermes.store.delegations import Running

_DONE = ("completed", "success")
_NON_RETRYABLE = frozenset({"auth", "auth_permanent", "billing", "model_not_found", "provider_policy_blocked",
                            "data_policy_denied", "content_policy_blocked", "guardrail_blocked", "region_blocked",
                            "model_entitlement", "format_error", "reasoning_configuration"})
_TAIL_LINES = 12


def _age(seconds: Seconds) -> str:
    s = int(max(0, seconds))
    if s < 60:
        return f"{s}s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m}m"
    h, m = divmod(m, 60)
    return f"{h}h{m}m" if m else f"{h}h"


def _preamble(event: Mapping[str, Any], n_unit: int, completed_at: EpochSeconds) -> list[str]:
    group = event.get("group")
    unit = f"group '{group}' ({n_unit} subagent(s))" if group is not None else f"{n_unit} subagent(s)"
    lines = [text("frame", "batch_intro").format(unit=unit), ""]
    dispatched = event.get("dispatched_at")
    if isinstance(dispatched, int | float):
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(dispatched))
        lines.append(f"Dispatched: {stamp} ({_age(units.seconds(completed_at - dispatched))} ago)")
    if event.get("context"):
        lines.append(f"Context you provided: {event['context']}")
    role = f"Role: {event.get('role') or 'leaf'}" + (f"   Model: {event['model']}" if event.get("model") else "")
    total = event.get("total_duration_seconds", event.get("duration_seconds", "?"))
    lines.append(f"{role}   Total duration: {total}s")
    return lines


def notice(delegation_id: str, event: Mapping[str, Any], completed_at: EpochSeconds) -> Notice:
    ref = notice_ref(delegation_id)
    results = [r for r in event.get("results") or () if isinstance(r, dict)]
    goals = [str(g) for g in event.get("goals") or ()]
    n = len(goals) or len(results)
    stamped = event.get("completed_at")
    if isinstance(stamped, int | float) and not isinstance(stamped, bool) and 0 < stamped <= units.EPOCH_MAX_SECONDS:
        completed_at = units.epoch_seconds(stamped)
    lines = _preamble(event, len(results) or len(goals), completed_at)
    lines += _recovery(event)
    if event.get("error") and not results:
        lines += [text("frame", "error_head"), text("frame", "error").format(error=event["error"])]
        return Notice(Kind.DELEGATION, "\n".join(lines), ref=ref)
    for entry in sorted(results, key=lambda r: r.get("task_index", 0)):
        lines += ["", *_task(entry, goals, n)]
    return Notice(Kind.DELEGATION, "\n".join(lines), ref=ref)


def _task(entry: Mapping[str, Any], goals: list[str], n: int) -> list[str]:
    index = entry.get("task_index", 0)
    status, summary, error = entry.get("status", "?"), entry.get("summary"), entry.get("error")
    truncated = bool(entry.get("truncated") or entry.get("exit_reason") == "max_iterations")
    goal = goals[index] if index < len(goals) else entry.get("goal", "")
    icon = "⚠" if truncated else ("✓" if status in _DONE else "✗")
    header = (f"--- {icon} TASK {index + 1}/{n}" + (f": {goal}" if goal else "") + f"  (status={status}"
              + (f", api_calls={entry['api_calls']}" if entry.get("api_calls") else "")
              + (f", {entry['duration_seconds']}s" if entry.get("duration_seconds") is not None else "")
              + (", TRUNCATED: hit max_iterations — work may be incomplete" if truncated else "") + ") ---")
    lines = [header]
    if status in _DONE and summary:
        lines += [text("frame", "truncated_note")] if truncated else []
        lines.append(summary)
    elif summary:
        lines += [f"({status}: {error})"] if error else []
        lines += ["Partial output:", summary]
    else:
        lines.append(f"(no summary — status={status}" + (f": {error}" if error else "") + ")")
    reason = entry.get("failure_reason")
    if status not in _DONE and reason in _NON_RETRYABLE:
        lines.append(text("frame", "nonretryable").format(reason=reason))
    if entry.get("live_transcript"):
        lines.append(text("frame", "transcript").format(path=entry["live_transcript"]))
    return lines


def _recovery(event: Mapping[str, Any]) -> list[str]:
    if not event.get("last_known_status"):
        return []
    lines = [text("frame", "last_status").format(status=event["last_known_status"])]
    tails = event.get("transcript_tails") or {}
    for index, path in (event.get("task_transcripts") or {}).items():
        lines.append(text("frame", "task_transcript").format(index=index, path=path))
        if tails.get(index):
            lines += [text("frame", "tail_open").format(index=index), tails[index], text("frame", "tail_close")]
    return lines


def unknown(row: Running) -> dict[str, Any]:
    """The result recorded for a unit whose owner died mid-run: the children it had recorded, the
    rest unknown, each transcript's last lines, and how to continue."""
    task = row.task
    recorded = [r for r in row.partial.get("results") or () if isinstance(r, dict)]
    goals = list(task.get("goals") or ())
    message = text("frame", "unknown")
    results: list[dict[str, Any]] = []
    if recorded:
        done = {r.get("task_index") for r in recorded}
        indexes = task.get("task_indexes") or range(len(goals))  # a group's unit owns only its tasks
        results = sorted([*recorded, *({"task_index": i, "status": "unknown", "summary": None, "error": message}
                                       for i in indexes if i not in done)], key=lambda r: r["task_index"])
        message = text("frame", "unknown_partial").format(done=len(recorded), n=len(results))
    transcripts = {str(k): v for k, v in (task.get("task_transcripts") or {}).items() if v}
    tails = {k: tail for k, path in transcripts.items() if (tail := _tail(path))}
    event: dict[str, Any] = {
        "status": "unknown", "summary": None, "error": message + text("frame", "continue_hint"),
        "last_known_status": "running", "task_transcripts": transcripts, "goals": goals,
        "context": task.get("context"), "role": task.get("role"), "model": task.get("model"), "is_batch": True,
        "dispatched_at": row.dispatched_at, "completed_at": time.time()}
    if tails:
        event["transcript_tails"] = tails
    if results:
        event["results"] = results
    return event


def _tail(path: str) -> str:
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-_TAIL_LINES:])
