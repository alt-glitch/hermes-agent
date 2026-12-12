"""Desktop board access. Every mutation names the board the user saw, even when
another window or a command changes the current board while the page is open.
"""

import os
import sqlite3
import time
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.home import InvalidProfileName
from hermes.core.ids import InvalidId, task_id
from hermes.core.units import epoch_seconds
from hermes.kanban import tasks
from hermes.kanban.boards import Board, BoardError, Boards, MissingBoard, required_slug
from hermes.kanban.moves import MoveFailed, MoveRequest, move_task
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.types import KanbanTask
from hermes.store import StoreBusy, StoreError
from hermes.store.kanban import KanbanStore, Task, TaskComment, open_board
from hermes.store.kanban_workflow import Goal, Start, TaskFields
from hermes.store.kanban_writes import BoardWriter, KanbanRefused, MoveRefused, UnknownTask
from hermes.store.projects import open_projects

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services

COLUMNS = ("triage", "todo", "scheduled", "ready", "running", "blocked", "review", "done")


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.KANBAN_BOARDS)(list_boards)
    handlers.add(m.KANBAN_CREATE_BOARD)(create_board)
    handlers.add(m.KANBAN_UPDATE_BOARD)(update_board)
    handlers.add(m.KANBAN_ARCHIVE_BOARD)(archive_board)
    handlers.add(m.KANBAN_BOARD)(board)
    handlers.add(m.KANBAN_MOVE)(move)
    handlers.add(m.KANBAN_OPTIONS)(options)
    handlers.add(m.KANBAN_CREATE)(create)
    handlers.add(m.KANBAN_DETAIL)(detail)
    handlers.add(m.KANBAN_EDIT)(edit)
    handlers.add(m.KANBAN_COMMENT)(comment)
    handlers.add(m.KANBAN_DELETE)(delete)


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
    except UnknownTask as error:
        raise Fail("not_found", str(error)) from None
    except MoveRefused as error:
        raise Fail("conflict", str(error)) from None
    except (KanbanRefused, InvalidId, InvalidProfileName) as error:
        raise Fail("invalid_params", str(error)) from None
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
        cards = ()
        if path.is_file():
            with closing(open_board(path)) as store:
                cards = tuple(_card(task) for task in store.tasks(include_archived=params.archived))
        columns = (*COLUMNS, "archived") if params.archived else COLUMNS
        return m.KanbanBoard(board=slug, columns=columns, tasks=cards)


def move(call: Call[Services], params: m.MoveTask) -> KanbanTask:
    boards = _boards(call)
    with _errors(), boards.lock():
        request = MoveRequest(params.board, params.task, params.status)
        return _card(move_task(boards, request, home=call.services.home))


@contextmanager
def _open(call: Call[Services], slug: str, *, create_board: bool = False) -> Generator[tuple[Board, KanbanStore]]:
    boards = _boards(call)
    with _errors(), boards.lock():
        selected = boards.resolve(slug)
        path = boards.database(selected, explicit=True)
        if not create_board and not path.is_file():
            raise Fail("not_found", f"board {slug!r} has no cards yet")
        with closing(open_board(path)) as store:
            yield boards.board(selected), store


def _task(store: KanbanStore, task: str) -> Task:
    found = store.task(task_id(task))
    if found is None:
        raise Fail("not_found", f"no such task: {task}")
    return found


def options(call: Call[Services], params: m.GetBoard) -> m.BoardOptions:
    with _errors():
        boards = _boards(call)
        selected = boards.board(boards.resolve(params.board))
        directory = tasks.default_directory(selected)
        home = call.services.home
        profiles = ("default", *(profile.name for profile in home.store.profiles()))
        config = config_files.read(home).merged.get("kanban")
        configured = config.get("default_assignee") if isinstance(config, dict) else None
        sticky = home.store.read_sticky()
        active = sticky if sticky in profiles else "default"
        return m.BoardOptions(
            profiles=profiles,
            assignee=configured if configured in profiles else active,
            directory=str(directory) if directory else None,
            workspace=tasks.default_kind(directory),
            efforts=tasks.EFFORTS,
        )


def create(call: Call[Services], params: m.CreateTask) -> KanbanTask:
    with _open(call, params.board, create_board=True) as (selected, store):
        fields = tasks.validated(params.fields)
        if not params.request.strip():
            raise Fail("invalid_params", "a creation request id is required")
        directory = (params.directory or "").strip()
        choice = tasks.workspace(selected, params.workspace, Path(directory).expanduser() if directory else None)
        workspace, project = tasks.resolve_workspace(call.services.home.path, selected, choice)
        task = BoardWriter(store.db).create(
            fields.title,
            epoch_seconds(time.time()),
            body=fields.body or None,
            priority=fields.priority,
            assignee=fields.assignee,
            created_by="dashboard",
            parents=tuple(task_id(parent) for parent in params.parents),
            start={"queue": Start.LAND, "triage": Start.TRIAGE, "blocked": Start.BLOCKED}[params.start],
            idempotency_key=f"desktop:{params.request}",
            skills=tasks.skill_names(params.skills),
            workspace=workspace,
            project=project,
            pin=fields.model,
            effort=None if fields.effort == "inherit" else fields.effort,
            goal=Goal() if params.goal else None,
        )
        return _card(_task(store, task))


