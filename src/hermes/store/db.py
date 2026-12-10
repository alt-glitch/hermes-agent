"""One SQLite file: its writer connection, its schema, its typed busy outcome.

The caller (an entry point) opens a `Database` once per file and hands it down: one writer
connection per process per file, so writes from this process never contend with each other.
Every write is one `BEGIN IMMEDIATE` transaction with a bounded, jittered retry; contention past
that is `StoreBusy`, never an empty answer.
"""
from __future__ import annotations

import random
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TypeVar

T = TypeVar("T")

SCHEMA_VERSION = 36
BUSY_TIMEOUT_MS = 5000
WRITE_ATTEMPTS = 4


class StoreError(Exception):
    pass


class StoreBusy(StoreError):
    """Another process held the write lock past the retry budget."""


class SchemaMismatch(StoreError):
    """The file holds a schema version this code does not write (an older one needs migrating first)."""


def statements(script: str) -> Iterator[str]:
    """Split a DDL script into whole statements (trigger bodies hold `;`)."""
    pending = ""
    for line in script.splitlines(keepends=True):
        if not pending and line.startswith("--"):
            continue
        pending += line
        if sqlite3.complete_statement(pending):
            yield pending.strip()
            pending = ""


class Database:
    def __init__(self, path: Path, conn: sqlite3.Connection) -> None:
        self.path = path
        self._conn = conn
        self._lock = threading.Lock()

    @classmethod
    def open(cls, path: Path, schema: str, init: Callable[[sqlite3.Connection], None]) -> Database:
        """Open (creating if new) the file at *path*. *schema* names a DDL file in
        `src/hermes/store/schema/`; *init* writes the rows a fresh file starts with, in the
        same transaction as the DDL."""
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None, check_same_thread=False)
        conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        conn.execute("PRAGMA foreign_keys=ON")
        database = cls(path, conn)
        if not database._has_schema():
            conn.execute("PRAGMA journal_mode=wal")
            database.write(lambda c: database._create(c, schema, init))
        version = conn.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
        if version is None or version[0] != SCHEMA_VERSION:
            conn.close()
            raise SchemaMismatch(f"{path} has schema {version and version[0]}, this store writes {SCHEMA_VERSION}")
        return database

    def _has_schema(self) -> bool:
        row = self._conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_version'").fetchone()
        return row is not None

    def _create(self, conn: sqlite3.Connection, schema: str, init: Callable[[sqlite3.Connection], None]) -> None:
        if self._has_schema():
            return  # another process created it while we waited for the lock
        script = (Path(__file__).parent / "schema" / schema).read_text(encoding="utf-8")
        for statement in statements(script):
            conn.execute(statement)
        init(conn)

    def write(self, change: Callable[[sqlite3.Connection], T]) -> T:
        """Run *change* in one immediate transaction; retry the lock a bounded number of times."""
        with self._lock:
            for attempt in range(WRITE_ATTEMPTS):
                try:
                    self._conn.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as error:
                    if "locked" not in str(error) and "busy" not in str(error):
                        raise
                    time.sleep(random.uniform(0.05, 0.2) * (attempt + 1))
                    continue
                try:
                    result = change(self._conn)
                except BaseException:
                    self._conn.execute("ROLLBACK")
                    raise
                self._conn.execute("COMMIT")
                return result
        raise StoreBusy(f"{self.path}: write lock held by another process")

    def read(self, query: Callable[[sqlite3.Connection], T]) -> T:
        with self._lock:
            return query(self._conn)

    def close(self) -> None:
        with self._lock:
            self._conn.close()
