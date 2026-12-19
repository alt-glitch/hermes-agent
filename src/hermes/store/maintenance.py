"""Explicit session-store maintenance, scoped to the file the operator opened."""

import json
import os
import re
import sqlite3
import stat
import tempfile
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.profiles.ownership import ProfileOwner
from hermes.store import holders
from hermes.store.db import StoreError
from hermes.store.records import tool_marker

if TYPE_CHECKING:
    from hermes.store.db import Database

_INDEXES = ("messages_fts", "messages_fts_trigram")


def _file(path: Path) -> tuple[int, int] | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"Expected a regular database file without other links at {path}.")
    return info.st_dev, info.st_ino


def _sidecars(path: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        _file(Path(f"{path}{suffix}"))


@dataclass(frozen=True, slots=True)
class StoreFile:
    owner: ProfileOwner
    path: Path
    identity: tuple[int, int] | None

    @classmethod
    def bind(cls, home: Path) -> StoreFile:
        owner = ProfileOwner.bind(home)
        owner.check()
        path = home / "state.db"
        _sidecars(path)
        return cls(owner, path, _file(path))

    def check(self, path: Path) -> None:
        self.owner.check()
        _sidecars(self.path)
        if path != self.path or self.identity is None or _file(self.path) != self.identity:
            raise ValueError("The session store changed. Reopen the profile and try again.")


@dataclass(frozen=True, slots=True)
class Optimized:
    indexes: int
    before: int
    after: int


def optimize(db: Database, target: StoreFile) -> Optimized:
    """VACUUM owns its transaction. Keep the writer's lock through the final checkpoint (`Database.maintain`)."""
    def run(conn: sqlite3.Connection) -> Optimized:
        target.check(db.path)
        before = db.path.stat().st_size
        if conn.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
            raise ValueError("The database failed its integrity check.")
        indexes = []
        for table in _INDEXES:
            found = conn.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()
            if found:
                if not re.match(rf'CREATE\s+VIRTUAL\s+TABLE\s+"?{table}"?\s+USING\s+fts5\s*\(', found[0], re.I):
                    raise ValueError(f"{table} is not an FTS5 index.")
                indexes.append(table)
        for table in indexes:
            target.check(db.path)
            conn.execute(f"INSERT INTO {table}({table}) VALUES ('optimize')")
        conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
        target.check(db.path)
        conn.execute("VACUUM")
        target.check(db.path)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        pages = conn.execute("PRAGMA page_count").fetchone()[0]
        return Optimized(len(indexes), before, pages * conn.execute("PRAGMA page_size").fetchone()[0])

    return db.maintain(run)


def stale_markers(conn: sqlite3.Connection) -> list[int]:
    rows = conn.execute("SELECT id, content FROM messages WHERE role='assistant'"
                        " AND tool_calls IS NOT NULL AND tool_calls != '' ORDER BY id")
    return [key for key, text in rows if tool_marker(text)]


def _snapshot(target: StoreFile) -> Path:
    """The caller holds BEGIN IMMEDIATE. A second read connection sees exactly the pre-edit rows."""
    path = target.path
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = path.with_name(f"{path.name}.pre-clean-markers-backup-{stamp}")
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".markers-", suffix=".partial")
    os.close(fd)
    partial = Path(name)
    try:
        uri = f"{path.absolute().as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as source, closing(sqlite3.connect(partial)) as copy:
            source.backup(copy)
            # Publish a standalone file. Opening the backup read-only must not require WAL sidecars.
            copy.execute("PRAGMA journal_mode=DELETE")
        target.check(path)
        os.link(partial, backup)  # never overwrite a snapshot created in this same second
    finally:
        partial.unlink(missing_ok=True)
    return backup


def clear_markers(db: Database, target: StoreFile, *, backup: bool) -> tuple[list[int], Path | None]:
    def change(conn: sqlite3.Connection) -> tuple[list[int], Path | None]:
        target.check(db.path)
        ids = stale_markers(conn)
        saved = _snapshot(target) if backup and ids else None
        if ids:
            target.check(db.path)
            conn.execute("UPDATE messages SET content='' WHERE id IN (SELECT value FROM json_each(?))",
                         (json.dumps(ids),))
        return ids, saved

    return db.write(change)


# --- the journal mode, converted offline (`main` #100896) -------------------------------------------------

SHARED_FS = frozenset({"virtiofs", "9p", "nfs", "nfs4", "cifs", "smb3", "smbfs", "fuse.sshfs"})
CROSS_VM_FS = frozenset({"virtiofs", "9p"})  # where WAL's shared memory silently corrupts
_MODE_BY_HEADER = {(1, 1): "delete", (2, 2): "wal"}


