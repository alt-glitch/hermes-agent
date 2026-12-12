"""One task brief for the dispatcher, the show tool and the CLI."""

import json
from collections.abc import Sequence
from dataclasses import asdict
from typing import TypedDict

from hermes.core.ids import task_id
from hermes.store.kanban import KanbanStore, Task, TaskComment, TaskRun, TaskStatus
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


def _handoff(run: TaskRun) -> str:
    parts = [f"{run.profile or 'unknown'} ({run.outcome or run.status}, {run.started_at})"]
    if run.summary:
        parts.append(run.summary[:4000])
    if run.error:
        parts.append(f"Error: {run.error[:4000]}")
    if run.metadata:
        parts.append(json.dumps(run.metadata, ensure_ascii=False)[:4000])
    return "\n".join(parts)


def brief(store: KanbanStore, task: Task, *, comments: Sequence[TaskComment] | None = None) -> str:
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
    if comments is None:
        comments = store.comments(task.id)
    if comments:
        lines.extend(("", "## Comments"))
        lines.extend(f"**{c.author}** ({c.created_at}): {c.body[:4000]}" for c in comments[-30:])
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
