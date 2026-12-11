"""A person's move of one card to another column (`kanban.move` on the RPC wire: the desktop's and the
TUI's drag): `main`'s manual matrix decides what may be asked, and the verb behind the target applies its
own gates (a card goes `done` only as `kanban complete` would let it, `blocked` as `kanban block`,
`archived` as `kanban archive`; `todo`/`ready` are decided by the parents).
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, assert_never

from hermes.core.ids import InvalidId, task_id
from hermes.core.units import epoch_seconds
from hermes.services.kanban._boards import BoardError, Boards, slug_of
from hermes.store.kanban import Task, TaskStatus, open_board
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


def move_task(data_root: Path, environ: Mapping[str, str], request: MoveRequest) -> Task:
    """Move the card and return it as it now is."""
    boards = Boards.at(data_root, environ)
    try:
        chosen = slug_of(request.board)
    except BoardError as error:
        raise MoveFailed("invalid", str(error)) from None
    if chosen is not None and not boards.exists(chosen):
        raise MoveFailed("not_found", f"no board {chosen!r}")
    try:
        target = TaskStatus(request.status)
        task = task_id(request.task)
    except (ValueError, InvalidId) as error:
        raise MoveFailed("invalid", str(error)) from None
    store = open_board(boards.database(boards.current(chosen), explicit=chosen is not None))
    try:
        found = store.task(task)
        if found is None:
            raise MoveFailed("not_found", f"no such task: {task}")
        if not can_move(TaskStatus(found.status), target) and found.status != target:
            raise MoveFailed("invalid", f"cannot move {task} from {found.status} to {target}")
        _apply(BoardWriter(store.db), found, target)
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
                verdict = writer.complete_by_hand(tid, now)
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