class JournalRefused(StoreError):
    """The journal mode was not changed; the message says why and what to do."""


def fstype(path: Path) -> str:
    """The filesystem type of the mount holding *path*'s directory (longest mount point); "" when unknown."""
    directory = os.path.dirname(os.path.realpath(path)) or "/"
    best, kind = -1, ""
    try:
        lines = Path("/proc/self/mountinfo").read_text().splitlines()
    except OSError:
        return ""
    for line in lines:
        head, _, tail = line.partition(" - ")
        fields = head.split()
        mount = fields[4] if len(fields) >= 5 and tail else ""
        if mount and (directory == mount or directory.startswith(mount.rstrip("/") + "/")) and len(mount) > best:
            best, kind = len(mount), tail.split()[0].lower()
    return kind


def wal_reset_vulnerable(info: tuple[int, ...]) -> bool:
    """SQLite releases with the WAL-reset bug (https://sqlite.org/wal.html#walresetbug)."""
    v = (*info, 0, 0, 0)[:3]
    return not (v < (3, 7, 0) or v >= (3, 51, 3) or (3, 50, 7) <= v < (3, 51, 0) or (3, 44, 6) <= v < (3, 45, 0))


def header_mode(path: Path) -> str:
    """The journal mode the file's header records (bytes 18/19), read without opening SQLite."""
    with path.open("rb") as handle:
        head = handle.read(20)
    if len(head) < 20 or head[:16] != b"SQLite format 3\x00":
        return "not-a-database"
    return _MODE_BY_HEADER.get((head[18], head[19]), f"unknown({head[18]}/{head[19]})")


def set_journal_mode(path: Path, target: str, *, force: bool) -> tuple[str, str]:
    """Convert *path* to journal mode *target* (`delete` or `wal`) with every holder stopped; (the mode before, the
    mode the header reads after). Refused while another process holds the file or a sidecar (*force* waives only a
    holder scan that could not finish), when an opener appears between the scan and the switch, for WAL on a
    cross-VM filesystem or a SQLite with the WAL-reset bug, and for a file that is not a SQLite store."""
    try:
        current = header_mode(path)
    except OSError as error:
        raise JournalRefused(f"Cannot read {path}: {error}") from error
    if current == target:
        return current, current
    if current == "not-a-database" or current.startswith("unknown("):
        raise JournalRefused(f"Refusing to change the journal mode of {path}: its file header reads {current}, so it "
                             "is not a Hermes SQLite store this command can convert (pass --db PATH to point at one).")
    if target == "wal" and fstype(path) in CROSS_VM_FS:
        raise JournalRefused(f"Refusing to change the journal mode of {path}: WAL shared memory silently corrupts on "
                             "cross-VM filesystems (virtiofs/9p — Docker Desktop, OrbStack, Lima bind mounts). Keep "
                             "this store on journal_mode=delete or move it to a native filesystem.")
    if target == "wal" and wal_reset_vulnerable(sqlite3.sqlite_version_info):
        raise JournalRefused(f"Refusing to enable WAL: the linked SQLite {sqlite3.sqlite_version} has the WAL-reset "
                             "bug (https://sqlite.org/wal.html#walresetbug). Upgrade to 3.51.3+ first.")
    try:
        reader = holders.holder(path)
    except holders.ScanIncomplete as incomplete:
        if not force:
            raise JournalRefused(f"Refusing to change the journal mode of {path}: cannot prove no other process holds "
                                 f"it ({incomplete}). Stop every Hermes process, then re-run with --force.") from None
        reader = None
    if reader is not None:
        raise JournalRefused(f"Refusing to change the journal mode of {path}: other processes hold it open (a live "
                             f"switch would destroy their uncheckpointed commits). Stop them and re-run:\n"
                             f"    pid {reader}: {path}")
    try:  # no wait: an opener that appeared since the scan makes the switch fail instead of slipping in
        with closing(sqlite3.connect(path, timeout=0.0, isolation_level=None)) as conn:
            reported = conn.execute(f"PRAGMA journal_mode={target.upper()}").fetchone()[0]
    except sqlite3.OperationalError as error:
        raise JournalRefused(f"journal_mode={target.upper()} refused: {error} (another opener appeared; nothing was "
                             "changed)") from error
    after = header_mode(path)
    if after != target:
        raise JournalRefused(f"SQLite reported journal_mode={reported or '?'} but the file header reads {after}; not "
                             "converted.")
    return current, after
