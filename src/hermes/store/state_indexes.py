"""This build's own indexes on `state.db`, built beside a running server instead of while the file opens.

All are additions to `main`'s schema on `main`'s own columns (`notes/plans/core.md` "R4 item 4"): `main` ignores
them and keeps them through its writes. A file this build creates has them from the start (`add`). A file `main` or an
earlier build wrote gets them from `IndexBuild`, owned by one long-lived server (`hermes.rpc.assembly`), because
building them reads every message: 82 s on a 5.4 GB home under load (the scale fixture), and SQLite builds an index
in one write transaction. Opening the file therefore never builds them, so a start, a command or a sign-in is never
held up by them, and every reader answers without them, more slowly (`hermes.store.queries._freshest_first`,
`hermes.store.catalog._newest_shown`).

While a build runs no other connection can write the file. The build therefore runs only while its server has no
turn running or waiting, and gives way to every writer, in any process: a build holds `<state.db>.build.lock`, and a
`Database.write` that finds it held holds `<state.db>.build-wanted.lock` for the length of its write
(`hermes.store.db`); the build's progress handler sees that, interrupts the statement (SQLite rolls it back) and
starts again once the file and the server have been quiet for a moment. A turn arrives through such a write (its
admission). One process builds a file at a time (the build lock is never waited for: another server already
building it is left to it). A Hermes that does not know these locks (`main`) waits for the build within its own
busy budget, as for any writer.

A build begins only once its server has served for `SETTLE`. SQLite keeps nothing of an index build it rolls back, so
a server that stops mid-build throws the whole scan away, and every terminal UI start (and each `-q` run) is its own
short-lived server: on the scale fixture such a server began the 5.4 GB scan 2.7 s after hello, slowed its own first
sidebar pages to 4.7 s and all 180 to 45.7 s (indexed: 0.4 s and 24 s) by competing for the disk, and left the file
with neither index at exit, so the next start scanned from zero again. After `SETTLE` the start's burst of reads is
over, and a one-shot run never begins a scan.
"""

import enum
import logging
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from hermes.core.fs import FileLock, LockTimeout
from hermes.core.owner import Background, Job, Stop
from hermes.core.proc import probe_held
from hermes.core.units import Seconds
from hermes.store.db import build_lock, wanted_lock
from hermes.store.state_upgrade import LEDGER

TIMESTAMP_INDEX = "hermes_messages_timestamp"
"""`messages(timestamp, session_id)`: a list reads conversations freshest first from it instead of computing every
conversation's activity (`hermes.store.queries._freshest_first`). `session_id` makes the read index-only: a page below
a cursor meets the older messages of every conversation already listed, and a table lookup per message made a cold
page 0.5 s on 975k messages (0.07 s with it)."""
UID_INDEX = "hermes_messages_session_uid"
"""`messages(session_id, message_uid, active, compacted, _compressed_summary)`: where history shows a message (its
first row) and whether any of its rows is shown, asked of each row of a page instead of grouping the whole
conversation (`hermes.store.catalog._SHOWN_ROW`). Keyed by session first, a page's lookups stay inside its own
conversation's part of the index, and the shown test reads no table row: scrolling the scale fixture's 3,597-row
chat back cold took 0.4-0.6 s with it, 1.0-1.3 s keyed by `message_uid` alone (random pages of a 975k-row index)."""
PINNED_INDEX = "hermes_sessions_pinned"
"""`sessions(id) WHERE pinned = 1`: the sidebar's first page finds the pinned conversations by their flag
(`hermes.store.queries._pinned`), which without it reads every session (12,011 on the scale fixture: 529 ms cold).
Partial, so it holds as many entries as there are pins, and building it reads `sessions` once, not `messages`."""
INDEXES: tuple[tuple[str, str], ...] = (
    (TIMESTAMP_INDEX, f"CREATE INDEX IF NOT EXISTS {TIMESTAMP_INDEX} ON messages(timestamp, session_id)"),
    (UID_INDEX, f"CREATE INDEX IF NOT EXISTS {UID_INDEX}"
                " ON messages(session_id, message_uid, active, compacted, _compressed_summary)"),
    (PINNED_INDEX, f"CREATE INDEX IF NOT EXISTS {PINNED_INDEX} ON sessions(id) WHERE pinned = 1"),
)
LEDGER_STEP = "hermes.indexes"   # the ledger row an index build writes (as the upgrade step that built them did)

