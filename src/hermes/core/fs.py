"""Files Hermes shares between processes: decode, publish, lock, read-modify-write.

Every state file goes through four rules:

- A read never guesses. `read_json` returns the value, `MISSING`, or `Corrupt` (with the bytes),
  so "unreadable" can never collapse into "empty and permissive".
- A write is all or nothing. `atomic_write` stages a temp file beside the real target, fsyncs it,
  renames it over the target and fsyncs the directory, so a crash or a full disk leaves the old
  bytes or the new ones, never a torn file.
- Mutual exclusion comes from the kernel. `FileLock` holds `flock` (`msvcrt.locking` on Windows)
  on an open descriptor; the kernel drops it when the holder dies, so no reader ever judges a
  holder's liveness from file content.
- A read-modify-write holds the lock across the read and the write (`update_json`), so two
  writers can never drop each other's change.
"""

import errno
import os
import stat
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from functools import cache, partial
from pathlib import Path
from typing import Any, Final, NamedTuple

_NT = os.name == "nt"
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)


class _Missing:
    """The file does not exist. A singleton: compare with `is MISSING`."""

    _instance: _Missing | None = None

    def __new__(cls) -> _Missing:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "MISSING"

    def __bool__(self) -> bool:
        return False


MISSING: Final = _Missing()


class Corrupt(NamedTuple):
    """The file exists but does not decode: its raw bytes (possibly empty) and why."""

    raw: bytes
    reason: str

    def __bool__(self) -> bool:
        return False


class CorruptFile(ValueError):
    """A read-modify-write refused to replace a file it could not read."""

    def __init__(self, path: str | os.PathLike[str], corrupt: Corrupt) -> None:
        super().__init__(f"{os.fspath(path)} is unreadable ({corrupt.reason}); refusing to overwrite it")
        self.path = Path(path)
        self.corrupt = corrupt


class LockTimeout(TimeoutError):
    """Another holder kept the lock past the timeout."""

    def __init__(self, path: str, timeout: float) -> None:
        super().__init__(f"Timed out after {timeout:g}s waiting for lock {path}")
        self.path = path


# --- decoding ------------------------------------------------------------------------------

_BOMS: Final = (
    (b"\xef\xbb\xbf", "utf-8"),
    (b"\xff\xfe\x00\x00", "utf-32-le"),
    (b"\x00\x00\xfe\xff", "utf-32-be"),
    (b"\xff\xfe", "utf-16-le"),
    (b"\xfe\xff", "utf-16-be"),
)


def decode_text(raw: bytes, *, strict: bool = False, newlines: bool = True) -> str:
    """Bytes a person or another tool wrote, as text: a BOM picks the codec (and is dropped), else
    UTF-8. Not decodable and *strict*: `UnicodeDecodeError`; otherwise bad bytes are replaced (a
    BOM-less file that is not UTF-8 reads as Latin-1, so a file saved in a legacy locale still
    reads). *newlines*: CRLF and lone CR become LF."""
    for bom, codec in _BOMS:
        if raw.startswith(bom):
            text = raw[len(bom):].decode(codec, "strict" if strict else "replace")
            break
    else:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            if strict:
                raise
            text = raw.decode("latin-1")
    return text.replace("\r\n", "\n").replace("\r", "\n") if newlines else text


def read_text_tolerant(path: str | os.PathLike[str]) -> str:
    """`decode_text` of the file's bytes; `OSError` (including `FileNotFoundError`) as `open` raises it."""
    with open(path, "rb") as handle:
        return decode_text(handle.read())


def _open_regular(path: str | os.PathLike[str], flags: int, *, follow_symlinks: bool = False) -> int:
    """Refuse devices and pipes even if the file changes. App-owned files also refuse links."""
    before = os.stat(path, follow_symlinks=follow_symlinks)
    if not stat.S_ISREG(before.st_mode):
        raise OSError(errno.EINVAL, "Expected a regular file", path)
    fd = os.open(path, flags | (0 if follow_symlinks else _O_NOFOLLOW) | getattr(os, "O_NONBLOCK", 0))
    try:
        if not os.path.samestat(before, os.fstat(fd)):
            raise OSError(errno.EINVAL, "File changed while opening", path)
        return fd
    except BaseException:
        os.close(fd)
        raise


