"""Resolve a claimed card's working directory. Never derive it from the gateway's cwd."""

import os
import subprocess
from collections.abc import Mapping
from pathlib import Path

from hermes.core.ids import task_id
from hermes.kanban.boards import Board
from hermes.kanban.tasks import default_directory
from hermes.store.kanban import Task


def _git(env: Mapping[str, str], root: Path, *args: str, required: bool = False) -> str | None:
    try:
        command = ["git", "-c", f"core.hooksPath={os.devnull}", "-C", str(root), *args]
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired as error:
        raise OSError("git took too long to prepare the workspace") from error
    if result.returncode == 0:
        return result.stdout.strip()
    if required:
        raise OSError(f"git {args[0]}: {result.stderr.strip()}")
    return None


def _worktree(env: Mapping[str, str], path: Path, task: Task) -> tuple[Path, str]:
    tid = task_id(task.id)
    branch = task.branch_name or f"wt/{tid}"
    if branch.startswith("-"):
        raise ValueError("invalid worktree branch")
    target = path.resolve()
    anchor = next((ancestor for ancestor in (target, *target.parents) if ancestor.is_dir()), target)
    root = _git(env, anchor, "rev-parse", "--show-toplevel")
    if not root:
        raise ValueError(f"worktree path {path} must be inside a git repository")
    repo = Path(root).resolve()
    _git(env, repo, "check-ref-format", f"refs/heads/{branch}", required=True)
    if repo == target and (repo / ".git").is_file():
        actual = _git(env, repo, "symbolic-ref", "--short", "HEAD")
        if actual == branch:
            return repo, branch
        # A decomposed child can point at the parent's checkout. Give the child a separate one.
        outer = _git(env, target.parent, "rev-parse", "--show-toplevel")
        if not outer or Path(outer).resolve() / ".worktrees" / tid == target:
            raise ValueError(f"worktree {path} belongs to a different branch")
        repo = Path(outer).resolve()
        target = repo
    if repo == target:
        target = repo / ".worktrees" / tid
        if target.parent.is_symlink() or target.is_symlink():
            raise ValueError("worktree parent cannot be a symlink")
        if (target / ".git").is_file():
            if _git(env, target, "symbolic-ref", "--short", "HEAD") != branch:
                raise ValueError(f"worktree {target} belongs to a different branch")
            return target, branch
    target.parent.mkdir(parents=True, exist_ok=True)
    exists = _git(env, repo, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}") is not None
    args = [str(target), branch] if exists else ["-b", branch, str(target), "HEAD"]
    _git(env, repo, "worktree", "add", *args, required=True)
    return target, branch


def prepare(board: Board, task: Task, scratch: Path, env: Mapping[str, str]) -> tuple[Path, str | None]:
    path = Path(task.workspace_path).expanduser() if task.workspace_path else None
    match task.workspace_kind:
        case "worktree":
            path = path or default_directory(board)
            if path is None or not path.is_absolute():
                raise ValueError("worktree requires an absolute repo path or board default_workdir")
            return _worktree(env, path, task)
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
