"""Where a task's worker works (`main`'s `resolve_workspace`, `hermes_cli/kanban_db_workspace.py`).

- `scratch`: `<board>/workspaces/<task id>/`, the same path for the dispatcher and every profile's worker (or
  the task's own absolute path).
- `dir`: the task's absolute path, created when missing (a relative one would resolve against wherever the
  dispatcher happens to run: refused).
- `worktree`: a linked git worktree on the task's branch (`wt/<task id>` unless it names one): under
  `<repo>/.worktrees/<task id>` when the task names a repository root or nothing (then the board's
  `default_workdir` anchors it; with none, refused rather than guessed), else at the path it names; a path
  already checked out on another task's branch is never reused (that would run this task on the other's work).
"""

import subprocess
from dataclasses import dataclass
from pathlib import Path

from hermes.store.kanban import Task


class WorkspaceRefused(ValueError):
    """A workspace this task cannot have; the message is `main`'s."""


@dataclass(frozen=True, slots=True)
class Place:
    path: Path
    branch: str | None = None  # the worktree's branch


def resolve(task: Task, scratch_root: Path, board: str, default_workdir: str | None) -> Place:
    """The task's workspace, made if needed."""
    kind = task.workspace_kind or "scratch"
    if kind == "worktree":
        return _worktree(task, board, default_workdir)
    if kind == "scratch" and not task.workspace_path:
        path = scratch_root / task.id
    elif kind in ("scratch", "dir"):
        if not task.workspace_path:
            raise WorkspaceRefused(f"task {task.id} has workspace_kind=dir but no workspace_path")
        path = Path(task.workspace_path).expanduser()
        if not path.is_absolute():
            tail = (
                "workspace paths must be absolute"
                if kind == "scratch"
                else ("use an absolute path (relative paths are ambiguous against the dispatcher's CWD)")
            )
            raise WorkspaceRefused(f"task {task.id} has non-absolute workspace_path {task.workspace_path!r}; {tail}")
    else:
        raise WorkspaceRefused(f"unknown workspace_kind: {kind}")
    path.mkdir(parents=True, exist_ok=True)
    return Place(path)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60, check=False)


def _toplevel(path: Path) -> Path | None:
    probe = _nearest(path)
    done = _git(probe, "rev-parse", "--show-toplevel")
    return Path(done.stdout.strip()) if done.returncode == 0 and done.stdout.strip() else None


def _nearest(path: Path) -> Path:
    while not path.exists() and path != path.parent:
        path = path.parent
    return path


def _common(path: Path) -> str | None:
    done = _git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return str(Path(done.stdout.strip()).resolve()) if done.returncode == 0 and done.stdout.strip() else None


def _linked(path: Path) -> bool:
    done = _git(path, "rev-parse", "--path-format=absolute", "--git-dir")
    common = _common(path)
    return done.returncode == 0 and common is not None and str(Path(done.stdout.strip()).resolve()) != common


def _branch_of(path: Path) -> str | None:
    done = _git(path, "branch", "--show-current")
    return done.stdout.strip() or None if done.returncode == 0 else None


def ensure(root: Path, target: Path, branch: str) -> None:
    """`target` as a linked worktree of `root` on `branch` (made from HEAD when the branch is new)."""
    if target.exists() and _common(target) is not None and _common(target) == _common(root):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    exists = _git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0
    args = (
        ["worktree", "add", str(target), branch] if exists else ["worktree", "add", "-b", branch, str(target), "HEAD"]
    )
    done = _git(root, *args)
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "").strip()
        raise WorkspaceRefused(f"git worktree add failed for {target} on branch {branch}: {detail}")


def _anchored(root: Path, task: Task, branch: str) -> Place:
    target = root / ".worktrees" / task.id
    ensure(root, target, branch)
    return Place(target, branch)


def _worktree(task: Task, board: str, default_workdir: str | None) -> Place:
    branch = (task.branch_name or "").strip() or f"wt/{task.id}"
    if not task.workspace_path:
        anchor_text = (default_workdir or "").strip()
        if not anchor_text:
            raise WorkspaceRefused(
                f"task {task.id} has workspace_kind=worktree but no workspace_path, and board {board!r} has no "
                "default_workdir set. Set a board default workdir (a git repo) or create the task with "
                "--workspace worktree:<absolute-repo-path>."
            )
        anchor = Path(anchor_text).expanduser()
        if not anchor.is_absolute():
            raise WorkspaceRefused(
                f"board {board!r} default_workdir {anchor_text!r} is not absolute; use an absolute path to a git repo"
            )
        root = _toplevel(anchor)
        if root is None:
            raise WorkspaceRefused(
                f"task {task.id} has workspace_kind=worktree but board {board!r} default_workdir {anchor_text!r} is "
                "not inside a git repo"
            )
        return _anchored(root, task, branch)
    requested = Path(task.workspace_path).expanduser()
    if not requested.is_absolute():
        raise WorkspaceRefused(
            f"task {task.id} has non-absolute worktree path {task.workspace_path!r}; use an absolute path"
        )
    if requested.exists() and _linked(requested):
        actual = _branch_of(requested)
        if actual == branch:
            return Place(requested.resolve(), actual)
        root = _toplevel(requested.parent)
        if root is not None and (root / ".worktrees" / task.id).resolve() != requested.resolve():
            return _anchored(root, task, branch)
        return Place(requested.resolve(), actual or branch)
    root = _toplevel(requested)
    if root is not None and root.resolve() == requested.resolve():
        return _anchored(root, task, branch)
    root = _toplevel(requested.parent)
    if root is None:
        raise WorkspaceRefused(
            f"task {task.id} worktree path {task.workspace_path!r} is not inside a git repo and does not point at "
            "a git repo root"
        )
    ensure(root, requested, branch)
    return Place(requested, branch)


__all__ = ["Place", "WorkspaceRefused", "ensure", "resolve"]
