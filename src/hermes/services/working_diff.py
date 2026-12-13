"""`/diff`: the git changes in a folder, read the same way on every surface (`main`'s
`hermes_cli/working_diff.py`). Modes: `working` (unstaged, plus untracked files as additions),
`staged` (`git diff --cached`), `all` (everything since HEAD, plus untracked).

Git runs as `services.worktrees.git.Git` runs it for worktree upkeep: hooks and fsmonitor off, the
repository's clean/smudge/process filters emptied, no prompts, no optional locks; diffs never call an
external differ or a textconv driver (`--no-ext-diff --no-textconv`, `main`'s GHSA-7x36-8jrh-v4pw fix)."""

import os
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from hermes.services.worktrees.git import Git, GitError

MODES: Mapping[str, tuple[str, ...]] = {"working": (), "staged": ("--cached",), "all": ("HEAD",)}
_TIMEOUT = 15
_MAX_UNTRACKED = 50     # a node_modules explosion must not hang the reply


class DiffError(Exception):
    """The diff could not be read; the message is the user's words."""


@dataclass(frozen=True, slots=True)
class WorkingDiff:
    stat: str
    diff: str
    untracked: tuple[str, ...]

    @property
    def empty(self) -> bool:
        return not (self.stat or self.diff or self.untracked)


def collect(folder: Path, environ: Mapping[str, str], mode: str = "working",
            paths: Sequence[str] = ()) -> WorkingDiff:
    """The diff of *folder*'s repository in *mode*, limited to *paths* (git pathspecs, verbatim) when
    given; untracked files only for `working` and `all` without paths. Raises `DiffError`."""
    if mode not in MODES:
        raise DiffError(f"Unknown mode '{mode}'. Use: {', '.join(MODES)}")
    env = {k: v for k, v in environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1")
    if not folder.is_dir():
        raise DiffError("Not a git repository.")
    try:
        git = Git(folder, env).at(folder)
        if _run(git, "rev-parse", "--is-inside-work-tree")[0] != 0:
            raise DiffError("Not a git repository.")
    except FileNotFoundError:
        raise DiffError("git is not installed or not on PATH.") from None
    except (GitError, NotADirectoryError):
        raise DiffError("Not a git repository.") from None
    base = ("diff", "--no-ext-diff", "--no-textconv", *MODES[mode])
    spec = ("--", *paths) if paths else ()
    stat = _out(git, *base, "--stat", *spec)
    body = _out(git, *base, *spec, slow=True)
    untracked: tuple[str, ...] = ()
    if mode in ("working", "all") and not paths:
        code, out = _run(git, "ls-files", "--others", "--exclude-standard", "-z")
        untracked = tuple(name for name in out.split("\0") if name) if code == 0 else ()
    added = [_out(git, "diff", "--no-ext-diff", "--no-textconv", "--no-index", "--", os.devnull, name, ok=(0, 1))
             for name in untracked[:_MAX_UNTRACKED]]
    if len(untracked) > _MAX_UNTRACKED:
        added.append(f"... ({len(untracked) - _MAX_UNTRACKED} more untracked files not shown)")
    diff = "\n".join(part for part in (body, *(a.rstrip("\n") for a in added)) if part.strip()).strip()
    return WorkingDiff(stat, diff, untracked)


def _run(git: Git, *args: str, slow: bool = False) -> tuple[int, str]:
    """git's exit code and output; a diff body (*slow*) gets twice the time."""
    try:
        done = subprocess.run(git.command("-c", "core.quotePath=false", *args), cwd=git.path, env=git.env,
                              capture_output=True, timeout=_TIMEOUT * (2 if slow else 1), check=False,
                              stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise DiffError("git diff timed out.") from None
    except OSError as error:
        if isinstance(error, FileNotFoundError) and error.filename == "git":
            raise DiffError("git is not installed or not on PATH.") from None
        raise DiffError(f"git failed: {error}") from None
    return done.returncode, os.fsdecode(done.stdout)


def _out(git: Git, *args: str, slow: bool = False, ok: tuple[int, ...] = (0,)) -> str:
    code, out = _run(git, *args, slow=slow)
    return out.strip() if code in ok else ""
