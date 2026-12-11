"""Run an existing job now, from outside a chat: a webhook's `cron_job` route (`main`'s
`execute_job_for_event`, `tools/cronjob_tools.py`).

The request is `main`'s run-now protocol, the one `hermes cron run` and `cronjob(action='run')` use:
the job is stamped due now (`manual_run_at`, the slot it replaces kept in `manual_run_restore_at`) with
the event as that one run's extra context (`manual_run_prompt`), under the jobs lock; the scheduler
serving the profile takes it once, so the claim, the run, its delivery and `[SILENT]` are the
schedule's own. The job's stored prompt is never changed.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from hermes.core import clock
from hermes.core.home import Home
from hermes.cron import jobs as store
from hermes.cron.jobs import AmbiguousReference, Store, StoreError

PAUSED = "Job is paused/disabled; resume it before running."


def request_run(home: Home, environ: Mapping[str, str], tree: Mapping[str, Any], ref: str,
                context: str | None) -> str | None:
    """Queue one run of job *ref* (its id, or its unique name) with *context*; None when queued, else
    why it was not (unknown, ambiguous, paused or finished)."""
    named = environ.get("HERMES_TIMEZONE") or tree.get("timezone")
    zone = clock.zone_or_host(named if isinstance(named, str) else None, environ=environ)[0]
    jobs = Store(home, lambda: datetime.now(zone))
    now = datetime.now(zone).isoformat()
    try:
        with jobs.editing() as entries:
            job = entries.resolve(ref)
            if job is None:
                return f"Cron job '{ref}' not found."
            if not store.runnable(job) or (store.terminal(job) and not store.recoverable_error(job)):
                return PAUSED
            queued = job.get("manual_run_at") is not None and job.get("manual_run_at") == job.get("next_run_at") \
                and "manual_run_restore_at" in job
            restore = job.get("manual_run_restore_at") if queued else job.get("next_run_at")
            entries.put({**job, "next_run_at": now, "manual_run_at": now, "manual_run_restore_at": restore,
                         "manual_run_prompt": context or None})
    except (AmbiguousReference, StoreError) as error:
        return str(error)
    return None
