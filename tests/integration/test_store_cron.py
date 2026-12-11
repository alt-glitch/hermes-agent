"""`cron/executions.db` through `hermes.store.cron`: real files, real SQLite.

- A fresh file is `main`'s schema byte for byte (`contracts/db/cron__executions.db.sql`).
- A file `main`'s first ledger release wrote (no `delivery_outcome`, `scheduled_instant`,
  `progress_at`, no occurrence index) opens: the columns are added in `main`'s order, so the stored
  table text ends equal to a fresh one's; every row is kept; a second open writes nothing.
- One occurrence is claimed once by two ledgers on the same file; a reclaim fences the old holder.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from hermes.core.clock import Instant
from hermes.store.cron import Claimed, Owner, Status, Taken, open_executions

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
