"""`cron/executions.db` through `hermes.store.cron`: real files, real SQLite.

- A fresh file is `main`'s schema byte for byte (`contracts/db/cron__executions.db.sql`).
- A file `main`'s first ledger release wrote (no `delivery_outcome`, `scheduled_instant`,
  `progress_at`, no occurrence index) opens: the columns are added in `main`'s order, so the stored
  table text ends equal to a fresh one's; every row is kept; a second open writes nothing.
- One occurrence is claimed once by two ledgers on the same file; a reclaim fences the old holder.
- `cron/deliveries.db`: a send is taken once, a dead taker's send is fenced `unknown` and never
  retried, settled payloads are dropped and the oldest past 1000 leave a tombstone.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

from hermes.core.clock import Instant
from hermes.store.cron import (
    KEEP_TERMINAL,
    Claimed,
    DeliveryReceipt,
    DeliveryStatus,
    DeliveryTombstone,
    Owner,
    Status,
    Taken,
    open_deliveries,
    open_executions,
)

REPO = Path(__file__).resolve().parents[2]
GOLDEN = (REPO / "contracts" / "db" / "cron__executions.db.sql").read_text(encoding="utf-8")
LATER = "\n           , delivery_outcome TEXT, scheduled_instant TEXT, progress_at TEXT);"
FIRST_RELEASE = GOLDEN[GOLDEN.index("CREATE TABLE executions"):].replace(LATER, "\n           );").strip()
OWNER = Owner("p-1", 100, 5)


def schema(path: Path) -> list[tuple[str, str]]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return conn.execute("SELECT name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' "
                            "ORDER BY type, name").fetchall()
    finally:
        conn.close()


def golden() -> list[tuple[str, str]]:
    found, name = [], None
    for line in GOLDEN.splitlines():
        if line.startswith("-- index ") or line.startswith("-- table "):
            name = line.split()[2]
        elif not line.startswith("--") and name:
            found.append([name, line])
            name = None
        elif found and not line.startswith("--"):
            found[-1][1] += "\n" + line
    return sorted(((n, sql.rstrip(";")) for n, sql in found), key=lambda r: (not r[0].startswith("idx_"), r[0]))


def test_a_fresh_file_is_mains_schema(tmp_path: Path) -> None:
    open_executions(tmp_path).close()
    assert schema(tmp_path / "cron" / "executions.db") == golden()


def test_a_first_release_file_opens_with_its_rows(tmp_path: Path) -> None:
    path = tmp_path / "cron" / "executions.db"
    path.parent.mkdir()
    conn = sqlite3.connect(path)
    conn.execute(FIRST_RELEASE)
    conn.execute("CREATE INDEX idx_executions_job_claimed ON executions(job_id, claimed_at DESC, id DESC)")
    conn.execute("CREATE INDEX idx_executions_status_claimed ON executions(status, claimed_at DESC, id DESC)")
    conn.executemany("INSERT INTO executions (id, job_id, source, process_id, pid, status, claimed_at, finished_at) "
                     "VALUES (?, 'job', 'builtin', 'p-0', 1, ?, ?, ?)",
                     [(f"e{i}", status, f"2026-01-0{i + 1}T00:00:00+00:00", None) for i, status in
                      enumerate(["completed", "failed", "running"])])
    conn.commit()
    conn.close()
    ledger = open_executions(tmp_path)
    try:
        assert [e.id for e in ledger.history("job")] == ["e2", "e1", "e0"]
        assert [e.status for e in ledger.open_rows()] == [Status.RUNNING]
    finally:
        ledger.close()
    assert schema(path) == golden()
    before = path.read_bytes()
    open_executions(tmp_path).close()
    assert path.read_bytes() == before


def test_one_occurrence_is_claimed_once_and_a_reclaim_fences_the_holder(tmp_path: Path) -> None:
    first, second = open_executions(tmp_path), open_executions(tmp_path)
    try:
        at, now = Instant(1_800_000_000.0), Instant(1_800_000_010.0)
        got = first.claim("job", at, "builtin", OWNER, now, lambda row, now: False)
        assert isinstance(got, Claimed)
        assert isinstance(second.claim("job", at, "builtin", Owner("p-2", 200, 6), now, lambda row, now: False), Taken)
        again = second.claim("job", at, "builtin", Owner("p-2", 200, 6), now, lambda row, now: True)
        assert isinstance(again, Claimed) and again.execution.id != got.execution.id
        assert not first.start(got.execution.id, now)
        assert second.start(again.execution.id, now)
        assert second.finish(again.execution.id, Status.COMPLETED, None, "delivered", now)
        assert second.runs("job") == 1
    finally:
        first.close()
        second.close()


def test_a_delivery_is_taken_once_and_a_dead_takers_send_is_never_retried(tmp_path: Path) -> None:
    queue, other = open_deliveries(tmp_path), open_deliveries(tmp_path)
    try:
        now = Instant(1_800_000_000.0)
        first = queue.enqueue("e1", '{"id": "job"}', "report", for_failure=False, now=now)
        assert first.status is DeliveryStatus.PENDING
        assert queue.enqueue("e1", "{}", "again", for_failure=True, now=now).content == "report"
        taken = queue.take(OWNER)
        assert taken is not None and taken.status is DeliveryStatus.DELIVERING
        assert other.take(Owner("p-2", 200, 6)) is None
        assert not other.finish("e1", Owner("p-2", 200, 6), error=None, suppressed=False, now=now)
        assert [d.execution_id for d in other.delivering()] == ["e1"]
        assert other.fence("e1", "gateway exited during delivery", now)
        assert not queue.finish("e1", OWNER, error=None, suppressed=False, now=now)
        settled = queue.get("e1")
        assert isinstance(settled, DeliveryReceipt) and settled.status is DeliveryStatus.UNKNOWN
        assert settled.error == "gateway exited during delivery"
        assert settled.created_at == settled.finished_at == first.created_at
        assert queue.enqueue("e1", "{}", "late", for_failure=True, now=now) == settled
        with closing(sqlite3.connect(tmp_path / "cron" / "deliveries.db")) as reader:
            assert reader.execute("SELECT job_json, content FROM deliveries").fetchall() == [("{}", "")]
    finally:
        queue.close()
        other.close()


def test_settled_deliveries_past_the_limit_leave_tombstones(tmp_path: Path) -> None:
    queue = open_deliveries(tmp_path)
    try:
        for i in range(KEEP_TERMINAL + 2):
            at = Instant(1_800_000_000.0 + i)
            queue.enqueue(f"e{i:04}", "{}", "x", for_failure=False, now=at)
            queue.take(OWNER)
            queue.finish(f"e{i:04}", OWNER, error=None if i else "boom", suppressed=False, now=at)
        oldest = queue.get("e0000")
        assert type(oldest) is DeliveryTombstone and oldest.status is DeliveryStatus.FAILED
        assert oldest.finished_at is not None
        with closing(sqlite3.connect(tmp_path / "cron" / "deliveries.db")) as reader:
            assert reader.execute("SELECT 1 FROM deliveries WHERE execution_id='e0000'").fetchone() is None
            row = reader.execute("SELECT terminal_status FROM delivery_tombstones WHERE execution_id='e0000'")
            assert row.fetchone() == ("failed",)
        again = queue.enqueue("e0000", "{}", "late", for_failure=False, now=Instant(1_900_000_000.0))
        assert again.status is DeliveryStatus.FAILED  # a late enqueue learns how it ended, nothing is resent
    finally:
        queue.close()