TICK_OPS = 100_000               # SQLite VM instructions between two looks at the server (about 10 ms of a build)
REPORT_EVERY = Seconds(10.0)     # how often a running build says how long it has run
SETTLE = Seconds(60.0)           # how long a server serves before its build begins (see the module's last paragraph)
IDLE_LOOK = Seconds(1.0)         # how long the server must be quiet before a build (again)
QUIET_MOST = Seconds(60.0)       # the longest quiet asked for after giving way (it doubles each time: a burst of
                                 # writes does not restart the scan once per write)

log = logging.getLogger("hermes.store")


def add(conn: sqlite3.Connection) -> None:
    """Every index on a file being created (no rows yet: instant)."""
    for _name, statement in INDEXES:
        conn.execute(statement)


def missing(conn: sqlite3.Connection) -> tuple[str, ...]:
    """The indexes the file lacks, in build order."""
    names = tuple(name for name, _statement in INDEXES)
    marks = ", ".join("?" * len(names))
    sql = f"SELECT name FROM sqlite_master WHERE type = 'index' AND name IN ({marks})"
    found = {row[0] for row in conn.execute(sql, names)}
    return tuple(name for name in names if name not in found)


class Phase(enum.Enum):
    STARTED = "started"       # the first index's build began
    BUILDING = "building"     # still building (every `REPORT_EVERY`)
    PAUSED = "paused"         # gave way to the server's work; starts again when it is idle
    DONE = "done"             # every index is there
    FAILED = "failed"         # SQLite refused (a full disk, a damaged file): the readers keep working without


@dataclass(frozen=True, slots=True)
class IndexProgress:
    phase: Phase
    index: str                # the index being built (the last one, once done)
    step: int                 # 1-based, of `steps`
    steps: int
    elapsed: Seconds          # since the build began, pauses included
    detail: str = ""          # why it failed; how often it gave way


