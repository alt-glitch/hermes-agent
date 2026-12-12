"""Publish a flushed package without deleting the destination or a previous build."""

import ctypes
import errno
import os
import shutil
import sys
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import NamedTuple

from pm.disk import fs
from pm.errors import InstallError


class _Previous(NamedTuple):
    device: int
    inode: int
    modified: int
    changed: int
    occupied: bool


def _snapshot(path: Path, validate: Callable[[Path], None]) -> _Previous | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not path.is_dir() or path.is_symlink() or path.is_junction():
        raise InstallError("bundle", f"expected a real output directory at {path}")
    occupied = any(path.iterdir())
    if occupied:
        validate(path)
    return _Previous(info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, occupied)


def _rename(parent: int, old: str, new: str, *, exchange: bool) -> None:
    """Both names relative to the same pinned folder. Never replace an unexpected arrival."""
    darwin = sys.platform == "darwin"
    function = "renameatx_np" if darwin else "renameat2"
    rename = getattr(ctypes.CDLL(None, use_errno=True), function, None)
    if rename is None:
        raise OSError(errno.ENOTSUP, f"{function} is unavailable")
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    # Both platforms use 2 for exchange. RENAME_EXCL is 4, RENAME_NOREPLACE is 1.
    flag = 2 if exchange else (4 if darwin else 1)
    if rename(parent, os.fsencode(old), parent, os.fsencode(new), flag):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def _windows_publish(staging: Path, out: Path, backup: Path | None, check_parent: Callable[[], None]) -> None:
    """Windows rename refuses a destination that already exists. Keep the backup if rollback fails."""
    if backup is None:
        staging.rename(out)
        return
    out.rename(backup)
    try:
        check_parent()
        staging.rename(out)
    except BaseException:
        try:
            check_parent()
            backup.rename(out)
        except OSError as error:
            raise InstallError("bundle", f"could not restore the previous package from {backup}: {error}") from error
        raise


@contextmanager
def staging_directory(out: Path, validate: Callable[[Path], None]) -> Generator[Path]:
    """Accept a fresh directory or a recognized package. Preserve any prior package, including user files."""
    if not out.name or out.name == "..":
        raise InstallError("bundle", f"invalid output path {out}")
    parent = out.parent
    parent.mkdir(parents=True, exist_ok=True)
    directory = parent.stat()

    def check_parent() -> None:
        if not os.path.samestat(directory, parent.stat()):
            raise OSError(f"output parent changed: {parent}")

    before = _snapshot(out, validate)
    prefix = f"{out.name}.previous"
    if any(p.name.startswith(f".{prefix}-") for p in parent.iterdir()):
        print(f"Prior builds in {parent} (.{prefix}-*) are retained. Check them before removing them.")
    staging = parent / fs.scratch_name(prefix if before else f"{out.name}.staging")
    fd = None if os.name == "nt" else os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        check_parent()
        if fd is not None and not os.path.samestat(directory, os.fstat(fd)):
            raise OSError(f"output parent changed: {parent}")
        # Use the builder's umask so a service user can traverse the installed directory.
        os.mkdir(staging.name if fd is not None else staging, dir_fd=fd)
        created = os.stat(staging.name if fd is not None else staging, dir_fd=fd, follow_symlinks=False)
        published = False
        try:
            check_parent()
            yield staging
            check_parent()
            if not os.path.samestat(created, staging.lstat()):
                raise InstallError("bundle", f"staging directory changed: {staging}")
            fs.sync_tree(staging)
            check_parent()
            validate(staging)
            if not os.path.samestat(created, staging.lstat()) or _snapshot(out, validate) != before:
                raise InstallError("bundle", f"output changed while staging {out}")
            if fd is not None:
                backup = staging if before else None
                _rename(fd, staging.name, out.name, exchange=before is not None)
            else:
                backup = parent / fs.scratch_name(prefix) if before else None
                _windows_publish(staging, out, backup, check_parent)
            published = True
            if backup and before:
                check_parent()
                name = backup.name if fd is not None else backup
                prior = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if not before.occupied and (prior.st_dev, prior.st_ino) == (before.device, before.inode):
                    os.rmdir(name, dir_fd=fd)
                else:
                    print(f"Previous package retained at {backup}")
            if fd is not None:
                try:
                    os.fsync(fd)
                except OSError as error:
                    if error.errno not in (errno.EINVAL, errno.ENOTSUP):
                        raise
        finally:
            if not published:
                with suppress(FileNotFoundError):
                    if fd is not None:
                        info = os.stat(staging.name, dir_fd=fd, follow_symlinks=False)
                        if os.path.samestat(created, info):
                            shutil.rmtree(staging.name, dir_fd=fd)
                    elif os.path.samestat(directory, parent.stat()) and os.path.samestat(created, staging.lstat()):
                        shutil.rmtree(staging)
    finally:
        if fd is not None:
            os.close(fd)
