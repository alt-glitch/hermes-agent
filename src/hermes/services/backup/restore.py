"""`hermes import`: an archive back into a home, staged whole before anything in the home changes.

Every member is first decompressed into a staging folder inside the home (same filesystem, so
publishing is a rename). Only when every member read back with a good CRC does the home change:
each file is renamed over its target (never truncated in place), and a database whose target is a
live database is written into it page by page, so a process holding it open sees the restored
rows. One classification (`plan`) decides what is restored, skipped or refused, and staging and
publishing both read it.
"""

import errno
import os
import secrets
import shutil
import stat
import zipfile
import zlib
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path, PurePosixPath, PureWindowsPath

from hermes.services.backup import exclusions, sqlite

EXTERNAL = "_external/"
MARKERS = frozenset({"config.yaml", ".env", "state.db"})
SECRETS = frozenset({".env", "auth.json", "state.db", "vault.key", "vault.json.enc"})
_READ_ERRORS: tuple[type[BaseException], ...] = (zipfile.BadZipFile, zlib.error, EOFError, OSError)
try:
    import lzma

    _READ_ERRORS += (lzma.LZMAError,)
except ImportError:  # pragma: no cover - a Python built without liblzma
    pass


class Fate(Enum):
    RESTORE = "restore"
    SKIP = "skip"  # left as this machine has it
    SILENT = "silent"  # an unfinished write the archive caught; never restored, never listed
    BLOCKED = "blocked"  # would land outside the home


@dataclass(frozen=True, slots=True)
class Member:
    name: str  # in the archive
    shown: str  # in messages: the home-relative path
    parts: tuple[str, ...]
    fate: Fate
    external: bool = False  # restored under the user's home, not the Hermes home


@dataclass(slots=True)
class Outcome:
    restored: int = 0
    external: int = 0
    errors: list[str] = field(default_factory=list)
    preserved: list[str] = field(default_factory=list)
    shrunk: list[tuple[str, int, tuple[int, int], tuple[int, int]]] = field(default_factory=list)


class Damaged(Exception):
    def __init__(self, bad: list[str]) -> None:
        super().__init__(f"{len(bad)} damaged member(s)")
        self.bad = bad


def safe_parts(name: str) -> tuple[str, ...] | None:
    """The path parts of a member name, or None for one that could leave its folder (absolute,
    a drive, `..`), however it is spelled."""
    folded = name.replace("\\", "/")
    posix, windows = PurePosixPath(folded), PureWindowsPath(name)
    parts = tuple(p for p in posix.parts if p not in ("", "."))
    if not folded or posix.is_absolute() or windows.is_absolute() or windows.drive or not parts or ".." in parts:
        return None
    if any(PureWindowsPath(p).drive or PureWindowsPath(p).root for p in parts):
        return None
    return parts


def files(zf: zipfile.ZipFile) -> list[str]:
    return [n for n in zf.namelist() if not n.endswith("/")]


def not_a_backup(names: list[str]) -> str | None:
    if not names:
        return "zip archive is empty"
    if not any(PurePosixPath(n.replace("\\", "/")).name in MARKERS for n in names):
        return "zip does not appear to be a Hermes backup (no config.yaml, .env, or state databases found)"
    return None


def prefix_of(names: list[str]) -> str:
    """`.hermes/` or `hermes/` when every member sits under it (a folder zipped by hand)."""
    firsts = {PurePosixPath(n).parts[0] for n in names if len(PurePosixPath(n).parts) > 1}
    if len(firsts) == 1 and (first := firsts.pop()) in (".hermes", "hermes"):
        return first + "/"
    return ""


def plan(names: list[str], prefix: str, live_profile: Callable[[str], bool]) -> list[Member]:
    """What happens to each member. A profile's deletion record is skipped while that profile is
    live here: restoring it would delete a profile the user has."""
    out = []
    for name in names:
        if name.startswith(EXTERNAL):
            rest = name[len(EXTERNAL) :]
            if rest:
                parts = safe_parts(rest)
                out.append(Member(name, name, parts or (), Fate.RESTORE if parts else Fate.BLOCKED, external=True))
            continue
        rel = name[len(prefix) :] if prefix and name.startswith(prefix) else name
        if not rel:
            continue
        parts = safe_parts(rel)
        if parts is None:
            out.append(Member(name, rel, (), Fate.BLOCKED))
            continue
        record = parts[2] if len(parts) == 3 and parts[:2] == ("profiles", ".deleted") else None
        left = exclusions.import_skip(parts)
        if left is exclusions.Left.STAGING:
            fate = Fate.SILENT
        elif left is not None or (record is not None and live_profile(record)):
            fate = Fate.SKIP
        else:
            fate = Fate.RESTORE
        out.append(Member(name, rel, parts, fate))
    return out


# --- staging -----------------------------------------------------------------------------------


