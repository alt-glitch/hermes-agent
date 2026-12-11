"""`Ledger` on `<home>/cron/executions.db`, `main`'s schema byte for byte (`contracts/db/cron__executions.db.sql`).

Interim: `hermes.store` takes this file over (plans/core.md, "Asked by cron"); the SQL below is the
specification of each operation. The schema has no unique index on an occurrence (and `main` must
keep opening the file), so `claim` is check-then-insert inside one `BEGIN IMMEDIATE` transaction:
SQLite admits one writer at a time, so two claimers of one occurrence are serialised and the second
sees the first one's row.
"""
from __future__ import annotations

import sqlite3
import threading
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC
from pathlib import Path
from typing import TypeVar

from hermes.core import clock
from hermes.core.clock import Instant
from hermes.cron.ledger import (
    Claimed,
    Execution,
    Lapsed,
    Owner,
    Source,
    Status,
    Taken,
    instant_text,
)

T = TypeVar("T")

SCHEMA = """
CREATE TABLE IF NOT EXISTS executions (
             id TEXT PRIMARY KEY,
             job_id TEXT NOT NULL,
             source TEXT NOT NULL,
             process_id TEXT NOT NULL,
             pid INTEGER NOT NULL,
             process_started_at INTEGER,
             status TEXT NOT NULL CHECK(status IN
               ('claimed','running','completed','failed','unknown','cancelled','missed')),
             handoff_pending INTEGER NOT NULL DEFAULT 0,
             handoff_started_at REAL,
             claimed_at TEXT NOT NULL,
             started_at TEXT,
             finished_at TEXT,
             error TEXT
           , delivery_outcome TEXT, scheduled_instant TEXT, progress_at TEXT);
CREATE INDEX IF NOT EXISTS idx_executions_job_claimed ON executions(job_id, claimed_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_executions_status_claimed ON executions(status, claimed_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_executions_occurrence ON executions(job_id, scheduled_instant) WHERE status='completed';
"""
_COLUMNS = ("id, job_id, source, process_id, pid, process_started_at, status, claimed_at, started_at, "
            "finished_at, error, delivery_outcome, scheduled_instant, progress_at")
_ADDED = (("delivery_outcome", "TEXT"), ("scheduled_instant", "TEXT"), ("progress_at", "TEXT"))
MAX_ERROR = 2000
# a scheduled occurrence that ran, or may have: what `repeat: N` counts
_RAN = ("claimed", "running", "completed", "failed", "unknown")


def _text(at: Instant) -> str:
    return at.at(UTC).isoformat()


def _when(value: object) -> Instant | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return clock.parse_instant(value, UTC)
    except ValueError:
        return None


def _row(r: sqlite3.Row) -> Execution:
    try:
        status = Status(r["status"])
    except ValueError:
        status = Status.UNKNOWN
    return Execution(
        id=r["id"], job_id=r["job_id"], source=r["source"],
        owner=Owner(r["process_id"], int(r["pid"] or 0), r["process_started_at"]), status=status,
        claimed_at=_when(r["claimed_at"]) or Instant(0.0), started_at=_when(r["started_at"]),
        finished_at=_when(r["finished_at"]), error=r["error"], delivery=r["delivery_outcome"],
        scheduled=_when(r["scheduled_instant"]), progress_at=_when(r["progress_at"]))


