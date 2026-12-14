"""One SQLite file: its writer connection, its schema, its typed busy outcome.

The caller (an entry point) opens a `Database` once per file and hands it down: one writer
connection per process per file, so writes from this process never contend with each other.
Every write is one `BEGIN IMMEDIATE` transaction with a bounded, jittered retry; contention past
that is `StoreBusy`, never an empty answer.
"""

import logging
import os
import random
import sqlite3
import stat
import tempfile
import threading
import time
from collections.abc import Callable, Generator, Iterator
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar

from hermes.core.fs import FileLock
from hermes.core.proc import probe_held
from hermes.core.units import Millis, Seconds, to_seconds

if TYPE_CHECKING:
    from hermes.store.migrate import Plan, UpgradeReport

T = TypeVar("T")

BUSY_TIMEOUT_MS = Millis(5000)
INSPECT_TIMEOUT = Seconds(5.0)  # how long a diagnostic read waits on a live writer
WRITE_ATTEMPTS = 4


def build_lock(path: Path) -> str:
    """Held while a long write that can give way runs on the file at *path* (`hermes.store.state_indexes`)."""
    return f"{path}.build.lock"


def wanted_lock(path: Path) -> str:
    """Held by a writer waiting for such a build: the build gives way while anyone holds it."""
    return f"{path}.build-wanted.lock"


class StoreError(Exception):
    pass


class StoreBusy(StoreError):
    """Another process held the write lock past the retry budget."""


class SchemaMismatch(StoreError):
    """The file holds a schema this code cannot read or bring up to date (named in the message)."""


def wal_header(path: Path) -> bool:
    """Whether the database header specifies WAL, even on a checkpointed copy."""
    try:
        with path.open("rb") as handle:
            return handle.read(20)[18:19] == b"\x02"
    except OSError:
        return False


def _generation(path: Path) -> tuple[int, ...] | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise sqlite3.OperationalError("expected a regular SQLite database or journal")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def inspect_database(path: Path, *, timeout: Seconds = INSPECT_TIMEOUT) -> Generator[sqlite3.Connection]:
    """A diagnostic must not create WAL sidecars. Use SQLite's locking for a live writer.
    A checkpointed WAL database or one copied without its index needs a private snapshot.
    Never mark the original immutable: a writer can start and checkpoint between reads."""
    path = path.resolve()
    wal, shm = Path(f"{path}-wal"), Path(f"{path}-shm")
    for _ in range(3):
        if (wal.exists() and shm.exists()) or not wal_header(path):
            with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=timeout,
                                         isolation_level=None)) as conn:
                yield conn
            return
        with tempfile.TemporaryDirectory(prefix="hermes-wal-") as folder:
            copy = Path(folder) / path.name
            before = _generation(path), _generation(wal)
            try:
                # Path.copy uses a copy-on-write clone when the filesystem supports it.
                path.copy(copy)
                if before[1] is not None:
                    wal.copy(Path(folder) / wal.name)
            except FileNotFoundError:
                continue
            except OSError as error:
                raise sqlite3.OperationalError("cannot snapshot the database for inspection") from error
            if before != (_generation(path), _generation(wal)):
                continue
            with closing(sqlite3.connect(copy, timeout=timeout, isolation_level=None)) as conn:
                conn.execute("PRAGMA query_only=ON")
                yield conn
            return
    raise sqlite3.OperationalError("database changed during inspection")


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


def _identity(path: Path) -> tuple[int, int] | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_dev, info.st_ino


