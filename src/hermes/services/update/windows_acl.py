"""After an elevated `hermes update` on Windows: the person's own access to every entry of the home (`main`'s
`repair_windows_home_acl`, update_windows_acl.py, over `hermes_dir_acl.grant_tree_user_access`).

An elevated process can create entries whose DACL grants only Administrators and SYSTEM; Administrators is
deny-only in the person's normal (filtered) UAC token, so the next unelevated `hermes` cannot read its own
home. Only an elevated update leaves such entries and only an elevated token can rewrite them, so the repair
runs only then (a recursive grant on every update would cost minutes).

The walk never enters or grants through a junction, symlink or other reparse point, and never grants on a
hard-linked file (its other names live outside the home): `icacls /T` follows junctions, so a same-user
junction in the home would have turned the elevated grant into full control of whatever it points at. A
directory that holds such an entry is not granted either: `icacls` applies an inheritable entry through
`SetNamedSecurityInfo`, which propagates it down the existing subtree. Each grant is `icacls PATH /grant
*SID:(OI)(CI)F /Q /L` (files `:F`), `/L` acting on a link itself should one appear between the walk and the
grant. `main` prefers pywin32 handles where installed; this port has the `icacls` path only.

Standard library only. Unverified on this host (no Windows): the elevation probe, `whoami` and `icacls`.
"""

import ctypes
import os
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator
from ctypes import wintypes
from pathlib import Path
from typing import NamedTuple

Grant = Callable[[Path, bool], None]  # one entry (is it a directory); raises OSError or CalledProcessError
_REPARSE_POINT = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT
_TOKEN_QUERY, _TOKEN_ELEVATION = 0x0008, 20


class Repaired(NamedTuple):
    granted: int
    skipped: list[Path]  # links, hard-linked files and the directories holding them: never granted
    failed: list[tuple[Path, str]]


def repair(root: Path, grant: Grant) -> Repaired:
    """Grant on *root* (the person's own choice: resolved once, it may be a link) and everything below it."""
    root = Path(os.path.realpath(root))
    skipped: list[Path] = []
    entries = list(_walk(root, skipped))
    linked = {*skipped, *(path for path, is_dir in entries if not is_dir and _hard_linked(path))}
    holds_link = {parent for bad in linked for parent in bad.parents if parent == root or root in parent.parents}
    granted, failed = 0, []
    for path, is_dir in entries:
        if path in linked or (is_dir and path in holds_link):
            skipped.append(path)
            continue
        try:
            grant(path, is_dir)
        except (OSError, subprocess.SubprocessError) as error:  # like icacls /C: keep going, say the first
            failed.append((path, str(error) or type(error).__name__))
        else:
            granted += 1
    return Repaired(granted, skipped, failed)


def repair_home(home: Path, say: Callable[[str], None], *, elevated: bool | None = None,
                grant: Grant | None = None) -> bool:
    """The update's step: nothing unless this process is elevated (default: probed; False off Windows). False when
    the repair is still owed (said as `main`'s follow-up line); a few failures beside real grants are not."""
    if not (process_is_elevated() if elevated is None else elevated):
        return True
    try:
        done = repair(home, grant or icacls_grant(user_sid()))
    except OSError as error:
        reason = f"could not restore user access to {home}: {error}"
    else:
        if done.granted:
            return True
        why = (f"{done.failed[0][0]}: {done.failed[0][1]}" if done.failed
               else f"nothing was repaired ({done.skipped[0]} is a junction, symlink or hard link)" if done.skipped
               else "nothing was repaired (nothing was walkable)")
        reason = f"could not restore user access to {home}: {why}"
    say(f"  ⚠ Update follow-up 'windows_home_acl' did not finish: {reason} "
        "(the next launch or `hermes update` retries it)")
    return False


def icacls_grant(sid: str) -> Grant:
    def grant(path: Path, is_dir: bool) -> None:
        ace = f"*{sid}:(OI)(CI)F" if is_dir else f"*{sid}:F"
        subprocess.run(["icacls", str(path), "/grant", ace, "/Q", "/L"], capture_output=True, check=True,
                       timeout=60, stdin=subprocess.DEVNULL)

    return grant


def user_sid() -> str:
    """This token's user SID (`whoami /user`), or OSError."""
    try:
        whoami = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, check=True,
                                encoding="utf-8", errors="replace", timeout=30, stdin=subprocess.DEVNULL)
    except subprocess.SubprocessError as error:
        raise OSError(f"whoami failed: {error}") from error
    sid = whoami.stdout.strip().rsplit(",", 1)[-1].strip().strip('"')
    if not sid.upper().startswith("S-1-"):
        raise OSError(f"could not resolve the current user SID from whoami: {whoami.stdout!r}")
    return sid


def process_is_elevated() -> bool:
    """A UAC full-token (elevated) Windows process (`TokenElevation`); False elsewhere or on any error."""
    if sys.platform != "win32":
        return False
    advapi, kernel = ctypes.WinDLL("advapi32"), ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    token, value, size = wintypes.HANDLE(), wintypes.DWORD(), wintypes.DWORD()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
        return False
    try:
        if not advapi.GetTokenInformation(token, _TOKEN_ELEVATION, ctypes.byref(value), ctypes.sizeof(value),
                                          ctypes.byref(size)):
            return False
        return bool(value.value)
    finally:
        kernel.CloseHandle(token)


def _walk(root: Path, skipped: list[Path]) -> Iterator[tuple[Path, bool]]:
    """*root* and everything under it, never entering or yielding a reparse point (each goes to *skipped*).
    `os.walk` is not enough: it follows directory junctions. Unreadable directories are passed, like icacls /C."""
    if _reparse_point(root):
        skipped.append(root)
        return
    stack = [root]
    while stack:
        directory = stack.pop()
        yield directory, True
        try:
            with os.scandir(directory) as found:
                children = sorted(Path(entry.path) for entry in found)
        except OSError:
            continue
        for child in children:
            if _reparse_point(child):
                skipped.append(child)
            elif child.is_dir():
                stack.append(child)
            else:
                yield child, False


def _reparse_point(path: Path) -> bool:
    """A symlink, junction or other reparse point, or a path that cannot be looked at (the safe answer)."""
    try:
        st = os.lstat(path)
    except OSError:
        return True
    return (stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _REPARSE_POINT)
            or os.path.isjunction(path))


def _hard_linked(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return True
    return not stat.S_ISDIR(st.st_mode) and st.st_nlink > 1
