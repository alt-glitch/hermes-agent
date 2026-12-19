"""Detect a second owner before structural operations on a profile database."""

import hashlib
import os
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

import psutil

from hermes.core.proc import lease_holder, python_target

if TYPE_CHECKING:
    import psutil


def turn_path(home: Path, key: str) -> Path:
    """The agent turn itself, including a local terminal with no RPC connection."""
    return home / "state" / "turns" / hashlib.sha256(key.encode()).hexdigest()[:32]


def rpc_path(home: Path, key: str) -> Path:
    """The RPC reservation starts before the agent takes its turn lease."""
    return home / "rpc" / "busy" / hashlib.sha256(key.encode()).hexdigest()[:32]


def busy(home: Path, key: str) -> bool:
    return lease_holder(turn_path(home, key)) is not None or lease_holder(rpc_path(home, key)) is not None


def _linux_holds(pid: int, watched: set[str], identities: set[tuple[int, int]]) -> bool:
    """The old WAL can still be open after replacement. open_files() omits unlinked files."""
    with os.scandir(f"/proc/{pid}/fd") as entries:
        for entry in entries:
            try:
                if os.readlink(entry.path).removesuffix(" (deleted)") in watched:
                    return True
                info = entry.stat()
                if (info.st_dev, info.st_ino) in identities:
                    return True
            except (FileNotFoundError, ProcessLookupError):
                continue
    return False


def _check_linux(pid: int, watched: set[str], identities: set[tuple[int, int]]) -> bool:
    # During exec, Linux temporarily denies access even to a same-user process's fd directory.
    # Retry that pid alone. A persistent denial still takes the normal incomplete-scan path.
    for delay in (0.001, 0.01):
        try:
            return _linux_holds(pid, watched, identities)
        except PermissionError:
            time.sleep(delay)
    return _linux_holds(pid, watched, identities)


_COMMANDS = {"hermes", "hermes-agent", "hermes-acp", "hermes-gateway", "hermes-cli"}


def _possible_owner(process: psutil.Process) -> bool:
    """An unreadable Hermes launch is busy. A private, unrelated process need not veto every prune."""
    name = process.name().lower().removesuffix(".exe")
    if name in _COMMANDS:
        return True
    if not name.startswith(("python", "pypy")):
        return False
    target = python_target(process.cmdline())
    if target is None:
        return False
    if target.kind == "inline":
        # The old checkout and bundled launchers imported their entry point via python -I -c.
        return any(prefix in target.value for prefix in (
            "import hermes_bootstrap", "from hermes_bootstrap import", "from hermes_cli.main import",
            "from hermes.cli import", "from hermes.cli.", "from acp_adapter import",
        ))
    if target.kind == "module":
        return (target.value.partition(".")[0] in {"hermes", "hermes_cli", "acp_adapter", "run_agent"}
                or target.value == "gateway.run")
    script = Path(target.value.lower().replace("\\", "/"))
    return (script.name.removesuffix(".exe") in _COMMANDS
            or script.name in {"cli.py", "run_agent.py", "desktop-gateway.py"}
            or script.parts[-2:] in {("hermes_cli", "main.py"), ("gateway", "run.py")})


def _scan(watched: set[str], identities: set[tuple[int, int]], recheck: set[int], delayed: set[int]) -> int | None:

    if recheck:
        # Check these PIDs directly. Absence from a later enumeration is not
        # evidence that a process stopped holding the database.
        for pid in recheck:
            try:
                if _linux_holds(pid, watched, identities):
                    return pid
            except (FileNotFoundError, ProcessLookupError):
                continue
    for process in psutil.process_iter():
        if process.pid == os.getpid() or process.pid in recheck:
            continue
        try:
            if hasattr(os, "geteuid") and process.uids().effective != os.geteuid():
                continue
            if sys.platform == "linux":
                held = _check_linux(process.pid, watched, identities)
            else:
                held = any(item.path in watched for item in process.open_files())
        except (psutil.NoSuchProcess, FileNotFoundError, ProcessLookupError):
            continue
        except (PermissionError, psutil.AccessDenied):
            try:
                if not _possible_owner(process):
                    continue
            except (psutil.NoSuchProcess, ProcessLookupError):
                continue
            if sys.platform != "linux":
                raise
            delayed.add(process.pid)
            continue
        if held:
            return process.pid
    return None


class ScanIncomplete(Exception):
    """No complete scan: a process could not be inspected, so the file cannot be proven quiet."""


def holder(path: Path) -> int | None:
    """The pid of another process holding *path* (or a sidecar) open, None when none does; raises
    `ScanIncomplete` when that cannot be proven."""
    watched = {str(path.resolve()) + suffix for suffix in ("", "-wal", "-shm", "-journal")}
    delayed: set[int] = set()
    try:
        identities = set()
        for name in watched:
            try:
                info = os.stat(name)
            except FileNotFoundError:
                continue
            identities.add((info.st_dev, info.st_ino))
        # Under CPU contention exec can deny inspection for a full
        # scheduling interval. Wait once per group, rescan for new readers,
        # and cap the shared waits at four even if more launches keep arriving.
        for _ in range(5):
            recheck, delayed = delayed, set()
            if recheck:
                time.sleep(0.2)
            reader = _scan(watched, identities, recheck, delayed)
            if reader is not None:
                return reader
            if not delayed:
                return None
    except (OSError, psutil.Error) as error:
        raise ScanIncomplete(str(error)) from error
    raise ScanIncomplete(f"{len(delayed)} process(es) could not be inspected")


def refusal(path: Path, command: str) -> str | None:
    """Report only a pid, never the process's command line or the paths of unrelated files."""
    try:
        reader = holder(path)
    except ScanIncomplete:
        return f"Refusing `hermes sessions {command}`: cannot prove the database is quiet (holder scan incomplete)."
    if reader is None:
        return None
    return (f"Refusing `hermes sessions {command}`: another process is using {path}.\n"
            f"Stop process {reader} first, then re-run. Override with --force if you accept the risk.")
