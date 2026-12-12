"""One task brief for the dispatcher, the show tool and the CLI."""

import json
from dataclasses import asdict
from typing import Any

from hermes.store.kanban import KanbanStore, Task, TaskRun, TaskStatus
from hermes.store.kanban_writes import BoardWriter

_SUMMARY = (
    "id",
    "title",
    "assignee",
    "status",
    "priority",
    "tenant",
    "workspace_kind",
    "workspace_path",
    "project_id",
    "created_by",
    "created_at",
    "started_at",
    "completed_at",
    "current_run_id",
    "model_override",
    "provider_override",
)


def summary(store: KanbanStore, task: Task) -> dict[str, Any]:
    links = store.links()
    parents = [link.parent_id for link in links if link.child_id == task.id]
    children = [link.child_id for link in links if link.parent_id == task.id]
    return {
        **{key: getattr(task, key) for key in _SUMMARY},
        "parents": parents,
        "children": children,
        "parent_count": len(parents),
        "child_count": len(children),
    }


def _handoff(run: TaskRun) -> str:
    parts = [f"{run.profile or 'unknown'} ({run.outcome or run.status}, {run.started_at})"]
    if run.summary:
        parts.append(run.summary[:4000])
    if run.error:
        parts.append(f"Error: {run.error[:4000]}")
    if run.metadata:
        parts.append(json.dumps(run.metadata, ensure_ascii=False)[:4000])
    return "\n".join(parts)


def brief(store: KanbanStore, task: Task) -> str:
    lines = [
        f"# Kanban task {task.id}: {task.title}",
        "",
        f"Assignee: {task.assignee or '(unassigned)'}",
        f"Status:   {task.status}",
        f"Workspace: {task.workspace_kind} @ {task.workspace_path or '(unresolved)'}",
    ]
    if task.tenant:
        lines.append(f"Tenant:   {task.tenant}")
    if task.branch_name:
        lines.append(f"Branch:   {task.branch_name}")
    if task.max_runtime_seconds is not None:
        lines.append(f"Max runtime: {task.max_runtime_seconds}s")
    if task.body:
        lines.extend(("", "## Body", task.body[:16000]))
    if files := store.attachments(task.id):
        lines.extend(("", "## Attachments"))
        lines.extend(f"- {item.filename} ({item.size} bytes) → {item.stored_path}" for item in files[-50:])
    if prior := [run for run in store.runs(task.id) if run.ended_at is not None]:
        lines.extend(("", "## Prior attempts on this task"))
        lines.extend(_handoff(run) for run in prior[-5:])
    for parent in summary(store, task)["parents"][-20:]:
        upstream = store.task(parent)
        if upstream and upstream.status == TaskStatus.DONE:
            lines.extend(("", f"## Parent task results — {parent}: {upstream.title}"))
            done = next((r for r in reversed(store.runs(parent)) if r.outcome == "completed"), None)
            lines.append(_handoff(done) if done else (upstream.result or "")[:4000])
    if comments := store.comments(task.id):
        lines.extend(("", "## Comments"))
        lines.extend(f"**{c.author}** ({c.created_at}): {c.body[:4000]}" for c in comments[-30:])
    return "\n".join(lines).rstrip() + "\n"


def detail(store: KanbanStore, task: Task) -> dict[str, Any]:
    from hermes.core.ids import task_id

    row = summary(store, task)
    fields = ("id", "profile", "status", "outcome", "summary", "error", "metadata", "started_at", "ended_at")
    open_parents = BoardWriter(store.db).open_parents(task_id(task.id))
    return {
        "task": {
            key: getattr(task, key)
            for key in (*_SUMMARY, "body", "result", "completion_contract", "last_failure_error")
            if key != "project_id"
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