def detail(call: Call[Services], params: m.TaskRef) -> m.TaskDetail:
    with _open(call, params.board) as (_, store):
        task = _task(store, params.task)
        links = store.links()
        return m.TaskDetail(
            card=_card(task),
            fields=TaskFields.of(task),
            parents=tuple(link.parent_id for link in links if link.child_id == task.id),
            children=tuple(link.child_id for link in links if link.parent_id == task.id),
            comments=tuple(store.comments(task.id)),
            activity=tuple(
                m.TaskActivity(kind=event.kind, created_at=event.created_at) for event in store.events(task.id)
            ),
            runs=tuple(
                m.TaskAttempt(status=run.status, started_at=run.started_at, summary=run.summary, error=run.error)
                for run in store.runs(task.id)
            ),
            result=task.result,
            workspace=task.workspace_path or task.workspace_kind,
            skills=task.skills or (),
            goal=task.goal_mode,
        )


def edit(call: Call[Services], params: m.EditTask) -> KanbanTask:
    with _open(call, params.board) as (_, store):
        task = task_id(params.task)
        BoardWriter(store.db).edit(task, params.before, tasks.validated(params.fields), epoch_seconds(time.time()))
        return _card(_task(store, task))


def comment(call: Call[Services], params: m.CommentTask) -> TaskComment:
    with _open(call, params.board) as (_, store):
        task = task_id(params.task)
        author = call.services.home.profile.name
        now = epoch_seconds(time.time())
        key = BoardWriter(store.db).comment(task, author, params.body, now)
        return TaskComment(id=key, task_id=task, author=author, body=params.body.strip(), created_at=int(now))


def delete(call: Call[Services], params: m.TaskRef) -> m.Deleted:
    with _open(call, params.board) as (_, store):
        task = task_id(params.task)
        if BoardWriter(store.db).delete_archived(task, epoch_seconds(time.time())):
            return m.Deleted(deleted=True)
        if store.task(task) is not None:
            raise Fail("conflict", "archive this task before deleting it")
        return m.Deleted(deleted=False)


def _info(entry: Board) -> m.BoardInfo:
    project = entry.meta.get("project_id")
    directory = tasks.default_directory(entry)
    return m.BoardInfo(
        slug=entry.slug,
        name=entry.name,
        project=project if isinstance(project, str) and project else None,
        directory=str(directory) if directory else None,
    )


def list_boards(call: Call[Services], params: m.Empty) -> m.BoardList:
    boards = _boards(call)
    with _errors():
        return m.BoardList(
            current=boards.current(), boards=tuple(_info(entry) for entry in boards.listed(include_archived=False))
        )


def _changes(call: Call[Services], name: str, project: str | None) -> dict[str, str | None]:
    if not name.strip():
        raise Fail("invalid_params", "a board name is required")
    changes: dict[str, str | None] = {"name": name, "project_id": None, "default_workdir": None}
    if project is not None:
        with closing(open_projects(call.services.home.path)) as store:
            selected = store.project(project)
            if selected is None or selected.archived:
                raise Fail("not_found", f"no active project {project!r}")
            changes.update(project_id=selected.id, default_workdir=selected.primary_path)
    return changes


def create_board(call: Call[Services], params: m.CreateBoard) -> m.BoardInfo:
    boards = _boards(call)
    with _errors(), boards.lock():
        slug = required_slug(params.slug)
        if boards.exists(slug) and not boards.board(slug).archived:
            raise Fail("conflict", f"board {slug!r} already exists")
        return _info(boards.create(slug, _changes(call, params.name, params.project)))


def _check_board(boards: Boards, before: m.BoardInfo) -> str:
    slug = boards.resolve(before.slug)
    if _info(boards.board(slug)) != before:
        raise Fail("conflict", f"board {slug!r} was changed elsewhere. Reopen the board and try again.")
    return slug


def update_board(call: Call[Services], params: m.UpdateBoard) -> m.BoardInfo:
    boards = _boards(call)
    with _errors(), boards.lock():
        slug = _check_board(boards, params.before)
        if params.before.project == params.project:
            changes = {"name": params.name}
        else:
            changes = _changes(call, params.name, params.project)
        boards.write_meta(slug, changes)
        return _info(boards.board(slug))


def archive_board(call: Call[Services], params: m.ArchiveBoard) -> m.BoardArchive:
    boards = _boards(call)
    with _errors(), boards.lock():
        slug = _check_board(boards, params.before)
        destination = boards.remove(slug)
        if destination is None:
            raise Fail("internal", "archive destination missing")
        return m.BoardArchive(destination=str(destination))
