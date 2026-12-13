"""The cron execution ledger: `<home>/cron/executions.db` on `main`'s schema, unchanged.

An occurrence of a job is `(job_id, scheduled instant)`. It has at most one row, and that row is
the only place "this occurrence is taken" is recorded (formal/cron_occurrence). Its life:

    (none) --claim--> claimed --start--> running --finish--> completed | failed
    (none) --miss---> missed                     \\--settle--> unknown (holder dead or silent)
    claimed --reclaim (new id)--> claimed        claimed|running --cancel--> cancelled
    claimed --abandon--> missed (holder died before starting, past the grace)
    unknown --finish (same id)--> completed | failed

Every arrow is one `BEGIN IMMEDIATE` compare-and-set: it names the row id and the status it
expects, and reports whether it matched. A reclaim gives the row a new id, so the old holder's
`start` matches nothing; a `running` row is never run again, only settled `unknown`. A manual run
is a row with no scheduled instant. The table has no unique index on an occurrence (`main` must
keep opening the file), so `claim` checks and inserts inside one transaction.

The records and operations are the cron lead's (`hermes.cron.ledger` re-exports the records; the
SQL was specified by its interim ledger); the file is opened through `db.Database`, so an
executions file an older `main` wrote gets the columns `main` added later, as steps.
"""

import contextlib
import enum
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path
from typing import NewType

from hermes.core import clock
from hermes.core.clock import Instant
from hermes.core.ids import JobId
from hermes.core.units import Millis
from hermes.store.db import Database
from hermes.store.migrate import Plan, Step


class Status(enum.StrEnum):
    CLAIMED = "claimed"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    UNKNOWN = "unknown"
    CANCELLED = "cancelled"
    MISSED = "missed"


OPEN = frozenset({Status.CLAIMED, Status.RUNNING})
TERMINAL = frozenset(Status) - OPEN
# from-status -> statuses one write may move it to (None: the row does not exist yet)
TRANSITIONS: dict[Status | None, frozenset[Status]] = {
    None: frozenset({Status.CLAIMED, Status.MISSED}),
    Status.CLAIMED: frozenset({Status.CLAIMED, Status.RUNNING, Status.CANCELLED, Status.MISSED}),
    Status.RUNNING: frozenset({Status.COMPLETED, Status.FAILED, Status.UNKNOWN, Status.CANCELLED}),
    Status.UNKNOWN: frozenset({Status.COMPLETED, Status.FAILED}),
}


class Source(enum.StrEnum):
    """`executions.source` as `main` writes it."""

    TICK = "builtin"
    MANUAL = "direct"
    SCHEDULER = "scheduler"   # rows the scheduler books itself (missed)
    RETRY = "retry"           # a silent re-run of a run that never reached the model: spends no `repeat`


class Delivery(enum.StrEnum):
    """`executions.delivery_outcome` as `main` writes it."""

    DELIVERED = "delivered"
    FAILED = "failed"
    QUEUED = "queued"
    NOT_CONFIGURED = "not_configured"
    SUPPRESSED = "suppressed"
    SUPPRESSED_ACKED = "suppressed_acked"   # a failure notice withheld: the user was told, or acknowledged it


@dataclass(frozen=True, slots=True)
class Owner:
    """The process holding a row: `main`'s per-process id, pid and start time (clock ticks)."""

    process_id: str
    pid: int
    started: int | None


@dataclass(frozen=True, slots=True)
class Execution:
    id: str
    job_id: JobId
    source: str
    owner: Owner
    status: Status
    claimed_at: Instant
    started_at: Instant | None
    finished_at: Instant | None
    error: str | None
    delivery: str | None
    scheduled: Instant | None
    progress_at: Instant | None

    @property
    def heard(self) -> Instant:
        """When the holder last showed it was alive."""
        return self.progress_at or self.started_at or self.claimed_at


@dataclass(frozen=True, slots=True)
class Claimed:
    execution: Execution


@dataclass(frozen=True, slots=True)
class Taken:
    """Someone else holds or already settled the occurrence."""

    execution: Execution


Lapsed = Callable[[Execution, Instant], bool]