class IndexBuild:
    """The build of one file's missing indexes, owned by one server: `start` once it serves, `close` when it stops
    (the build is interrupted and joined).

    *busy*: whether the server has work a build would hold up (a turn running or waiting). *report*: each phase,
    from the build's thread. *settle*: how long after `start` the build begins (a server: `SETTLE`)."""

    def __init__(self, path: Path, *, busy: Callable[[], bool], report: Callable[[IndexProgress], None],
                 settle: Seconds) -> None:
        self.path = path
        self._settle = settle
        self._busy = busy
        self._report = report
        self._jobs = Background("state-indexes")
        self._stop = Stop()           # the job's own, once it runs
        self._wanted = wanted_lock(path)
        self._job: Job | None = None
        self._began: float | None = None   # when the first statement began
        self._gave_way = 0
        self._last_report = 0.0
        self._current = ("", 0, 0)

    def start(self) -> bool:
        """Begin building, once the server has served for *settle*, when the file lacks an index; False (nothing
        started) when it has them all, is not a file, or is not in WAL mode. Another process already building it is
        found once the build begins (it is left to that process)."""
        pending = self._pending()
        if not pending:
            return False
        self._job = self._jobs.thread(self.path.name, self._run, pending)
        return True

    def wait(self, timeout: Seconds | None = None) -> bool:
        """Whether the build ended (built, failed, closed, or nothing to build) within *timeout*."""
        return self._job is None or self._job.wait(timeout) is not None

    def close(self) -> None:
        """Interrupt a running build (SQLite rolls it back) and wait for it."""
        self._jobs.close(timeout=None)

    def _pending(self) -> tuple[str, ...]:
        if not self.path.is_file():
            return ()
        try:
            with closing(sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True, isolation_level=None)) as conn:
                pending = missing(conn)
                journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
        except sqlite3.Error as error:
            log.warning("%s: cannot read which indexes it has (%s); readers work without them", self.path, error)
            return ()
        if pending and str(journal).lower() != "wal":
            # Without WAL a long write takes the file whole once its pages spill, and every reader waits for it.
            log.info("%s: journal mode %s: its indexes are built only on a WAL file; readers work without them",
                     self.path, journal)
            return ()
        return pending

    def _run(self, stop: Stop, pending: tuple[str, ...]) -> None:
        self._stop = stop
        if stop.wait(self._settle):
            return    # the server stopped before it settled: nothing read, nothing to throw away
        try:
            with FileLock(build_lock(self.path), timeout=0):
                self._build(pending)
        except LockTimeout:
            log.info("%s: another Hermes process is building its indexes", self.path)

    def _build(self, pending: tuple[str, ...]) -> None:
        statements = dict(INDEXES)
        conn = sqlite3.connect(self.path, timeout=5, isolation_level=None, check_same_thread=False)
        try:
            conn.set_progress_handler(self._tick, TICK_OPS)
            for step, name in enumerate(pending, 1):
                self._current = (name, step, len(pending))
                if not self._until_built(conn, name, statements[name]):
                    return
            if self._began is not None:     # else another server built them while this one settled: nothing to say
                self._say(Phase.DONE)
        except sqlite3.Error as error:
            self._say(Phase.FAILED, str(error))
        finally:
            conn.close()

    def _until_built(self, conn: sqlite3.Connection, name: str, statement: str) -> bool:
        """Build one index, starting again after each time it gave way; False when the server stopped first. An index
        another server built since `start` looked is left as it is (asked once this build holds the file)."""
        while True:
            if self._busy() or probe_held(self._wanted):
                # Wait until the server is quiet for a moment: a writer that made the build give way gets the
                # file first, and a turn that is starting is not met by a build that started again.
                if self._stop.wait(IDLE_LOOK):
                    return False
                continue
            if self._stop.stopped:
                return False
            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as error:
                if error.sqlite_errorcode not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_INTERRUPT):
                    raise
                continue    # another writer holds the file: look again
            if name not in missing(conn):
                conn.execute("ROLLBACK")
                return True
            if self._began is None:
                self._began = time.monotonic()
                self._say(Phase.STARTED)
            try:
                conn.execute(statement)
                LEDGER.record(conn, LEDGER_STEP, time.strftime("%Y-%m-%dT%H:%M:%S%z") + " built beside a server")
                conn.execute("COMMIT")
                return True
            except sqlite3.OperationalError as error:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                if error.sqlite_errorcode != sqlite3.SQLITE_INTERRUPT:
                    raise
                if self._stop.stopped:
                    return False
                self._gave_way += 1
                self._say(Phase.PAUSED, f"gave way to a writer {self._gave_way} time(s)")
                if self._stop.wait(min(Seconds(IDLE_LOOK * 2 ** self._gave_way), QUIET_MOST)):
                    return False

    def _tick(self) -> int:
        """SQLite's progress handler: nonzero interrupts the statement. It never asks *busy*: that takes the
        server's session locks, and a thread holding one may be the writer waiting for this build's lock (a turn
        arrives through a write, which holds the wanted lock)."""
        if self._stop.stopped or probe_held(self._wanted):
            return 1
        now = time.monotonic()
        if now - self._last_report >= REPORT_EVERY:
            self._say(Phase.BUILDING)
        return 0

    def _say(self, phase: Phase, detail: str = "") -> None:
        name, step, steps = self._current
        self._last_report = time.monotonic()
        began = self._last_report if self._began is None else self._began
        progress = IndexProgress(phase, name, step, steps, Seconds(self._last_report - began), detail)
        log.info("%s: index %s (%d of %d) %s after %.0f s%s", self.path, name, step, steps, phase.value,
                 progress.elapsed, f": {detail}" if detail else "")
        self._report(progress)
