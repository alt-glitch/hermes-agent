"""Is this home's gateway running: the one answer every package asks for.

A gateway is proven by a kernel lock its process holds, never by a pid file alone (a pid is reused).
Two kinds of gateway can serve a home: one `main` started holds `gateway.lock` itself with `flock`
and names its pid in `gateway.pid` (or `gateway_state.json`); one this build started holds the
kernel lease `gateway.lock.lease` (`proc.acquire`) and publishes its `ProcessId` in `gateway.lock`.
The look takes no lock exclusively and creates or writes no file, so a gateway starting at that
moment is never made to believe another one holds the home.
"""

import contextlib
import json
import os
from pathlib import Path

from hermes.core import fs, proc
from hermes.core.home import Home, ProfileState


def change_lock(home: Home) -> fs.FileLock:
    """A held lock asks the multiplexer to release this name for rename or deletion.

    Keep it outside the directory being moved. Unlike a parked marker, a failed operation
    or a crashed editor automatically gives the name back to the host.
    """
    return fs.FileLock(home.store.profiles_dir / f".{home.profile.name}.changing.lock", timeout=0)


def changing(home: Home) -> bool:
    return not home.profile.is_default and proc.probe_held(change_lock(home).path)


def claim_gateway(home: Home, *, timeout: float,
                  expected: os.stat_result | None = None) -> proc.Lease | proc.Held | None:
    """Check a named profile under the same publication lock used by acquire().
    A start racing retirement either publishes its lease before the editor looks, or
    sees the withdrawn name. A stale roster cannot recreate a moved home.
    """
    path = home.path / "gateway.lock"
    if home.profile.is_default:
        return proc.acquire(path, timeout=timeout)
    try:
        with fs.FileLock.beside(path, timeout=timeout):
            if changing(home) or home.store.state(home.profile) is not ProfileState.LIVE:
                return None
            if expected is not None and not os.path.samestat(expected, home.path.stat()):
                return None
            return proc.acquire(path, timeout=timeout)
    except FileNotFoundError:
        return None


class Running:
    """A gateway serving the home: its pid (None when its lock is held but nothing it wrote names
    it), its `ProcessId` when this build started it, and whether `main` started it."""

    __slots__ = ("by_main", "owner", "pid")

    def __init__(self, pid: int | None, owner: proc.ProcessId | None, *, by_main: bool) -> None:
        self.pid, self.owner, self.by_main = pid, owner, by_main

    def __repr__(self) -> str:
        return f"Running(pid={self.pid}, by_main={self.by_main})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Running) and (self.pid, self.by_main) == (other.pid, other.by_main)

    def __hash__(self) -> int:
        return hash((self.pid, self.by_main))


def gateway(home: os.PathLike[str] | str) -> Running | None:
    """The gateway serving the home at *home* now, or None. A gateway `main` started is looked at
    first: this build's lease file sits beside `main`'s lock, never in it."""
    root = Path(home)
    lock = root / "gateway.lock"
    if proc.probe_held(lock):  # the lock is the proof; the pid file only names the process
        return Running(_main_pid(root), None, by_main=True)
    held = proc.lease_holder(lock)
    if held is None:
        return None
    owner = held.record.owner if held.record is not None else None
    return Running(owner.pid if owner is not None else None, owner, by_main=False)


def _main_pid(root: Path) -> int | None:
    for name in ("gateway.pid", "gateway_state.json"):
        with contextlib.suppress(OSError, ValueError):
            found = json.loads((root / name).read_text(encoding="utf-8"))
            pid = found.get("pid") if isinstance(found, dict) else found
            if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
                return pid
    return None
