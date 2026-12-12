"""Which process a pid names, and leases the kernel holds for a process.

A pid is a number the kernel hands out again, so a pid alone never says who holds something.

- `ProcessId` is one incarnation: `(pid, start_ticks, boot_id, pidns)`. `ProcessId.current()` and
  `ProcessId.read(pid)` read it from the live system; `read` answers None only on proof that no
  process runs under the pid (a zombie counts as none). `start_ticks` count 10 ms since boot
  on Linux, where `boot_id` names that boot (a Linux reading without its boot id carries no
  start), or since the Unix epoch on macOS and Windows,
  where `boot_id` is None. `pidns` is the PID namespace the number belongs to (Linux only; a Linux
  reader that cannot name its own namespace proves nothing).
- `same(recorded, live, here)` is the one comparator. First matching rule wins:
  1. both boot ids known and different: OTHER (every process of that boot is gone; containers
     share the host's boot id);
  2. pid namespaces differ, an unstamped record counting as different from a stamped reader:
     UNKNOWN (the pid may name a live process this namespace cannot see);
  3. nothing runs under the pid here: OTHER;
  4. a start time unknown, or a boot id on one side only (the ticks then share no clock): UNKNOWN;
  5. starts within `START_TOLERANCE_TICKS`: SAME; otherwise OTHER (the pid was reused).
- `pid_alive` and `send_signal` take a `ProcessId`, never a bare pid, and act only on SAME.
- `record_live` judges a pid-stamped file another process wrote: live iff SAME, or UNKNOWN and
  `0 <= age <= ceiling`, so a future start or an ancient legacy marker is never live unproven.
- `acquire` takes a lease: a kernel lock on `<path>.lease` held on a descriptor the `Lease` keeps
  open, so the kernel frees it the moment the holder dies. The holder publishes
  `{owner, token, acquired_at}` to `<path>`, read for display only: liveness never comes from it.
  Tokens strictly increase across holders, and `fence` runs a write only while its token is the
  held lease's, so a superseded holder's late write is refused.
"""

import contextlib
import enum
import os
import signal
import sys
import threading
import time
from collections.abc import Generator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

import psutil

from hermes.core import fs
from hermes.core.fs import try_lock, unlock
from hermes.core.units import Seconds

if os.name != "nt":
    import fcntl

TICKS_PER_SECOND: Final = 100
# Same-process readings of an epoch start drift up to ~1 s (macOS moves it with kern.boottime;
# `ps -o lstart` writers truncate to whole seconds). Reusing a pid inside 2 s needs the whole
# pid space to wrap that fast.
START_TOLERANCE_TICKS: Final = 2 * TICKS_PER_SECOND

_Probe = tuple[bool, int | None, str | None, str | None]  # exists, start, boot id, pidns


@dataclass(frozen=True, slots=True)
class PythonTarget:
    kind: Literal["script", "module", "inline"]
    value: str
    index: int  # interpreter option or script in the original argv


def python_target(argv: Sequence[str]) -> PythonTarget | None:
    """Stop at Python's entry point. Its remaining arguments belong to the application."""
    args = iter(enumerate(argv[1:], start=1))
    for index, token in args:
        if token == "--":
            script = next(args, None)
            return PythonTarget("script", script[1], script[0]) if script else None
        if token == "-" or not token.startswith("-"):
            return PythonTarget("script", token, index)
        if token in ("--check-hash-based-pycs", "--jit"):
            next(args, None)
        if token.startswith("--"):
            continue
        for i, letter in enumerate(token[1:], start=2):
            if letter in "cm":
                value = token[i:] or next(args, (0, ""))[1]
                return PythonTarget("module" if letter == "m" else "inline", value, index)
            if letter in "QWX":
                if not token[i:]:
                    next(args, None)
                break
    return None


class Verdict(enum.Enum):
    SAME = "same"  # provably the recorded incarnation, running now
    OTHER = "other"  # provably not: gone, a zombie, an earlier boot, or a reused pid
    UNKNOWN = "unknown"  # not provable from here


