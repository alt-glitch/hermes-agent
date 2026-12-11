"""The scheduler's side files the tool touches: the executions ledger (`cron/executions.db`,
read only, to find a run in flight), cancel markers (`cron/cancels/<execution>.cancel`, which the
running job polls) and the per-job notepad (`cron/notepad.db`, cleared when a job is removed)."""
from __future__ import annotations

import contextlib
import os
import sqlite3
from pathlib import Path
from typing import Any

from hermes.core import proc

DEFAULT_REASON = "cancelled on request (hermes cron cancel)"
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


def live_execution(cron_dir: Path, job_id: str) -> dict[str, Any] | None:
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
            return next((dict(row) for row in rows if _owner_live(row)), None)
    except (sqlite3.Error, ValueError):
        return None


def request_cancel(cron_dir: Path, execution_id: str, reason: str | None) -> None:
    """Idempotent: the first request's reason stays (the run may already have reported it)."""
    if not execution_id or any(sep in execution_id for sep in "/\\") or execution_id in (".", ".."):
        raise ValueError(f"Not a usable execution id: {execution_id!r}")
    folder = cron_dir / "cancels"
    folder.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(FileExistsError):
        fd = os.open(folder / f"{execution_id}.cancel", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "wb") as handle:
            handle.write((reason or DEFAULT_REASON).strip().encode("utf-8"))


def clear_notepad(cron_dir: Path, job_id: str) -> None:
    db = cron_dir / "notepad.db"
    if not db.exists():
        return
    with contextlib.suppress(sqlite3.Error), contextlib.closing(sqlite3.connect(db, timeout=5)) as conn, conn:
        conn.execute("DELETE FROM cron_notepad WHERE job_id = ?", (job_id,))
