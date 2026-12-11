"""`hermes kanban show` and `hermes kanban diagnostics`: one task in full, and the board's distress signals,
as `main` prints them (`hermes_cli/kanban.py` `_cmd_show`, `_cmd_diagnostics`)."""

import json
import time
from typing import Final

from hermes.core.json import JsonObject, JsonValue
from hermes.core.units import EpochSeconds
from hermes.services.kanban import diagnostics as kd
from hermes.services.kanban import settings, workers
from hermes.services.kanban.listing import Request, task_dict
from hermes.services.kanban.verbs import Board, Flags, _err, _run
from hermes.store.kanban import Task, TaskEvent, TaskRun
from hermes.store.kanban_details import (
    Neighbours,
    latest_summary,
    linked_ids,
    neighbours,
    stored_order,
    worker_fingerprint,
)
from hermes.store.kanban_transaction import DEFAULT_FAILURE_LIMIT

SHOW_RUN_FIELDS: Final = (
    "id",
    "profile",
    "step_key",
    "status",
    "outcome",
    "summary",
    "error",
    "metadata",
    "worker_pid",
    "started_at",
    "ended_at",
)


def stamp(at: EpochSeconds | int | None) -> str:
    """`main`'s `_fmt_ts`: local minutes, empty for no time."""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(at)) if at else ""


def _events(board: Board, task: str) -> list[TaskEvent]:
    """In `main`'s order: by time, then arrival."""
    return sorted(board.store.events(task), key=lambda e: (e.created_at, e.id))


def _runs(board: Board, task: str) -> list[TaskRun]:
    return sorted(board.store.runs(task), key=lambda r: (r.started_at, r.id))


def _alive(pid: int, fingerprint: str | None) -> bool:
    return workers.alive(pid) and workers.same_process(pid, fingerprint) is not False


def _facts(board: Board, task: Task, events: list[TaskEvent], runs: list[TaskRun], graph: Neighbours | None):
    return kd.Facts(
        task,
        events,
        runs,
        int(time.time()),
        graph,
        _alive,
        worker_fingerprint(board.store, task.id),
        workers.host_prefix(),
    )


def _tree(request: Request) -> settings.Tree | None:
    return settings.effective(request.home, request.environ)


def _user(request: Request) -> settings.Tree | None:
    return settings.user(request.home, request.environ)


def _show(board: Board, flags: Flags, request: Request) -> int:
    kind, name = flags.text("state_type"), flags.text("state_name")
    if (kind is None) != (name is None):
        return _err("kanban show: pass both --state-type and --state-name, or omit both", 2)
    raw = flags.text("task_id") or ""
    task = board.store.task(raw)
    if task is None:
        return _err(f"no such task: {raw}")
    events, runs = _events(board, task.id), _runs(board, task.id)
    if kind is not None:
        runs = [r for r in runs if (r.status if kind == "status" else r.outcome) == name]
    parents, children = linked_ids(board.store, task.id)
    summary = latest_summary(board.store, task.id)
    if flags.flag("json"):
        document: JsonObject = {
            "task": task_dict(task),
            "latest_summary": summary,
            "parents": list[JsonValue](parents),
            "children": list[JsonValue](children),
            "comments": [
                {"author": c.author, "body": c.body, "created_at": c.created_at} for c in board.store.comments(task.id)
            ],
            "events": [
                {"kind": e.kind, "payload": e.payload, "created_at": e.created_at, "run_id": e.run_id} for e in events
            ],
            "runs": [{f: getattr(r, f) for f in SHOW_RUN_FIELDS} for r in runs],
        }
        print(json.dumps(document, indent=2, ensure_ascii=False))
        return 0
    graph = neighbours(board.store, [task.id])[task.id]
    for line in _show_lines(
        board, task, events, runs, graph, parents, children, summary, settings.failure_limit(_tree(request))
    ):
        print(line)
    return 0


def _field(label: str, value: object) -> str:
    return f"  {label + ':':<11}{value}"


