"""Report worker, dependency and handoff problems without advancing the scheduler."""

import json
import time
from collections import defaultdict
from contextlib import closing
from dataclasses import asdict

from hermes.core.config.store import ConfigStore
from hermes.kanban.diagnostics import Finding, inspect
from hermes.kanban.runner import profile_summary
from hermes.services.kanban.listing import Request, _open
from hermes.services.kanban.verbs import _err
from hermes.store.kanban import Task, TaskEvent, TaskRun

_MARKERS = {"critical": "!!!", "error": "!!", "warning": "⚠"}


def render(findings: list[Finding], *, with_kind: bool) -> None:
    for finding in findings:
        kind = f"{finding.kind}: " if with_kind else ""
        print(f"    {_MARKERS[finding.severity]} [{finding.severity}] {kind}{finding.title}")
        if finding.data:
            parts = [f"{key}={','.join(map(str, value)) if isinstance(value, list) else value}"
                     for key, value in finding.data.items()]
            print(f"       data: {' | '.join(parts)}")
        for action in finding.actions:
            if action.suggested:
                print(f"       → {action.label}")


def command(request: Request) -> int:
    config = ConfigStore(request.home.path).load(lookup=request.boards.environ.get)
    only, severity = request.args.task, request.args.severity
    _, store = _open(request)
    with closing(store):
        # `main` reports the board in the order its cards were added (its rows unsorted), not by priority.
        tasks = {t.id: t for t in store.tasks(include_archived=True, order="created")}
        if only and only not in tasks:
            return _err(f"no such task: {only}")
        events: defaultdict[str, list[TaskEvent]] = defaultdict(list)
        runs: defaultdict[str, list[TaskRun]] = defaultdict(list)
        parents: defaultdict[str, list[Task]] = defaultdict(list)
        children: defaultdict[str, list[Task]] = defaultdict(list)
        for event in store.events(only):
            events[event.task_id].append(event)
        for run in store.runs(only):
            runs[run.task_id].append(run)
        for link in store.links():
            if link.parent_id in tasks and link.child_id in tasks:
                parents[link.child_id].append(tasks[link.parent_id])
                children[link.parent_id].append(tasks[link.child_id])
    reports = []
    now = int(time.time())
    for key, task in tasks.items():
        if (only and only != key) or (not only and task.status == "archived"):
            continue
        findings = inspect(task, events[key], runs[key], parents[key], children[key], now, config=config,
                           severity=severity)
        if findings or (only and not severity):
            reports.append((task, findings))
    profiles = profile_summary(config)
    if request.args.json:
        payload = [
            {"task_id": task.id, "status": task.status, "title": task.title, "assignee": task.assignee,
             "diagnostics": [asdict(finding) for finding in findings]}
            for task, findings in reports
        ]
        payload.append({"task_id": None, "dispatch_profiles": profiles, "diagnostics": []})
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    print(f"kanban.dispatch_profiles: {profiles}")
    if not reports:
        print("No active diagnostics on this board.")
        return 0
    total = sum(len(findings) for _, findings in reports)
    print(f"{total} active diagnostic(s) across {len(reports)} task(s):\n")
    for task, findings in reports:
        print(f"  {task.id}  {task.status or '?':8s}  @{task.assignee or '(unassigned)':18s}  "
              f"{task.title or '(untitled)'}")
        render(findings, with_kind=True)
        print()
    return 0
