"""`hermes kanban request-review|request-changes|reopen-review`: a task's review lifecycle, `main`'s screens.

An implementer hands a task to review (reassigned to its reviewer, the implementer recorded so changes route
back); the reviewer's run either completes it or requests changes (back to the implementer); a person can
also send a waiting review back (`reopen-review`). Run from a dispatched worker, these act only on the
worker's own task and carry its run id, so a stale worker cannot end someone else's run. The store keeps the
rules (`hermes.store.kanban_writes.request_review`, `request_changes`, `reopen_review`).
"""

import os
import sys
import time

from hermes.core.ids import TaskId
from hermes.core.units import epoch_seconds
from hermes.services.kanban import Invocation, _request
from hermes.services.kanban.verbs import Board, Flags, _alive, _bulk, _id, _metadata, _run
from hermes.store.kanban_workflow import RunId
from hermes.store.kanban_writes import ReviewRefused, redact_review, reopen_review, request_changes, request_review


def _now():
    return epoch_seconds(time.time())


def worker_run(task: str) -> RunId | None:
    """The run a dispatched worker holds on `task` (`HERMES_KANBAN_RUN_ID`); a worker scoped to another task is
    refused (`main`'s `_worker_run_id_for`)."""
    from hermes.store.kanban_transaction import KanbanRefused

    mine = os.environ.get("HERMES_KANBAN_TASK")
    if mine and mine != task:
        raise KanbanRefused(f"worker is scoped to task {mine}; refusing to mutate {task}")
    raw = os.environ.get("HERMES_KANBAN_RUN_ID")
    if mine != task or not raw:
        return None
    try:
        return RunId(int(raw))
    except ValueError:
        return None


def _latest_summary(board: Board, task: TaskId) -> str | None:
    runs = sorted(board.store.runs(task), key=lambda r: (r.started_at, r.id))
    return runs[-1].summary if runs else None


def _request_review(board: Board, flags: Flags) -> int:
    raw = flags.text("task_id") or ""
    summary = flags.text("summary")
    summary = None if summary is None else (summary.strip() or None)
    try:
        metadata = _metadata(flags.text("metadata"))
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    task = _id(raw)
    try:
        request_review(
            board.store.db,
            task,
            _now(),
            summary=summary,
            metadata=metadata,
            reviewer=flags.text("reviewer"),
            run=worker_run(raw),
            force=flags.flag("force"),
            worker_alive=_alive,
        )
    except ReviewRefused as refused:
        print(f"cannot request review for {raw}: {refused or 'not running/ready?'}", file=sys.stderr)
        return 1
    shown = _latest_summary(board, task)
    print(f"Requested review for {raw}" + (f": {shown}" if shown else ""))
    return 0


def request_review_command(ctx: Invocation) -> int:
    """`hermes kanban request-review`."""
    return _run(_request(ctx), _request_review)


def _request_changes(board: Board, flags: Flags) -> int:
    raw = flags.text("task_id") or ""
    reason = " ".join(flags.words("reason")).strip()
    try:
        implementer = request_changes(board.store.db, _id(raw), reason, _now(), run=worker_run(raw))
    except ReviewRefused as refused:
        print(f"cannot request changes for {raw}: {refused or 'invalid review state'}", file=sys.stderr)
        return 1
    print(f"Requested changes for {raw}" + (f"; routed to {implementer}" if implementer else ""))
    return 0


def request_changes_command(ctx: Invocation) -> int:
    """`hermes kanban request-changes`."""
    return _run(_request(ctx), _request_changes)


def _reopen(board: Board, flags: Flags, profile: str) -> int:
    ids = flags.words("task_ids")
    if not ids:
        print("at least one task_id is required", file=sys.stderr)
        return 1
    given = flags.text("reason")
    said = None if given is None else redact_review(given.strip())
    reason = said.strip() or None if isinstance(said, str) else None
    suffix = f": {reason}" if reason else ""

    def op(task: TaskId) -> bool:
        if not reopen_review(board.store.db, task, _now()):
            return False
        if reason:
            board.writer.comment(task, profile, f"CHANGES REQUESTED: {reason}", _now())
        return True

    return _bulk(ids, op, lambda raw: f"Reopened {raw}{suffix}", lambda raw: f"cannot reopen {raw} (not in review?)")


def reopen_review_command(ctx: Invocation) -> int:
    """`hermes kanban reopen-review`."""
    request = _request(ctx)
    return _run(request, lambda board, flags: _reopen(board, flags, request.profile))


__all__ = ["reopen_review_command", "request_changes_command", "request_review_command", "worker_run"]
