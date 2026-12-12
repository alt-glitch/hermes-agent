"""The tool's view of `hermes.tools.scheduling.schedule`: aware datetimes in, stored ISO strings out.

A one-shot more than `ONESHOT_GRACE_SECONDS` in the past is refused at create and resume, as `main`
refuses it. Interval arithmetic stays on datetimes so a stored `next_run_at` keeps its microseconds.
"""

from datetime import UTC, datetime, timedelta, tzinfo

from hermes.core.clock import Instant
from hermes.core.json import JsonValue
from hermes.tools.scheduling import schedule as sch
from hermes.tools.scheduling.schedule import Cron, Every, Once, Schedule, ScheduleError

ONESHOT_GRACE_SECONDS = 120

__all__ = ["ONESHOT_GRACE_SECONDS", "Cron", "Every", "Once", "Schedule", "ScheduleError", "first_run", "from_json",
           "instant", "next_run", "parse"]


def parse(text: str, zone: tzinfo, now: datetime) -> Schedule:
    return sch.parse(text, zone, Instant.of(now))


def from_json(value: JsonValue, zone: tzinfo) -> Schedule | None:
    """A stored schedule, or None when the record is not one this build can compute."""
    try:
        return sch.from_stored(value, zone)
    except ScheduleError:
        return None


def instant(value: JsonValue, zone: tzinfo) -> datetime | None:
    """A stored timestamp as an aware datetime; an offset-less one is wall time in *zone*."""
    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=zone)


def next_run(schedule: Schedule, zone: tzinfo, now: datetime, last_run: datetime | None = None) -> str | None:
    """The next run after *last_run* (else *now*) as stored, or None: a one-shot that already ran
    or lies more than the grace window in the past."""
    match schedule:
        case Once(at=at, run_at=run_at):
            if last_run is not None or (Instant.of(now) - at) > ONESHOT_GRACE_SECONDS:
                return None
            return run_at
        case Every(minutes=minutes):
            base = last_run or now
            return (base.astimezone(UTC) + timedelta(minutes=minutes)).astimezone(base.tzinfo).isoformat()
        case Cron():
            nxt = sch.next_after(schedule, zone, Instant.of(last_run or now))
            return None if nxt is None else nxt.at(zone).isoformat()


def first_run(schedule: Schedule, zone: tzinfo, now: datetime) -> str | None:
    """`next_run`, refusing a one-shot outside the grace window: stored, it would never fire."""
    nxt = next_run(schedule, zone, now)
    if nxt is None and isinstance(schedule, Once):
        raise ValueError(f"Requested one-shot time {schedule.run_at} is more than {ONESHOT_GRACE_SECONDS}s in the "
                         "past and cannot be scheduled.")
    return nxt
