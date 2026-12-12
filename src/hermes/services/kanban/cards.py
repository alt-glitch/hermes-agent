"""CLI views of cards, their worker context, run history, and attachments."""

import json
import mimetypes
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from hermes.core.config.store import ConfigStore
from hermes.core.config.views import KanbanSection
from hermes.core.home import Home
from hermes.kanban import attachments, context, diagnostics
from hermes.services.kanban.diagnostics import render
from hermes.services.kanban.listing import Request, task_dict
from hermes.services.kanban.verbs import Board, Flags, _err, _fmt_ts, _id, _now, _run
from hermes.store.kanban import Task, TaskRun

_SHOW = (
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
_FILES = ("id", "filename", "content_type", "size", "uploaded_by", "stored_path", "created_at")


def action(verb: Callable[[Request, Board, Flags], int]) -> Callable[[Request], int]:
    def invoke(request: Request) -> int:
        return _run(request, lambda board, flags: verb(request, board, flags))

    return invoke


def _profiles(home: Home) -> list[str]:
    return sorted(["default", *(p.name for p in home.store.profiles())])


def init(request: Request, board: Board, _flags: Flags) -> int:
    path = request.boards.database(board.entry.slug, explicit=request.board is not None)
    profiles = _profiles(request.home)
    print(f"Kanban DB initialized at {path}\n")
    print(f"Discovered {len(profiles)} profile(s) on disk; any of these can be an --assignee:")
    for name in profiles:
        print(f"  {name}")
    print(
        "\nNext step: start the gateway so ready tasks actually get picked up.\n"
        "  hermes gateway start\n\nThe gateway hosts an embedded dispatcher that ticks every 60 seconds\n"
        "by default (config: kanban.dispatch_interval_seconds). Without a\n"
        "running gateway, tasks stay in 'ready' forever."
    )
    return 0


def assignees(request: Request, board: Board, flags: Flags) -> int:
    installed = set(_profiles(request.home))
    counts: dict[str, Counter[str]] = {name: Counter() for name in installed}
    for task in board.store.tasks():
        if task.assignee:
            counts.setdefault(task.assignee, Counter())[task.status] += 1
    if flags.flag("json"):
        print(
            json.dumps(
                [
                    dict(name=name, on_disk=name in installed, counts=dict(sorted(counts[name].items())))
                    for name in sorted(counts)
                ],
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        print(f"{'NAME':20s}  {'ON DISK':8s}  COUNTS")
        for name in sorted(counts):
            disk = "yes" if name in installed else "no"
            totals = ", ".join(f"{k}={v}" for k, v in sorted(counts[name].items())) or "(idle)"
            print(f"{name:20s}  {disk:8s}  {totals}")
    return 0


def _history(task: Task, runs: list[TaskRun], before_filter: list[TaskRun], board: Board) -> dict[str, object]:
    links = context.summary(board.store, task)
    ordered = sorted(before_filter, key=lambda r: (r.ended_at or r.started_at, r.id), reverse=True)
    summary = next((run.summary for run in ordered if run.summary), None)
    return dict(
        task=task_dict(task),
        latest_summary=summary,
        parents=links["parents"],
        children=links["children"],
        comments=[dict(author=c.author, body=c.body, created_at=c.created_at) for c in board.store.comments(task.id)],
        events=[
            dict(kind=e.kind, payload=e.payload, created_at=e.created_at, run_id=e.run_id)
            for e in board.store.events(task.id)
        ],
        runs=[{k: getattr(r, k) for k in _SHOW} for r in runs],
    )


def _print_card(task: Task, board: Board, runs: list[TaskRun], failure_limit: int, latest: object) -> None:
    def field(name: str, value: object) -> None:
        if value:
            print(f"  {name + ':':<11}{value}")

    print(f"Task {task.id}: {task.title}")
    field("status", task.status)
    field("assignee", task.assignee or "-")
    field("tenant", task.tenant)
    field("workspace", task.workspace_kind + (f" @ {task.workspace_path}" if task.workspace_path else ""))
    field("branch", task.branch_name)
    field("skills", ", ".join(task.skills or ()))
    if task.model_override:
        provider = f" (provider: {task.provider_override})" if task.provider_override else ""
        field("model", task.model_override + provider)
    source = (
        "task" if task.max_retries is not None else "config kanban.failure_limit" if failure_limit != 2 else "default"
    )
    print(f"  max-retries: {task.max_retries or failure_limit} ({source})")
    field("created", f"{_fmt_ts(task.created_at)} by {task.created_by or '-'}")
    links = context.summary(board.store, task)
    parents = [parent for key in links["parents"] if (parent := board.store.task(key))]
    children = [child for key in links["children"] if (child := board.store.task(key))]
    events = board.store.events(task.id)
    if findings := diagnostics.inspect(task, events, runs, parents, children, int(_now())):
        print(f"\n  Diagnostics ({len(findings)}):")
        render(findings, with_kind=False)
    field("started", _fmt_ts(task.started_at))
    field("completed", _fmt_ts(task.completed_at))
    for key in ("parents", "children"):
        field(key, ", ".join(links[key]))
    if task.body:
        print(f"\nBody:\n{task.body}")
    if task.result:
        print(f"\nResult:\n{task.result}")
    elif latest:
        print(f"\nLatest summary:\n{latest}")
    if comments := board.store.comments(task.id):
        print(f"\nComments ({len(comments)}):")
        for item in comments:
            print(f"  [{_fmt_ts(item.created_at)}] {item.author}: {item.body}")
    if events:
        print(f"\nEvents ({len(events)}):")
        for event in events[-20:]:
            run = f" [run {event.run_id}]" if event.run_id else ""
            payload = f" {event.payload}" if event.payload else ""
            print(f"  [{_fmt_ts(event.created_at)}]{run} {event.kind}{payload}")
    if runs:
        print(f"\nRuns ({len(runs)}):")
        for row in runs:
            elapsed = f"{max(0, row.ended_at - row.started_at)}s" if row.ended_at else "active"
            outcome = row.outcome or row.status or "active"
            print(f"  #{row.id:<3} {outcome:<12} @{row.profile or '-'}  {elapsed}  {_fmt_ts(row.started_at)}")
            if row.summary:
                print(f"        → {row.summary.splitlines()[0][:160]}")
            if row.error:
                print(f"        ! {row.error.splitlines()[0][:160]}")


def show(request: Request, board: Board, flags: Flags) -> int:
    tid = _id(flags.text("task_id") or "")
    if not (task := board.store.task(tid)):
        return _err(f"no such task: {tid}")
    if request.args.kanban_action == "context":
        print(context.brief(board.store, task))
        return 0
    kind, state = flags.text("state_type"), flags.text("state_name")
    if (kind is None) != (state is None):
        return _err("kanban show: pass both --state-type and --state-name, or omit both", 2)
    all_runs = sorted(board.store.runs(tid), key=lambda r: (r.started_at, r.id))
    runs = [r for r in all_runs if not kind or (r.status if kind == "status" else r.outcome) == state]
    history = _history(task, runs, all_runs, board)
    if flags.flag("json"):
        print(json.dumps(history, indent=2, ensure_ascii=False))
    else:
        config = ConfigStore(request.home.path).load(lookup=request.boards.environ.get)
        _print_card(task, board, runs, config.view(KanbanSection).failure_limit, history["latest_summary"])
    return 0


def log(request: Request, board: Board, flags: Flags) -> int:
    tid = _id(flags.text("task_id") or "")
    path = request.boards.files(board.entry.slug) / "logs" / f"{tid}.log"
    if path.is_symlink() or not path.is_file():
        return _err(f"(no log for {tid} — task may not have spawned yet)")
    with path.open("rb") as file:
        if (tail := flags.number("tail")) and tail > 0:
            file.seek(max(0, path.stat().st_size - tail))
        text = file.read().decode("utf-8", "replace")
    print(text, end="" if text.endswith("\n") else "\n")
    return 0


def files(request: Request, board: Board, flags: Flags) -> int:
    root = request.boards.attachments(board.entry.slug, explicit=request.board is not None)
    if request.args.kanban_action == "attach-rm":
        key = flags.number("attachment_id") or 0
        removed = board.writer.detach(key, _now())
        if removed is None:
            return _err(f"no such attachment: {key}")
        tid, name, blob = removed
        if blob:
            with suppress(OSError):
                expected = root / _id(tid)
                if blob.parent.resolve() == expected.resolve() and not expected.is_symlink() and blob.name == name:
                    blob.unlink(missing_ok=True)
        print(f"Deleted attachment {key} ({name}) from {tid}")
        return 0
    tid = _id(flags.text("task_id") or "")
    if board.store.task(tid) is None:
        return _err(f"no such task: {tid}")
    if request.args.kanban_action == "attach":
        board.scoped(tid)
        path = Path(flags.text("path") or "").expanduser()
        if not path.is_file():
            return _err(f"kanban: no such file: {path}")
        with path.open("rb") as source:
            data = source.read(attachments.MAX_BYTES + 1)
        name = flags.text("name") or path.name
        mime = flags.text("content_type") or mimetypes.guess_type(name)[0]
        with attachments.stage(root / tid, name, data, mime, flags.text("author") or request.profile) as upload:
            key = board.writer.attach(tid, upload, _now())
        print(f"Attached {name} to {tid} (attachment {key}, {len(data)} bytes)")
        return 0
    rows = board.store.attachments(tid)
    if flags.flag("json"):
        print(json.dumps([{k: getattr(item, k) for k in _FILES} for item in rows], indent=2))
    elif not rows:
        print(f"No attachments on {tid}")
    else:
        print(f"Attachments on {tid}:")
        for item in rows:
            print(
                f"  [{item.id}] {item.filename}  ({item.size} bytes, {item.content_type or '-'}, "
                f"by {item.uploaded_by or '-'})\n        {item.stored_path}"
            )
    return 0
