"""Local Git checkouts for a chat or task. The caller owns the checkout's lifetime."""

import os
import secrets
import subprocess
from collections.abc import Mapping
from pathlib import Path


def workspace(cwd: Path) -> Path:
    """Git repository (including a linked worktree) or the launch directory itself."""
    return next((folder for folder in (cwd, *cwd.parents) if (folder / ".git").exists()), cwd)


def chat(env: Mapping[str, str], cwd: Path) -> Path:
    """Keep the checkout for future turns and for background work still running at pane exit."""
    name = "session-" + secrets.token_hex(6)
    path, _ = prepare(env, cwd, name, f"hermes/{name}", fresh=True)
    return path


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


def prepare(env: Mapping[str, str], path: Path, name: str, branch: str, *, fresh: bool = False) -> tuple[Path, str]:
    """A board reattaches its existing task checkout. A new chat must create a new branch and
    checkout even if launched from an existing worktree or a subdirectory of the repository."""
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        raise ValueError("invalid worktree name")
    if branch.startswith("-"):
        raise ValueError("invalid worktree branch")
    target = path.resolve()
    anchor = next((ancestor for ancestor in (target, *target.parents) if ancestor.is_dir()), target)
    root = _git(env, anchor, "rev-parse", "--show-toplevel")
    if not root:
        raise ValueError(f"worktree path {path} must be inside a git repository")
    repo = Path(root).resolve()
    _git(env, repo, "check-ref-format", f"refs/heads/{branch}", required=True)
    if fresh:
        target = repo
    elif repo == target and (repo / ".git").is_file():
        actual = _git(env, repo, "symbolic-ref", "--short", "HEAD")
        if actual == branch:
            return repo, branch
        # A decomposed child can point at the parent's checkout. Give the child a separate one.
        outer = _git(env, target.parent, "rev-parse", "--show-toplevel")
        if not outer or Path(outer).resolve() / ".worktrees" / name == target:
            raise ValueError(f"worktree {path} belongs to a different branch")
        repo = Path(outer).resolve()
        target = repo
    if repo == target:
        target = repo / ".worktrees" / name
        if target.parent.is_symlink() or target.is_symlink():
            raise ValueError("worktree parent cannot be a symlink")
        if fresh and target.exists():
            raise ValueError(f"worktree {target} already exists")
        if (target / ".git").is_file():
            if _git(env, target, "symbolic-ref", "--short", "HEAD") != branch:
                raise ValueError(f"worktree {target} belongs to a different branch")
            return target, branch
    target.parent.mkdir(parents=True, exist_ok=True)
    exists = _git(env, repo, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}") is not None
    if fresh and exists:
        raise ValueError(f"branch {branch} already exists")
    args = [str(target), branch] if exists else ["-b", branch, str(target), "HEAD"]
    _git(env, repo, "worktree", "add", *args, required=True)
    return target, branch


def retire(env: Mapping[str, str], checkout: Path, branch: str, *, generated: bool) -> bool:
    """Remove only a clean linked checkout with a remote-tracking ref containing its tip.

    Git's non-forced remove rechecks dirtiness. A branch created by a user is always kept.
    """
    if checkout.is_symlink() or not (checkout / ".git").is_file() or not branch or branch.startswith("-"):
        return False
    checkout = checkout.resolve()
    ignore = {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"}
    git_env = {k: v for k, v in env.items() if k not in ignore}
    common = _git(git_env, checkout, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common or Path(common).name != ".git":
        return False
    repo = Path(common).resolve().parent
    if checkout == repo or _git(git_env, checkout, "rev-parse", "--show-toplevel") != str(checkout):
        return False
    if _git(git_env, checkout, "symbolic-ref", "HEAD") != f"refs/heads/{branch}":
        return False
    if _git(git_env, checkout, "status", "--porcelain", "--untracked-files=all", "--ignored=matching") != "":
        return False
    tip = _git(git_env, checkout, "rev-parse", "--verify", "HEAD")
    if not tip or not _git(git_env, repo, "for-each-ref", "--contains", tip, "--format=%(refname)", "refs/remotes"):
        return False
    if _git(git_env, repo, "worktree", "remove", str(checkout)) is None:
        return False
    if generated:
        # A new commit made during cleanup must not lose its last reference.
        _git(git_env, repo, "update-ref", "-d", f"refs/heads/{branch}", tip)
    return not checkout.exists()
