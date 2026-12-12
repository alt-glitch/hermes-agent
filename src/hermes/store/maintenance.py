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

if TYPE_CHECKING:
    from hermes.store.db import Database

_MARKER = re.compile(r"\[[A-Za-z_][A-Za-z0-9_.-]*\]")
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
    """VACUUM owns its transaction. Keep the connection lock through the final checkpoint."""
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

    return db.read(run)


def stale_markers(conn: sqlite3.Connection) -> list[int]:
    rows = conn.execute("SELECT id, content FROM messages WHERE role='assistant'"
                        " AND tool_calls IS NOT NULL AND tool_calls != '' ORDER BY id")
    return [key for key, text in rows if isinstance(text, str) and _MARKER.fullmatch(text.strip())]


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