MAX_ERROR = 2000
KEEP_TERMINAL = 1000  # settled rows kept per file, as `main` prunes
BUSY_MS = Millis(30_000)
_COLUMNS = ("id, job_id, source, process_id, pid, process_started_at, status, claimed_at, started_at, "
            "finished_at, error, delivery_outcome, scheduled_instant, progress_at")
_RAN = ("claimed", "running", "completed", "failed", "unknown")  # what `repeat: N` counts


def instant_text(at: Instant) -> str:
    """`scheduled_instant` (and every other time here) as `main` stores it: UTC isoformat, `+00:00`."""
    return at.at(UTC).isoformat()


def _when(value: object) -> Instant | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return clock.parse_instant(value, UTC)
    except ValueError:
        return None


def _execution(r: tuple) -> Execution:
    try:
        status = Status(r[6])
    except ValueError:
        status = Status.UNKNOWN
    return Execution(id=r[0], job_id=JobId(r[1]), source=r[2], owner=Owner(r[3], int(r[4] or 0), r[5]), status=status,
                     claimed_at=_when(r[7]) or Instant(0.0), started_at=_when(r[8]), finished_at=_when(r[9]),
                     error=r[10], delivery=r[11], scheduled=_when(r[12]), progress_at=_when(r[13]))


# --- the file ------------------------------------------------------------------------------------

# Columns `main` added to the table after its first release, in the order it added them, and the
# index that reads one of them.
_LATER = (("delivery_outcome", "TEXT"), ("scheduled_instant", "TEXT"), ("progress_at", "TEXT"))
_OCCURRENCE_INDEX = ("CREATE INDEX idx_executions_occurrence ON executions(job_id, scheduled_instant) "
                     "WHERE status='completed'")


def _have(conn: sqlite3.Connection) -> set[str]:
    return {row[1] for row in conn.execute("PRAGMA table_info(executions)")}


def _columns_due(conn: sqlite3.Connection) -> bool:
    return any(name not in _have(conn) for name, _ in _LATER)


def _add_columns(conn: sqlite3.Connection) -> None:
    for name, kind in _LATER:
        if name not in _have(conn):
            conn.execute(f"ALTER TABLE executions ADD COLUMN {name} {kind}")


