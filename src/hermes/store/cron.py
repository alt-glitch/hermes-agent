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
from __future__ import annotations

import enum
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from pathlib import Path

from hermes.core import clock
from hermes.core.clock import Instant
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


class Delivery(enum.StrEnum):
    """`executions.delivery_outcome` as `main` writes it."""

    DELIVERED = "delivered"
    FAILED = "failed"
    QUEUED = "queued"
    NOT_CONFIGURED = "not_configured"
    SUPPRESSED = "suppressed"


@dataclass(frozen=True, slots=True)
class Owner:
    """The process holding a row: `main`'s per-process id, pid and start time (clock ticks)."""

    process_id: str
    pid: int
    started: int | None


@dataclass(frozen=True, slots=True)
class Execution:
    id: str
    job_id: str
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
BUSY_MS = 30_000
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
    return Execution(id=r[0], job_id=r[1], source=r[2], owner=Owner(r[3], int(r[4] or 0), r[5]), status=status,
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


_PLAN = Plan((Step("executions.columns", _columns_due, _add_columns),
              Step("executions.occurrence_index", _index_due, lambda c: c.execute(_OCCURRENCE_INDEX))),
             lambda conn: None, 0, None)  # one table, `main`'s: the copy and the log line say what changed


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

    def claim(self, job_id: str, scheduled: Instant | None, source: str, owner: Owner, now: Instant,
              lapsed: Lapsed, limit: int | None = None) -> Claimed | Taken:
        """Take the occurrence: insert a `claimed` row unless a row exists for it or for a later
        occurrence of the job, or the job already has *limit* runs; a `claimed` row whose holder
        *lapsed* is reclaimed under a new id."""
        return self.db.write(lambda c: self._claim(c, job_id, scheduled, source, owner, now, lapsed, limit))

    def _claim(self, c: sqlite3.Connection, job_id: str, scheduled: Instant | None, source: str, owner: Owner,
               now: Instant, lapsed: Lapsed, limit: int | None) -> Claimed | Taken:
        new_id, stamp = uuid.uuid4().hex, instant_text(now)
        if scheduled is not None:
            booked = [(at, row_id, status) for row_id, raw, status in c.execute(
                "SELECT id, scheduled_instant, status FROM executions WHERE job_id=? AND scheduled_instant IS NOT "
                "NULL", (job_id,)) if (at := _when(raw)) is not None]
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

    def miss(self, job_id: str, scheduled: Instant, reason: str, owner: Owner, now: Instant) -> bool:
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

    def last_scheduled(self, job_id: str) -> Instant | None:
        """The latest scheduled instant booked for the job, any status."""
        rows = self.db.read(lambda c: c.execute(
            "SELECT scheduled_instant FROM executions WHERE job_id=? AND scheduled_instant IS NOT NULL",
            (job_id,)).fetchall())
        found = [w for (raw,) in rows if (w := _when(raw)) is not None]
        return max(found) if found else None

    def open_rows(self) -> list[Execution]:
        return self.db.read(lambda c: [_execution(r) for r in c.execute(
            f"SELECT {_COLUMNS} FROM executions WHERE status IN ('claimed','running')")])

    def get(self, execution_id: str) -> Execution | None:
        row = self.db.read(lambda c: c.execute(f"SELECT {_COLUMNS} FROM executions WHERE id=?",
                                               (execution_id,)).fetchone())
        return None if row is None else _execution(row)

    def history(self, job_id: str | None = None, limit: int = 20) -> list[Execution]:
        where, args = ("WHERE job_id=?", (job_id,)) if job_id else ("", ())
        return self.db.read(lambda c: [_execution(r) for r in c.execute(
            f"SELECT {_COLUMNS} FROM executions {where} ORDER BY claimed_at DESC, id DESC LIMIT ?",
            (*args, max(1, limit)))])

    def runs(self, job_id: str) -> int:
        """Scheduled occurrences of the job that ran or may have: what `repeat: N` counts."""
        marks = ",".join("?" * len(_RAN))
        return self.db.read(lambda c: c.execute(
            "SELECT COUNT(*) FROM executions WHERE job_id=? AND scheduled_instant IS NOT NULL AND status IN "
            f"({marks})", (job_id, *_RAN)).fetchone()[0])
