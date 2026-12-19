"""A person's move of one card to another column (`kanban.move` on the RPC wire: the desktop's and the
TUI's drag): `main`'s manual matrix decides what may be asked, and the verb behind the target applies its
own gates (a card goes `done` only as `kanban complete` would let it, `blocked` as `kanban block`,
`archived` as `kanban archive`; `todo`/`ready` are decided by the parents).
"""

import time
from dataclasses import dataclass
from typing import Literal, assert_never

from hermes.core.home import Home
from hermes.core.ids import InvalidId, task_id
from hermes.core.units import epoch_seconds
from hermes.kanban import acceptance, cleanup
from hermes.kanban.boards import BoardError, Boards, MissingBoard
from hermes.kanban.workers import still_running, terminate
from hermes.store.kanban import Reconciled, Task, TaskStatus, open_board
from hermes.store.kanban_workflow import can_move
from hermes.store.kanban_writes import BoardWriter, KanbanRefused, Verdict


@dataclass(frozen=True, slots=True)
class MoveRequest:
    board: str | None  # None: the current board
    task: str
    status: str


type Failure = Literal["not_found", "invalid", "refused"]


class MoveFailed(Exception):
    """Why the card did not move: `not_found` (board or task), `invalid` (a status that is no column,
    a move the matrix does not allow), `refused` (the verb's own gate: open parents, no evidence, a
    live worker)."""

    def __init__(self, kind: Failure, message: str) -> None:
        super().__init__(message)
        self.kind: Failure = kind
        self.message = message


def move_task(boards: Boards, request: MoveRequest, *, home: Home | None = None,
              reconciled: Reconciled | None = None) -> Task:
    """Move the card and return it as it now is. *reconciled*: a long-lived caller's boards already opened up to
    date (`hermes.store.kanban.open_board`)."""
    try:
        chosen = boards.resolve(request.board)
    except MissingBoard as error:
        raise MoveFailed("not_found", str(error)) from None
    except BoardError as error:
        raise MoveFailed("invalid", str(error)) from None
    try:
        target = TaskStatus(request.status)
        task = task_id(request.task)
    except (ValueError, InvalidId) as error:
        raise MoveFailed("invalid", str(error)) from None
    if target in (TaskStatus.SCHEDULED, TaskStatus.REVIEW, TaskStatus.RUNNING):
        raise MoveFailed("invalid", f"{target} requires a scheduler or a dispatcher")
    path = boards.database(chosen, explicit=True)
    if not path.is_file():
        raise MoveFailed("not_found", f"no such task: {task}")
    store = open_board(path, reconciled=reconciled)
    try:
        found = store.task(task)
        if found is None:
            raise MoveFailed("not_found", f"no such task: {task}")
        if found.status == target:
            return found
        if found.status not in TaskStatus or not can_move(TaskStatus(found.status), target):
            raise MoveFailed("invalid", f"cannot move {task} from {found.status} to {target}")
        writer = BoardWriter(store.db, expected=found)
        if target == TaskStatus.DONE:
            try:
                writer = acceptance.prepare(writer, found, None, home or Home.at(boards.root), boards.environ)
            except KanbanRefused as error:
                raise MoveFailed("refused", str(error)) from None
        _apply(writer, found, target)
        if found.status == TaskStatus.RUNNING:
            terminate(found.worker_pid, found.claim_lock, found.worker_started_at)
        if target in (TaskStatus.DONE, TaskStatus.ARCHIVED):
            cleanup.after_handoff(boards, chosen, store, explicit=True, task=task)
        moved = store.task(task)
        if moved is None:
            raise MoveFailed("not_found", f"no such task: {task}")
        return moved
    finally:
        store.close()


def _apply(writer: BoardWriter, task: Task, target: TaskStatus) -> None:
    now = epoch_seconds(time.time())
    tid = task_id(task.id)
    try:
        match target:
            case TaskStatus.DONE:
                verdict = writer.complete_by_hand(tid, now, worker_alive=still_running)
                if verdict is Verdict.EMPTY:
                    raise MoveFailed("refused", f"cannot complete {tid} without a result or summary")
                if verdict is Verdict.LIVE:
                    raise MoveFailed("refused", f"cannot complete {tid} while its worker is running")
                if verdict is not Verdict.DONE:
                    raise MoveFailed("refused", f"cannot complete {tid}: {verdict.value.replace('_', ' ')}")
            case TaskStatus.BLOCKED:
                if not writer.block_by_hand(tid, None, None, now):
                    raise MoveFailed("refused", f"cannot block {tid}")
            case TaskStatus.ARCHIVED:
                writer.archive(tid, now)
            case (
                TaskStatus.TRIAGE
                | TaskStatus.TODO
                | TaskStatus.READY
                | TaskStatus.RUNNING
                | TaskStatus.REVIEW
                | TaskStatus.SCHEDULED
            ):
                writer.move_by_hand(tid, target, now)
            case _:
                assert_never(target)
    except KanbanRefused as error:
        raise MoveFailed("refused", str(error)) from None


__all__ = ["MoveFailed", "MoveRequest", "move_task"]