class SqliteLedger:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout=30000")
        self._conn.execute("PRAGMA journal_mode=WAL")
        with self._write() as c:
            for statement in SCHEMA.strip().split(";\n"):
                if statement.strip():
                    c.execute(statement)
            have = {row[1] for row in c.execute("PRAGMA table_info(executions)")}
            for name, kind in _ADDED:
                if name not in have:
                    c.execute(f"ALTER TABLE executions ADD COLUMN {name} {kind}")

    @classmethod
    def at(cls, cron_dir: Path) -> SqliteLedger:
        return cls(cron_dir / "executions.db")

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def _write(self) -> Generator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def _read(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        with self._lock:
            return fn(self._conn)

    def _update(self, sql: str, args: tuple[object, ...]) -> bool:
        with self._write() as c:
            return c.execute(sql, args).rowcount == 1

    # --- the operations -------------------------------------------------------------------------

    def claim(self, job_id: str, scheduled: Instant | None, source: str, owner: Owner, now: Instant,
              lapsed: Lapsed, limit: int | None = None) -> Claimed | Taken:
        new_id = uuid.uuid4().hex
        stamp = _text(now)
        when = None if scheduled is None else instant_text(scheduled)
        with self._write() as c:
            if scheduled is not None:
                booked = [(at, row_id, status) for row_id, raw, status in c.execute(
                    "SELECT id, scheduled_instant, status FROM executions WHERE job_id=? "
                    "AND scheduled_instant IS NOT NULL", (job_id,)) if (at := _when(raw)) is not None]
                same = [row_id for at, row_id, _ in booked if at == scheduled]
                if same:
                    held = self._get(c, same[-1])
                    if held.status is not Status.CLAIMED or not lapsed(held, now):
                        return Taken(held)
                    c.execute("UPDATE executions SET id=?, source=?, process_id=?, pid=?, process_started_at=?, "
                              "claimed_at=?, progress_at=? WHERE id=? AND status='claimed'",
                              (new_id, source, owner.process_id, owner.pid, owner.started, stamp, stamp, held.id))
                    return Claimed(self._get(c, new_id))
                # The booked occurrences of a job only move forward: one at or after this one means
                # this claim comes from a plan another process has overtaken. And `repeat: N` is a
                # ceiling on runs, a run whose outcome is unknown included.
                ahead = [(at, row_id) for at, row_id, _ in booked if at >= scheduled]
                ran = sum(1 for _, _, status in booked if status in _RAN)
                if ahead or (limit is not None and ran >= limit):
                    return Taken(self._get(c, max(ahead or [(at, i) for at, i, _ in booked])[1]))
            c.execute("INSERT INTO executions (id, job_id, source, process_id, pid, process_started_at, status, "
                      "claimed_at, scheduled_instant, progress_at) VALUES (?, ?, ?, ?, ?, ?, 'claimed', ?, ?, ?)",
                      (new_id, job_id, source, owner.process_id, owner.pid, owner.started, stamp, when, stamp))
            return Claimed(self._get(c, new_id))

    @staticmethod
    def _get(c: sqlite3.Connection, execution_id: str) -> Execution:
        return _row(c.execute(f"SELECT {_COLUMNS} FROM executions WHERE id=?", (execution_id,)).fetchone())

    def start(self, execution_id: str, now: Instant) -> bool:
        return self._update("UPDATE executions SET status='running', started_at=?, progress_at=? "
                            "WHERE id=? AND status='claimed'", (_text(now), _text(now), execution_id))

    def beat(self, execution_id: str, now: Instant) -> bool:
        return self._update("UPDATE executions SET progress_at=? WHERE id=? AND status IN ('claimed','running')",
                            (_text(now), execution_id))

    def finish(self, execution_id: str, status: Status, error: str | None, delivery: str | None,
               now: Instant) -> bool:
        if status not in (Status.COMPLETED, Status.FAILED):
            raise ValueError(f"finish to {status}")
        return self._update("UPDATE executions SET status=?, finished_at=?, error=?, delivery_outcome=? "
                            "WHERE id=? AND status IN ('running','unknown')",
                            (status.value, _text(now), (error or None) and error[:MAX_ERROR], delivery, execution_id))

    def miss(self, job_id: str, scheduled: Instant, reason: str, owner: Owner, now: Instant) -> bool:
        when, stamp = instant_text(scheduled), _text(now)
        with self._write() as c:
            if c.execute("SELECT 1 FROM executions WHERE job_id=? AND scheduled_instant=?", (job_id, when)).fetchone():
                return False
            c.execute("INSERT INTO executions (id, job_id, source, process_id, pid, process_started_at, status, "
                      "claimed_at, finished_at, error, scheduled_instant) "
                      "VALUES (?, ?, ?, ?, ?, ?, 'missed', ?, ?, ?, ?)",
                      (uuid.uuid4().hex, job_id, Source.SCHEDULER.value, owner.process_id, owner.pid, owner.started,
                       stamp, stamp, reason[:MAX_ERROR], when))
            return True

    def settle(self, execution: Execution, reason: str, now: Instant) -> bool:
        seen = None if execution.progress_at is None else _text(execution.progress_at)
        return self._update("UPDATE executions SET status='unknown', finished_at=?, error=? "
                            "WHERE id=? AND status='running' AND progress_at IS ?",
                            (_text(now), reason[:MAX_ERROR], execution.id, seen))

    def abandon(self, execution: Execution, reason: str, now: Instant) -> bool:
        seen = None if execution.progress_at is None else _text(execution.progress_at)
        return self._update("UPDATE executions SET status='missed', finished_at=?, error=? "
                            "WHERE id=? AND status='claimed' AND progress_at IS ?",
                            (_text(now), reason[:MAX_ERROR], execution.id, seen))

    def cancel(self, execution_id: str, reason: str, now: Instant) -> bool:
        return self._update("UPDATE executions SET status='cancelled', finished_at=?, error=? "
                            "WHERE id=? AND status IN ('claimed','running')", (_text(now), reason, execution_id))

    def set_delivery(self, execution_id: str, expected: str | None, outcome: str) -> bool:
        return self._update("UPDATE executions SET delivery_outcome=? WHERE id=? AND delivery_outcome IS ?",
                            (outcome, execution_id, expected))

    # --- reads ----------------------------------------------------------------------------------

    def last_scheduled(self, job_id: str) -> Instant | None:
        rows = self._read(lambda c: c.execute(
            "SELECT scheduled_instant FROM executions WHERE job_id=? AND scheduled_instant IS NOT NULL",
            (job_id,)).fetchall())
        found = [w for (raw,) in rows if (w := _when(raw)) is not None]
        return max(found) if found else None

    def open_rows(self) -> list[Execution]:
        return self._read(lambda c: [_row(r) for r in c.execute(
            f"SELECT {_COLUMNS} FROM executions WHERE status IN ('claimed','running')")])

    def get(self, execution_id: str) -> Execution | None:
        row = self._read(lambda c: c.execute(f"SELECT {_COLUMNS} FROM executions WHERE id=?",
                                             (execution_id,)).fetchone())
        return None if row is None else _row(row)

    def history(self, job_id: str | None = None, limit: int = 20) -> list[Execution]:
        where, args = ("WHERE job_id=?", (job_id,)) if job_id else ("", ())
        return self._read(lambda c: [_row(r) for r in c.execute(
            f"SELECT {_COLUMNS} FROM executions {where} ORDER BY claimed_at DESC, id DESC LIMIT ?",
            (*args, max(1, limit)))])

    def runs(self, job_id: str) -> int:
        marks = ",".join("?" * len(_RAN))
        return self._read(lambda c: c.execute(
            f"SELECT COUNT(*) FROM executions WHERE job_id=? AND scheduled_instant IS NOT NULL AND status IN ({marks})",
            (job_id, *_RAN)).fetchone()[0])