def stage(zf: zipfile.ZipFile, members: list[Member], folder: Path) -> dict[str, Path]:
    """Decompress every restorable member into *folder*; `Damaged` lists every member that fails
    to read back (all of them, so the user sees the whole damage at once)."""
    staged: dict[str, Path] = {}
    bad: list[str] = []
    for index, member in enumerate(members):
        if member.fate is not Fate.RESTORE:
            continue
        path = folder / str(index)
        try:
            with zf.open(member.name) as src, open(path, "xb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
        except OSError as error:
            if error.errno in (errno.ENOSPC, errno.EDQUOT, errno.EROFS, errno.EACCES):
                raise
            bad.append(f"{member.name}: {error}")
            continue
        except _READ_ERRORS as error:
            bad.append(f"{member.name}: {error}")
            continue
        staged[member.name] = path
    if bad:
        raise Damaged(bad)
    durable(staged.values())
    return staged


def durable(paths: Iterable[Path]) -> None:
    """Every staged file on disk before any rename publishes it (a crash must not leave a renamed,
    empty file). One fsync per file, many at once: the file system commits concurrent fsyncs
    together (3,000 files: ~2.8 s, against ~30 s one by one). Not sync(2): it waits on every mount
    on the machine, so one unresponsive mount (a dead share, a stuck FUSE or WSL file system) left
    the import unkillable; and os.sync does not exist on Windows."""
    with ThreadPoolExecutor(max_workers=32) as pool:
        for _ in pool.map(_fsync, paths):
            pass


def _fsync(path: Path) -> None:
    fd = os.open(path, os.O_RDWR)  # Windows flushes only a handle open for writing
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def needed_bytes(zf: zipfile.ZipFile, members: list[Member]) -> int:
    return sum(zf.getinfo(m.name).file_size for m in members if m.fate is Fate.RESTORE)


# --- publishing --------------------------------------------------------------------------------


def umask_mode() -> int:
    current = os.umask(0o077)
    os.umask(current)
    return 0o666 & ~current


def _mode(target: Path, archive_mode: int, new_mode: int) -> int:
    """The live file's mode without setuid/setgid (archive bytes must not run as another user), or
    for a new file the umask's mode plus the archive's execute bits where reading is allowed."""
    try:
        return stat.S_IMODE(target.stat().st_mode) & ~(stat.S_ISUID | stat.S_ISGID)
    except OSError:
        return new_mode | (archive_mode & 0o111 & (new_mode >> 2))


def _tightened(name: str, mode: int) -> int:
    if name in SECRETS:
        return 0o600
    if name == "config.yaml":
        return mode & ~0o007
    return mode


def _inside(path: Path, base: Path) -> bool:
    try:
        return path.resolve().is_relative_to(base.resolve())
    except OSError, RuntimeError:
        return False


def _replace(staged: Path, target: Path) -> None:
    try:
        os.replace(staged, target)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        temp = target.with_name(f".{target.name[:80]}.{secrets.token_hex(4)}.partial")
        try:
            shutil.copyfile(staged, temp)
            shutil.copymode(staged, temp)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)


def _owner(target: Path) -> tuple[int, int] | None:
    try:
        st = target.stat()
    except OSError:
        return None
    return st.st_uid, st.st_gid


def publish(member: Member, staged: Path, base: Path, zf: zipfile.ZipFile, outcome: Outcome, new_mode: int) -> None:
    """Put one staged member at its place under *base*. Raises `OSError` with the reason."""
    target = base.joinpath(*member.parts)
    if not _inside(target, base):
        raise PermissionError("path traversal blocked")
    target.parent.mkdir(parents=True, exist_ok=True)
    if not _inside(target, base):
        raise PermissionError("path traversal blocked")
    real = target.resolve() if target.is_symlink() else target  # a linked config.yaml keeps its link
    if real.suffix == ".db" and sqlite.is_database(real):
        _into_live_database(member, staged, real, outcome)
        return
    if real.suffix == ".db":
        for suffix in ("-wal", "-shm", "-journal"):  # a journal of the file being replaced would replay over it
            real.with_name(real.name + suffix).unlink(missing_ok=True)
    info = zf.getinfo(member.name)
    archive_mode = (info.external_attr >> 16) & 0o7777 if info.create_system == 3 else 0
    owner = _owner(real)
    mode = _tightened(real.name, _mode(real, archive_mode, new_mode))
    if member.external and real.suffix in (".json", ".env", ".conf"):
        mode = 0o600
    os.chmod(staged, mode)
    if owner is not None and os.geteuid() == 0:
        os.chown(staged, *owner)
    _replace(staged, real)


def _into_live_database(member: Member, staged: Path, live: Path, outcome: Outcome) -> None:
    problem = sqlite.check(staged) if sqlite.is_database(staged) else "not a SQLite database"
    if problem is not None:
        raise OSError(
            f"the archived database failed its integrity check ({problem}); the existing database was left untouched."
        )
    before = sqlite.tally(live)
    sqlite.restore_into(staged, live)
    after = sqlite.tally(staged)
    # Sessions shrink when messages go; a board when tasks or events go.
    if before and after and before[0] == after[0] and (after[2] < before[2] or (before[0] and after[1] < before[1])):
        outcome.shrunk.append((member.shown, before[0], (before[1], before[2]), (after[1], after[2])))
    if live.name in SECRETS:
        fd = os.open(live, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
