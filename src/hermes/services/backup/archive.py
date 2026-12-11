"""A full backup: walk the Hermes root under the exclusion rule and publish one zip.

The zip is written under a hidden name beside its destination (created 0600, fsynced) and renamed
into place, so the destination only ever holds a finished archive. Databases go in as one
consistent SQLite image each (`sqlite.snapshot`), staged beside the destination because `/tmp`
may be too small for them.
"""

from __future__ import annotations

import os
import secrets
import shutil
import stat
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from hermes.core import fs
from hermes.services.backup import exclusions, sqlite

PREFIX = "hermes-backup-"
INCOMPLETE = ".incomplete.zip"
PROGRESS_EVERY = 500


@dataclass(frozen=True, slots=True)
class Entry:
    path: Path
    arcname: str


@dataclass(slots=True)
class Report:
    """What one archive holds and what it could not."""

    out: Path
    files: int = 0
    original: int = 0
    seconds: float = 0.0
    errors: list[str] = field(default_factory=list)
    excluded_dirs: list[str] = field(default_factory=list)
    paused: int = 0

    @property
    def complete(self) -> bool:
        return not self.errors


def _is_link(path: Path) -> bool:
    try:
        return stat.S_ISLNK(path.lstat().st_mode)
    except OSError:
        return False


def _regular(path: Path) -> bool:
    """Symlinks, sockets and devices are never archived; an unreadable entry is, so its error shows."""
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return True


def _same(path: Path, other: Path) -> bool:
    try:
        return path.name == other.name and path.resolve() == other.resolve()
    except OSError:
        return False


def walk(root: Path, skip: Path) -> tuple[list[Entry], list[str]]:
    """Every file of *root* a backup holds, and the directories the rule left out (root-relative).
    Links are never followed; *skip* (the archive being written) is never its own member."""
    entries: list[Entry] = []
    excluded: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        rel = here.relative_to(root).parts
        kept = []
        for name in sorted(dirnames):
            if exclusions.directory((*rel, name)) is not None:
                excluded.append("/".join((*rel, name)))
            elif not _is_link(here / name):
                kept.append(name)
        dirnames[:] = kept
        for name in sorted(filenames):
            path = here / name
            if exclusions.file((*rel, name)) is None and _regular(path) and not _same(path, skip):
                entries.append(Entry(path, "/".join((*rel, name))))
    return entries, excluded


def _member(path: Path, arcname: str, size: int | None = None) -> zipfile.ZipInfo:
    # Files dated before 1980 exist (copied from archives); zip cannot say so, so they get 1980.
    info = zipfile.ZipInfo.from_file(path, arcname, strict_timestamps=False)
    info.compress_type = zipfile.ZIP_DEFLATED
    if size is not None:
        info.file_size = size
    return info


def _add(zf: zipfile.ZipFile, info: zipfile.ZipInfo, source: Path | bytes) -> None:
    """Add one member; a read that fails half way leaves no member behind (zipfile would finish it)."""
    count, start = len(zf.filelist), zf.start_dir
    try:
        if isinstance(source, bytes):
            zf.writestr(info, source, compresslevel=6)
            return
        with open(source, "rb") as src, zf.open(info, "w") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
    except BaseException:
        if len(zf.filelist) > count and zf.fp is not None:
            del zf.filelist[count:]
            zf.NameToInfo.pop(info.filename, None)
            zf.fp.seek(start)
            zf.fp.truncate()
            zf.start_dir = start
        raise


def _routine_store(arcname: str) -> bool:
    return exclusions.home_relative(tuple(arcname.split("/"))) == ("cron", "jobs.json")


def _add_entry(zf: zipfile.ZipFile, entry: Entry, stage: Path, report: Report, routines_paused: bool) -> None:
    path = entry.path
    if path.suffix == ".db" and path.stat().st_size and sqlite.is_database(path):
        image = stage / f"{len(zf.filelist)}.db"
        try:
            sqlite.snapshot(path, image)
            size = image.stat().st_size
            _add(zf, _member(path, entry.arcname, size), image)
            report.original += size
        except sqlite.CopyFailed:
            report.errors.append(f"{entry.arcname}: SQLite safe copy failed")
        finally:
            image.unlink(missing_ok=True)
        return
    if routines_paused and _routine_store(entry.arcname):
        from hermes.services.backup import routines

        raw, names = routines.pause_all(path.read_bytes(), datetime.now().astimezone())
        _add(zf, _member(path, entry.arcname, len(raw)), raw)
        report.paused += len(names)
        report.original += len(raw)
        return
    info = _member(path, entry.arcname)
    _add(zf, info, path)
    report.original += info.file_size


def write(
    root: Path,
    out: Path,
    entries: list[Entry],
    *,
    routines_paused: bool = False,
    on_progress: Callable[[int], None] = lambda _i: None,
) -> Report:
    """Archive *entries* to *out*, published whole. Read errors are listed in the report and the
    archive keeps the rest; any other failure leaves *out* as it was."""
    report = Report(out, files=len(entries))
    token = secrets.token_hex(8)
    stage = out.parent / f"{exclusions.STAGE_PREFIX}{token}"
    partial = out.parent / f"{exclusions.STAGE_PREFIX}{token}.zip.partial"
    started = time.monotonic()
    stage.mkdir(mode=0o700)
    try:
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "wb") as handle:
            with zipfile.ZipFile(handle, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                for index, entry in enumerate(entries, 1):
                    try:
                        _add_entry(zf, entry, stage, report, routines_paused)
                    except (OSError, ValueError) as error:
                        report.errors.append(f"{entry.arcname}: {error}")
                    if index % PROGRESS_EVERY == 0:
                        on_progress(index)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(partial, out)
        fs.fsync_dir(out.parent)
    finally:
        partial.unlink(missing_ok=True)
        shutil.rmtree(stage, ignore_errors=True)
    report.seconds = time.monotonic() - started
    return report


def archive(root: Path, out: Path, *, routines_paused: bool = False) -> Report:
    """A full backup of *root* at *out* (for callers other than `hermes backup`: a pre-update backup)."""
    entries, excluded = walk(root, out)
    report = write(root, out, entries, routines_paused=routines_paused)
    report.excluded_dirs = excluded
    return report


def default_name(now: datetime) -> str:
    return f"{PREFIX}{now:%Y-%m-%d-%H%M%S}.zip"


def prune(folder: Path, keep: int) -> int:
    """Remove the oldest `hermes-backup-*.zip` in *folder* beyond the newest *keep*; how many went.
    Hand-made zips and salvaged incomplete ones are never touched."""
    try:
        names = sorted(
            (
                p
                for p in folder.iterdir()
                if p.name.startswith(PREFIX)
                and p.suffix.lower() == ".zip"
                and not p.name.lower().endswith(INCOMPLETE)
                and p.is_file()
            ),
            key=lambda p: p.name,
            reverse=True,
        )
    except OSError:
        return 0
    removed = 0
    for path in names[keep:]:
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed
