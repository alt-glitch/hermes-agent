"""The scheduler's side files the tool touches: the executions ledger (`cron/executions.db`,
read only, to find a run in flight), cancel markers (`cron/cancels/<execution>.cancel`, which the
running job polls) and the per-job notepad (`cron/notepad.db`, cleared when a job is removed)."""

import contextlib
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from hermes.core import proc
from hermes.core.ids import JobId
from hermes.core.json import JsonObject
from hermes.tools.scheduling.cancellation import request_cancel as request_cancel

# Start times read on one host can drift by a few ticks between readings.
_START_DRIFT_TICKS = 200


def _owner_live(row: sqlite3.Row) -> bool:
    """The process that claimed the run still runs (a reused pid does not count)."""
    live = proc.ProcessId.read(int(row["pid"]))
    if live is None:
        return False
    if row["process_started_at"] is None or live.start_ticks is None:
        return row["process_started_at"] is not None
    return abs(int(live.start_ticks) - int(row["process_started_at"])) <= _START_DRIFT_TICKS


@dataclass(frozen=True, slots=True)
class Active:
    id: str
    status: str
    pid: int


def live_execution(cron_dir: Path, job_id: JobId) -> Active | None:
    """The job's newest claimed or running attempt whose owner is alive."""
    db = cron_dir / "executions.db"
    if not db.exists():
        return None
    try:
        with contextlib.closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM executions WHERE job_id = ? AND status IN ('claimed', 'running') "
                "ORDER BY julianday(claimed_at) DESC, claimed_at DESC, id DESC", (job_id,)).fetchall()
            return next((Active(row["id"], row["status"], row["pid"]) for row in rows if _owner_live(row)), None)
    except (sqlite3.Error, ValueError):
        return None


def newest(cron_dir: Path, job_ids: list[str]) -> tuple[dict[str, JsonObject], dict[str, JsonObject]]:
    """Each job's newest attempt and its newest claimed or running one under a live owner, as stored rows
    (`main`'s `latest_executions` / `live_executions`, which its job list carries)."""
    db, clean = cron_dir / "executions.db", list(dict.fromkeys(i for i in job_ids if i))
    if not clean or not db.exists():
        return {}, {}
    marks = ",".join("?" for _ in clean)
    order = "ORDER BY julianday(claimed_at) DESC, claimed_at DESC, id DESC"
    try:
        with contextlib.closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            latest = conn.execute(
                f"SELECT * FROM executions WHERE id IN (SELECT id FROM (SELECT id, ROW_NUMBER() OVER "
                f"(PARTITION BY job_id {order}) AS rn FROM executions WHERE job_id IN ({marks})) WHERE rn=1)",
                clean).fetchall()
            running = conn.execute(f"SELECT * FROM executions WHERE job_id IN ({marks}) AND status IN "
                                   f"('claimed', 'running') {order}", clean).fetchall()
    except (sqlite3.Error, ValueError):
        return {}, {}
    live: dict[str, JsonObject] = {}
    for row in running:
        if row["job_id"] not in live and _owner_live(row):
            live[row["job_id"]] = _row(row)
    return {row["job_id"]: _row(row) for row in latest}, live


def _row(row: sqlite3.Row) -> JsonObject:
    return dict(row)  # sqlite3.Row maps its column names (iterating it yields values, not names)


def clear_notepad(cron_dir: Path, job_id: JobId) -> None:
    db = cron_dir / "notepad.db"
    if not db.exists():
        return
    with contextlib.suppress(sqlite3.Error), contextlib.closing(sqlite3.connect(db, timeout=5)) as conn, conn:
        conn.execute("DELETE FROM cron_notepad WHERE job_id = ?", (job_id,))