def read_regular_bytes(path: Path, *, follow_symlinks: bool = True) -> bytes:
    """Require a regular file. App-owned records can refuse links even to regular files."""
    with open(path, "rb", opener=partial(_open_regular, follow_symlinks=follow_symlinks)) as handle:
        return handle.read()


def read_json(path: str | os.PathLike[str], *, follow_symlinks: bool = True) -> Any:
    """The decoded JSON value, `MISSING`, or `Corrupt`. UTF-8, or the codec a BOM names; invalid
    UTF-8, an empty file, a torn write or a non-JSON hand edit are `Corrupt`. Other `OSError`s
    (permission denied, a directory) are raised: they are not facts about the content."""
    try:
        with open(path, "rb", opener=None if follow_symlinks else _open_regular) as handle:
            raw = handle.read()
    except FileNotFoundError:
        return MISSING
    import json  # off the import path of every CLI run, which reads no JSON

    try:
        return json.loads(decode_text(raw, strict=True, newlines=False))
    except (ValueError, RecursionError) as error:  # UnicodeDecodeError is a ValueError
        return Corrupt(raw, f"{type(error).__name__}: {error}")


def read_state[T](path: str | os.PathLike[str], parse: Callable[[Any], T]) -> T | _Missing | Corrupt:
    """`read_json`, then *parse* the value into the caller's type. A `ValueError`, `TypeError`
    or `KeyError` from *parse* makes the file `Corrupt`, so a wrong shape and a torn file are
    handled by the same branch."""
    value = read_json(path)
    if value is MISSING or isinstance(value, Corrupt):
        return value
    try:
        return parse(value)
    except (ValueError, TypeError, KeyError) as error:
        import json

        return Corrupt(json.dumps(value).encode(), f"{type(error).__name__}: {error}")


# --- publishing ----------------------------------------------------------------------------


def _publish_target(path: str) -> str:
    """Where a write to *path* lands: a symlink's real file (the link survives), else *path*."""
    return os.path.realpath(path) if os.path.islink(path) else path


def _umask_mode() -> int:
    """The mode `open(path, "w")` gives a new file: 0o666 minus the umask (read without a race
    window that could loosen a file another thread creates)."""
    current = os.umask(0o077)
    os.umask(current)
    return 0o666 & ~current


# The ordinary POSIX rename can overwrite a concurrent arrival after the last check.
_EXCLUSIVE = {"linux": ("renameat2", 1), "darwin": ("renameatx_np", 4)}  # RENAME_NOREPLACE / RENAME_EXCL


@cache
def _native_rename() -> Callable[[int, str, int, str], None] | None:
    """Only the POSIX exclusive operation needs CPython's optional native bindings."""
    if sys.platform not in _EXCLUSIVE:
        return None
    symbol, flag = _EXCLUSIVE[sys.platform]
    try:
        import ctypes

        rename = getattr(ctypes.CDLL(None, use_errno=True), symbol)
    except (ImportError, AttributeError, OSError):
        return None
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int

    def apply(source: int, old: str, target: int, new: str) -> None:
        if rename(source, os.fsencode(old), target, os.fsencode(new), flag):
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))
    return apply


def supports_exclusive_rename() -> bool:
    """The OS offers a native no-replace move. A particular filesystem can still refuse it."""
    return _NT or _native_rename() is not None


