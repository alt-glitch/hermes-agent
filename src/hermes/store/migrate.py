"""Bring a SQLite file a user owns up to what this code reads, one small step at a time.

A `Step` is a name, a probe and a change. The probe (`needed`) reads the file and answers whether
the step's change is missing; the change (`apply`) makes it. `upgrade` runs the missing steps in
table order, each in its own `BEGIN IMMEDIATE` transaction that asks the probe again first, so:

- a crash at any point leaves the file before or after a whole step (SQLite DDL is transactional),
  and the next open finds exactly the steps still missing: an interrupted upgrade converges;
- a second process that opens the file at the same moment waits on the upgrade lock, then finds
  nothing missing: the file is upgraded once;
- a file that needs nothing is only read: no lock, no transaction, no write;
- a step applied twice is impossible by construction, and a step whose change another program
  removed (an older Hermes rebuilding a table) is applied again on the next open.

Before the first change the file is copied whole (`backup_dir`), and every applied step is
recorded in the file itself (`ledger`), so what was changed, when and by which step can always be
said. Patterns taken from `sqlite_utils/migrations.py` (a step and its record commit together) and
from Home Assistant's recorder (probe the live schema, never trust a counter alone); see the plan.
"""

import datetime
import enum
import os
import shutil
import sqlite3
import tempfile
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from hermes.core.fs import FileLock

BUSY_TIMEOUT_MS = 5000
# Free space the copy needs beyond the file's own size, so the copy never fills the disk.
_BACKUP_HEADROOM = 64 * 1024 * 1024


class UpgradeRefused(Exception):
    """The file cannot be brought up to date safely; nothing in it was changed."""


class SchemaTooNew(UpgradeRefused):
    """The file was written by a newer version than this code knows."""


@dataclass(frozen=True, slots=True)
class Step:
    name: str                                       # stable: it is the ledger key
    needed: Callable[[sqlite3.Connection], bool]    # reads only
    apply: Callable[[sqlite3.Connection], object]   # runs inside the step's transaction; its result is unused
    # A chunked step does a bounded part of its work per transaction and runs again while it is
    # still needed, so a large file never holds the write lock for one long rewrite.
    chunked: bool = False
    # Whether the file is copied before it runs. A step that changes no row (an index made from the rows)
    # has nothing to undo: copying a large file for it would cost the user a long first start for nothing.
    copy: bool = True


@dataclass(frozen=True, slots=True)
class Ledger:
    """Where applied steps are recorded inside the file: a key/value table and a key prefix."""
    table: str
    prefix: str

    def record(self, conn: sqlite3.Connection, step: str, value: str) -> None:
        conn.execute(f"INSERT OR REPLACE INTO {self.table} (key, value) VALUES (?, ?)", (self.prefix + step, value))


class NoBackup(enum.Enum):
    NOT_REQUESTED = enum.auto()
    NO_ROOM = enum.auto()
    NOT_NEEDED = enum.auto()     # every step that ran changes no row (`Step.copy`)


@dataclass(frozen=True, slots=True)
class UpgradeReport:
    path: Path
    applied: tuple[str, ...]         # step names, in the order they ran
    backup: Path | NoBackup
    from_version: int | None
    to_version: int | None

    @property
    def changed(self) -> bool:
        return bool(self.applied)

    def summary(self) -> str:
        """One line for the user."""
        versions = f"schema {self.from_version} -> {self.to_version}, " if self.from_version != self.to_version else ""
        saved = f"; the file as it was is saved at {self.backup}" if isinstance(self.backup, Path) else ""
        if self.backup is NoBackup.NO_ROOM:
            saved = "; no copy was kept: the disk has no room for one"
        return f"Upgraded {self.path.name} ({versions}{len(self.applied)} steps){saved}"


@dataclass(frozen=True, slots=True)
class Plan:
    """How to upgrade one kind of file."""
    steps: Sequence[Step]
    version: Callable[[sqlite3.Connection], int | None]   # the version the file says it has
    newest: int                                           # the newest version this code understands
    ledger: Ledger | None                                 # None: the file has nowhere to record steps


def due(conn: sqlite3.Connection, steps: Sequence[Step]) -> bool:
    """Whether any step is due. Asked in order and stopping at the first: a later probe may read a
    column an earlier step adds."""
    return any(step.needed(conn) for step in steps)


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None, check_same_thread=False)
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    return conn


def _check_version(path: Path, conn: sqlite3.Connection, plan: Plan) -> int | None:
    version = plan.version(conn)
    if version is not None and version > plan.newest:
        raise SchemaTooNew(f"{path} was written by a newer Hermes (schema {version}; this version knows up to "
                           f"{plan.newest}). Update Hermes to open it; nothing in the file was changed.")
    return version