class Database:
    def __init__(self, path: Path, conn: sqlite3.Connection, upgraded: UpgradeReport | None = None) -> None:
        self.path = path
        self._conn = conn
        self._lock = threading.Lock()
        self.upgraded = upgraded  # what opening changed in an existing file (None: nothing)
        self._identity = _identity(path) if str(path) != ":memory:" else None

    def replaced(self) -> bool:
        """Whether the file at `path` is no longer the one this connection writes: a backup restored, an import
        or a reset swapped or removed it under the live process (its writes would reach no one)."""
        return self._identity is not None and _identity(self.path) != self._identity

    @classmethod
    def open(cls, path: Path, schema: str, init: Callable[[sqlite3.Connection], None], plan: Plan,
             current: int | None, *, backup_dir: Path | None = None, busy_ms: Millis = BUSY_TIMEOUT_MS,
             known: Callable[[sqlite3.Connection], bool] = lambda conn: False) -> Database:
        """Open (creating if new) the file at *path*. *schema* names a DDL file in
        `src/hermes/store/schema/`; *init* writes the rows a fresh file starts with, in the
        same transaction as the DDL. An existing file is first brought up to date by *plan*
        (a copy goes to *backup_dir* before its first change), unless *known* says the caller
        already saw this very file up to date, and must then say *current* (None: a file with no
        version, as `main` writes several)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=to_seconds(busy_ms), isolation_level=None, check_same_thread=False)
        try:
            conn.execute(f"PRAGMA busy_timeout={busy_ms}")
            conn.execute("PRAGMA foreign_keys=ON")
            database = cls(path, conn)
            if not database._has_schema():
                conn.execute("PRAGMA journal_mode=wal")
                database.write(lambda c: database._create(c, schema, init))
            elif not known(conn):
                database.upgraded = upgrade_existing(path, conn, plan, backup_dir)
            found = plan.version(conn)
            if found != current:
                raise SchemaMismatch(f"{path} has schema {found}, this store writes {current}")
        except BaseException:
            conn.close()
            raise
        return database

    def _has_schema(self) -> bool:
        """Any table at all: a file someone wrote is upgraded, never created over."""
        row = self._conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                                 " LIMIT 1").fetchone()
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
        with self._lock, ExitStack() as waiting:
            said = False
            for attempt in range(WRITE_ATTEMPTS):
                if not said and self._building():
                    # A build that can give way holds the file (any process): say so for the length of this write,
                    # so the build stops and starts again later and the write waits a moment, not the whole build.
                    # Asked again before each try: a build can take the file while this write waits for it.
                    waiting.enter_context(FileLock(wanted_lock(self.path), timeout=None))
                    said = True
                try:
                    self._conn.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as error:
                    if "locked" not in str(error) and "busy" not in str(error):
                        raise
                    time.sleep(random.uniform(0.05, 0.2) * (attempt + 1))
                    continue
                # After another connection changed the schema (an index built beside a server, another process's
                # upgrade), SQLite 3.53 fails the first re-prepared insert into `messages` (its triggers write the
                # full-text tables, whose content is a view of `messages`) with "no such table: messages". A plain
                # statement first loads the new schema, so the change's own statements are prepared against it.
                self._conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                # SQLite can reject COMMIT itself, for example a deferred foreign key.
                # The connection context rolls back on either that or a failed change.
                with self._conn:
                    return change(self._conn)
        raise StoreBusy(f"{self.path}: write lock held by another process")

    def _building(self) -> bool:
        """Whether a build that can give way holds this file now (`build_lock`)."""
        return self._identity is not None and probe_held(build_lock(self.path))

    def read(self, query: Callable[[sqlite3.Connection], T]) -> T:
        with self._lock:
            return query(self._conn)

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def upgrade_existing(path: Path, conn: sqlite3.Connection, plan: Plan, backup_dir: Path | None) -> UpgradeReport | None:
    """Run *plan* on an existing file; the user is told once, through the log, what changed."""
    from hermes.store.migrate import UpgradeRefused, upgrade

    try:
        report = upgrade(path, plan, backup_dir=backup_dir, conn=conn)
    except UpgradeRefused as refused:
        raise SchemaMismatch(str(refused)) from refused
    if not report.changed:
        return None

    logging.getLogger("hermes.store").warning("%s", report.summary())
    return report
