"""CLI actions that edit a card, obtain a lease or hand work to its next owner."""

import json
from dataclasses import replace

from hermes.core import clock
from hermes.core.config.store import ConfigStore
from hermes.core.config.views import ConfigRoot
from hermes.core.home import ProfileId, ProfileState
from hermes.core.ids import TaskId
from hermes.core.redact import Redactor
from hermes.core.units import seconds
from hermes.kanban import attachments, tasks, workspace
from hermes.kanban.dispatcher import claimer
from hermes.kanban.launch import environment
from hermes.kanban.workers import still_running
from hermes.services.kanban.listing import Request
from hermes.services.kanban.verbs import Board, Flags, _bulk, _err, _id, _metadata, _now
from hermes.store.kanban import TaskStatus
from hermes.store.kanban_workflow import TaskFields
from hermes.store.kanban_writes import BoardWriter, KanbanRefused, claim_of


def claim(request: Request, board: Board, flags: Flags) -> int:
    tid = _id(flags.text("task_id") or "")
    if board.writer.holder:
        return _err("a worker cannot claim another task")
    ttl = flags.number("ttl")
    if ttl is None or ttl <= 0:
        return _err("kanban: --ttl must be positive", 2)
    held = board.writer.claim(tid, claimer(), _now(), seconds(ttl))
    task = board.store.task(tid)
    if task is None:
        return _err(f"no such task: {tid}")
    if held is None:
        return _err(f"cannot claim {tid}: status={task.status} lock={task.claim_lock or '(none)'}")
    try:
        scratch = request.boards.workspaces(board.entry.slug, explicit=request.board is not None)
        env = environment(request.home, request.home, request.boards.environ)
        path, branch = workspace.prepare(board.entry, task, scratch, env)
        board.writer.workspace(held, path, branch, _now())
    except (OSError, ValueError) as error:
        board.writer.fail(tid, "spawn_failed", str(error), _now(), run=held.run)
        return _err(f"kanban: {error}")
    print(f"Claimed {tid}\nWorkspace: {path}")
    return 0


def heartbeat(_request: Request, board: Board, flags: Flags) -> int:
    tid = _id(flags.text("task_id") or "")
    board.scoped(tid)
    task = board.store.task(tid)
    if task and (current := claim_of(task)) and current.expires > _now():
        board.writer.heartbeat(current, _now(), note=flags.text("note"))
        print(f"Heartbeat recorded for {tid}")
        return 0
    return _err(f"cannot heartbeat {tid} (not running?)")


def edit(request: Request, board: Board, flags: Flags) -> int:
    tid = _id(flags.text("task_id") or "")
    board.scoped(tid)
    task = board.store.task(tid)
    if request.args.kanban_action == "set-model":
        if task is None:
            return _err(f"no such task: {tid}")
        before = TaskFields.of(task)
        model = flags.text("model")
        if model and model.lower() in ("none", "-", "null"):
            model = None
        try:
            pin = tasks.model_pin(model, flags.text("provider"))
            board.writer.edit(tid, before, replace(before, model=pin), _now())
        except KanbanRefused as error:
            return _err(f"kanban: {error}", 2)
        if pin:
            label = f"{pin.provider}:{pin.model}" if pin.provider else pin.model
            print(f"Set model override on {tid}: {label} (applies on next dispatch)")
        else:
            print(f"Cleared model override on {tid} (worker uses its profile default)")
        return 0
    title, body, priority = flags.text("title"), flags.text("body"), flags.number("priority")
    result, summary, raw = flags.text("result"), flags.text("summary"), flags.text("metadata")
    if result is None and (summary is not None or raw is not None):
        return _err("kanban edit: --summary and --metadata require --result", 2)
    if all(value is None for value in (title, body, priority, result)):
        return _err("kanban edit: provide --title, --body, --priority, or --result", 2)
    if task is None or (result is not None and task.status != TaskStatus.DONE):
        return _err(f"cannot edit {tid} (unknown id, or --result used on a task that is not done)")
    try:
        metadata = _metadata(raw)
    except ValueError as error:
        return _err(str(error), 2)
    board.writer.patch(
        tid, _now(), title=title, body=body, priority=priority, result=result, summary=summary, metadata=metadata
    )
    print(f"Edited {tid}")
    return 0