@dataclass(frozen=True, slots=True)
class ProcessId:
    pid: int
    start_ticks: int | None = None
    boot_id: str | None = None
    pidns: str | None = None

    def __post_init__(self) -> None:
        # pid 0 and negative pids address process groups in kill(2): never an incarnation.
        if type(self.pid) is not int or not 0 < self.pid < 2**31:
            raise ValueError(f"not a pid: {self.pid!r}")
        if self.start_ticks is not None and (type(self.start_ticks) is not int or self.start_ticks < 0):
            raise ValueError(f"not a start time in ticks: {self.start_ticks!r}")
        for text in (self.boot_id, self.pidns):
            if text is not None and not (isinstance(text, str) and text):
                raise ValueError(f"not a boot or namespace id: {text!r}")

    @classmethod
    def current(cls) -> ProcessId:
        pid = os.getpid()
        _, start, boot, pidns = _probe(pid)
        return cls(pid, start, boot, pidns)

    @classmethod
    def read(cls, pid: int) -> ProcessId | None:
        """What runs under *pid* in this process's namespace now. None only on proof of absence: no
        such process, or a zombie."""
        exists, start, boot, pidns = _probe(pid)
        return cls(pid, start, boot, pidns) if exists else None

    @classmethod
    def parse(cls, value: object) -> ProcessId:
        """The JSON form `to_json` writes; `ValueError`/`TypeError`/`KeyError` on any other shape."""
        if not isinstance(value, dict):
            raise TypeError(f"process id must be an object, got {value!r}")
        return cls(value["pid"], value.get("start_ticks"), value.get("boot_id"), value.get("pidns"))

    def to_json(self) -> dict[str, Any]:
        return {"pid": self.pid, "start_ticks": self.start_ticks, "boot_id": self.boot_id, "pidns": self.pidns}


def same(recorded: ProcessId, live: ProcessId | None, here: ProcessId) -> Verdict:
    """THE comparator: is *live* (`ProcessId.read(recorded.pid)` taken by *here*, the reading
    process) the incarnation *recorded* names? The rule is in the module docstring."""
    if recorded.boot_id and here.boot_id and recorded.boot_id != here.boot_id:
        return Verdict.OTHER
    if recorded.pidns != here.pidns:
        return Verdict.UNKNOWN
    if live is None:
        return Verdict.OTHER
    if recorded.start_ticks is None or live.start_ticks is None or recorded.boot_id != here.boot_id:
        return Verdict.UNKNOWN
    if abs(recorded.start_ticks - live.start_ticks) <= START_TOLERANCE_TICKS:
        return Verdict.SAME
    return Verdict.OTHER


def verdict(recorded: ProcessId) -> Verdict:
    """`same` against the live system."""
    return same(recorded, ProcessId.read(recorded.pid), ProcessId.current())


def pid_alive(recorded: ProcessId) -> bool:
    """True only when *recorded*'s incarnation provably runs now."""
    return verdict(recorded) is Verdict.SAME


def record_live(judged: Verdict, age: float, ceiling: float) -> bool:
    """Whether a pid-stamped record written *age* seconds ago still has a live writer: proven
    SAME, or unprovable and `0 <= age <= ceiling`. A record dated in the future (a clock stepped
    back) or older than *ceiling* is never live without proof."""
    return judged is Verdict.SAME or (judged is Verdict.UNKNOWN and 0 <= age <= ceiling)


def send_signal(recorded: ProcessId, sig: int) -> bool:
    """Deliver *sig* to *recorded*'s incarnation: True when delivered, False when it is gone or
    not provably that incarnation (a pid is never signalled on a guess). Linux pins the process
    with a pidfd so the check and the signal reach one process; Windows terminates through the
    handle it checked, whatever *sig* is. Signal 0 is refused: probing is `pid_alive`."""
    if sig == 0:
        raise ValueError("signal 0 is a probe; use pid_alive()")
    if sys.platform == "win32":
        return _terminate_windows(recorded)
    try:
        pidfd = _pidfd(recorded.pid)
        try:
            if not pid_alive(recorded):
                return False
            if pidfd is None:
                os.kill(recorded.pid, sig)
            else:
                signal.pidfd_send_signal(pidfd, sig)
        finally:
            if pidfd is not None:
                os.close(pidfd)
    except ProcessLookupError:
        return False
    return True


