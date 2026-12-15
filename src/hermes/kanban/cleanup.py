"""Release completed workspaces only when the board and the filesystem agree they are unused."""

import logging
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from hermes.core import worktrees
from hermes.core.ids import task_id
from hermes.core.units import epoch_seconds
from hermes.kanban.boards import Boards
from hermes.store import StoreError
from hermes.store.kanban import KanbanStore, Task, open_board
from hermes.store.kanban_writes import BoardWriter, KanbanRefused

_ERRORS = (OSError, RuntimeError, sqlite3.Error, StoreError, ValueError, KanbanRefused)
_TERMINAL = {"archived", "done", "failed", "cancelled"}
_log = logging.getLogger(__name__)


def scratch_directory(root: Path, task: Task) -> Path | None:
    """A strict child of this board's own scratch root, with no indirect path into another directory."""
    if task.workspace_kind != "scratch" or root.is_symlink():
        return None
    path = Path(task.workspace_path).expanduser() if task.workspace_path else root / task_id(task.id)
    if not path.is_absolute() or not path.is_relative_to(root) or path == root or ".." in path.parts:
        return None
    if root.resolve() / path.relative_to(root) != path.resolve() or path.is_symlink():
        return None
    return path


def _live(store: KanbanStore, root: Path) -> set[Path]:
    """Workspaces still in use: a live card's, and a finished parent's while a child still works (`main`'s
    9405cd0812 keeps that one for the child; another card's release must not take it either)."""
    tasks = store.tasks(include_archived=True)
    status = {task.id: task.status for task in tasks}
    waited_on = {link.parent_id for link in store.links()
                 if link.child_id not in status or status[link.child_id] not in _TERMINAL}
    live = set()
    for task in tasks:
        if task.status in _TERMINAL and task.id not in waited_on:
            continue
        if task.workspace_path:
            live.add(Path(task.workspace_path).expanduser().resolve())
        elif task.workspace_kind == "scratch":
            live.add((root / task_id(task.id)).resolve())
    return live


def _active(boards: Boards, store: KanbanStore, root: Path) -> set[Path] | None:
    try:
        paths = _live(store, root)
        for board in boards.listed(include_archived=False):
            path = boards.database(board.slug, explicit=True)
            if path.is_file() and not path.samefile(store.db.path):
                with closing(open_board(path)) as other:
                    paths.update(_live(other, boards.workspaces(board.slug, explicit=True)))
        return paths
    except _ERRORS as error:
        _log.warning("Cannot check shared Kanban workspaces: %s", error)
        return None


def collect(boards: Boards, slug: str, store: KanbanStore, *, explicit: bool, finished: str | None = None) -> int:
    """After a handoff check this task and its parents. A GC pass sweeps archived cards."""
    root = boards.workspaces(slug, explicit=explicit)
    tasks = {task.id: task for task in store.tasks(include_archived=True)}
    links = store.links()
    blocked = {
        link.parent_id for link in links
        if link.child_id not in tasks or tasks[link.child_id].status not in _TERMINAL
    }
    if finished is None:
        candidates = {t.id for t in tasks.values() if t.status == "archived"}
    else:
        candidates = {finished, *(link.parent_id for link in links if link.child_id == finished)}
    active: set[Path] | None = None
    scanned = False
    removed = 0
    for key in candidates - blocked:
        task = tasks.get(key)
        if not task or task.status not in {"done", "archived"}:
            continue
        try:
            if task.workspace_kind == "worktree" and task.workspace_path:
                path = Path(task.workspace_path).expanduser()
                if not path.is_absolute() or not (path / ".git").is_file():
                    continue
            else:
                path = scratch_directory(root, task)
            if not path or not path.is_dir() or path.is_symlink():
                continue
            if not scanned:
                active = _active(boards, store, root)
                scanned = True
            resolved = path.resolve()
            if Path.cwd().is_relative_to(resolved):
                continue  # A detached worker retries after leaving its workspace.
            if active is None or any(
                p.is_relative_to(resolved) or (task.workspace_kind == "scratch" and resolved.is_relative_to(p))
                for p in active
            ):
                BoardWriter(store.db).deferred(
                    task_id(key), "workspace_cleanup_deferred_shared",
                    {"path": str(path), "reason": "shared" if active is not None else "unknown"},
                    epoch_seconds(time.time()),
                )
                continue
            if task.workspace_kind == "worktree":
                branch = task.branch_name or f"wt/{key}"
                removed += int(worktrees.retire(boards.environ, path, branch, generated=branch == f"wt/{key}"))
            else:
                shutil.rmtree(path)
                removed += 1
        except _ERRORS as error:
            _log.warning("Keeping workspace for %s: %s", key, error)
    return removed


def after_handoff(boards: Boards, slug: str, store: KanbanStore, *, explicit: bool, task: str) -> None:
    """The handoff has committed. An unavailable sibling can only defer cleanup."""
    try:
        with boards.lock():
            collect(boards, slug, store, explicit=explicit, finished=task)
    except _ERRORS as error:
        _log.warning("Deferring Kanban workspace cleanup for %s: %s", task, error)