def schedule(request: Request, board: Board, flags: Flags) -> int:
    reason = " ".join(flags.words("reason")).strip() or None
    env = request.boards.environ
    config = ConfigStore(request.home.path).load(lookup=env.get)
    zone, _ = clock.zone_or_host(env.get("HERMES_TIMEZONE") or config.view(ConfigRoot).timezone, environ=env)
    try:
        wake = tasks.deadline(reason, flags.text("until"), zone)
    except (KanbanRefused, ValueError) as error:
        return _err(f"kanban schedule: {error}")

    def park(tid: TaskId) -> bool:
        board.scoped(tid)
        task = board.store.task(tid)
        if not task:
            return False
        if reason:
            board.writer.comment(tid, request.profile, f"SCHEDULED: {reason}", _now())
        BoardWriter(board.store.db, expected=task, holder=board.writer.holder).schedule(tid, _now(), reason, wake)
        return True

    suffix = f": {reason}" if reason else ""
    return _bulk(
        [flags.text("task_id") or "", *flags.words("ids")],
        park,
        lambda tid: f"Scheduled {tid}{suffix}",
        lambda tid: f"cannot schedule {tid}",
    )


def review(request: Request, board: Board, flags: Flags) -> int:
    tid = _id(flags.text("task_id") or "")
    board.scoped(tid)
    task = board.store.task(tid)
    if not task:
        return _err(f"no such task: {tid}")
    redact = Redactor()
    writer = BoardWriter(board.store.db, expected=task, holder=board.writer.holder)
    if request.args.kanban_action == "request-changes":
        reason = redact.redact(" ".join(flags.words("reason")).strip())
        if not reason:
            return _err(f"cannot request changes for {tid}: a reason is required")
        try:
            target = writer.request_changes(tid, _now(), reason)
        except KanbanRefused as error:
            return _err(f"cannot request changes for {tid}: {error}")
        print(f"Requested changes for {tid}; routed to {target}")
        return 0
    if (
        task.worker_pid
        and not writer.holder
        and not flags.flag("force")
        and still_running(task.worker_pid, task.worker_started_at)
    ):
        return _err(f"cannot request review for {tid}: a live worker is running it")
    reviewer = flags.text("reviewer")
    summary = redact.redact((flags.text("summary") or "").strip())
    try:
        metadata = redact.walk(_metadata(flags.text("metadata")))
        if reviewer:
            profile = ProfileId.parse(reviewer)
            if request.home.store.state(profile) != ProfileState.LIVE:
                return _err(f"cannot request review for {tid}: reviewer profile {reviewer!r} is not installed")
            reviewer = profile.name
        with attachments.handoff(
            request.boards, board.entry.slug, task, explicit=request.board is not None,
            metadata=metadata, summary=summary, review=True,
        ) as (handoff, uploads):
            writer.request_review(tid, _now(), summary, reviewer, handoff, uploads=uploads)
    except ValueError as error:
        return _err(str(error), 2)
    except KanbanRefused as error:
        return _err(f"cannot request review for {tid}: {error}")
    print(f"Requested review for {tid}" + (f": {summary}" if summary else ""))
    return 0


def reopen(request: Request, board: Board, flags: Flags) -> int:
    reason = Redactor().redact((flags.text("reason") or "").strip())

    def change(tid: TaskId) -> bool:
        board.scoped(tid)
        if not board.writer.reopen_review(tid, _now()):
            return False
        if reason:
            board.writer.comment(tid, request.profile, f"CHANGES REQUESTED: {reason}", _now())
        return True

    suffix = f": {reason}" if reason else ""
    return _bulk(
        flags.words("task_ids"),
        change,
        lambda tid: f"Reopened {tid}{suffix}",
        lambda tid: f"cannot reopen {tid} (not in review?)",
    )


def promote(request: Request, board: Board, flags: Flags) -> int:
    reason = " ".join(flags.words("reason")).strip() or None
    dry = flags.flag("dry_run")
    results = []
    for raw in dict.fromkeys([flags.text("task_id") or "", *flags.words("ids")]):
        failure = None
        try:
            board.scoped(raw)
            board.writer.promote(_id(raw), request.profile, reason, _now(), dry_run=dry)
        except KanbanRefused as error:
            failure = str(error)
        results.append(dict(task_id=raw, promoted=failure is None, dry_run=dry, reason=reason, error=failure))
        if not flags.flag("json"):
            if failure:
                _err(f"cannot promote {raw}: {failure}")
            else:
                label, tag = ("Would promote", " (dry)") if dry else ("Promoted", "")
                suffix = f": {reason}" if reason else ""
                print(f"{label} {raw} -> ready{tag}{suffix}")
    if flags.flag("json"):
        print(json.dumps(results[0] if len(results) == 1 else results, indent=2, ensure_ascii=False))
    return int(any(r["error"] for r in results))