def pid_namespace() -> str | None:
    """This process's PID namespace inode (`"4026531836"`), the namespace its pid numbers belong
    to; None on platforms without namespaces or when /proc cannot say."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        inode = os.readlink("/proc/self/ns/pid").partition("[")[2].rstrip("]")  # "pid:[4026531836]"
    except OSError:
        return None
    return inode if inode.isdigit() else None


# --- probes: psutil reads the process table on every platform (as `main`) ------------------------


def _probe(pid: int) -> _Probe:
    if sys.platform.startswith("linux"):
        return _probe_linux(pid)
    exists, created = _created(pid)
    return exists, None if created is None else round(created * TICKS_PER_SECOND), None, None


def _created(pid: int) -> tuple[bool, float | None]:
    """(exists, creation time in epoch seconds or None). Only "no such process" or a zombie proves
    absence: access denied is a live process owned by another user or elevated."""
    try:
        process = psutil.Process(pid)
        if process.status() in (psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD):  # exited, not reaped: dead
            return False, None
        return True, process.create_time()
    except psutil.NoSuchProcess:
        return False, None
    except psutil.AccessDenied:
        return True, None


def _probe_linux(pid: int) -> _Probe:
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as handle:
            boot = handle.read().strip() or None
    except OSError:
        boot = None
    pidns = pid_namespace()
    if pidns is None:  # pid numbers of a namespace we cannot name prove nothing, not even absence
        return True, None, boot, None
    exists, created = _created(pid)
    # Ticks since boot name an instant only together with the boot they count from. psutil's creation
    # time is the boot time plus the kernel's start ticks, so the difference gives those ticks back.
    start = None if boot is None or created is None else round((created - psutil.boot_time()) * TICKS_PER_SECOND)
    return exists, start, boot, pidns


def _terminate_windows(recorded: ProcessId) -> bool:
    """Terminate *recorded* when it is provably that incarnation; psutil refuses a reused pid itself."""
    try:
        process = psutil.Process(recorded.pid)
        live = ProcessId(recorded.pid, round(process.create_time() * TICKS_PER_SECOND))
        if same(recorded, live, ProcessId.current()) is not Verdict.SAME:
            return False
        process.terminate()
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied as error:
        raise PermissionError(f"pid {recorded.pid} cannot be opened for termination") from error
    return True


def _pidfd(pid: int) -> int | None:
    """A pidfd pinning *pid* (Linux 5.3+); None where the call does not exist or is filtered.
    Raises `ProcessLookupError` when nothing runs under *pid*."""
    if not hasattr(os, "pidfd_open"):
        return None
    try:
        return os.pidfd_open(pid)
    except ProcessLookupError:
        raise
    except OSError:  # ENOSYS on an older kernel, EPERM under a seccomp filter
        return None


# --- leases ----------------------------------------------------------------------------------


class Superseded(RuntimeError):
    """A fenced write carried a token that is not the held lease's."""


@dataclass(frozen=True, slots=True)
class LeaseRecord:
    """What a holder publishes: who it is, its fencing token, when it took the lease."""

    owner: ProcessId
    token: int
    acquired_at: float

    @classmethod
    def parse(cls, value: object) -> LeaseRecord:
        """The one parser of a lease file; `ValueError`/`TypeError`/`KeyError` on any other shape."""
        if not isinstance(value, dict):
            raise TypeError(f"lease record must be an object, got {value!r}")
        token, acquired_at = value["token"], value["acquired_at"]
        if type(token) is not int or token < 1 or type(acquired_at) not in (int, float) \
                or not -1e18 < acquired_at < 1e18:  # also refuses NaN, and ints no float holds
            raise ValueError(f"bad lease token or time: {token!r}, {acquired_at!r}")
        return cls(ProcessId.parse(value["owner"]), token, float(acquired_at))

    def to_json(self) -> dict[str, Any]:
        return {"owner": self.owner.to_json(), "token": self.token, "acquired_at": self.acquired_at}


@dataclass(frozen=True, slots=True)
class Held:
    """Someone else holds the lease. *record* is what the holder published (None when unreadable),
    for display and logs only."""

    record: LeaseRecord | None

    def __bool__(self) -> bool:
        return False


# fd -> the Lease holding it, so a forked child can close every copy it inherited.
_HELD: dict[int, Lease] = {}
_HELD_GUARD = threading.Lock()


def _drop_leases_in_child() -> None:
    """A forked child is not the holder. Closing its copies (never unlocking: the description is
    shared with the parent) lets the lease die with the holder."""
    global _HELD_GUARD
    for fd in _HELD:
        os.close(fd)
    _HELD.clear()
    _HELD_GUARD = threading.Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_drop_leases_in_child)


