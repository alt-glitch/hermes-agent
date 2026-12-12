"""An in-place rename on a gateway. Keep both names relative to one open
directory and rely on the filesystem to refuse destination collisions."""

import ctypes
import errno
import hashlib
import os
import stat
import sys
from pathlib import Path

from hermes.rpc import methods as m
from hermes.rpc.artifact_files import DirectoryIdentity, credential_aliases, sensitive
from hermes.rpc.server import Fail
from hermes.tools import ToolContext
from hermes.tools.files.paths import write_block_error
from hermes.tools.files.write_lock import editing

# Ordinary POSIX rename can replace a file that appears after validation.
# Expose the action only where a directory-relative exclusive rename exists.
_NATIVE = {"linux": ("renameat2", 1), "darwin": ("renameatx_np", 4)}  # RENAME_NOREPLACE / RENAME_EXCL
_LIMIT = 10_000
_SKIP = frozenset({"node_modules", "bower_components", "build", "dist", "target", "venv", "__pycache__", "Pods"})


def _available() -> bool:
    return (sys.platform in _NATIVE and os.open in os.supports_dir_fd and os.scandir in os.supports_fd
            and hasattr(os, "O_NOFOLLOW") and hasattr(ctypes.CDLL(None), _NATIVE[sys.platform][0]))


def _move(fd: int, old: str, new: str) -> None:
    name, flag = _NATIVE[sys.platform]
    rename = getattr(ctypes.CDLL(None, use_errno=True), name)
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(fd, os.fsencode(old), fd, os.fsencode(new), flag):
        code = ctypes.get_errno()
        if code in {errno.ENOSYS, errno.ENOTSUP, errno.EINVAL}:
            raise Fail("unsupported", "This filesystem cannot rename without replacing another file.")
        raise OSError(code, os.strerror(code))


def _version(source: str, path: Path, info: os.stat_result) -> str:
    fields = (source, str(path), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return hashlib.sha256(repr(fields).encode()).hexdigest()


def versions(root: DirectoryIdentity, directory: Path, source: str,
             entries: tuple[m.WorkspaceEntry, ...]) -> dict[str, str]:
    if not _available():
        return {}
    result = {}
    with root.opened(directory) as fd:
        for item in entries:
            try:
                info = os.stat(item.name, dir_fd=fd, follow_symlinks=False)
            except OSError:
                continue
            if (stat.S_ISDIR(info.st_mode) if item.directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1):
                result[item.name] = _version(source, directory / item.name, info)
    return result


def hidden(name: str) -> bool:
    return name in _SKIP or not name.isprintable() or name.startswith(".") or ":" in name or "\\" in name


def _inspect(ctx: ToolContext, parent: int, source: Path, target: Path) -> os.stat_result:
    """A folder rename must pass policy for every old and new path. Never
    follow a nested link or skip a directory that couldn't be inspected."""
    count = 0

    def inspect(fd: int, old: Path, new: Path) -> os.stat_result:
        nonlocal count
        count += 1
        if count > _LIMIT:
            raise Fail("invalid_params", "This directory is too large to check for rename.")
        info = os.stat(old.name, dir_fd=fd, follow_symlinks=False)
        directory = stat.S_ISDIR(info.st_mode)
        if not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            raise PermissionError
        for path in (old, new):
            if (hidden(path.name) or sensitive(path)
                    or path.name.casefold().endswith((".sqlite3", "-journal", "-shm", "-wal"))
                    or ctx.home.root.is_relative_to(path) or path.is_relative_to(ctx.home.root)
                    or Path.home().is_relative_to(path) or write_block_error(str(path), path, ctx)):
                raise PermissionError
        child = os.open(old.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            if not os.path.samestat(os.fstat(child), info):
                raise PermissionError
            if directory:
                with os.scandir(child) as contents:
                    for item in contents:
                        inspect(child, old / item.name, new / item.name)
            elif os.read(child, 16) == b"SQLite format 3\x00":
                raise PermissionError
            if os.fstat(child).st_ctime_ns != info.st_ctime_ns:
                raise Fail("conflict", "The file or folder changed during the check.")
        finally:
            os.close(child)
        return info

    return inspect(parent, source, target)


def rename(ctx: ToolContext, root: DirectoryIdentity, params: m.RenameWorkspace) -> m.WorkspaceEntry:
    if not _available():
        raise Fail("unsupported", "This host cannot rename files safely.")
    path = root.path / params.path
    name = params.name
    if (not params.path or not name.strip() or name != name.strip() or "/" in name or hidden(name)
            or sensitive(path.parent / name) or any(hidden(part) for part in params.path.split("/"))):
        raise Fail("invalid_params", "Choose one visible name in this folder.", path="$.name")
    target = path.with_name(name)
    with editing(str(path), str(target)), root.opened(path.parent) as fd:
        def verify() -> None:
            root.verify()
            if any(item.is_relative_to(alias) or alias.is_relative_to(item)
                   for alias in credential_aliases(ctx.home) for item in (path, target)):
                raise PermissionError
            if (path.parent.resolve(strict=True) != path.parent
                    or not os.path.samestat(path.parent.lstat(), os.fstat(fd))
                    or _version(params.source, path, os.stat(path.name, dir_fd=fd, follow_symlinks=False))
                    != params.version):
                raise Fail("conflict", "The workspace entry changed. Refresh the folder before renaming.")

        verify()
        if name != path.name:
            try:
                os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise FileExistsError
        info = _inspect(ctx, fd, path, target)
        verify()
        if name != path.name:
            _move(fd, path.name, name)
        return m.WorkspaceEntry(name=name, directory=stat.S_ISDIR(info.st_mode))
