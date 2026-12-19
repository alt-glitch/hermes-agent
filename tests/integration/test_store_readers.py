"""A profile's `state.db` keeps read connections besides its writer (`hermes.store.db.Readers`), bounded as `main`'s
read pool bounds them (persistence/sqlite/_state/readpool.py): what a person would hit if they were not.

Descriptors are counted in `/proc/self/fd` (each SQLite connection holds the database file open once), so the file
is Linux-only; the in-flight reads are threads waiting on an event, never a sleep.
"""

import contextlib
import os
import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from hermes.store.db import READERS, READERS_PER_PROCESS, Database
from hermes.store.sessions import open_state

pytestmark = pytest.mark.platforms("linux")


def _opened(path: Path) -> int:
    """How many descriptors this process holds on the file at *path* (one per SQLite connection)."""
    count = 0
    for fd in os.listdir("/proc/self/fd"):
        with contextlib.suppress(OSError):  # closed while listed
            count += os.readlink(f"/proc/self/fd/{fd}") == str(path)
    return count


class _Held:
    """Reads of a store in flight on threads of their own until `release`."""

    def __init__(self) -> None:
        self._go = threading.Event()
        self._threads: list[threading.Thread] = []

    def hold(self, db: Database, count: int) -> None:
        for _ in range(count):
            started = threading.Event()

            def read(conn: sqlite3.Connection, started: threading.Event = started) -> None:
                conn.execute("SELECT COUNT(*) FROM sessions").fetchone()
                started.set()
                self._go.wait(60)

            thread = threading.Thread(target=db.read, args=(read,))
            thread.start()
            assert started.wait(30), "a held read never began"
            self._threads.append(thread)

    def release(self) -> None:
        self._go.set()
        for thread in self._threads:
            thread.join(60)


@pytest.fixture
def held() -> Iterator[_Held]:
    holding = _Held()
    yield holding
    holding.release()


def _sessions(db: Database) -> int:
    return db.read(lambda conn: conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])


def _add(db: Database, ident: str) -> None:
    db.write(lambda conn: conn.execute(
        "INSERT INTO sessions (id, source, started_at) VALUES (?, 'cli', 1.0)", (ident,)))


def test_a_read_that_failed_leaves_no_reader_on_an_old_view_of_the_file(tmp_path: Path) -> None:
    """A read that raises while one of its statements is still open (the traceback holds the cursor) must not hand
    that connection to the next read: an open statement keeps a connection reading the file as it was, so a
    conversation written meanwhile would be missing from the next sidebar page."""
    db = open_state(tmp_path)
    try:
        _add(db, "first")
        _add(db, "second")   # two rows: after the first the statement is still open (one row would end it)

        def fails(conn: sqlite3.Connection) -> None:
            rows = conn.execute("SELECT id FROM sessions")
            rows.fetchone()
            raise LookupError("a read that failed halfway")

        with pytest.raises(LookupError) as failed:
            db.read(fails)
        _add(db, "third")
        assert _sessions(db) == 3
        assert failed.value.__traceback__ is not None   # the cursor is still referenced here
    finally:
        db.close()


def test_the_process_opens_no_more_readers_than_its_ceiling(tmp_path: Path, held: _Held) -> None:
    """A gateway serving many profiles opens a state.db for each; `main`'s #98573 was such a process running out of
    descriptors (the terminal tool's pipes failed with EMFILE). Past `READERS_PER_PROCESS` read connections in the
    process, a read on another profile's file uses that file's writer connection instead of opening one more."""
    full = -(-READERS_PER_PROCESS // READERS)   # files whose readers take every permit
    stores = [open_state(tmp_path / f"profile-{n}") for n in range(full + 1)]
    try:
        for db in stores[:full]:
            held.hold(db, READERS)
        last = stores[-1]
        before = _opened(last.path)
        assert _sessions(last) == 0
        assert _opened(last.path) == before, "a reader opened past the process's ceiling"
        held.release()   # an idle reader keeps its permit, as `main`'s does, until its store closes
        stores[0].close()
        assert _sessions(last) == 0
        assert _opened(last.path) == before + 1, "with a store closed the file gets a reader"
    finally:
        held.release()
        for db in stores:
            db.close()


def test_closed_and_dropped_stores_give_their_readers_back(tmp_path: Path) -> None:
    """A command opens a profile's store, reads, and closes it (or just drops it); a long-lived process that does
    so more times than the ceiling still gets readers afterwards."""
    for n in range(READERS_PER_PROCESS + 2):
        db = open_state(tmp_path / f"closed-{n % 3}")
        assert _sessions(db) == 0
        db.close()
    for n in range(READERS_PER_PROCESS + 2):
        dropped = open_state(tmp_path / f"dropped-{n % 3}")
        assert _sessions(dropped) == 0
        del dropped
    db = open_state(tmp_path / "last")
    try:
        before = _opened(db.path)
        assert _sessions(db) == 0
        assert _opened(db.path) == before + 1
    finally:
        db.close()