def _show_lines(
    board: Board,
    task: Task,
    events: list[TaskEvent],
    runs: list[TaskRun],
    graph: Neighbours,
    parents: list[str],
    children: list[str],
    summary: str | None,
    limit: int,
) -> list[str]:
    out = [f"Task {task.id}: {task.title}", _field("status", task.status), _field("assignee", task.assignee or "-")]
    if task.tenant:
        out.append(_field("tenant", task.tenant))
    where = f" @ {task.workspace_path}" if task.workspace_path else ""
    out.append(_field("workspace", f"{task.workspace_kind}{where}"))
    if task.branch_name:
        out.append(_field("branch", task.branch_name))
    if task.skills:
        out.append(_field("skills", ", ".join(task.skills)))
    if task.model_override:
        provider = f" (provider: {task.provider_override})" if task.provider_override else ""
        out.append(_field("model", f"{task.model_override}{provider}"))
    if task.max_retries is not None:
        out.append(f"  max-retries: {task.max_retries} (task)")
    elif limit != DEFAULT_FAILURE_LIMIT:
        out.append(f"  max-retries: {limit} (config kanban.failure_limit)")
    else:
        out.append(f"  max-retries: {DEFAULT_FAILURE_LIMIT} (default)")
    out.append(_field("created", f"{stamp(task.created_at)} by {task.created_by or '-'}"))
    found = kd.diagnose(_facts(board, task, events, runs, graph))
    if found:
        out += ["", f"  Diagnostics ({len(found)}):", *kd.lines(found, "    ", with_kind=False)]
    if task.started_at:
        out.append(_field("started", stamp(task.started_at)))
    if task.completed_at:
        out.append(_field("completed", stamp(task.completed_at)))
    if parents:
        out.append(_field("parents", ", ".join(parents)))
    if children:
        out.append(_field("children", ", ".join(children)))
    if task.body:
        out += ["", "Body:", task.body]
    if task.result:
        out += ["", "Result:", task.result]
    elif summary:
        out += ["", "Latest summary:", summary]
    comments = board.store.comments(task.id)
    if comments:
        out += ["", f"Comments ({len(comments)}):"]
        out += [f"  [{stamp(c.created_at)}] {c.author}: {c.body}" for c in comments]
    if events:
        out += ["", f"Events ({len(events)}):"]
        for e in events[-20:]:
            run = f" [run {e.run_id}]" if e.run_id else ""
            shown = f" {e.payload}" if e.payload else ""
            out.append(f"  [{stamp(e.created_at)}]{run} {e.kind}{shown}")
    if runs:
        out += ["", f"Runs ({len(runs)}):"]
        for r in runs:
            elapsed = f"{max(0, r.ended_at - r.started_at)}s" if r.ended_at else "active"
            outcome = r.outcome or r.status or "active"
            out.append(f"  #{r.id:<3} {outcome:<12} @{r.profile or '-'}  {elapsed}  {stamp(r.started_at)}")
            if r.summary:
                out.append(f"        → {r.summary.splitlines()[0][:160]}")
            if r.error:
                out.append(f"        ! {r.error.splitlines()[0][:160]}")
    return out


def show_command(request: Request) -> int:
    """`hermes kanban show`."""
    return _run(request, lambda board, flags: _show(board, flags, request))


def _diagnostics(board: Board, flags: Flags, request: Request) -> int:
    tree = _tree(request)
    found_settings = settings.diagnostics(tree)
    one = flags.text("task")
    if one:
        task = board.store.task(one)
        if task is None:
            return _err(f"no such task: {one}")
        tasks = [task]
    else:
        live = {t.id: t for t in board.store.tasks()}
        tasks = [live[t] for t in stored_order(board.store) if t in live]
    graphs = neighbours(board.store, [t.id for t in tasks])
    found: dict[str, list[kd.Diagnostic]] = {}
    for task in tasks:
        events = sorted(board.store.events(task.id), key=lambda e: e.id)
        runs = sorted(board.store.runs(task.id), key=lambda r: r.id)
        facts = _facts(board, task, events, runs, graphs.get(task.id))
        listed = kd.diagnose(facts, found_settings)
        if listed or one:
            found[task.id] = listed
    floor = flags.text("severity")
    if floor:
        rank = kd.Severity(floor).rank
        found = {t: kept for t, listed in found.items() if (kept := [d for d in listed if d.severity.rank >= rank])}
    by_id = {t.id: t for t in tasks}
    allowed = settings.allowlist_summary(_user(request))
    if flags.flag("json"):
        rows: list[JsonValue] = [
            {
                "task_id": t,
                "title": by_id[t].title,
                "status": by_id[t].status,
                "assignee": by_id[t].assignee,
                "diagnostics": [d.as_json() for d in listed],
            }
            for t, listed in found.items()
        ]
        rows.append({"task_id": None, "dispatch_profiles": allowed, "diagnostics": []})
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return 0
    print(f"kanban.dispatch_profiles: {allowed}")
    if not found:
        print("No active diagnostics on this board.")
        return 0
    total = sum(len(listed) for listed in found.values())
    print(f"{total} active diagnostic(s) across {len(found)} task(s):\n")
    for t, listed in found.items():
        task = by_id[t]
        print(f"  {t}  {task.status or '?':8s}  @{task.assignee or '(unassigned)':18s}  {task.title or '(untitled)'}")
        for line in kd.lines(listed, "    ", with_kind=True):
            print(line)
        print()
    return 0


def diagnostics_command(request: Request) -> int:
    """`hermes kanban diagnostics`."""
    return _run(request, lambda board, flags: _diagnostics(board, flags, request))
