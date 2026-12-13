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
import time
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Final, NamedTuple

from hermes.core import fs, proc
from hermes.core.home import RESERVED_NAMES, Home, ProfileId, ProfileMissing, ProfileState
from hermes.core.units import Seconds, seconds

RELEASE_TIMEOUT: Final = seconds(12)
"""How long an editor waits for the default host to unroute a named profile."""


def change_lock(home: Home) -> fs.FileLock:
    """A held lock asks the multiplexer to release this name for rename or deletion.

    Keep it outside the directory being moved. If an editor crashes while waiting, the
    kernel releases the name. A rename already in progress also has a recovery record.
    """
    return fs.FileLock(home.store.profiles_dir / f".{home.profile.name}.changing.lock", timeout=0)


def rename_record(home: Home) -> Path:
    return home.store.profiles_dir / ".pending-rename.json"


class PendingRename(NamedTuple):
    old: ProfileId
    new: ProfileId
    device: int
    inode: int


def pending_rename(home: Home) -> PendingRename | None:
    """The host and recovery must agree on both names before either can move or serve them."""
    data = fs.read_json(rename_record(home))
    if data is fs.MISSING:
        return None
    if not isinstance(data, dict):
        raise ValueError("unreadable profile rename record")
    old, new = ProfileId.parse(data.get("old")), ProfileId.parse(data.get("new"))
    device, inode = data.get("device"), data.get("inode")
    if (old.name != data.get("old") or new.name != data.get("new") or old == new
            or old.name in RESERVED_NAMES or new.name in RESERVED_NAMES
            or type(device) is not int or type(inode) is not int):
        raise ValueError("invalid profile rename record")
    return PendingRename(old, new, device, inode)


def changing(home: Home) -> bool:
    if home.profile.is_default:
        return False
    return proc.probe_held(change_lock(home).path) or _pending(home)


def _pending(home: Home) -> bool:
    try:
        record = pending_rename(home)
    except (OSError, ValueError):
        return True
    return record is not None and home.profile in (record.old, record.new)


class ProfileBusy(RuntimeError):
    """An independent gateway or an unresponsive host still owns a profile."""


class ProfileChanged(RuntimeError):
    """A previously selected directory no longer owns the name."""


@contextlib.contextmanager
def release_profile(home: Home, *, timeout: Seconds = RELEASE_TIMEOUT, check: Callable[[], None] | None = None,
                    expected: os.stat_result | None = None) -> Generator[None]:
    """Hold a named profile offline while an editor changes it. Never move a
    replacement that arrived during confirmation or while the host was closing."""
    if not home.path.is_dir():
        raise ProfileMissing(home.profile, home.path, f"No profile named '{home.profile}'.", from_sticky=False)
    if changing(home):
        raise ProfileBusy("The profile is being changed. Try again.")
    identity = home.path.lstat()
    if expected and not os.path.samestat(expected, identity):
        raise ProfileChanged("The profile was moved or replaced.")
    with change_lock(home):
        if _pending(home):
            raise ProfileBusy("A profile rename needs recovery. Restart the default gateway.")
        wait_for_release(home, timeout=timeout, check=check)
        if not os.path.samestat(identity, home.path.lstat()):
            raise ProfileChanged("The profile was moved or replaced.")
        yield


def wait_for_release(home: Home, *, timeout: Seconds = RELEASE_TIMEOUT,
                     check: Callable[[], None] | None = None) -> None:
    """Inside change_lock, wait for the default host to unroute a named profile.

    Taking the publication lock once lets a start that already checked the name
    publish its claim. Never ask a standalone gateway to stop.
    """
    with fs.FileLock.beside(home.path / "gateway.lock", timeout=2):
        root = gateway(home.root)
    deadline = time.monotonic() + timeout
    while True:
        if check is not None:
            check()
        current = gateway(home.path)
        if current is None:
            return
        if not (current.owner and root and current.owner == root.owner):
            name = home.profile.name
            raise ProfileBusy(f"the gateway of {name!r} is running; stop it first "
                              f"(`hermes -p {name} gateway stop`)")
        if time.monotonic() >= deadline:
            raise ProfileBusy("The gateway is still releasing this profile. Try again.")
        time.sleep(0.05)


def claim_gateway(home: Home, *, timeout: Seconds,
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