def rename_exclusive(source: Path, target: Path, *, directory: int | None = None) -> None:
    """Rename one entry only when the new name is free. Never fall back to overwriting.

    An already pinned directory accepts only two child names. Otherwise open the two parents
    separately, for example when publishing a staged tree across directories.
    """
    for path in (source, target):
        if (not path.name or path.name == ".." or "\x00" in path.name
                or (directory is not None and Path(path.name) != path)):
            raise ValueError("Expected a file or folder name.")
    if not supports_exclusive_rename() or (_NT and directory is not None):
        raise OSError(errno.ENOTSUP, "This host has no exclusive rename for this operation.")
    if _NT:
        source.rename(target)  # Windows already refuses an occupied destination.
        return
    rename = _native_rename()
    assert rename is not None
    if directory is not None:
        rename(directory, source.name, directory, target.name)
    else:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        old = os.open(source.parent, flags)
        try:
            new = os.open(target.parent, flags)
            try:
                rename(old, source.name, new, target.name)
            finally:
                os.close(new)
        finally:
            os.close(old)


def fsync_dir(path: str | os.PathLike[str]) -> None:
    """Make a rename in *path* durable. A no-op on Windows, which cannot open a directory."""
    if _NT:
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        _sync_directory(fd)
    finally:
        os.close(fd)


def _sync_directory(fd: int) -> None:
    try:
        os.fsync(fd)
    except OSError as error:
        if error.errno not in (errno.EINVAL, errno.ENOTSUP):  # filesystems without dir fsync
            raise


def _replace(tmp: str, target: str, validate: Callable[[], None], *, create_only: bool) -> None:
    """`os.replace`, retried briefly on Windows where another open handle on the target refuses
    the rename (winerror 5/32/33). A cross-device rename is not atomic and is refused."""
    for attempt in range(5 if _NT else 1):
        validate()
        try:
            if create_only:  # Windows rename refuses any destination that already exists.
                os.rename(tmp, target)
            else:
                os.replace(tmp, target)
            return
        except PermissionError as error:
            if not _NT or getattr(error, "winerror", None) not in (5, 32, 33) or attempt == 4:
                raise
            time.sleep(0.02 * 2**attempt)


def atomic_write(path: str | os.PathLike[str], data: bytes | str, *, mode: int | None = None,
                 encoding: str = "utf-8", follow_symlinks: bool = True,
                 before_replace: Callable[[], None] | None = None, create_only: bool = False) -> Path:
    """Replace *path* with *data* so a crash leaves the old bytes or the new ones.

    By default a symlink at *path* is kept and its target is replaced. Application state can set
    follow_symlinks=False to require a regular file and rename onto the literal path.
    *mode*: given, it is set on the temp
    file before the rename (the target never shows looser bits); omitted, an existing file keeps
    its mode and a new one gets the umask default. A root caller keeps the old file's owner.
    *create_only* claims a new name and never replaces a file or follows a final symlink.
    *before_replace* may raise to reject an intervening edit after staging, including on a
    Windows retry. This narrows the race with outside editors. It does not lock their writes.
    The parent directory must exist. Returns the path that was replaced."""
    payload = data.encode(encoding) if isinstance(data, str) else data
    target = _publish_target(os.fspath(path)) if follow_symlinks and not create_only else os.fspath(path)
    directory = os.path.dirname(target) or "."
    parent = None
    if not _NT and (create_only or before_replace is not None):
        # Keep staged bytes, rename and cleanup in one folder even if a project moves mid-save.
        parent = os.open(directory, os.O_RDONLY | _O_NOFOLLOW | os.O_DIRECTORY)
    try:
        _write_staged(target, payload, mode, follow_symlinks, before_replace, create_only, parent)
    finally:
        if parent is not None:
            os.close(parent)
    return Path(target)


