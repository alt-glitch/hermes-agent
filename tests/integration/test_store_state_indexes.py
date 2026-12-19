"""This build's own `state.db` indexes on a file `main` (or an earlier build) wrote: opening the file never builds
them (on the scale fixture the build took 82 s, and the gateway gave no endpoint for 60 s while it ran), readers
answer without them, and the server that owns the build adds them beside its work, gives way to its own writers
and turns, stops when it stops, and says what it is doing.

The home is written through the store's own write path; a file `main` wrote is this file without those indexes
(`main`'s schema has none of them: `hermes.store.state_indexes`)."""

import json
import os
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from hermes.core.fs import FileLock
from hermes.core.home import Home
from hermes.core.ids import SessionId
from hermes.core.proc import probe_held
from hermes.core.units import Seconds, seconds
from hermes.rpc import assembly
from hermes.rpc import events as ev
from hermes.rpc.types import SessionId as WireSessionId
from hermes.services.backup.sqlite import restore_into
from hermes.store.catalog import Catalog
from hermes.store.db import Database, build_lock, wanted_lock
from hermes.store.queries import SessionQuery, query
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import insert_message, insert_session, inspect_history, open_state, open_state_reader
from hermes.store.state_indexes import INDEXES, SETTLE, IndexBuild, IndexProgress, Phase, missing

ALL = tuple(name for name, _statement in INDEXES)
SESSIONS = 30
ROWS = 2000         # per session: 60,000 messages, so a build runs long enough to be asked to give way
WAIT = seconds(60)
NOW = seconds(0)    # a build that begins at once (a server waits `SETTLE` first)


def _record(ident: str, at: float) -> SessionRecord:
    return SessionRecord(ident, "cli", "model-a", at, "/work", "default", None, "system prompt", "[]", "custom",
                         "http://127.0.0.1:1/v1")


def _write(conn: sqlite3.Connection) -> None:
    for s in range(SESSIONS):
        ident, at = f"s{s:03d}", 1_760_000_000.0 + s * 86400
        insert_session(conn, _record(ident, at))
        for n in range(ROWS):
            insert_message(conn, ident, MessageRecord(("user", "assistant")[n % 2], f"{ident} turn {n}", at + n), None)


