"""The scheduler's side files the tool touches: the executions ledger (`cron/executions.db`,
read only, to find a run in flight), cancel markers (`cron/cancels/<execution>.cancel`, which the
running job polls) and the per-job notepad (`cron/notepad.db`, cleared when a job is removed)."""

import contextlib
import os
import sqlite3
from pathlib import Path

from hermes.core import ids, proc
from hermes.store.cron import Execution, Owner, in_flight

DEFAULT_REASON = "cancelled on request (hermes cron cancel)"
# Start times read on one host can drift by a few ticks between readings.
_START_DRIFT_TICKS = 200


def _owner_live(owner: Owner) -> bool:
    """The process that claimed the run still runs (a reused pid does not count)."""
    live = proc.ProcessId.read(owner.pid) if owner.pid > 0 else None
    if live is None:
        return False
    if owner.started is None or live.start_ticks is None:
        return owner.started is not None
    return abs(int(live.start_ticks) - int(owner.started)) <= _START_DRIFT_TICKS


def live_execution(cron_dir: Path, job_id: str) -> Execution | None:
    """The job's newest claimed or running attempt whose owner is alive."""
    try:
        job = ids.job_id(job_id)
    except ids.InvalidId:
        return None   # no run can be booked under an id no job can have
    return next((row for row in in_flight(cron_dir, job) if _owner_live(row.owner)), None)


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