def _write_staged(target: str, payload: bytes, mode: int | None, follow_symlinks: bool,
                  before_replace: Callable[[], None] | None, create_only: bool, parent: int | None) -> None:
    directory, name = os.path.split(target)
    directory = directory or "."
    entry = name if parent is not None else target
    try:
        old = os.stat(entry, dir_fd=parent, follow_symlinks=follow_symlinks and not create_only)
        if create_only:
            raise FileExistsError(errno.EEXIST, "File already exists", target)
        if not follow_symlinks and not stat.S_ISREG(old.st_mode):
            raise OSError(errno.EINVAL, "Expected a regular file", target)
    except FileNotFoundError:
        old = None
    final_mode = mode if mode is not None else (stat.S_IMODE(old.st_mode) if old else _umask_mode())
    tmp = f".{name}.{os.urandom(6).hex()}.tmp"
    if parent is None:
        tmp = os.path.join(directory, tmp)
    staged = None

    def same_temp() -> bool:
        return staged is None or os.path.samestat(staged, os.stat(tmp, dir_fd=parent, follow_symlinks=False))

    def validate() -> None:
        if before_replace is not None:
            before_replace()
        if not same_temp():
            raise OSError("Staged file changed while preparing the edit")

    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_BINARY, 0o600, dir_fd=parent)
    try:
        try:
            if create_only or before_replace is not None:
                staged = os.fstat(fd)
            view = memoryview(payload)
            while view:
                view = view[os.write(fd, view):]
            if not _NT:  # after the writes and the chown: each clears a setgid bit
                if old is not None and os.geteuid() == 0:
                    os.fchown(fd, old.st_uid, old.st_gid)
                os.fchmod(fd, final_mode)
            os.fsync(fd)
        finally:
            os.close(fd)
        if parent is None:
            _replace(tmp, target, validate, create_only=create_only)
        else:
            validate()
            if not os.path.samestat(os.stat(directory, follow_symlinks=False), os.fstat(parent)):
                raise OSError("Folder changed while preparing the edit")
            if create_only:
                os.link(tmp, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
                if same_temp():
                    os.unlink(tmp, dir_fd=parent)
            else:
                os.replace(tmp, name, src_dir_fd=parent, dst_dir_fd=parent)
    except BaseException:
        with suppress(OSError):
            if same_temp():
                os.unlink(tmp, dir_fd=parent)
        raise
    if _NT:
        os.chmod(target, final_mode)
    if parent is None:
        fsync_dir(directory)
    else:
        _sync_directory(parent)


def write_secret(path: str | os.PathLike[str], data: bytes | str, *, encoding: str = "utf-8") -> Path:
    """`atomic_write` at mode 0600: the secret is owner-only from its first byte, and no chmod is
    ever applied by path, so a link can never carry the mode change to someone else's file."""
    return atomic_write(path, data, mode=0o600, encoding=encoding)


def write_json(path: str | os.PathLike[str], value: Any, *, mode: int | None = None, indent: int | None = 2,
               sort_keys: bool = False, follow_symlinks: bool = True) -> Path:
    """`atomic_write` of *value* as UTF-8 JSON with a trailing newline. A string holding a lone
    surrogate (`os.fsdecode` of a non-UTF-8 path or argv) is written as a `\\udcff` escape, which
    `json.loads` turns back into the same string, instead of failing before any byte is written."""
    import json

    text = json.dumps(value, indent=indent, ensure_ascii=False, sort_keys=sort_keys) + "\n"
    try:
        payload = text.encode("utf-8")
    except UnicodeEncodeError:
        payload = (json.dumps(value, indent=indent, ensure_ascii=True, sort_keys=sort_keys) + "\n").encode("ascii")
    return atomic_write(path, payload, mode=mode, follow_symlinks=follow_symlinks)


# --- locking -------------------------------------------------------------------------------


class _Held:
    """One process-wide hold on a lock file: the descriptor, the owning thread and its depth."""

    __slots__ = ("cond", "depth", "fd", "owner")

    def __init__(self) -> None:
        self.cond = threading.Condition(threading.Lock())
        self.fd: int | None = None
        self.owner: int | None = None
        self.depth = 0


_HELD: dict[str, _Held] = {}
_HELD_GUARD = threading.Lock()


def _forget_holds_in_child() -> None:
    """A forked child shares the parent's locked descriptions; it must never unlock them, and it
    starts holding nothing of its own."""
    global _HELD, _HELD_GUARD
    _HELD, _HELD_GUARD = {}, threading.Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_forget_holds_in_child)


