"""Which ready cards should wait, based on the board's durable evidence."""

import re

from hermes.core.units import EpochSeconds
from hermes.store.kanban import KanbanStore, Task, TaskEvent, TaskStatus

_ACCESS = re.compile(
    r"\b(?:quota|rate[\s_-]?limit|429|403|auth|authenticat(?:e|es|ed|ing|ion)|authori[sz](?:e|es|ed|ing|ation)|authz|"
    r"unauthorized|forbidden|billing|subscription|(?:access|permission)[\s_]denied|invalid[\s_]api[\s_]key)\b",
    re.I,
)
_PR = re.compile(r"https?://github\.com/[^/\s]+/[^/\s]+/pull/\d+", re.I)


def _handoff(event: TaskEvent) -> bool:
    if event.kind in {"changes_requested", "review_reopened"}:
        return True
    payload = event.payload
    if event.kind != "assigned" or not isinstance(payload, dict) or payload.get("source") == "kanban.default_assignee":
        return False
    return bool(payload.get("assignee")) and "from" in payload and payload["from"] != payload["assignee"]


def wait_for(store: KanbanStore, task: Task, now: EpochSeconds, cooldown: int) -> str | None:
    runs = [r for r in store.runs(task.id) if r.ended_at is not None]
    last = max(runs, key=lambda r: (r.ended_at or 0, r.id), default=None)
    if last:
        metadata = last.metadata if isinstance(last.metadata, dict) else {}
        infrastructure = last.outcome == "spawn_failed" and metadata.get("infrastructure")
        recent = cooldown > 0 and now - (last.ended_at or 0) < cooldown
        if last.outcome == "rate_limited":
            return "rate_limit_cooldown" if recent else None
        if infrastructure and recent:
            return "infrastructure_cooldown"
    stamp = task.last_failure_error
    if stamp and (not last or last.outcome != "crashed"):
        error = last.error if last else stamp
        if last and last.outcome in {"spawn_failed", "timed_out", "gave_up"} and not error:
            error = stamp
        if error and _ACCESS.search(error):
            return "blocker_auth"
    if task.status == TaskStatus.REVIEW:
        return None
    completed = max((r.ended_at for r in runs if r.outcome == "completed" and r.ended_at), default=None)
    if (
        completed is not None
        and now - completed <= 3600
        and not any(
            e.created_at >= completed and e.kind in {"status", "promoted", "unblocked", "reclaimed"}
            for e in store.events(task.id)
        )
    ):
        return "recent_success"
    latest = max(
        (
            c.created_at
            for c in store.comments(task.id)
            if (not c.created_at or now - c.created_at <= 86400) and _PR.search(c.body)
        ),
        default=None,
    )
    if latest is not None and not any(e.created_at > (latest or now) and _handoff(e) for e in store.events(task.id)):
        return "active_pr"
    return None
