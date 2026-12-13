"""One task brief for the dispatcher, the show tool and the CLI."""

import json
import time
from collections.abc import Sequence
from dataclasses import asdict
from typing import TypedDict

from hermes.core.ids import task_id
from hermes.core.units import EpochSeconds, UnitError, epoch_seconds
from hermes.store.kanban import KanbanStore, Task, TaskAttachment, TaskComment, TaskRun, TaskStatus
from hermes.store.kanban_writes import BoardWriter


class Summary(TypedDict):
    id: str
    title: str
    assignee: str | None
    status: str
    priority: int
    tenant: str | None
    workspace_kind: str
    workspace_path: str | None
    project_id: str | None
    created_by: str | None
    created_at: int | None
    started_at: int | None
    completed_at: int | None
    current_run_id: int | None
    model_override: str | None
    provider_override: str | None
    parents: list[str]
    children: list[str]
    parent_count: int
    child_count: int


def summary(store: KanbanStore, task: Task) -> Summary:
    links = store.links()
    parents = [link.parent_id for link in links if link.child_id == task.id]
    children = [link.child_id for link in links if link.parent_id == task.id]
    return {
        "id": task.id, "title": task.title, "assignee": task.assignee, "status": task.status,
        "priority": task.priority, "tenant": task.tenant, "workspace_kind": task.workspace_kind,
        "workspace_path": task.workspace_path, "project_id": task.project_id, "created_by": task.created_by,
        "created_at": task.created_at, "started_at": task.started_at, "completed_at": task.completed_at,
        "current_run_id": task.current_run_id, "model_override": task.model_override,
        "provider_override": task.provider_override,
        "parents": parents,
        "children": children,
        "parent_count": len(parents),
        "child_count": len(children),
    }


# The caps of `main`'s `build_worker_context`, sized for a ~100k-character prompt with headroom.
MAX_PRIOR_ATTEMPTS = 10
MAX_COMMENTS = 30
MAX_FIELD = 4 * 1024
MAX_BODY = 8 * 1024
MAX_COMMENT = 2 * 1024
_PARENT_NOTE = (
    "_Handoffs from upstream tasks, captured when each parent completed (see age below). These are "
    "point-in-time snapshots, not live state — if a result drives your current work and it's not recent, "
    "re-verify against the source before acting on it as current._"
)