def backup(path: Path, conn: sqlite3.Connection, backup_dir: Path, label: str) -> Path | None:
    """A consistent copy of the whole database (WAL included) taken through *conn*, or None when
    the disk has no room for it. Every step is its own transaction, so going on without the copy
    risks no half-changed file; refusing would lock a user with a full disk out of their history."""
    size = path.stat().st_size + (Path(f"{path}-wal").stat().st_size if Path(f"{path}-wal").exists() else 0)
    backup_dir.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(backup_dir).free < size + _BACKUP_HEADROOM:
        return None
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
    # A retry can arrive in the same second. Give each snapshot a private, unique
    # file and publish it only after SQLite has closed it.
    fd, name = tempfile.mkstemp(dir=backup_dir, prefix=f"{path.name}.before-{label}.{stamp}.", suffix=".partial")
    os.close(fd)
    partial = Path(name)
    target = partial.with_suffix("")
    try:
        with closing(sqlite3.connect(partial)) as copy:
            conn.backup(copy)
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    return target


def upgrade(path: Path, plan: Plan, *, backup_dir: Path | None, conn: sqlite3.Connection | None = None,
            ) -> UpgradeReport:
    """Run the plan's missing steps on the file at *path* (which exists). *conn*, when given, is
    the caller's connection (autocommit); otherwise one is opened and closed here."""
    own = conn is None
    conn = conn or _connect(path)
    try:
        start = _check_version(path, conn, plan)
        if not due(conn, plan.steps):
            return UpgradeReport(path, (), NoBackup.NOT_REQUESTED, start, start)
        with FileLock(f"{path}.upgrade.lock", timeout=None):
            return _upgrade_locked(path, conn, plan, backup_dir)
    finally:
        if own:
            conn.close()


def _upgrade_locked(path: Path, conn: sqlite3.Connection, plan: Plan, backup_dir: Path | None) -> UpgradeReport:
    start = _check_version(path, conn, plan)  # again: another process may have upgraded while we waited
    if not due(conn, plan.steps):
        return UpgradeReport(path, (), NoBackup.NOT_REQUESTED, start, start)
    label = "upgrade" if start is None else f"upgrade-from-{start}"
    wanted = backup_dir is not None and _copy_due(conn, plan.steps)
    copy = backup(path, conn, backup_dir, label) if backup_dir is not None and wanted else None
    applied = _apply(conn, plan, start, copy)
    skipped = NoBackup.NOT_REQUESTED if backup_dir is None else NoBackup.NO_ROOM if wanted else NoBackup.NOT_NEEDED
    return UpgradeReport(path, applied, copy or skipped, start, plan.version(conn))


def upgrade_private(path: Path, conn: sqlite3.Connection, plan: Plan) -> None:
    """Run the plan's missing steps on *conn*, a private copy of the file at *path* that only the
    caller sees (a command that only looks reads an older file this way): no lock, no backup, and
    the file at *path* is never opened."""
    start = _check_version(path, conn, plan)
    if due(conn, plan.steps):
        _apply(conn, plan, start, None)


def _apply(conn: sqlite3.Connection, plan: Plan, start: int | None, copy: Path | None) -> tuple[str, ...]:
    applied: list[str] = []
    # Rows are carried over as the file holds them: an orphan row an older Hermes left must not
    # make a table rebuild fail (foreign keys cannot be switched inside a transaction).
    enforced = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        for step in plan.steps:  # every step is asked in order: an earlier change can make a later one due
            while step.needed(conn) and _run_step(conn, plan, step, start, copy):
                if step.name not in applied:
                    applied.append(step.name)
                if not step.chunked:
                    break
    finally:
        conn.execute(f"PRAGMA foreign_keys={'ON' if enforced else 'OFF'}")
    return tuple(applied)


def _copy_due(conn: sqlite3.Connection, steps: Sequence[Step]) -> bool:
    """Whether a step that changes rows is due. A probe can read what an earlier step adds: one that cannot
    run yet counts as due (a copy too many is harmless; one too few is not)."""
    for step in steps:
        if not step.copy:
            continue
        try:
            if step.needed(conn):
                return True
        except sqlite3.Error:
            return True
    return False


def _run_step(conn: sqlite3.Connection, plan: Plan, step: Step, start: int | None, copy: Path | None) -> bool:
    """One transaction of *step*; False when the second look inside it finds nothing to do."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        due = step.needed(conn)
        if due:
            step.apply(conn)
            at = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
            saved = f" backup={copy}" if copy else ""
            if plan.ledger is not None:
                plan.ledger.record(conn, step.name, f"{at} from schema {start}{saved}")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return due