class Lease:
    """A held lease. It stays held until `release()` or the holder's death, whichever comes first;
    dropping the object without releasing keeps it held until the process exits."""

    __slots__ = ("_fd", "path", "record")

    def __init__(self, path: Path, fd: int, record: LeaseRecord) -> None:
        self.path, self._fd, self.record = path, fd, record

    @property
    def token(self) -> int:
        return self.record.token

    def release(self) -> None:
        """Free the lease. Idempotent; a no-op in a forked child."""
        with _HELD_GUARD:
            if _HELD.get(self._fd) is not self:
                return
            del _HELD[self._fd]
        try:
            unlock(self._fd)
        finally:
            os.close(self._fd)

    def __enter__(self) -> Lease:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()


def acquire(path: str | os.PathLike[str], *, timeout: float | None = 15.0) -> Lease | Held:
    """Take the lease named by *path* now, or report its holder. Never waits for a holder: a live
    holder keeps it, a dead one's kernel lock is already gone. *timeout* bounds only the wait for
    the publish lock (`FileLock.beside(path)`), which acquirers and `fence` hold briefly; under it
    a held lease's record is always its holder's."""
    real = os.path.realpath(os.fspath(path))
    with fs.FileLock.beside(real, timeout=timeout):
        fd = os.open(real + ".lease", os.O_RDWR | os.O_CREAT, 0o600)
        if not try_lock(fd):
            os.close(fd)
            return Held(_read_record(real))
        try:
            previous = _read_record(real)
            # The clock floor keeps tokens growing when the record was deleted or hand-edited.
            token = max(previous.token + 1 if previous else 1, time.time_ns() // 1000)
            record = LeaseRecord(ProcessId.current(), token, time.time())
            fs.write_json(real, record.to_json())
            lease = Lease(Path(real), fd, record)
            with _HELD_GUARD:
                _HELD[fd] = lease
        except BaseException:
            try:
                unlock(fd)
            finally:
                os.close(fd)
            raise
    return lease


@contextlib.contextmanager
def fence(path: str | os.PathLike[str], token: int, *, timeout: float | None = 15.0
          ) -> Generator[LeaseRecord]:
    """Run the block only if *token* is the current token of a held lease at *path*, else raise
    `Superseded`. No new holder can take the lease while the block runs, so a write done inside
    it can never land after a successor's first write."""
    real = os.path.realpath(os.fspath(path))
    with fs.FileLock.beside(real, timeout=timeout):
        record = _read_record(real)
        if record is None or record.token != token or not _held(real):
            raise Superseded(f"lease {real}: token {token} is not the held lease's")
        yield record


def _held(real: str) -> bool:
    """Whether any descriptor, in any process, holds the lease lock. Called under the publish lock,
    so the probe cannot race an acquirer."""
    fd = os.open(real + ".lease", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if not try_lock(fd):
            return True
        unlock(fd)
        return False
    finally:
        os.close(fd)


def _read_record(real: str) -> LeaseRecord | None:
    value = fs.read_state(real, LeaseRecord.parse)
    return value if isinstance(value, LeaseRecord) else None


_LOOK_WAIT: Final = Seconds(5.0)


def lease_holder(path: str | os.PathLike[str], *, timeout: Seconds = _LOOK_WAIT) -> Held | None:
    """Whether someone holds the lease named by *path* now (`Held`, with what the holder
    published), judged without taking the lease and without creating a file. The probe runs under
    the publish lock, as an acquirer's does, so a holder starting at that moment never sees the
    look as a rival; when that lock stays busy past *timeout*, the published owner decides (held
    while that very process runs)."""
    real = os.path.realpath(os.fspath(path))
    if not os.path.exists(real + ".lease"):
        return None
    try:
        with fs.FileLock.beside(real, timeout=timeout):
            return Held(_read_record(real)) if _held(real) else None
    except fs.LockTimeout:
        record = _read_record(real)
        return Held(record) if record is not None and verdict(record.owner) is Verdict.SAME else None


def probe_held(lock: str | os.PathLike[str]) -> bool:
    """A kernel lock held on an existing file *lock*, probed with a shared lock (POSIX)."""
    try:
        fd = os.open(lock, os.O_RDONLY)
    except OSError:
        return False
    try:
        if os.name == "nt":  # no shared lock to probe with: an instant exclusive one
            if try_lock(fd):
                unlock(fd)
                return False
            return True
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except OSError:
            return False
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)