def try_lock(fd: int) -> bool:
    """Take the kernel's exclusive lock on *fd* without waiting; False when another holds it. The
    kernel drops it when the descriptor closes, so a holder that dies frees it at once."""
    if _NT:
        import msvcrt

        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def unlock(fd: int) -> None:
    """Release `try_lock`'s lock on *fd*."""
    if _NT:
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


class FileLock:
    """An exclusive lock on *lock_path*, held by the kernel on an open descriptor.

    Reentrant in the thread that holds it; other threads of this process and other processes wait
    up to *timeout* seconds (None: forever) and then get `LockTimeout`. The lock file is created
    if missing and never deleted (deleting it would let two holders lock two different inodes).
    Use `FileLock.beside(path)` to lock a file through `<real path>.lock`, so homes that share one
    file through symlinks share one lock."""

    __slots__ = ("path", "timeout")

    def __init__(self, lock_path: str | os.PathLike[str], *, timeout: float | None = 15.0) -> None:
        self.path = os.path.abspath(os.fspath(lock_path))
        self.timeout = timeout

    @classmethod
    def beside(cls, path: str | os.PathLike[str], *, timeout: float | None = 15.0) -> FileLock:
        return cls(os.path.realpath(os.fspath(path)) + ".lock", timeout=timeout)

    def _held(self) -> _Held:
        with _HELD_GUARD:
            return _HELD.setdefault(self.path, _Held())

    def acquire(self) -> None:
        deadline = None if self.timeout is None else time.monotonic() + self.timeout
        held, me = self._held(), threading.get_ident()
        with held.cond:
            if held.owner == me:
                held.depth += 1
                return
            while held.owner is not None:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise LockTimeout(self.path, self.timeout or 0)
                held.cond.wait(remaining)
            held.owner, held.depth = me, 1
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT | _O_BINARY, 0o600)
            try:
                delay = 0.001
                while not try_lock(fd):
                    if deadline is not None and time.monotonic() >= deadline:
                        raise LockTimeout(self.path, self.timeout or 0)
                    time.sleep(delay)
                    delay = min(delay * 2, 0.05)
            except BaseException:
                os.close(fd)
                raise
        except BaseException:
            self._release_owner(held)
            raise
        held.fd = fd

    def _release_owner(self, held: _Held) -> None:
        with held.cond:
            held.owner, held.depth = None, 0
            held.cond.notify()

    def release(self) -> None:
        held, me = self._held(), threading.get_ident()
        with held.cond:
            if held.owner != me:
                raise RuntimeError(f"lock {self.path} is not held by this thread")
            held.depth -= 1
            if held.depth:
                return
            fd, held.fd = held.fd, None
        try:
            if fd is not None:
                try:
                    unlock(fd)
                finally:
                    os.close(fd)
        finally:
            self._release_owner(held)

    def __enter__(self) -> FileLock:
        self.acquire()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()


def update_json[T](path: str | os.PathLike[str], change: Callable[[T], T | None], *,
                   default: Callable[[], T], lock: FileLock | None = None, mode: int | None = None,
                   indent: int | None = 2) -> T:
    """Read-modify-write *path* under its lock: *change* gets the current value (or *default()*
    when the file is missing) and returns the new one (or mutates in place and returns None).
    A file that does not decode raises `CorruptFile` and is left untouched: a writer never
    replaces entries it could not read. Returns the value written."""
    with lock or FileLock.beside(path):
        current = read_json(path)
        if isinstance(current, Corrupt):
            raise CorruptFile(path, current)
        value: T = default() if current is MISSING else current
        result = change(value)
        new = value if result is None else result
        write_json(path, new, mode=mode, indent=indent)
        return new
