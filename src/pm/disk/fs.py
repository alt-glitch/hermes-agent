"""The only module that writes, renames, removes or locks pm's files.

Four rules hold for every pm file:

- A read never guesses: `read_state` returns the parsed value, `MISSING` or `Corrupt`, and every
  reader of a file goes through it, so a byte-order mark, CRLF or a torn file reads the same way
  everywhere (PM-11).
- A write is all or nothing: `atomic_write` stages beside the target, fsyncs, renames, fsyncs the
  directory.
- A tree is never edited in place: it is published by renaming a complete sibling, and removed by
  first renaming it to a `.trash-*` sibling (PM-02). A name that exists is whole.
- Mutual exclusion and liveness come from kernel locks (`flock`, `LockFileEx`); the kernel drops
  them when the holder dies (PM-01).
"""

import errno
import json
import os
import stat
import sys
import time
import uuid
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Final, NamedTuple

_NT: Final = os.name == "nt"
# Windows refuses a rename or delete while a scanner or indexer holds the file open.
_HELD_WINERRORS: Final = frozenset({5, 32, 33, 145})


class Missing:
    """The file does not exist. Test with `isinstance(found, Missing)`."""

    def __repr__(self) -> str:
        return "MISSING"

    def __bool__(self) -> bool:
        return False


MISSING: Final = Missing()


class Corrupt(NamedTuple):
    """The file exists and does not parse: its bytes and why."""

    raw: bytes
    reason: str

    def __bool__(self) -> bool:
        return False


def decode_json(raw: bytes) -> Any:
    """JSON from bytes another program may have written: a UTF-8 BOM is accepted, nothing else is
    guessed. Raises `ValueError` (which `UnicodeDecodeError` is)."""
    return json.loads(raw.decode("utf-8-sig"))


