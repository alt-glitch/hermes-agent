"""What to do with the occurrences that are due: `main`'s missed-run policy as one pure function.

Every occurrence that comes due is either run or booked `missed` with its reason; none is dropped
silently and at most one runs per decision (CRON-6):

- the latest due occurrence runs if it is within the job's grace, or, past the grace, if the job
  catches up (one catch-up run); otherwise it is booked missed;
- the earlier ones are booked missed, collapsed into one row (`missed \u00d7N`);
- while a run of the job is still going, due occurrences are booked missed, never queued (`main`
  drops overlapping slots: "no catch-up queue is needed").

Grace is half the period clamped to 2 min..2 h; a job's `grace_minutes` replaces it (floored at
2 min) and turns catch-up off. Catch-up is the job's `catch_up`, else off for one-shots and for jobs
with `grace_minutes`, else `cron.catch_up_missed` (default on).
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import tzinfo

from hermes.core.clock import Instant
from hermes.cron.schedule import Every, Once, Schedule, next_after

MISSED = "missed \u00d7"  # `main`'s ledger wording, as in "missed \u00d73 (...)"
MIN_GRACE = 120.0
MAX_GRACE = 7200.0
ONESHOT_GRACE = 120.0


@dataclass(frozen=True, slots=True)
class Decision:
    run: Instant | None            # the occurrence to claim now
    missed: tuple[Instant, ...]    # booked missed, oldest first
    reason: str                    # why they were missed ("" when none)


def grace_seconds(schedule: Schedule, zone: tzinfo, now: Instant, grace_minutes: int | None) -> float:
    if isinstance(schedule, Once):
        return ONESHOT_GRACE if grace_minutes is None else max(MIN_GRACE, grace_minutes * 60.0)
    if grace_minutes is not None:
        return max(MIN_GRACE, grace_minutes * 60.0)
    if isinstance(schedule, Every):
        period = schedule.seconds
    else:
        first = next_after(schedule, zone, now)
        second = None if first is None else next_after(schedule, zone, first)
        period = MAX_GRACE * 2 if first is None or second is None else second - first
    return min(MAX_GRACE, max(MIN_GRACE, period / 2))


def catches_up(schedule: Schedule, catch_up: bool | None, grace_minutes: int | None, default: bool) -> bool:
    if catch_up is not None:
        return catch_up
    if isinstance(schedule, Once) or grace_minutes is not None:
        return False
    return default


def decide(due: Sequence[Instant], now: Instant, grace: float, catch_up: bool, busy: bool,
           next_run: Instant | None) -> Decision:
    """*due*: the occurrences owed and not yet booked, oldest first, none after *now*."""
    if not due:
        return Decision(None, (), "")
    if busy:
        return Decision(None, tuple(due), f"{MISSED}{len(due)} (skipped: the previous run was still going)")
    latest, earlier = due[-1], tuple(due[:-1])
    if now - latest <= grace or catch_up:
        reason = f"{MISSED}{len(earlier)} (collapsed into one catch-up run)" if earlier else ""
        return Decision(latest, earlier, reason)
    after = f"; next run {next_run.isoformat()}" if next_run is not None else ""
    return Decision(None, tuple(due), f"{MISSED}{len(due)} (skipped, catch-up off{after})")