def relative_age(at: EpochSeconds | None, now: EpochSeconds) -> str:
    """`just now`, `18m ago`, `3h ago`, `2d ago`; "" without a time. A worker reads a bare stamp as current
    fact; the age prompts it to re-verify stale work. Clock skew never reads as the future."""
    if at is None:
        return ""
    delta = int(now) - int(at)
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{delta // 60}m ago"
    if delta < 86400:
        return f"{delta // 3600}h ago"
    return f"{delta // 86400}d ago"


def _cap(text: str | None, limit: int = MAX_FIELD) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + f"… [truncated, {len(text) - limit} chars omitted]"


def _when(stored: int | None) -> EpochSeconds | None:
    """A board's stored stamp (whole epoch seconds) as an instant; None when missing or not an instant (an
    outside writer's milliseconds): the brief is still written."""
    try:
        return None if stored is None else epoch_seconds(stored)
    except UnitError:
        return None


def _stamp(at: EpochSeconds | None, now: EpochSeconds) -> str:
    at = epoch_seconds(0) if at is None else at   # `main`: a missing stamp reads as the epoch
    shown = time.strftime("%Y-%m-%d %H:%M", time.localtime(at))
    age = relative_age(at, now)
    return f"{shown}, {age}" if age else shown


def _metadata(metadata: object) -> str | None:
    if not metadata:
        return None
    return f"_metadata_: `{_cap(json.dumps(metadata, ensure_ascii=False, sort_keys=True))}`"


def _tail[T](items: list[T], cap: int, noun: str) -> tuple[list[T], str | None]:
    omitted = max(0, len(items) - cap)
    if not omitted:
        return items, None
    return items[-cap:], f"_({omitted} earlier {noun}{'s' if omitted != 1 else ''} omitted; showing most recent {cap})_"


def _header(lines: list[str], task: Task) -> None:
    lines += [f"# Kanban task {task.id}: {task.title}", "", f"Assignee: {task.assignee or '(unassigned)'}",
              f"Status:   {task.status}"]
    if task.tenant:
        lines.append(f"Tenant:   {task.tenant}")
    lines.append(f"Workspace: {task.workspace_kind} @ {task.workspace_path or '(unresolved)'}")
    if task.max_runtime_seconds is not None:
        lines.append(f"Max runtime: {task.max_runtime_seconds}s")
    if task.branch_name:
        lines.append(f"Branch:   {task.branch_name}")
    lines.append("")
    if task.body and task.body.strip():
        lines += ["## Body", _cap(task.body, MAX_BODY), ""]


def _attachments(lines: list[str], files: Sequence[TaskAttachment]) -> None:
    """Absolute paths, so the worker's file tools read them directly."""
    if not files:
        return
    lines += ["## Attachments", "Files attached to this task. Read them with the file/terminal tools at the absolute "
              "paths below:"]
    for item in files:
        kib = max(1, (item.size + 1023) // 1024) if item.size else 0
        kind = f", {item.content_type}" if item.content_type else ""
        lines.append(f"- `{item.filename}`{kind}{f', {kib} KB' if kib else ''} → `{item.stored_path}`")
    lines.append("")


def _prior_attempts(lines: list[str], runs: list[TaskRun], now: EpochSeconds) -> None:
    """Closed runs on this task (an open one is this worker's), the newest in full."""
    closed = [run for run in runs if run.ended_at is not None]
    shown, note = _tail(closed, MAX_PRIOR_ATTEMPTS, "attempt")
    if not shown:
        return
    lines.append("## Prior attempts on this task")
    if note:
        lines.append(note)
    first = len(closed) - len(shown) + 1
    for offset, run in enumerate(shown):
        lines.append(f"### Attempt {first + offset} — {run.outcome or run.status} "
                     f"({run.profile or '(unknown)'}, {_stamp(_when(run.started_at), now)})")
        if run.summary and run.summary.strip():
            lines.append(_cap(run.summary))
        if run.error and run.error.strip():
            lines.append(f"_error_: {_cap(run.error)}")
        if line := _metadata(run.metadata):
            lines.append(line)
        lines.append("")


def _parent_results(lines: list[str], store: KanbanStore, parents: list[str], now: EpochSeconds) -> None:
    """Each done parent's handoff: its newest completed run, else the task's result, with its age."""
    wrote = False
    for parent in sorted(parents):
        upstream = store.task(parent)
        if upstream is None or upstream.status != TaskStatus.DONE:
            continue
        completed = sorted((r for r in store.runs(parent) if r.outcome == "completed"), key=lambda r: r.started_at)
        run = completed[-1] if completed else None
        if not wrote:
            lines += ["## Parent task results", _PARENT_NOTE]
            wrote = True
        age = relative_age(_when(run.ended_at if run is not None and run.ended_at else upstream.completed_at), now)
        lines.append(f"### {parent}" + (f" (completed {age})" if age else ""))
        if run is not None and run.summary and run.summary.strip():
            lines.append(_cap(run.summary))
        elif upstream.result:
            lines.append(_cap(upstream.result))
        else:
            lines.append("(no result recorded)")
        if run is not None and (line := _metadata(run.metadata)):
            lines.append(line)
        lines.append("")


def _role_history(lines: list[str], store: KanbanStore, task: Task, now: EpochSeconds) -> None:
    """The assignee's recent completed work on other tasks: role continuity without a memory file."""
    if not task.assignee or not (done := store.recent_completions(task.assignee, task.id)):
        return
    lines.append(f"## Recent work by @{task.assignee}")
    for item in done:
        first = next(iter((item.summary or "").strip().splitlines()), "")[:200] or "(no summary)"
        lines.append(f"- {item.task_id} — {item.title} ({_stamp(_when(item.ended_at), now)}): {first}")
    lines.append("")


def _comments(lines: list[str], comments: Sequence[TaskComment], now: EpochSeconds) -> None:
    """The author is framed as a worker's comment, so a profile named like "hermes-system" is never read
    as a system directive above a body anyone could have written (`main` #22452)."""
    shown, note = _tail(list(comments), MAX_COMMENTS, "comment")
    if not shown:
        return
    lines.append("## Comment thread")
    if note:
        lines.append(note)
    for comment in shown:
        author = (comment.author or "").replace("`", "")
        lines += [f"comment from worker `{author}` at {_stamp(_when(comment.created_at), now)}:",
                  _cap(comment.body, MAX_COMMENT), ""]


def brief(store: KanbanStore, task: Task, *, comments: Sequence[TaskComment] | None = None) -> str:
    """Everything a worker reads about its task, as `main`'s `build_worker_context` renders it: header,
    body, attachments, prior attempts, done parents' handoffs, the assignee's recent work, comments. Lists
    keep their newest entries and fields are cut, so the prompt stays bounded on any board."""
    now = epoch_seconds(int(time.time()))  # one clock reading, whole seconds as `main`'s: every age agrees
    lines: list[str] = []
    _header(lines, task)
    _attachments(lines, store.attachments(task.id))
    _prior_attempts(lines, sorted(store.runs(task.id), key=lambda r: (r.started_at, r.id)), now)
    _parent_results(lines, store, summary(store, task)["parents"], now)
    _role_history(lines, store, task, now)
    _comments(lines, store.comments(task.id) if comments is None else comments, now)
    return "\n".join(lines).rstrip() + "\n"


def detail(store: KanbanStore, task: Task) -> dict[str, object]:
    row = summary(store, task)
    fields = ("id", "profile", "status", "outcome", "summary", "error", "metadata", "started_at", "ended_at")
    open_parents = BoardWriter(store.db).open_parents(task_id(task.id))
    return {
        "task": {
            **{key: value for key, value in row.items()
               if key not in {"project_id", "parents", "children", "parent_count", "child_count"}},
            "body": task.body, "result": task.result, "completion_contract": task.completion_contract,
            "last_failure_error": task.last_failure_error,
        },
        "parents": row["parents"],
        "children": row["children"],
        "unsatisfied_parents": [{"id": parent, "status": status} for parent, status in open_parents],
        "comments": [{"author": c.author, "body": c.body, "created_at": c.created_at} for c in store.comments(task.id)],
        "events": [
            {k: v for k, v in asdict(e).items() if k not in ("id", "task_id")} for e in store.events(task.id)[-50:]
        ],
        "runs": [{key: getattr(r, key) for key in fields} for r in store.runs(task.id)],
        "worker_context": brief(store, task),
    }
