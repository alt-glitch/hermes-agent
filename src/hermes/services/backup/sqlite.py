"""SQLite files in and out of an archive: a consistent copy of a live database, and a restore that
writes into a live file's pages instead of replacing it.

A database in WAL mode keeps committed pages in `<name>-wal`; copying the main file alone loses
them, and pairing it with a `-wal` from another moment tears it. So a database goes into an
archive as one `Connection.backup()` image (no sidecars), and comes out the same way.
"""

import os
import sqlite3
import time
from pathlib import Path

from hermes.store.db import giving_way

HEADER = b"SQLite format 3\x00"
BUSY_SECONDS = 10.0
_BUSY = (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
# Tables that say what a database holds, and what a restore over it would take away.
COUNTED = (
    ("sessions", "messages", ("session(s)", "message(s)"), "Session data"),
    ("tasks", "task_events", ("task(s)", "event(s)"), "Kanban board data"),
)


class CopyFailed(Exception):
    """No consistent copy of the database could be made."""


def is_database(path: Path) -> bool:
    """*path* starts with SQLite's header (a zero-byte or foreign `.db` file is copied as bytes)."""
    try:
        with open(path, "rb") as handle:
            return handle.read(len(HEADER)) == HEADER
    except OSError:
        return False


def _readonly(path: Path, timeout: float = 0.0) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=timeout)


def snapshot(src: Path, dst: Path, *, busy_seconds: float = BUSY_SECONDS) -> None:
    """Write one consistent image of the database *src* to the new file *dst* (created 0600).

    One backup step, so a writer cannot restart it; a source locked past *busy_seconds* fails
    instead of hanging (Python's `backup` retries a busy step forever)."""
    fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    os.close(fd)
    deadline = time.monotonic() + busy_seconds

    def progress(status: int, _remaining: int, _total: int) -> None:
        if status & 0xFF in _BUSY and time.monotonic() > deadline:
            raise CopyFailed(f"database remained locked for {busy_seconds:g} seconds")

    source = target = None
    try:
        source = _readonly(src)
        target = sqlite3.connect(dst)
        source.backup(target, progress=progress)
    except (sqlite3.Error, OSError) as error:
        raise CopyFailed(str(error)) from error
    finally:
        for conn in (target, source):
            if conn is not None:
                conn.close()


def check(path: Path) -> str | None:
    """None when the database at *path* passes `quick_check`, else what is wrong."""
    try:
        conn = _readonly(path)
        try:
            rows = conn.execute("PRAGMA quick_check").fetchall()
        finally:
            conn.close()
    except sqlite3.Error as error:
        return str(error)
    return None if rows == [("ok",)] else "; ".join(str(r[0]) for r in rows[:3])


def restore_into(staged: Path, live: Path) -> None:
    """Write the database *staged* into the existing database *live*, page by page.

    The live file keeps its inode, mode and owner, so a process that has it open reads the
    restored rows on its next transaction instead of a deleted file's. A history-index build on
    the live file gives way meanwhile (`hermes.store.db.giving_way`). A live file another
    process keeps locked past BUSY_SECONDS fails instead of hanging (Python's `backup`
    retries a busy step forever), with nothing written."""
    source = target = None
    deadline = time.monotonic() + BUSY_SECONDS

    def progress(status: int, _remaining: int, _total: int) -> None:
        if status & 0xFF in _BUSY and time.monotonic() > deadline:
            raise CopyFailed(f"database remained locked for {BUSY_SECONDS:g} seconds")

    try:
        source = _readonly(staged)
        target = sqlite3.connect(live, timeout=BUSY_SECONDS)
        with giving_way(live):
            source.backup(target, progress=progress)
    except CopyFailed as error:
        raise OSError(f"could not write into the existing database: {error}") from error
    except sqlite3.Error as error:
        raise OSError(f"could not write into the existing database: {error}") from error
    finally:
        for conn in (target, source):
            if conn is not None:
                conn.close()


def tally(path: Path) -> tuple[int, int, int] | None:
    """`(row of COUNTED, parents, children)` of a Hermes database at *path*; None when unknown
    (never read as zero: an unreadable database must not look emptied)."""
    if not is_database(path):
        return None
    try:
        conn = _readonly(path, timeout=BUSY_SECONDS)
    except sqlite3.Error:
        return None
    try:
        for index, (parent, child, _units, _title) in enumerate(COUNTED):
            try:
                a = conn.execute(f"SELECT COUNT(*) FROM {parent}").fetchone()[0]  # fixed names from COUNTED
                b = conn.execute(f"SELECT COUNT(*) FROM {child}").fetchone()[0]
            except sqlite3.Error:
                continue
            return index, int(a), int(b)
        return None
    finally:
        conn.close()