def read_state[T](path: Path, parse: Callable[[Any], T]) -> T | Missing | Corrupt:
    """The file parsed by *parse*, `MISSING`, or `Corrupt`. Any `ValueError`, `TypeError` or
    `KeyError` from decoding or *parse* is `Corrupt`; other `OSError`s propagate."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return MISSING
    except NotADirectoryError:
        return MISSING
    try:
        return parse(decode_json(raw))
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
        return Corrupt(raw, f"{type(error).__name__}: {error}")


def dump_json(value: Any) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def fsync_dir(path: Path) -> None:
    if _NT:
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    except OSError as error:
        if error.errno not in (errno.EINVAL, errno.ENOTSUP):
            raise
    finally:
        os.close(fd)


def retry_held[T](action: Callable[[], T], *, attempts: int = 8) -> T:
    """Run *action*, retrying while Windows reports the file held by another handle (PM-06)."""
    for attempt in range(attempts):
        try:
            return action()
        except PermissionError as error:
            if not _NT or getattr(error, "winerror", None) not in _HELD_WINERRORS or attempt == attempts - 1:
                raise
            time.sleep(0.05 * 2**attempt)
    raise AssertionError("unreachable")


def atomic_write(path: Path, data: bytes, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(tmp, flags, 0o644 if mode is None else mode)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        retry_held(lambda: os.replace(tmp, path))
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    fsync_dir(path.parent)


def write_json(path: Path, value: Any) -> None:
    atomic_write(path, dump_json(value))


def write_if_changed(path: Path, data: bytes) -> bool:
    """Write only when the bytes differ, so a no-op leaves the file and its mtime alone."""
    try:
        if path.read_bytes() == data:
            return False
    except OSError:
        pass
    atomic_write(path, data)
    return True


def sync_tree(root: Path) -> None:
    """Flush every file of a freshly built tree before anything names it (a selection or a record
    written after a power loss must not point at empty files)."""
    if _NT:
        return
    for directory, _dirs, files in os.walk(root):
        for name in files:
            path = os.path.join(directory, name)
            try:
                fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            except OSError:
                continue  # a symlink or a special file: nothing of ours to flush
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        fsync_dir(Path(directory))


def scratch_name(prefix: str) -> str:
    return f".{prefix}-{uuid.uuid4().hex[:12]}"


def publish_tree(staged: Path, final: Path) -> None:
    """Rename a complete staged tree to its final name. The name must be free: a name that exists
    is a whole tree by construction, and replacing it would break a reader."""
    sync_tree(staged)
    retry_held(lambda: os.rename(staged, final))
    fsync_dir(final.parent)


def _make_writable(func: Callable[..., Any], path: str, _exc: BaseException) -> None:
    # Read-only files (Git for Windows ships them) refuse deletion until their bit is cleared.
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD | (stat.S_IEXEC if os.path.isdir(path) else 0))
    func(path)


def remove_tree(path: Path) -> bool:
    """Take a tree out of service: rename it to a `.trash-*` sibling (one atomic step: the real
    name is free and never half-deleted), then delete the trash. A trash left by a crash or a held
    file is finished by `empty_trash`. False when *path* did not exist."""
    trash = path.with_name(scratch_name("trash"))
    try:
        retry_held(lambda: os.rename(path, trash))
    except FileNotFoundError:
        return False
    except PermissionError:
        if not _NT:
            raise
        return False  # still held after retries: the name stays, the next gc tries again
    fsync_dir(path.parent)
    import shutil

    shutil.rmtree(trash, onexc=_make_writable)  # a failure leaves trash, never a torn live name
    return True


def empty_trash(root: Path) -> int:
    """Finish what killed writers left in *root*: `.trash-*` and `.staging-*` trees and the temp
    files of interrupted `atomic_write`s. Call it only while holding the lock every writer of
    *root* takes, so none of them is still running."""
    count = 0
    for child in _children(root):
        if child.name.startswith((".trash-", ".staging-")) and child.is_dir() and not child.is_symlink():
            import shutil

            shutil.rmtree(child, ignore_errors=True)
            count += 0 if child.exists() else 1
        elif child.name.startswith(".") and child.name.endswith(".tmp") and child.is_file():
            child.unlink(missing_ok=True)
            count += 1
    return count


def _children(root: Path) -> Iterator[Path]:
    try:
        yield from root.iterdir()
    except (FileNotFoundError, NotADirectoryError):
        return


def hash_file(path: Path) -> str:
    import hashlib

    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def tree_digest(root: Path) -> str:
    """sha256 over the tree's sorted (relative path, kind, mode bit, content or link) records.
    `__pycache__` directories are left out: any interpreter run from a store entry (the store
    Python itself, a tool's embedded one) writes bytecode for what it imports, and that cache is
    derived from the sources the digest covers."""
    import hashlib

    total = hashlib.sha256()
    for relative, kind, payload in sorted(_walk_records(root, "")):
        total.update(f"{relative}\0{kind}\0{payload}\n".encode())
    return total.hexdigest()


def _walk_records(root: Path, prefix: str) -> Iterator[tuple[str, str, str]]:
    with os.scandir(root) as entries:
        for entry in entries:
            relative = f"{prefix}{entry.name}"
            if entry.is_symlink():
                yield relative, "l", os.readlink(entry.path)
            elif entry.is_dir():
                if entry.name == "__pycache__":
                    continue
                yield relative, "d", ""
                yield from _walk_records(Path(entry.path), relative + "/")
            elif entry.is_file():
                executable = "x" if not _NT and entry.stat().st_mode & stat.S_IXUSR else "-"
                yield relative, "f" + executable, hash_file(Path(entry.path))
            else:
                raise OSError(f"not a regular file: {entry.path}")


# --- kernel locks ----------------------------------------------------------------------------


class LockBusy(Exception):
    """A non-blocking lock attempt found another holder."""


def _lock_fd(fd: int, *, shared: bool, blocking: bool) -> None:
    if _NT:
        _lock_windows(fd, shared=shared, blocking=blocking)
        return
    import fcntl

    flags = (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | (0 if blocking else fcntl.LOCK_NB)
    try:
        fcntl.flock(fd, flags)
    except BlockingIOError as error:
        raise LockBusy from error


def _unlock_fd(fd: int) -> None:
    if _NT:
        return  # closing the handle releases a LockFileEx lock
    import fcntl

    fcntl.flock(fd, fcntl.LOCK_UN)


def _lock_windows(fd: int, *, shared: bool, blocking: bool) -> None:
    assert sys.platform == "win32"
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class Overlapped(ctypes.Structure):
        _fields_ = (("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p),
                    ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE))

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    flags = (0 if shared else 0x2) | (0 if blocking else 0x1)  # EXCLUSIVE_LOCK, FAIL_IMMEDIATELY
    # Lock one byte far past any content: Windows locks are mandatory, and a lock over the record
    # would stop other processes from reading the holder's name.
    overlapped = Overlapped(OffsetHigh=1)
    handle = msvcrt.get_osfhandle(fd)
    if not kernel32.LockFileEx(wintypes.HANDLE(handle), flags, 0, 1, 0, ctypes.byref(overlapped)):
        error = ctypes.get_last_error()
        if error in (33, 158):  # ERROR_LOCK_VIOLATION, ERROR_NOT_LOCKED
            raise LockBusy
        raise ctypes.WinError(error)


class KernelLock:
    """An open lock file holding a kernel lock. Close it (or exit) to release."""

    def __init__(self, path: Path, fd: int) -> None:
        self.path = path
        self.fd = fd

    def release(self) -> None:
        if self.fd < 0:
            return
        try:
            _unlock_fd(self.fd)
        finally:
            os.close(self.fd)
            self.fd = -1

    def __enter__(self) -> KernelLock:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()


def open_lock(path: Path, *, shared: bool = False, timeout: float | None = None,
              on_wait: Callable[[], None] | None = None) -> KernelLock:
    """Take a kernel lock on *path* (created if missing). *timeout* None waits forever, 0 tries
    once. *on_wait* runs once when the first attempt finds another holder."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)
    deadline = None if timeout is None else time.monotonic() + timeout
    waited = False
    try:
        while True:
            try:
                _lock_fd(fd, shared=shared, blocking=False)
                return KernelLock(path, fd)
            except LockBusy:
                if deadline is not None and time.monotonic() >= deadline:
                    raise
                if not waited and on_wait is not None:
                    on_wait()
                waited = True
                time.sleep(0.05)
    except BaseException:
        os.close(fd)
        raise


def lock_is_held(path: Path) -> bool:
    """True when another open description holds any kernel lock on *path*. Never creates it."""
    try:
        fd = os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0))
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return False
    try:
        _lock_fd(fd, shared=False, blocking=False)
    except LockBusy:
        return True
    finally:
        os.close(fd)
    return False


@contextmanager
def locked(path: Path, *, shared: bool = False, timeout: float | None = None,
           on_wait: Callable[[], None] | None = None) -> Generator[KernelLock]:
    lock = open_lock(path, shared=shared, timeout=timeout, on_wait=on_wait)
    try:
        yield lock
    finally:
        lock.release()
