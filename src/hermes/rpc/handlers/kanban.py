"""Desktop board access. Every mutation names the board the user saw, even when
another window or a command changes the current board while the page is open.
"""

import os
import sqlite3
from collections.abc import Generator
from contextlib import closing, contextmanager
from typing import TYPE_CHECKING

from hermes.kanban.boards import BoardError, Boards, MissingBoard
from hermes.kanban.moves import MoveFailed, MoveRequest, move_task
from hermes.rpc import methods as m
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.types import KanbanTask
from hermes.store import StoreBusy, StoreError
from hermes.store.kanban import Task, open_board

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services

COLUMNS = ("triage", "todo", "scheduled", "ready", "running", "blocked", "review", "done")


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.KANBAN_BOARD)(board)
    handlers.add(m.KANBAN_MOVE)(move)


@contextmanager
def _errors() -> Generator[None]:
    try:
        yield
    except MissingBoard as error:
        raise Fail("not_found", str(error), path="$.board") from None
    except BoardError as error:
        raise Fail("invalid_params", str(error), path="$.board") from None
    except MoveFailed as error:
        match error.kind:
            case "invalid":
                raise Fail("invalid_params", str(error)) from None
            case "not_found":
                raise Fail("not_found", str(error)) from None
            case "refused":
                raise Fail("conflict", str(error)) from None
    except StoreBusy as error:
        raise Fail("busy", str(error)) from None
    except sqlite3.Error as error:
        busy = error.sqlite_errorcode in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
        raise Fail("busy" if busy else "internal", f"kanban.db: {error}") from None
    except (OSError, StoreError) as error:
        raise Fail("internal", str(error)) from None


def _card(task: Task) -> KanbanTask:
    stamps = (task.created_at, task.started_at, task.completed_at)
    return KanbanTask(
        id=task.id,
        title=task.title,
        status=task.status,
        body=task.body or "",
        assignee=task.assignee,
        updated_at=max((stamp for stamp in stamps if stamp is not None), default=None),
    )


def _boards(call: Call[Services]) -> Boards:
    return Boards.at(call.services.home.root, os.environ)


def board(call: Call[Services], params: m.GetBoard) -> m.KanbanBoard:
    with _errors():
        boards = _boards(call)
        slug = boards.resolve(params.board)
        path = boards.database(slug, explicit=True)
        tasks = ()
        if path.is_file():
            with closing(open_board(path)) as store:
                tasks = tuple(_card(task) for task in store.tasks())
        return m.KanbanBoard(board=slug, columns=COLUMNS, tasks=tasks)


def move(call: Call[Services], params: m.MoveTask) -> KanbanTask:
    with _errors():
        boards = _boards(call)
        request = MoveRequest(params.board, params.task, params.status)
        return _card(move_task(boards, request))