def _index_due(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'idx_executions_occurrence'").fetchone() is None


def _table_due(conn: sqlite3.Connection) -> bool:
    """A file `main` made for its incidents alone (they can precede the first execution) has no
    `executions` table yet."""
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='executions'").fetchone() is None


def _create_table(conn: sqlite3.Connection) -> None:
    text = (Path(__file__).parent / "schema" / "cron_executions.sql").read_text(encoding="utf-8")
    ddl = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--"))
    for statement in (part.strip() for part in ddl.split(";")):
        if statement:
            conn.execute(statement)


_PLAN = Plan((Step("executions.table", _table_due, _create_table),
              Step("executions.columns", _columns_due, _add_columns),
              Step("executions.occurrence_index", _index_due, lambda c: c.execute(_OCCURRENCE_INDEX))),
             lambda conn: None, 0, None)  # one table, `main`'s: the copy and the log line say what changed


def read_open_executions(home_path: Path) -> list[Execution]:
    """Inspect a peer agent's live attempts without starting it or migrating its ledger."""
    path = home_path / "cron" / "executions.db"
    if not path.is_file():
        return []
    with contextlib.closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as conn:
        if _table_due(conn):
            return []
        present = _have(conn)
        missing = {name for name, _ in _LATER if name not in present}
        columns = ", ".join("NULL" if name in missing else name for name in _COLUMNS.split(", "))
        return _open_rows(conn, columns)


def _open_rows(conn: sqlite3.Connection, columns: str = _COLUMNS) -> list[Execution]:
    return [_execution(row) for row in conn.execute(
        f"SELECT {columns} FROM executions WHERE status IN ('claimed','running')")]


def open_executions(home_path: Path) -> ExecutionLedger:
    """`<home>/cron/executions.db`, created on `main`'s schema when missing."""
    path = home_path / "cron" / "executions.db"
    return ExecutionLedger(Database.open(path, "cron_executions.sql", lambda conn: None, _PLAN, None,
                                         backup_dir=home_path / "backups" / "cron", busy_ms=BUSY_MS))


class ExecutionLedger:
    """cron's `Ledger` on the real file."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def close(self) -> None:
        self.db.close()

    def _update(self, sql: str, args: tuple[object, ...]) -> bool:
        return self.db.write(lambda c: c.execute(sql, args).rowcount == 1)

    @staticmethod
    def _get(c: sqlite3.Connection, execution_id: str) -> Execution:
        return _execution(c.execute(f"SELECT {_COLUMNS} FROM executions WHERE id=?", (execution_id,)).fetchone())

    def claim(self, job_id: JobId, scheduled: Instant | None, source: str, owner: Owner, now: Instant,
              lapsed: Lapsed, limit: int | None = None) -> Claimed | Taken:
        """Take the occurrence: insert a `claimed` row unless a row exists for it or for a later
        occurrence of the job, or the job already has *limit* runs; a `claimed` row whose holder
        *lapsed* is reclaimed under a new id."""
        return self.db.write(lambda c: self._claim(c, job_id, scheduled, source, owner, now, lapsed, limit))

    def _claim(self, c: sqlite3.Connection, job_id: JobId, scheduled: Instant | None, source: str, owner: Owner,
               now: Instant, lapsed: Lapsed, limit: int | None) -> Claimed | Taken:
        new_id, stamp = uuid.uuid4().hex, instant_text(now)
        if scheduled is not None:
            booked = [(at, row_id, status if kind != Source.RETRY else "") for row_id, raw, status, kind in c.execute(
                "SELECT id, scheduled_instant, status, source FROM executions WHERE job_id=? AND scheduled_instant IS "
                "NOT NULL", (job_id,)) if (at := _when(raw)) is not None]
            same = [row_id for at, row_id, _ in booked if at == scheduled]
            if same:
                held = self._get(c, same[-1])
                if held.status is not Status.CLAIMED or not lapsed(held, now):
                    return Taken(held)
                c.execute("UPDATE executions SET id=?, source=?, process_id=?, pid=?, process_started_at=?, "
                          "claimed_at=?, progress_at=? WHERE id=? AND status='claimed'",
                          (new_id, source, owner.process_id, owner.pid, owner.started, stamp, stamp, held.id))
                return Claimed(self._get(c, new_id))
            # Booked occurrences only move forward: one at or after this one means another process
            # overtook this plan. `repeat: N` is a ceiling on runs, unknown outcomes included.
            ahead = [(at, row_id) for at, row_id, _ in booked if at >= scheduled]
            ran = sum(1 for _, _, status in booked if status in _RAN)
            if ahead or (limit is not None and ran >= limit):
                return Taken(self._get(c, max(ahead or [(at, i) for at, i, _ in booked])[1]))
        c.execute("INSERT INTO executions (id, job_id, source, process_id, pid, process_started_at, status, "
                  "claimed_at, scheduled_instant, progress_at) VALUES (?, ?, ?, ?, ?, ?, 'claimed', ?, ?, ?)",
                  (new_id, job_id, source, owner.process_id, owner.pid, owner.started, stamp,
                   None if scheduled is None else instant_text(scheduled), stamp))
        return Claimed(self._get(c, new_id))

    def start(self, execution_id: str, now: Instant) -> bool:
        return self._update("UPDATE executions SET status='running', started_at=?, progress_at=? "
                            "WHERE id=? AND status='claimed'", (instant_text(now), instant_text(now), execution_id))

    def beat(self, execution_id: str, now: Instant) -> bool:
        """Renew the holder's lease; False once the row is no longer this holder's to run."""
        return self._update("UPDATE executions SET progress_at=? WHERE id=? AND status IN ('claimed','running')",
                            (instant_text(now), execution_id))

    def finish(self, execution_id: str, status: Status, error: str | None, delivery: str | None,
               now: Instant) -> bool:
        if status not in (Status.COMPLETED, Status.FAILED):
            raise ValueError(f"finish to {status}")
        done = self._update("UPDATE executions SET status=?, finished_at=?, error=?, delivery_outcome=? "
                            "WHERE id=? AND status IN ('running','unknown')",
                            (status.value, instant_text(now), (error or None) and error[:MAX_ERROR], delivery,
                             execution_id))
        if done:
            self.prune()
        return done

    def miss(self, job_id: JobId, scheduled: Instant, reason: str, owner: Owner, now: Instant) -> bool:
        when, stamp = instant_text(scheduled), instant_text(now)

        def book(c: sqlite3.Connection) -> bool:
            if c.execute("SELECT 1 FROM executions WHERE job_id=? AND scheduled_instant=?", (job_id, when)).fetchone():
                return False
            c.execute("INSERT INTO executions (id, job_id, source, process_id, pid, process_started_at, status, "
                      "claimed_at, finished_at, error, scheduled_instant) "
                      "VALUES (?, ?, ?, ?, ?, ?, 'missed', ?, ?, ?, ?)",
                      (uuid.uuid4().hex, job_id, Source.SCHEDULER.value, owner.process_id, owner.pid, owner.started,
                       stamp, stamp, reason[:MAX_ERROR], when))
            return True
        return self.db.write(book)

    def settle(self, execution: Execution, reason: str, now: Instant) -> bool:
        """`running` -> `unknown`, only if the row is still as *execution* saw it."""
        seen = None if execution.progress_at is None else instant_text(execution.progress_at)
        return self._update("UPDATE executions SET status='unknown', finished_at=?, error=? "
                            "WHERE id=? AND status='running' AND progress_at IS ?",
                            (instant_text(now), reason[:MAX_ERROR], execution.id, seen))

    def abandon(self, execution: Execution, reason: str, now: Instant) -> bool:
        """`claimed` -> `missed`, only if the row is still as *execution* saw it."""
        seen = None if execution.progress_at is None else instant_text(execution.progress_at)
        return self._update("UPDATE executions SET status='missed', finished_at=?, error=? "
                            "WHERE id=? AND status='claimed' AND progress_at IS ?",
                            (instant_text(now), reason[:MAX_ERROR], execution.id, seen))

    def cancel(self, execution_id: str, reason: str, now: Instant) -> bool:
        return self._update("UPDATE executions SET status='cancelled', finished_at=?, error=? "
                            "WHERE id=? AND status IN ('claimed','running')",
                            (instant_text(now), reason[:MAX_ERROR], execution_id))

    def set_delivery(self, execution_id: str, expected: str | None, outcome: str) -> bool:
        return self._update("UPDATE executions SET delivery_outcome=? WHERE id=? AND delivery_outcome IS ?",
                            (outcome, execution_id, expected))

    def prune(self, keep: int = KEEP_TERMINAL) -> int:
        """Settled rows beyond the newest *keep* go; open rows always stay."""
        marks = ", ".join(f"'{s.value}'" for s in TERMINAL)
        return self.db.write(lambda c: c.execute(
            f"DELETE FROM executions WHERE status IN ({marks}) AND id NOT IN (SELECT id FROM executions WHERE "
            f"status IN ({marks}) ORDER BY claimed_at DESC, id DESC LIMIT ?)", (keep,)).rowcount)

    # --- reads --------------------------------------------------------------------------------------

    def last_scheduled(self, job_id: JobId) -> Instant | None:
        """The latest scheduled instant booked for the job, any status."""
        rows = self.db.read(lambda c: c.execute(
            "SELECT scheduled_instant FROM executions WHERE job_id=? AND scheduled_instant IS NOT NULL",
            (job_id,)).fetchall())
        found = [w for (raw,) in rows if (w := _when(raw)) is not None]
        return max(found) if found else None

    def open_rows(self) -> list[Execution]:
        return self.db.read(_open_rows)

    def get(self, execution_id: str) -> Execution | None:
        row = self.db.read(lambda c: c.execute(f"SELECT {_COLUMNS} FROM executions WHERE id=?",
                                               (execution_id,)).fetchone())
        return None if row is None else _execution(row)

    def history(self, job_id: JobId | None = None, limit: int = 20) -> list[Execution]:
        where, args = ("WHERE job_id=?", (job_id,)) if job_id else ("", ())
        return self.db.read(lambda c: [_execution(r) for r in c.execute(
            f"SELECT {_COLUMNS} FROM executions {where} ORDER BY claimed_at DESC, id DESC LIMIT ?",
            (*args, max(1, limit)))])

    def runs(self, job_id: JobId) -> int:
        """Scheduled occurrences of the job that ran or may have: what `repeat: N` counts."""
        marks = ",".join("?" * len(_RAN))
        return self.db.read(lambda c: c.execute(
            "SELECT COUNT(*) FROM executions WHERE job_id=? AND scheduled_instant IS NOT NULL AND source != 'retry' "
            f"AND status IN ({marks})", (job_id, *_RAN)).fetchone()[0])


# --- the delivery queue: `<home>/cron/deliveries.db` ----------------------------------------------
#
# A cron run outside the gateway hands its final send to a gateway through this queue. A gateway
# takes each row at most once; a row whose taker died is fenced `unknown` and never retried (losing
# a send is safer than sending twice). Settled rows keep only their outcome; past 1000 the oldest
# leave a tombstone, so a late `enqueue` of the same execution still learns how it ended.

class DeliveryStatus(enum.StrEnum):
    PENDING = "pending"
    DELIVERING = "delivering"
    DELIVERED = "delivered"
    FAILED = "failed"
    UNKNOWN = "unknown"
    SUPPRESSED = "suppressed"


SETTLED = frozenset({DeliveryStatus.DELIVERED, DeliveryStatus.FAILED, DeliveryStatus.UNKNOWN,
                     DeliveryStatus.SUPPRESSED})
_SETTLED_SQL = "('delivered','failed','unknown','suppressed')"
_OLDEST = "julianday(finished_at), finished_at, julianday(created_at), created_at, execution_id"


@dataclass(frozen=True, slots=True)
class QueuedDelivery:
    """A pending or in-flight send. Only live rows have a payload."""

    execution_id: str
    status: DeliveryStatus
    job_json: str
    content: str
    for_failure: bool
    owner: Owner | None
    created_at: str


@dataclass(frozen=True, slots=True)
class DeliveryTombstone:
    """What pruning keeps so a duplicate send still learns how the first ended."""

    execution_id: str
    status: DeliveryStatus
    finished_at: str | None


@dataclass(frozen=True, slots=True)
class DeliveryReceipt(DeliveryTombstone):
    created_at: str
    error: str | None


type DeliveryRecord = QueuedDelivery | DeliveryTombstone


def _live_delivery(r: tuple) -> QueuedDelivery:
    owner = Owner(r[5], int(r[6] or 0), r[7]) if r[5] else None
    return QueuedDelivery(r[0], DeliveryStatus(r[4]), r[1], r[2], bool(r[3]), owner, r[8])


_DELIVERY_COLUMNS = ("execution_id, job_json, content, for_failure, status, owner_process_id, owner_pid, "
                     "owner_started_at, created_at, finished_at, error")


def _without_suppressed_due(conn: sqlite3.Connection) -> bool:
    rows = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name IN "
                        "('deliveries', 'delivery_tombstones')").fetchall()
    return any("'suppressed'" not in sql for (sql,) in rows)


def _allow_suppressed(conn: sqlite3.Connection) -> None:
    """Files from before the `suppressed` outcome: the status check is widened by a rebuild."""
    for table in ("deliveries", "delivery_tombstones"):
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
        if row and "'suppressed'" not in row[0]:
            conn.execute(f"ALTER TABLE {table} RENAME TO {table}_old")
            conn.execute(row[0].replace("'unknown'", "'unknown','suppressed'"))
            conn.execute(f"INSERT INTO {table} SELECT * FROM {table}_old")
            conn.execute(f"DROP TABLE {table}_old")


def _queue_tables_due(conn: sqlite3.Connection) -> bool:
    present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    return not {"deliveries", "delivery_tombstones"} <= present


def _create_queue_tables(conn: sqlite3.Connection) -> None:
    from hermes.store.db import statements

    present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for statement in statements((Path(__file__).parent / "schema" / "cron_deliveries.sql").read_text("utf-8")):
        if statement.split()[2] not in present:
            conn.execute(statement)


_QUEUE_PLAN = Plan((Step("deliveries.suppressed", _without_suppressed_due, _allow_suppressed),
                    Step("deliveries.tables", _queue_tables_due, _create_queue_tables),
                    Step("deliveries.for_failure", lambda c: "for_failure" not in {
                        r[1] for r in c.execute("PRAGMA table_info(deliveries)")}, lambda c: c.execute(
                        "ALTER TABLE deliveries ADD COLUMN for_failure INTEGER NOT NULL DEFAULT 0"))),
                   lambda conn: None, 0, None)


def open_deliveries(home_path: Path) -> DeliveryQueue:
    """`<home>/cron/deliveries.db`, created on `main`'s schema when missing (owner-only, as `main`)."""
    path = home_path / "cron" / "deliveries.db"
    queue = DeliveryQueue(Database.open(path, "cron_deliveries.sql", lambda conn: None, _QUEUE_PLAN, None,
                                        backup_dir=home_path / "backups" / "cron", busy_ms=BUSY_MS))
    with contextlib.suppress(OSError):
        path.chmod(0o600)
    return queue


class DeliveryQueue:
    def __init__(self, db: Database) -> None:
        self.db = db

    def close(self) -> None:
        self.db.close()

    def enqueue(self, execution_id: str, job_json: str, content: str, *, for_failure: bool,
                now: Instant) -> DeliveryRecord:
        """Queue one send, once per execution: a second call returns the first row (or its tombstone)."""
        def put(c: sqlite3.Connection) -> DeliveryRecord:
            known = self._get(c, execution_id)
            if known is not None:
                return known
            c.execute("INSERT OR IGNORE INTO deliveries (execution_id, job_json, content, for_failure, status, "
                      "created_at) VALUES (?, ?, ?, ?, 'pending', ?)",
                      (execution_id, job_json, content, int(for_failure), instant_text(now)))
            got = self._get(c, execution_id)
            assert got is not None
            return got
        return self.db.write(put)

    @staticmethod
    def _get(c: sqlite3.Connection, execution_id: str) -> DeliveryRecord | None:
        row = c.execute(f"SELECT {_DELIVERY_COLUMNS} FROM deliveries WHERE execution_id=?", (execution_id,)).fetchone()
        if row is not None:
            status = DeliveryStatus(row[4])
            if status in SETTLED:
                return DeliveryReceipt(row[0], status, row[9], row[8], row[10])
            return _live_delivery(row)
        stone = c.execute("SELECT terminal_status, finished_at FROM delivery_tombstones WHERE execution_id=?",
                          (execution_id,)).fetchone()
        return None if stone is None else DeliveryTombstone(execution_id, DeliveryStatus(stone[0]), stone[1])

    def get(self, execution_id: str) -> DeliveryRecord | None:
        return self.db.read(lambda c: self._get(c, execution_id))

    def take(self, owner: Owner, execution_id: str | None = None) -> QueuedDelivery | None:
        """The oldest pending send (or *execution_id*'s), now `delivering` under *owner*; None when
        there is none or another taker won it."""
        def claim(c: sqlite3.Connection) -> QueuedDelivery | None:
            row = c.execute("SELECT execution_id FROM deliveries WHERE status='pending' AND (? IS NULL OR "
                            "execution_id=?) ORDER BY julianday(created_at), created_at, execution_id LIMIT 1",
                            (execution_id, execution_id)).fetchone()
            if row is None or c.execute(
                    "UPDATE deliveries SET status='delivering', owner_process_id=?, owner_pid=?, owner_started_at=? "
                    "WHERE execution_id=? AND status='pending'",
                    (owner.process_id, owner.pid, owner.started, row[0])).rowcount != 1:
                return None
            taken = self._get(c, row[0])
            assert isinstance(taken, QueuedDelivery)
            return taken
        return self.db.write(claim)

    def finish(self, execution_id: str, owner: Owner, *, error: str | None, suppressed: bool,
               now: Instant) -> bool:
        """The taker's outcome (*error* already redacted by the caller); False when the row is no
        longer this taker's."""
        status = DeliveryStatus.FAILED if error else DeliveryStatus.SUPPRESSED if suppressed else \
            DeliveryStatus.DELIVERED
        return self._settle("UPDATE deliveries SET status=?, finished_at=?, error=? WHERE execution_id=? AND "
                            "status='delivering' AND owner_process_id=? AND owner_pid=?",
                            (status.value, instant_text(now), error, execution_id, owner.process_id, owner.pid))

    def fence(self, execution_id: str, error: str, now: Instant) -> bool:
        """A send whose taker is gone, or whose waiter gave up mid-send: `unknown`, never retried."""
        return self._settle("UPDATE deliveries SET status='unknown', finished_at=?, error=? WHERE execution_id=? "
                            "AND status='delivering'", (instant_text(now), error, execution_id))

    def delivering(self) -> list[QueuedDelivery]:
        """Rows being sent: the caller fences those whose taker is no longer alive."""
        return self.db.read(lambda c: [_live_delivery(r) for r in c.execute(
            f"SELECT {_DELIVERY_COLUMNS} FROM deliveries WHERE status='delivering'")])

    def _settle(self, sql: str, args: tuple[object, ...]) -> bool:
        def run(c: sqlite3.Connection) -> bool:
            done = c.execute(sql, args).rowcount == 1
            _prune_deliveries(c)
            return done
        return self.db.write(run)


def _prune_deliveries(c: sqlite3.Connection, keep: int = KEEP_TERMINAL) -> None:
    c.execute(f"UPDATE deliveries SET job_json='{{}}', content='' WHERE status IN {_SETTLED_SQL} "
              "AND (job_json != '{}' OR content != '')")
    excess = c.execute(f"SELECT COUNT(*) FROM deliveries WHERE status IN {_SETTLED_SQL}").fetchone()[0] - keep
    if excess > 0:
        c.execute("INSERT OR IGNORE INTO delivery_tombstones (execution_id, terminal_status, finished_at) SELECT "
                  f"execution_id, status, finished_at FROM deliveries WHERE status IN {_SETTLED_SQL} ORDER BY "
                  f"{_OLDEST} LIMIT ?", (excess,))
        c.execute(f"DELETE FROM deliveries WHERE execution_id IN (SELECT execution_id FROM deliveries WHERE status IN "
                  f"{_SETTLED_SQL} ORDER BY {_OLDEST} LIMIT ?)", (excess,))


# --- failure incidents: `cron_incidents` in the same file, on `main`'s DDL ---------------------------------

INCIDENTS_DDL = (
    "CREATE TABLE IF NOT EXISTS cron_incidents (id TEXT PRIMARY KEY, job_id TEXT NOT NULL, error_sig TEXT NOT NULL, "
    "state TEXT NOT NULL, failure_type TEXT NOT NULL DEFAULT 'unknown', first_seen_at TEXT NOT NULL, "
    "last_seen_at TEXT NOT NULL, acked_at TEXT, alerted_at TEXT, closed_at TEXT, error TEXT NOT NULL, "
    "output_file TEXT)",
    "CREATE INDEX IF NOT EXISTS idx_cron_incidents_job ON cron_incidents(job_id)",
    "CREATE INDEX IF NOT EXISTS idx_cron_incidents_state ON cron_incidents(state)",
)
DELIVERY_FAILED = "delivery_failed"   # a refused send: resolved by a clean send, never by a good run
IncidentId = NewType("IncidentId", str)
"""`<first 6 of the job id>_<signature>`, as `main` mints it."""


class IncidentState(enum.StrEnum):
    """`main`'s states: a failure is `detected`, `alerted` once its notice left, `resolved` by a good
    run (a repeat re-opens it), `closed` when the user acknowledged it (silent for good)."""

    DETECTED = "detected"
    ALERTED = "alerted"
    RESOLVED = "resolved"
    CLOSED = "closed"


@dataclass(frozen=True, slots=True)
class Incident:
    id: IncidentId
    job_id: JobId
    signature: str
    state: IncidentState
    failure_type: str
    first_seen: Instant
    last_seen: Instant
    alerted: Instant | None
    closed: Instant | None
    error: str
    output_file: str = ""     # the run document the failure left ("" when none)


_INCIDENT_COLUMNS = ("id, job_id, error_sig, state, failure_type, first_seen_at, last_seen_at, alerted_at, closed_at, "
                     "error, output_file")


def _incident(row: tuple) -> Incident:
    def at(value: object) -> Instant | None:
        try:
            return clock.parse_instant(value, UTC) if isinstance(value, str) and value else None
        except ValueError:
            return None

    state = row[3] if row[3] in IncidentState._value2member_map_ else IncidentState.DETECTED
    return Incident(IncidentId(row[0]), JobId(row[1]), row[2], IncidentState(state), row[4], at(row[5]) or Instant(0.0),
                    at(row[6]) or Instant(0.0), at(row[7]), at(row[8]), row[9], row[10] or "")


class Incidents:
    """One job's failures grouped by signature, so a job failing the same way pings once. The table is
    created with the first incident, as `main` does (a home that never failed has none)."""

    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _ensure(c: sqlite3.Connection) -> None:
        for statement in INCIDENTS_DDL:
            c.execute(statement)

    def record(self, key: IncidentId, job: JobId, signature: str, error: str, failure_type: str, now: Instant,
               output_file: str | None) -> Incident:
        """Open the incident (`detected`) or refresh it; a `resolved` one re-opens as `detected`."""
        stamp = instant_text(now)

        def write(c: sqlite3.Connection) -> Incident:
            self._ensure(c)
            c.execute(
                "INSERT INTO cron_incidents (id, job_id, error_sig, state, failure_type, first_seen_at, last_seen_at, "
                "error, output_file) VALUES (?, ?, ?, 'detected', ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "last_seen_at=excluded.last_seen_at, error=excluded.error, failure_type=excluded.failure_type, "
                "output_file=excluded.output_file, "
                "alerted_at=CASE WHEN state='resolved' THEN NULL ELSE alerted_at END, "
                "closed_at=CASE WHEN state='resolved' THEN NULL ELSE closed_at END, "
                "state=CASE WHEN state='resolved' THEN 'detected' ELSE state END",
                (key, job, signature, failure_type, stamp, stamp, error, output_file))
            return _incident(c.execute(f"SELECT {_INCIDENT_COLUMNS} FROM cron_incidents WHERE id=?",
                                       (key,)).fetchone())

        return self.db.write(write)

    def alerted(self, key: IncidentId, now: Instant) -> bool:
        """The notice left: `alerted`, stamped now (restarting the reminder window). Never a closed one."""
        def write(c: sqlite3.Connection) -> bool:
            self._ensure(c)
            return c.execute("UPDATE cron_incidents SET state='alerted', alerted_at=? WHERE id=? AND state != 'closed'",
                             (instant_text(now), key)).rowcount == 1

        return self.db.write(write)

    def ack(self, key: IncidentId, now: Instant) -> bool:
        """The user acknowledged it: `closed`, and that signature stays silent."""
        def write(c: sqlite3.Connection) -> bool:
            self._ensure(c)
            stamp = instant_text(now)
            return c.execute("UPDATE cron_incidents SET state='closed', closed_at=?, acked_at=? "
                             "WHERE id=? AND state != 'closed'", (stamp, stamp, key)).rowcount == 1

        return self.db.write(write)

    def resolve(self, job: JobId, now: Instant, *, delivery: bool = False) -> int:
        """A good run resolves the job's open incidents (a clean send, with *delivery*, its send ones)."""
        def write(c: sqlite3.Connection) -> int:
            self._ensure(c)
            kind = "failure_type = ?" if delivery else "failure_type != ?"
            sql = ("UPDATE cron_incidents SET state='resolved', closed_at=? WHERE job_id=? "
                   f"AND state IN ('detected', 'alerted') AND {kind}")
            return c.execute(sql, (instant_text(now), job, DELIVERY_FAILED)).rowcount

        return self.db.write(write)

    def find(self, job: JobId | None = None, state: IncidentState | None = None) -> list[Incident]:
        def read(c: sqlite3.Connection) -> list[Incident]:
            if c.execute("SELECT 1 FROM sqlite_master WHERE name='cron_incidents'").fetchone() is None:
                return []
            where = [*(["job_id=?"] if job else []), *(["state=?"] if state else [])]
            clause = f" WHERE {' AND '.join(where)}" if where else ""
            args = tuple(x for x in (job, state.value if state else None) if x)
            return [_incident(r) for r in c.execute(
                f"SELECT {_INCIDENT_COLUMNS} FROM cron_incidents{clause} ORDER BY last_seen_at DESC", args)]

        return self.db.read(read)
