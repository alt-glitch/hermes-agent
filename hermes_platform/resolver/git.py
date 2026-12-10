"""Usable-git resolution that refuses macOS's uninstalled `/usr/bin/git` Command Line Tools stub.

On macOS without the Command Line Tools, `/usr/bin/git` exists and is executable, but spawning it
pops Apple's modal "The git command requires the command line developer tools" dialog. Homebrew,
Nix and PM gits live elsewhere and stay usable. Only Apple's own `xcode-select -p` says whether the
stub would open the dialog (the link files it reads are undocumented and change between releases),
so deciding runs it: bounded at 2 s, a positive answer kept for the process, a negative one for 5 s
so installing the tools while Hermes runs heals promptly.

git is looked up the way the child that runs it will look it up (`hermes_core.platform.which` over
the child's environment and cwd), so the guard and the spawn never disagree about which git runs.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from hermes_core.platform import Search, is_executable_file, which

GitStatus = Literal["usable", "missing", "clt_stub"]

APPLE_GIT_STUB = "/usr/bin/git"
_NEGATIVE_TTL_S = 5.0


@dataclass(frozen=True)
class GitResolution:
    executable: str | None
    status: GitStatus
    raw_path: str | None = None

    @property
    def usable(self) -> bool:
        return self.status == "usable" and self.executable is not None


_clt_lock = threading.Lock()
_clt_answer: tuple[bool, float] | None = None  # (usable, expires at; inf for a positive answer)


def clear_git_usability_cache() -> None:
    """Forget the process-wide `xcode-select` answer."""
    global _clt_answer
    with _clt_lock:
        _clt_answer = None


def _has_developer_git(dev_dir: str) -> bool:
    # A leftover empty developer dir after a macOS upgrade is not usable (mirrors scripts/install.sh).
    # xcode-select(1): DEVELOPER_DIR may also name the Xcode app, whose shims use Contents/Developer.
    return bool(dev_dir) and any(is_executable_file(os.path.join(root, "usr", "bin", "git"))
                                 for root in (dev_dir, os.path.join(dev_dir, "Contents", "Developer")))


def _xcode_select_developer_dir(env: Mapping[str, str] | None) -> str:
    try:
        proc = subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, timeout=2.0,
                              env=dict(env) if env is not None else None, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (proc.stdout or "").strip() if proc.returncode == 0 else ""


def _clt_installed(env: Mapping[str, str] | None, cached: bool) -> bool:
    global _clt_answer
    with _clt_lock:  # one probe at a time; a waiter reuses the answer the first one stored
        if cached and _clt_answer is not None and time.monotonic() < _clt_answer[1]:
            return _clt_answer[0]
        usable = _has_developer_git(_xcode_select_developer_dir(env))
        _clt_answer = (usable, float("inf") if usable else time.monotonic() + _NEGATIVE_TTL_S)
        return usable


def is_usable_git_executable(executable: str | os.PathLike[str] | None, env: Mapping[str, str] | None = None, *,
                             cached: bool = True) -> bool:
    """True unless *executable* is macOS's uninstalled `/usr/bin/git` stub."""
    if not executable:
        return False
    if sys.platform != "darwin" or os.path.realpath(os.fspath(executable)) != os.path.realpath(APPLE_GIT_STUB):
        return True
    dev_dir = ((os.environ if env is None else env).get("DEVELOPER_DIR") or "").strip()
    return _has_developer_git(dev_dir) if dev_dir else _clt_installed(env, cached)


def inspect_git(env: Mapping[str, str] | None = None, *, cwd: str | os.PathLike[str] | None = None,
                cached: bool = True) -> GitResolution:
    """The git a child spawned with *env* in *cwd* runs, and whether it is usable or the macOS stub."""
    hit = which("git", Search.for_child(env), cwd=cwd)
    if hit is None:
        return GitResolution(None, "missing", None)
    if is_usable_git_executable(hit, env, cached=cached):
        return GitResolution(hit, "usable", hit)
    return GitResolution(None, "clt_stub", hit)


def resolve_usable_git(env: Mapping[str, str] | None = None, *, cached: bool = True) -> str | None:
    """Path to a usable git on *env*'s effective PATH, or None when missing or the macOS stub."""
    return inspect_git(env, cached=cached).executable


def _argv0_for_cwd(raw: str, cwd: str | os.PathLike[str] | None) -> str:
    return raw if cwd is None or os.path.isabs(raw) else os.path.join(os.fspath(cwd), raw)


def _has_dir_part(raw: str) -> bool:
    return os.sep in raw or bool(os.altsep and os.altsep in raw)


def is_git_command(argv0: str | os.PathLike[str] | None, *, cwd: str | os.PathLike[str] | None = None) -> bool:
    """True when *argv0* names git (bare or path-qualified, or a macOS link to `/usr/bin/git`)."""
    raw = os.fspath(argv0).strip() if argv0 else ""
    base = os.path.basename(raw)
    if os.name == "nt":
        return base.lower() in {"git", "git.exe"}
    if base == "git":
        return True
    return (sys.platform == "darwin" and _has_dir_part(raw)
            and os.path.realpath(_argv0_for_cwd(raw, cwd)) == os.path.realpath(APPLE_GIT_STUB))


def is_usable_git_command(argv0: str | os.PathLike[str] | None, env: Mapping[str, str] | None = None, *,
                          cwd: str | os.PathLike[str] | None = None, cached: bool = True) -> bool:
    """True when *argv0* (bare `git` or an executable path) runs without hitting the macOS stub.

    Only the stub is refused: a bare git this lookup cannot find is left to the launch to report."""
    raw = os.fspath(argv0).strip() if argv0 else ""
    if not raw:
        return False
    if _has_dir_part(raw):
        return is_usable_git_executable(_argv0_for_cwd(raw, cwd), env, cached=cached)
    return inspect_git(env, cwd=cwd, cached=cached).status != "clt_stub"
