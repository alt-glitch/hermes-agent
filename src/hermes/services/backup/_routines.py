"""`--routines-paused`: a copy of a home's `cron/jobs.json` with every job that could fire paused.

The pause is the record `hermes cron pause` writes, plus `skip_missed_on_resume`: the first resume
starts at the next future occurrence, because the occurrences that fell due meanwhile belong to the
computer the jobs came from. Only the copy changes; the live store keeps running.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from hermes.cron import jobs as cron_jobs

REASON = "Paused by the transfer: resume it to run it here"
SKIP_MISSED = "skip_missed_on_resume"


def _could_fire(record: dict[str, Any]) -> bool:
    return cron_jobs.runnable(record) and not (cron_jobs.terminal(record) and not cron_jobs.recoverable_error(record))


def pause_all(raw: bytes, now: datetime) -> tuple[bytes, list[str]]:
    """*raw* (a jobs file) with every job that could fire paused, and the names paused.

    Raises `ValueError` for a file that is not a jobs store: an archive must never carry a
    runnable copy, so an unreadable store is an error, not something to copy as it is."""
    data = json.loads(raw.decode("utf-8-sig"))
    if isinstance(data, list):
        top: dict[str, Any] = {}
        entries = data
    elif isinstance(data, dict) and isinstance(data.get("jobs", []), list):
        top = {k: v for k, v in data.items() if k not in ("jobs", "updated_at")}
        entries = data.get("jobs", [])
    else:
        raise ValueError("cron/jobs.json is not a list of jobs")
    names: list[str] = []
    stamp = now.isoformat()
    for record in entries:
        if not isinstance(record, dict) or not _could_fire(record):
            continue
        if not record.get("id"):  # older writers left it out; a pause is addressed by id
            record["id"] = record.pop("job_id", None) or uuid.uuid4().hex[:12]
        record.update({"enabled": False, "state": "paused", "paused_at": stamp, "paused_reason": REASON,
                       SKIP_MISSED: True})
        names.append(str(record.get("name") or record["id"]))
    if not names:
        return raw, names
    payload = {**top, "jobs": entries, "updated_at": stamp}
    return json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"), names
