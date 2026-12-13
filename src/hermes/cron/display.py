"""How a job's next run and a run started by hand read to the user: `hermes cron` and `/cron` both print them
(`main`'s `hermes_cli/cron.py` `_next_run_row` and `_run_outcome`, which its `/cron` lines shared)."""

from datetime import UTC, datetime

from hermes.core.json import JsonMapping
from hermes.core.units import Seconds, seconds

OVERDUE_GRACE = 15 * 60   # `cron doctor`'s grace: a stamp parked longer than this is a scheduler that is not firing


def lateness(late: Seconds) -> str:
    """`42s`, `3h 5m`, `2d 4h`."""
    whole = max(0, int(late))
    if whole < 60:
        return f"{whole}s"
    minutes = whole // 60
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    parts = [(days, "d"), (hours, "h"), (minutes if not days else 0, "m")]
    return " ".join(f"{n}{unit}" for n, unit in parts if n) or "0m"


def overdue(stamp: object) -> Seconds | None:
    """How long ago *stamp* passed, in seconds (negative while ahead); None for a stamp that does not parse."""
    if not isinstance(stamp, str):
        return None
    try:
        at = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    at = at if at.tzinfo else at.astimezone()
    return seconds((datetime.now(UTC) - at).total_seconds())


def next_run(job: JsonMapping) -> tuple[str, str]:
    """("Next run" | "Overdue", the value). A stamp parked past the grace on a job that is supposed to fire is the
    only trace of a dead scheduler: it never reads as an upcoming run (`main` #114309)."""
    stamp = job.get("next_run_at", "?")
    late = overdue(stamp)
    if late is None or late <= OVERDUE_GRACE or not job.get("enabled", True) or job.get("state") in ("paused",
                                                                                                    "completed"):
        return "Next run", str(stamp)
    return "Overdue", f"{stamp}  ({lateness(late)} ago — the job has not fired; is the scheduler running?)"


def run_outcome(job: JsonMapping) -> str:
    """The one-line verdict on a run started by hand."""
    if job.get("executed"):
        return f"Ran now: {'succeeded' if job.get('execution_success') else 'failed'}."
    return str(job.get("execution_skipped") or "It will run on the next scheduler tick.")