@pytest.fixture(scope="module")
def written(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A home whose state.db holds 60,000 messages and lacks this build's indexes, as one `main` wrote."""
    home = tmp_path_factory.mktemp("main-home")
    db = open_state(home)
    db.write(_write)
    db.close()
    with closing(sqlite3.connect(home / "state.db", isolation_level=None)) as conn:
        for name in ALL:
            conn.execute(f"DROP INDEX {name}")
    return home


@pytest.fixture
def home(written: Path, tmp_path: Path) -> Path:
    with closing(sqlite3.connect(written / "state.db")) as source, \
            closing(sqlite3.connect(tmp_path / "state.db")) as copy:
        source.backup(copy)
    return tmp_path


def _missing(home: Path) -> tuple[str, ...]:
    with closing(sqlite3.connect(home / "state.db")) as conn:
        return missing(conn)


def _held_for_writing(path: Path) -> bool:
    """Whether another connection holds the file's write lock now."""
    with closing(sqlite3.connect(path, timeout=0, isolation_level=None)) as probe:
        try:
            probe.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            return True
        probe.execute("ROLLBACK")
        return False


def _reads(db: Database) -> tuple[object, ...]:
    catalog = Catalog(db)
    page = db.read(lambda conn: query(conn, SessionQuery(limit=10)))
    return tuple(row.session.id for row in page.rows), catalog.messages(SessionId("s007"), before=None, limit=50)


def test_opening_a_file_main_wrote_does_not_build_the_indexes(home: Path) -> None:
    db = open_state(home)
    db.close()
    assert _missing(home) == ALL
    reader = open_state_reader(home)
    assert reader is not None
    reader.close()
    with inspect_history(home) as history:
        assert history is not None
    assert _missing(home) == ALL


def test_a_writer_keeps_writing_after_another_connection_changes_the_schema(home: Path) -> None:
    """The build (or another process's upgrade) changes the schema under a server's open connections; on SQLite
    3.53 the next insert into `messages` on a connection that had read but not yet written failed once with "no such
    table: messages"."""
    db = open_state(home)
    assert _reads(db)[0]
    with closing(sqlite3.connect(home / "state.db", isolation_level=None)) as other:
        other.execute(INDEXES[0][1])
    db.write(lambda conn: insert_message(conn, "s002", MessageRecord("user", "after the change", 2.0), None))
    db.close()


def test_a_build_beside_an_idle_server_adds_them_all_and_reads_answer_the_same(home: Path) -> None:
    db = open_state(home)
    before = _reads(db)
    said: list[IndexProgress] = []
    build = IndexBuild(home / "state.db", busy=lambda: False, report=said.append, settle=NOW)
    try:
        assert build.start()
        assert build.wait(WAIT)
    finally:
        build.close()
    assert _missing(home) == ()
    assert _reads(db) == before
    db.close()
    assert said[0].phase is Phase.STARTED and said[-1].phase is Phase.DONE
    assert (said[-1].step, said[-1].steps) == (len(ALL), len(ALL))
    with closing(sqlite3.connect(home / "state.db")) as conn:
        assert conn.execute("SELECT 1 FROM state_meta WHERE key = 'hermes.upgrade.hermes.indexes'").fetchone()
    again = IndexBuild(home / "state.db", busy=lambda: False, report=said.append, settle=NOW)
    assert not again.start()                    # nothing left to build: no thread, nothing said
    again.close()


def test_a_writer_says_it_waits_only_while_a_build_holds_the_file(home: Path) -> None:
    """Any `Database.write`, in any process: the build gives way while someone holds the wanted lock."""
    db = open_state(home)
    path = home / "state.db"
    seen: list[bool] = []
    try:
        db.write(lambda conn: seen.append(probe_held(wanted_lock(path))))
        with FileLock(build_lock(path), timeout=0):     # a build (here: this test) holds the file
            db.write(lambda conn: seen.append(probe_held(wanted_lock(path))))
        db.write(lambda conn: seen.append(probe_held(wanted_lock(path))))
    finally:
        db.close()
    assert seen == [False, True, False]


def test_a_build_gives_way_while_a_writer_waits_and_finishes_when_quiet(home: Path) -> None:
    path = home / "state.db"
    said: list[IndexProgress] = []
    waiting = FileLock(wanted_lock(path), timeout=0)

    def report(progress: IndexProgress) -> None:   # said from the build while it holds the file
        said.append(progress)
        if progress.phase is Phase.STARTED:
            assert _held_for_writing(path)
            waiting.acquire()                         # a writer elsewhere says it waits
        if progress.phase is Phase.PAUSED:
            assert not _held_for_writing(path)        # the file is free for that writer
            waiting.release()

    build = IndexBuild(path, busy=lambda: False, report=report, settle=NOW)
    try:
        assert build.start()
        assert build.wait(WAIT)
    finally:
        build.close()
    assert [p.phase for p in said] == [Phase.STARTED, Phase.PAUSED, Phase.DONE]
    assert said[1].detail == "gave way to a writer 1 time(s)"
    assert _missing(home) == ()


def test_a_write_from_a_connection_the_server_does_not_own_lands_mid_build(home: Path) -> None:
    """The agent's own `open_state`, a `chat -q` in another process: no hook, only the locks."""
    path = home / "state.db"
    db = open_state(home)
    wrote: list[threading.Thread] = []

    def write() -> None:
        db.write(lambda conn: insert_message(conn, "s001", MessageRecord("user", "sent mid-build", 1.0), None))

    def report(progress: IndexProgress) -> None:
        if progress.phase is Phase.STARTED and not wrote:
            wrote.append(threading.Thread(target=write))
            wrote[0].start()

    build = IndexBuild(path, busy=lambda: False, report=report, settle=NOW)
    try:
        assert build.start()
        assert build.wait(WAIT)
        wrote[0].join(WAIT)
    finally:
        build.close()
        db.close()
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM messages WHERE content = 'sent mid-build'").fetchone() == (1,)
    assert _missing(home) == ()


def test_a_restore_into_the_live_file_lands_mid_build_and_the_build_finishes_on_its_rows(
        home: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    """`hermes import` and the update's state.db guard write a backup into the live file page by page, outside
    `Database`. `main` has no build to wait for, so such a restore made while a gateway builds must not wait for the
    whole build (82 s on the scale fixture) or give up: the build gives way, the restore lands, and the build then
    runs again on the restored rows."""
    path = home / "state.db"
    staged = tmp_path_factory.mktemp("archive") / "state.db"
    with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(staged)) as copy:
        source.backup(copy)
    with closing(sqlite3.connect(staged)) as conn:
        conn.execute("DELETE FROM messages WHERE session_id = 's001'")
        conn.commit()
    said: list[IndexProgress] = []
    restoring: list[threading.Thread] = []

    def report(progress: IndexProgress) -> None:
        said.append(progress)
        if progress.phase is Phase.STARTED and not restoring:
            restoring.append(threading.Thread(target=restore_into, args=(staged, path)))
            restoring[0].start()
            # The build goes on once the restore says it waits: it then gives way mid-statement, whatever the load.
            deadline = time.monotonic() + WAIT
            while not probe_held(wanted_lock(path)):
                assert time.monotonic() < deadline, "the restore never asked the build to give way"
                os.sched_yield()

    build = IndexBuild(path, busy=lambda: False, report=report, settle=NOW)
    try:
        assert build.start()
        assert build.wait(WAIT)
        restoring[0].join(WAIT)
    finally:
        build.close()
    assert [p.phase for p in said] == [Phase.STARTED, Phase.PAUSED, Phase.DONE]
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = 's001'").fetchone() == (0,)
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone() == ((SESSIONS - 1) * ROWS,)
    assert _missing(home) == ()


def test_indexes_another_server_built_while_this_one_settled_are_left_and_nothing_is_said(home: Path) -> None:
    """Two servers on one home (a terminal UI beside the gateway) each look at `start` and build after `SETTLE`;
    the one that begins after the other finished finds both there, and tells no one it is indexing."""
    said: list[IndexProgress] = []
    looked: list[bool] = []

    def busy() -> bool:   # asked as the build begins: the other server has just finished meanwhile
        if not looked:
            with closing(sqlite3.connect(home / "state.db", isolation_level=None)) as other:
                for _name, statement in INDEXES:
                    other.execute(statement)
            looked.append(True)
        return False

    build = IndexBuild(home / "state.db", busy=busy, report=said.append, settle=NOW)
    try:
        assert build.start()
        assert build.wait(WAIT)
    finally:
        build.close()
    assert looked and said == []
    assert _missing(home) == ()


def test_a_busy_server_never_builds_and_closing_stops_the_wait(home: Path) -> None:
    said: list[IndexProgress] = []
    asked = threading.Semaphore(0)

    def busy() -> bool:   # a turn is running the whole time
        asked.release()
        return True

    build = IndexBuild(home / "state.db", busy=busy, report=said.append, settle=NOW)
    assert build.start()
    for _ in range(2):    # asked, waited for the server to be quiet, asked again: still busy
        assert asked.acquire(timeout=WAIT)
    build.close()
    assert build.wait(seconds(0))
    assert said == []
    assert _missing(home) == ALL


def test_a_file_without_wal_is_left_to_the_readers(home: Path) -> None:
    """A rollback-journal file (`sessions set-journal-mode delete`, a shared filesystem): a long write there takes the
    whole file once its pages spill, and every reader would wait for the build. It is not built; readers answer."""
    with closing(sqlite3.connect(home / "state.db", isolation_level=None)) as conn:
        conn.execute("PRAGMA journal_mode=delete")
    said: list[IndexProgress] = []
    build = IndexBuild(home / "state.db", busy=lambda: False, report=said.append, settle=NOW)
    assert not build.start()
    build.close()
    assert said == [] and _missing(home) == ALL


def test_one_process_builds_a_file_at_a_time(home: Path) -> None:
    said: list[IndexProgress] = []
    build = IndexBuild(home / "state.db", busy=lambda: False, report=said.append, settle=NOW)
    with FileLock(build_lock(home / "state.db"), timeout=0):
        started = build.start()
        assert build.wait(WAIT)
    build.close()
    assert started and said == []
    assert _missing(home) == ALL


def _start(home: Path, monkeypatch: pytest.MonkeyPatch, settle: Seconds) -> tuple[assembly.App, list[ev.Event]]:
    for key in ("HOME", "USERPROFILE", "HERMES_HOME"):
        monkeypatch.setenv(key, str(home))
    seen: list[ev.Event] = []

    def observer(key: WireSessionId | None, _seq: int, event: ev.Event) -> None:
        if key is None:
            seen.append(event)

    return assembly.start(Home.at(home), observer=observer, index_settle=settle), seen


@pytest.fixture
def server(home: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[assembly.App, list[ev.Event]]]:
    app, seen = _start(home, monkeypatch, NOW)
    try:
        yield app, seen
    finally:
        app.close()


def test_a_server_on_such_a_home_answers_at_once_builds_beside_and_says_so(
        server: tuple[assembly.App, list[ev.Event]], home: Path) -> None:
    app, seen = server
    assert _reads(app.services.state)[0]        # the list answers whether or not the build has run yet
    assert app.services.indexes.wait(WAIT)
    assert _missing(home) == ()
    notices = [event.text for event in seen if isinstance(event, ev.Notice)]
    assert len(notices) == 2, notices
    assert "chats work" in notices[0].lower() and "done" in notices[1].lower()


class _Window:
    """A client following the server's own stream, as the desktop window and the terminal UI do from their start."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def deliver(self, text: str) -> None:
        self.events.append(json.loads(text)["params"]["event"])


def test_a_client_that_follows_the_server_from_its_start_is_told_the_build_began_and_ended(
        home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """desktop-v1 (19-12 12:40): the first notice was said before any client could follow (the build began inside
    `assembly.start`), so a window saw only "done". A server now serves for its settle time first: a client that
    follows its stream once it answers hears the build begin, then end."""
    app, _seen = _start(home, monkeypatch, seconds(5))
    window = _Window()
    try:
        app.services.streams.follow(None, window, None, None)    # what `session.follow {session: null}` does
        assert app.services.indexes.wait(WAIT)
    finally:
        app.close()
    kinds = [event["kind"] for event in window.events]
    assert kinds == ["reset", "notice", "notice"], kinds
    texts = [str(event["text"]) for event in window.events[1:]]
    assert "chats work" in texts[0].lower() and "done" in texts[1].lower(), texts


def test_a_server_that_stops_before_it_settles_never_begins_the_scan(home: Path, monkeypatch: pytest.MonkeyPatch
                                                                     ) -> None:
    """Every terminal UI start and every `-q` run is a server of its own, and SQLite keeps nothing of an index build
    it rolls back: on the scale fixture such a server began the 5.4 GB scan 2.7 s after hello, slowed its own first
    pages (4.7 s instead of 0.4 s) and left neither index at exit. A server that stops within `SETTLE` (a real one,
    as a person starts it) has not begun one: no notice and no index, and its close does not wait out the rest."""
    app, seen = _start(home, monkeypatch, SETTLE)
    try:
        for _ in range(3):      # the start's burst of reads, all answered without the indexes
            assert _reads(app.services.state)[0]
    finally:
        app.close()
    assert [event for event in seen if isinstance(event, ev.Notice)] == []
    assert _missing(home) == ALL
