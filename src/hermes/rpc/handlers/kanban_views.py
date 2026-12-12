"""Desktop board summaries and the selected task's evidence."""

import json
import time
from collections import defaultdict
from dataclasses import replace

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.core.redact import Mode, Redactor
from hermes.kanban import diagnostics
from hermes.rpc import kanban_types as kt
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.types import KanbanTask
from hermes.store.kanban import KanbanStore, Task, TaskAttachment, TaskEvent, TaskRun
from hermes.store.kanban_workflow import TaskFields


def card(task: Task) -> KanbanTask:
    stamps = (task.created_at, task.started_at, task.completed_at)
    return KanbanTask(
        id=task.id,
        title=task.title,
        status=task.status,
        body=task.body or "",
        assignee=task.assignee,
        tenant=task.tenant,
        priority=task.priority,
        created_at=task.created_at,
        created_by=task.created_by,
        started_at=task.started_at,
        last_heartbeat_at=task.last_heartbeat_at,
        scheduled_until=task.scheduled_until,
        worker_pid=task.worker_pid,
        consecutive_failures=task.consecutive_failures,
        last_failure_error=task.last_failure_error,
        block_kind=task.block_kind,
        block_recurrences=task.block_recurrences,
        goal=task.goal_mode,
        run=task.current_run_id,
        model=task.model_override,
        updated_at=max((stamp for stamp in stamps if stamp is not None), default=None),
    )


def file_info(item: TaskAttachment) -> kt.TaskFile:
    return kt.TaskFile(id=item.id, filename=item.filename, content_type=item.content_type,
                       size=item.size, created_at=item.created_at, uploaded_by=item.uploaded_by)


def cards(store: KanbanStore, home: Home, *, archived: bool) -> tuple[KanbanTask, ...]:
    # Group evidence once. Running one query per task makes auto-refresh stall on large boards.
    tasks = {task.id: task for task in store.tasks(include_archived=True)}
    parents: dict[str, list[Task]] = defaultdict(list)
    children: dict[str, list[Task]] = defaultdict(list)
    for link in store.links():
        if link.parent_id in tasks and link.child_id in tasks:
            children[link.parent_id].append(tasks[link.child_id])
            parents[link.child_id].append(tasks[link.parent_id])
    comments, files = store.activity_counts()
    events: dict[str, list[TaskEvent]] = defaultdict(list)
    runs: dict[str, list[TaskRun]] = defaultdict(list)
    for event in store.events(None):
        events[event.task_id].append(event)
    for run in store.runs(None):
        runs[run.task_id].append(run)
    now = int(time.time())
    config = Config(config_files.read(home).merged)
    result = []
    for task in tasks.values():
        key = task.id
        if task.status == "archived" and not archived:
            continue
        findings = diagnostics.inspect(task, events[key], runs[key], parents[key], children[key], now, config=config)
        summary = next((run.summary for run in reversed(runs[key]) if run.summary), task.result)
        result.append(replace(
            card(task), comments=comments.get(key, 0), files=files.get(key, 0),
            parents=len(parents[key]), children=len(children[key]),
            finished_children=sum(child.status in {"done", "archived"} for child in children[key]),
            latest_summary=summary[:500] if summary else None,
            diagnostic=findings[0].title if findings else None,
        ))
    return tuple(result)


def _public(value: object) -> object:
    if isinstance(value, dict):
        return {
            key: _public(item) for key, item in value.items()
            if key.lower() not in {"lock", "claim_lock", "authorization", "api_key", "password", "token", "secret"}
        }
    if isinstance(value, list):
        return [_public(item) for item in value]
    return value


def detail(store: KanbanStore, home: Home, task: Task) -> m.TaskDetail:
    links = store.links()
    parents = tuple(link.parent_id for link in links if link.child_id == task.id)
    children = tuple(link.child_id for link in links if link.parent_id == task.id)
    neighbors = {key: item for key in (*parents, *children) if (item := store.task(key))}
    events = store.events(task.id)
    runs = store.runs(task.id)
    findings = diagnostics.inspect(task, events, runs, [neighbors[key] for key in parents if key in neighbors],
                                   [neighbors[key] for key in children if key in neighbors], int(time.time()),
                                   config=Config(config_files.read(home).merged))
    redact = Redactor()

    def info(data: object) -> str | None:
        if not data:
            return None
        text = json.dumps(_public(data), ensure_ascii=False, indent=2)
        return redact.redact(text, Mode(force=True, urls=True))

    return m.TaskDetail(
        card=card(task), fields=TaskFields.of(task),
        attachments=tuple(file_info(item) for item in store.attachments(task.id)),
        diagnostics=tuple(
            kt.TaskProblem(severity=finding.severity, kind=finding.kind, title=finding.title, detail=finding.detail,
                           suggested=tuple(action.label for action in finding.actions if action.suggested))
            for finding in findings
        ),
        parents=parents, children=children, comments=tuple(store.comments(task.id)),
        activity=tuple(
            m.TaskActivity(kind=event.kind, created_at=event.created_at, detail=info(event.payload), run=event.run_id)
            for event in events
        ),
        runs=tuple(
            m.TaskAttempt(status=run.status, started_at=run.started_at, summary=run.summary, error=run.error,
                          id=run.id, ended_at=run.ended_at, profile=run.profile, outcome=run.outcome,
                          metadata=info(run.metadata))
            for run in runs
        ),
        result=task.result, workspace=task.workspace_path or task.workspace_kind, skills=task.skills or (),
        goal=task.goal_mode,
    )
