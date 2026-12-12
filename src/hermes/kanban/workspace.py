"""Resolve a claimed card's working directory. Never derive it from the gateway's cwd."""

from collections.abc import Mapping
from pathlib import Path

from hermes.core import worktrees
from hermes.core.ids import task_id
from hermes.kanban.boards import Board
from hermes.kanban.tasks import default_directory
from hermes.store.kanban import Task


def prepare(board: Board, task: Task, scratch: Path, env: Mapping[str, str]) -> tuple[Path, str | None]:
    path = Path(task.workspace_path).expanduser() if task.workspace_path else None
    match task.workspace_kind:
        case "worktree":
            path = path or default_directory(board)
            if path is None or not path.is_absolute():
                raise ValueError("worktree requires an absolute repo path or board default_workdir")
            tid = task_id(task.id)
            return worktrees.prepare(env, path, tid, task.branch_name or f"wt/{tid}")
        case "dir":
            if path is None or not path.is_absolute():
                raise ValueError("directory workspace requires an absolute path")
        case "scratch":
            path = path or scratch / task_id(task.id)
            if not path.is_absolute() or path.is_symlink():
                raise ValueError("scratch workspace requires an absolute path without a symlink")
        case _:
            raise ValueError(f"unknown workspace kind: {task.workspace_kind}")
    path.mkdir(parents=True, exist_ok=True)
    return path, None
