"""Which other processes hold a SQLite store open: the proof structural maintenance needs before it rewrites
the file (a bulk delete, VACUUM, an index rebuild, a journal-mode switch).

Rewriting a store under a live writer is how every agent ends up refusing turns with a retired `-wal`
generation (`main` #110054), so the scan fails closed: a process it cannot inspect that looks like Hermes,
or a scan that itself fails, counts as a holder with pid -1 and an `uninspectable`/`failed` description; it
never reads as quiet. On Linux it reads `/proc/<pid>/fd` and matches the file, its `-wal` and `-shm` by
device and inode (a descriptor on an unlinked generation of them counts too); elsewhere it asks `psutil`.
"""

import errno
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import psutil

RECOVERY_GUIDE = "https://hermes-agent.nousresearch.com/docs/user-guide/session-storage-recovery"
_HERMES_PROGRAMS = frozenset({"hermes", "hermes-agent", "hermes-acp"})
_DELETED = " (deleted)"


@dataclass(frozen=True, slots=True)
class Holder:
    pid: int
    """-1 when the scan could not prove who (or whether anyone) holds the file."""
    target: str
    """The path the process holds, or why the scan could not tell."""


def foreign_holders(db_path: Path) -> list[Holder]:
    """Processes other than this one holding *db_path* or a sidecar of it."""
    real = os.path.realpath(db_path)
    family = (real, real + "-wal", real + "-shm")
    found: list[Holder] = []
    watched: set[tuple[int, int]] = set()
    device = None
    for path in family:
        try:
            stat = os.stat(path)
        except FileNotFoundError:
            continue
        except OSError as error:
            found.append(Holder(-1, f"watched-file stat failed: {path}: {error}"))
            continue
        watched.add((stat.st_dev, stat.st_ino))
        device = stat.st_dev if path == real else device
    if not sys.platform.startswith("linux"):
        return found + _psutil_holders(set(family))
    try:
        pids = [int(name) for name in os.listdir("/proc") if name.isdigit()]
    except OSError as error:
        return [*found, Holder(-1, f"open-file scan failed: {error}")]
    names = set(family)
    for pid in pids:
        if pid != os.getpid():
            found += _process_holds(pid, names, watched, device)
    return found


def _process_holds(pid: int, names: set[str], watched: set[tuple[int, int]], device: int | None) -> list[Holder]:
    directory = f"/proc/{pid}/fd"
    try:
        fds = os.listdir(directory)
    except OSError:
        return [Holder(pid, f"uninspectable holder: {' '.join(argv)[:80]}")] if _is_hermes(argv := _argv(pid)) else []
    held: list[Holder] = []
    for fd in fds:
        link = f"{directory}/{fd}"
        try:
            target = os.readlink(link)
            stat = os.stat(link)
        except OSError as error:
            if error.errno in (errno.ENOENT, errno.ESRCH):
                continue
            if _is_hermes(_argv(pid)):
                held.append(Holder(pid, f"uninspectable descriptor: {link}: {error}"))
            continue
        unlinked = target.endswith(_DELETED) and target.removesuffix(_DELETED) in names and stat.st_dev == device
        if (stat.st_dev, stat.st_ino) in watched or unlinked:
            held.append(Holder(pid, target))
    return held


def _psutil_holders(names: set[str]) -> list[Holder]:
    found: list[Holder] = []
    try:
        for process in psutil.process_iter(["pid", "open_files"]):
            if process.pid == os.getpid():
                continue
            for opened in process.info.get("open_files") or ():
                if os.path.realpath(opened.path) in names:
                    found.append(Holder(process.pid, opened.path))
    except (psutil.Error, OSError) as error:
        found.append(Holder(-1, f"open-file scan failed: {error}"))
    return found


def _argv(pid: int) -> list[str]:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        try:
            return psutil.Process(pid).cmdline()
        except (psutil.Error, OSError):
            return []
    return [part for part in raw.decode("utf-8", "replace").split("\0") if part]


def _is_hermes(argv: Sequence[str]) -> bool:
    """A Hermes program, or a Python interpreter running Hermes as a module."""
    if not argv:
        return False
    program = os.path.basename(argv[0]).lower().removesuffix(".exe")
    if program in _HERMES_PROGRAMS:
        return True
    return program.startswith(("python", "pypy")) and any(
        flag == "-m" and module.split(".")[0] in {"hermes", "hermes_cli", "acp_adapter"}
        for flag, module in zip(argv[1:], argv[2:], strict=False))


def describe(pid: int) -> str:
    """`PID 123 (hermes gateway run)`."""
    argv = _argv(pid)
    who = " ".join(" ".join([os.path.basename(argv[0]), *argv[1:]]).split())[:80] if argv else ""
    return f"PID {pid} ({who or 'command line unavailable'})"


def refusal(db_path: Path, command: str, holders: Sequence[Holder], selector: str,
            force_hint: str | None = "--force") -> str | None:
    """The refusal `hermes sessions <command>` prints while *holders* hold the store; None when there are
    none. *selector* is the `-p NAME ` a copied `hermes` command needs to reach this profile."""
    if not holders:
        return None
    by_pid: dict[int, set[str]] = {}
    unknown = [h.target for h in holders if h.pid <= 0 or h.target.startswith("uninspectable")]
    for holder in holders:
        if holder.pid > 0 and not holder.target.startswith("uninspectable"):
            by_pid.setdefault(holder.pid, set()).add(Path(holder.target.removesuffix(_DELETED)).name)
    lines = [f"Refusing `hermes sessions {command}`: another process is using {db_path}."]
    lines += [f"  {describe(pid)}: {', '.join(sorted(by_pid[pid]))}" for pid in sorted(by_pid)]
    if unknown:
        lines.append(f"  cannot prove the database is quiet (holder scan incomplete: {unknown[0][:120]})")
    lines += ["Rewriting the database under a live writer is how every agent ends up refusing turns with the "
              "retired state.db-wal error. Nothing is lost.",
              f"Stop them first (`hermes {selector}gateway stop`, quit the Desktop app, pause cron), then re-run."]
    if force_hint:
        lines.append(f"Override with {force_hint} if you accept the risk.")
    lines.append(f"Recovery guide: {RECOVERY_GUIDE}")
    return "\n".join(lines)
