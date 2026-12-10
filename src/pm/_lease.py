"""`Lease`: an exclusive kernel lock with a holder record and a fencing token.

The kernel lock is the only authority on liveness (formal `UpdateLockNew`): a taker that gets the
lock is right to take it, because the kernel drops a dead holder's lock, and a taker that does not
get it faces a live holder. The record inside the lock file (`{"token", "holder"}`) is advisory:
it names the holder in a "waiting for" message. The token increases on every acquisition and is
checked (`fence`) before a commit, so a write made under a lease that is no longer the newest one
is refused rather than landing.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pm._fs import KernelLock, decode_json, open_lock
from pm._proc import ProcessId


class Superseded(RuntimeError):
    """A commit was attempted under a lease that is no longer the current one."""


@dataclass(frozen=True, slots=True)
class LeaseRecord:
    token: int
    holder: ProcessId

    @classmethod
    def parse(cls, value: Any) -> LeaseRecord:
        token = value["token"]
        if not isinstance(token, int) or isinstance(token, bool) or token < 0:
            raise ValueError("token must be a non-negative integer")
        return cls(token, ProcessId.parse(value["holder"]))

    def to_bytes(self) -> bytes:
        import json

        return json.dumps({"token": self.token, "holder": self.holder.to_json()}).encode()


def read_record(path: Path) -> LeaseRecord | None:
    """The advisory record, or None when there is none or it does not parse (a torn record only
    loses a name in a message; it never decides anything)."""
    try:
        return LeaseRecord.parse(decode_json(path.read_bytes()))
    except (OSError, ValueError, TypeError, KeyError):
        return None


class Lease:
    def __init__(self, lock: KernelLock, record: LeaseRecord) -> None:
        self._lock = lock
        self.record = record

    @property
    def token(self) -> int:
        return self.record.token

    @property
    def path(self) -> Path:
        return self._lock.path

    def fence(self) -> None:
        """Raise `Superseded` unless this lease's token is still the one on record."""
        current = _read_fd(self._lock.fd)
        if self._lock.fd < 0 or current is None or current.token != self.record.token:
            raise Superseded(f"lease {self.path} is no longer held with token {self.record.token}")

    def release(self) -> None:
        self._lock.release()

    def __enter__(self) -> Lease:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()


def _read_fd(fd: int) -> LeaseRecord | None:
    if fd < 0:
        return None
    try:
        raw = os.pread(fd, 4096, 0) if hasattr(os, "pread") else _read_from_start(fd)
        return LeaseRecord.parse(decode_json(raw))
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _read_from_start(fd: int) -> bytes:
    os.lseek(fd, 0, os.SEEK_SET)
    return os.read(fd, 4096)


def acquire(path: Path, *, timeout: float | None = None,
            on_wait: Callable[[LeaseRecord | None], None] | None = None) -> Lease:
    """Take the lease. *on_wait* is told the current holder (as far as its record says) once,
    when the first attempt finds the lock held. Raises `pm._fs.LockBusy` after *timeout*."""
    lock = open_lock(path, timeout=timeout, on_wait=None if on_wait is None else lambda: on_wait(read_record(path)))
    try:
        previous = _read_fd(lock.fd)
        record = LeaseRecord((previous.token if previous else 0) + 1, ProcessId.current())
        data = record.to_bytes()
        os.ftruncate(lock.fd, 0)
        if hasattr(os, "pwrite"):
            os.pwrite(lock.fd, data, 0)
        else:
            os.lseek(lock.fd, 0, os.SEEK_SET)
            os.write(lock.fd, data)
        os.fsync(lock.fd)
    except BaseException:
        lock.release()
        raise
    return Lease(lock, record)
