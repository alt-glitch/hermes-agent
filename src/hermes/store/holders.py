"""Detect a second owner before structural operations on a profile database."""

import hashlib
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.proc import lease_holder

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


def _possible_owner(process: psutil.Process) -> bool:
    """A sandboxed, unrelated process with private fds must not veto every prune.
    Treat an unreadable Hermes launch (including Python module entry points) as busy."""
    name = process.name().lower().removesuffix(".exe")
    if name.startswith("hermes"):
        return True
    if not name.startswith(("python", "pypy")):
        return False
    for token in process.cmdline()[1:]:
        if token == "-c":
            break
        if not token.startswith("-"):
            target = token.lower().replace("\\", "/")
            return (target.startswith(("hermes.", "hermes_cli.")) or target in ("hermes", "acp_adapter")
                    or target.endswith(("/hermes", "/hermes_cli/main.py", "/run_agent.py")))
    return False


def refusal(path: Path, command: str) -> str | None:
    """Report only a pid, never the process's command line or the paths of unrelated files."""
    import psutil

    watched = {str(path.resolve()) + suffix for suffix in ("", "-wal", "-shm", "-journal")}
    incomplete = False
    try:
        identities = set()
        for name in watched:
            try:
                info = os.stat(name)
            except FileNotFoundError:
                continue
            identities.add((info.st_dev, info.st_ino))
        for process in psutil.process_iter():
            if process.pid == os.getpid():
                continue
            try:
                if hasattr(os, "geteuid") and process.uids().effective != os.geteuid():
                    continue
                if sys.platform == "linux":
                    held = _linux_holds(process.pid, watched, identities)
                else:
                    held = any(item.path in watched for item in process.open_files())
            except (psutil.NoSuchProcess, FileNotFoundError, ProcessLookupError):
                continue
            except (PermissionError, psutil.AccessDenied):
                try:
                    incomplete |= _possible_owner(process)
                except (psutil.NoSuchProcess, ProcessLookupError):
                    pass
                except (OSError, psutil.Error):
                    incomplete = True
                continue
            if held:
                return (f"Refusing `hermes sessions {command}`: another process is using {path}.\n"
                        f"Stop process {process.pid} first, then re-run. Override with --force if you accept the risk.")
    except (OSError, psutil.Error):
        incomplete = True
    if incomplete:
        return f"Refusing `hermes sessions {command}`: cannot prove the database is quiet (holder scan incomplete)."
    return None
