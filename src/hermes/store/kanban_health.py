"""A board's first open and explicit repair use the same narrow index repair."""

import hashlib
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing, suppress
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from hermes.core.fs import FileLock
from hermes.store.db import StoreError

_INDEX = re.compile(r"(?:wrong # of entries in index|row \d+ missing from index) (.+)")
_RETENTION = 10


@dataclass
class Report:
    status: str
    db_path: Path
    messages: list[str] = field(default_factory=list)
    post_repair_messages: list[str] = field(default_factory=list)
    backup_path: Path | None = None
    reindexed: list[str] = field(default_factory=list)


def _backup(path: Path, source: sqlite3.Connection | None) -> Path:
    """Quarantine the exact pre-repair snapshot, including WAL pages. If SQLite refused
    the file, preserve the raw database and sidecars instead. Never replace a prior copy."""
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        copy = Path(temp) / "snapshot"
        if source is not None:
            with closing(sqlite3.connect(copy)) as snapshot:
                source.backup(snapshot)
        else:
            shutil.copyfile(path, copy)
        with copy.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()[:16]
        target = path.with_name(f"{path.name}.corrupt.{digest}.bak")
        if target.is_symlink():
            raise StoreError(f"cannot quarantine {path} through a symlink")
        if target.is_file():
            with target.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest()[:16] != digest:
                    raise StoreError(f"existing quarantine file {target} does not match the database")
            return target
        if source is None:
            for suffix in ("-wal", "-shm"):
                extra = Path(str(path) + suffix)
                if extra.is_file() and not extra.is_symlink():
                    staged = Path(temp) / suffix
                    shutil.copyfile(extra, staged)
                    staged.chmod(0o600)
                    staged.replace(str(target) + suffix)
        copy.chmod(0o600)
        copy.rename(target)
    backups = sorted(
        (p for p in path.parent.glob(f"{path.name}.corrupt.*.bak") if p != target and p.is_file()),
        key=lambda p: p.stat().st_mtime_ns, reverse=True,
    )
    for stale in backups[_RETENTION - 1:]:
        if not re.fullmatch(re.escape(path.name) + r"\.corrupt\.[0-9a-f]{16}\.bak", stale.name):
            continue
        for suffix in ("", "-wal", "-shm"):
            with suppress(OSError):
                Path(str(stale) + suffix).unlink()
    return target


def _integrity(conn: sqlite3.Connection) -> list[str]:
    return [row[0] for row in conn.execute("PRAGMA integrity_check")]


def _repair(conn: sqlite3.Connection, path: Path, messages: list[str]) -> Report:
    report = Report("corrupt", path, messages, backup_path=_backup(path, conn))
    indexes = []
    for message in messages:
        match = _INDEX.fullmatch(message.strip())
        if not match:
            return report
        indexes.append(match.group(1))
    if not indexes:
        return report
    report.reindexed = list(dict.fromkeys(indexes))
    try:
        for name in report.reindexed:
            quoted = name.replace('"', '""')
            conn.execute(f'REINDEX main."{quoted}"')
        report.post_repair_messages = _integrity(conn)
        if report.post_repair_messages == ["ok"]:
            conn.commit()
            report.status = "repaired"
    except sqlite3.Error as error:
        report.post_repair_messages = [f"REINDEX failed: {error}"]
    return report


def repair(path: Path) -> Report:
    path = path.resolve()
    if not path.exists() or not path.stat().st_size:
        return Report("missing", path)
    with FileLock(f"{path}.upgrade.lock", timeout=10):
        # Hold the read transaction through the backup. If a competing writer changes the
        # snapshot, SQLite refuses the upgrade to a write transaction. Closing rolls it back.
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as conn:
            conn.execute("BEGIN")
            try:
                messages = _integrity(conn)
            except sqlite3.OperationalError:
                raise  # Busy or inaccessible does not mean corrupt.
            except sqlite3.DatabaseError as error:
                messages = [f"sqlite refused to open file: {error}"]
            else:
                if messages == ["ok"]:
                    return Report("ok", path, messages)
                return _repair(conn, path, messages)
        return Report("corrupt", path, messages, backup_path=_backup(path, None))


@lru_cache(maxsize=128)
def _checked(path: Path, identity: tuple[int, int, int]) -> None:
    report = repair(path)
    if report.status == "corrupt":
        raise StoreError(f"kanban database {path} failed integrity_check. Quarantined at {report.backup_path}")


def guard(path: Path) -> None:
    try:
        info = path.stat()
    except FileNotFoundError:
        return
    if info.st_size:
        _checked(path.resolve(), (info.st_dev, info.st_ino, info.st_mtime_ns))
