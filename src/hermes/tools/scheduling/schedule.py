"""When a job runs: the schedule as a value, the grammar people and the model type, and the one
occurrence function.

A schedule is `Once(at)`, `Every(minutes)` or `Cron(expr)`. Its occurrences are a pure function of
the schedule, a zone and, for an interval, its phase (any one instant on its lattice):

- `Once`: the one instant.
- `Every`: `phase + k * minutes` for every integer k. The lattice is fixed, so a late or long run
  never shifts the next one.
- `Cron`: every local wall time the expression matches, each resolved once with `fold=0`
  (`clock.wall_instant`): a time skipped by a forward transition lands as far past the gap as it
  was into it, a repeated time fires on its first pass, and two wall times resolving to one instant
  are one occurrence. That is what `main` (croniter in the zone) did on every DST day we ran.

`next_after(schedule, zone, after)` is the smallest occurrence strictly after *after*; nothing else
computes a run time. A timestamp without an offset is wall time in the job's zone (CRON-2), and every
accepted recurring schedule has a next occurrence (CRON-3).
"""
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo

from croniter import CroniterBadDateError, CroniterError, croniter

from hermes.core.clock import Instant, parse_instant, wall_instant
from hermes.core.json import JsonObject
from hermes.core.units import Seconds, seconds

MIN_MINUTES = 1
MAX_MINUTES = 100 * 366 * 1440
_DAY = seconds(86400.0)
_UNITS = {"m": 1, "h": 60, "d": 1440}
_DURATION = re.compile(r"^(\d*)\s*(m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)$")
_WEEKDAYS = {"sunday": "0", "sun": "0", "monday": "1", "mon": "1", "tuesday": "2", "tue": "2", "tues": "2",
             "wednesday": "3", "wed": "3", "weds": "3", "thursday": "4", "thu": "4", "thur": "4", "thurs": "4",
             "friday": "5", "fri": "5", "saturday": "6", "sat": "6"}
_DAY_SPECS = {"day": "*", "daily": "*", "everyday": "*", "weekday": "1-5", "weekdays": "1-5",
              "weekend": "0,6", "weekends": "0,6"}
_CLOCK = re.compile(r"^(\d{1,2})(?::(\d{2}))?(am|pm)?$")
_CRON_FIELD = re.compile(r"^[A-Za-z\d*\-,/]+$")
_INVALID = ("Invalid schedule '{0}'. Use:\n"
            "  - Interval: '30m', 'every 30m', 'every 2h' (recurring)\n"
            "  - One-shot delay: 'in 30m', 'in 2h' (fires once)\n"
            "  - Weekly/daily: 'every monday 9am', 'weekdays at 9am' (recurring)\n"
            "  - Cron: '0 9 * * *' (cron expression)\n"
            "  - Timestamp: '2026-02-03T14:00:00' (one-shot at time)")


class ScheduleError(ValueError):
    """Text or a stored record that is not a schedule; the message is the user's."""


@dataclass(frozen=True, slots=True)
class Once:
    at: Instant
    run_at: str  # as stored, kept byte for byte so a record round-trips unchanged
    display: str


@dataclass(frozen=True, slots=True)
class Every:
    minutes: int
    display: str

    def __post_init__(self) -> None:
        if not MIN_MINUTES <= self.minutes <= MAX_MINUTES:
            raise ScheduleError(f"Invalid interval: {self.minutes} minutes. It must be at least 1 minute "
                                "and at most 100 years.")

    @property
    def seconds(self) -> Seconds:
        return seconds(self.minutes * 60.0)


@dataclass(frozen=True, slots=True)
class Cron:
    """An expression croniter (what `main` scheduled with) reads: five fields, or six with seconds last."""

    expr: str
    display: str

    @classmethod
    def of(cls, expr: str, display: str | None = None) -> Cron:
        """Refuses what croniter refuses, in its words (`main`'s `_cron_schedule`), and also an
        expression that never fires (`0 0 30 2 *`), which `main` accepted and then never ran."""
        try:
            croniter(expr, datetime(2000, 1, 1)).get_next(datetime)
        except CroniterError as error:
            raise ScheduleError(f"Invalid cron expression '{expr}': {error}") from None
        return cls(expr, expr if display is None else display)


Schedule = Once | Every | Cron


# ---- occurrences ---------------------------------------------------------------------------------

def next_after(schedule: Schedule, zone: tzinfo, after: Instant, phase: Instant | None = None) -> Instant | None:
    """The first occurrence strictly after *after*; None when there is none (a past one-shot).
    *phase* places an interval's lattice (None: the lattice through *after*)."""
    match schedule:
        case Once(at=at):
            return at if at > after else None
        case Every():
            anchor = after if phase is None else phase
            steps = math.floor((after - anchor) / schedule.seconds) + 1
            candidate = anchor + seconds(steps * schedule.seconds)
            # Float rounding at a lattice point can land on *after* itself.
            return candidate if candidate > after else candidate + schedule.seconds
        case Cron(expr=expr):
            return _cron_next(expr, zone, after)


def occurrences(schedule: Schedule, zone: tzinfo, after: Instant, until: Instant,
                phase: Instant | None = None) -> Iterator[Instant]:
    """Every occurrence in (*after*, *until*], in order."""
    cursor = after
    while (nxt := next_after(schedule, zone, cursor, phase)) is not None and nxt <= until:
        yield nxt
        cursor = nxt


def _offset(at: Instant, zone: tzinfo) -> float:
    delta = at.at(zone).utcoffset()
    return delta.total_seconds() if delta is not None else 0.0


def _cron_next(expr: str, zone: tzinfo, after: Instant) -> Instant | None:
    """croniter steps the naive wall time; turning a wall time into an instant is ours. Wall
    resolution is monotonic except inside a forward gap, where a skipped wall time lands past real
    wall times that follow it. So the search starts as far before *after*'s wall time as
    the clock jumped forward in the day before it, and once it has a hit it keeps looking for as
    far as the clock jumps between *after* and that hit; the earliest instant wins."""
    here = _offset(after, zone)
    back = max(0.0, here - _offset(after - _DAY, zone))
    wall = after.at(zone).replace(tzinfo=None, fold=0) - timedelta(seconds=back)
    walls = croniter(expr, wall)
    best: Instant | None = None
    limit: datetime | None = None
    while True:
        try:
            candidate: datetime = walls.get_next(datetime)
        except CroniterBadDateError:
            break
        if limit is not None and candidate > limit:
            break
        instant = wall_instant(candidate, zone)
        if instant > after and (best is None or instant < best):
            best = instant
            if limit is None:
                ahead = max(back, _offset(instant, zone) - here, 0.0)
                limit = candidate + timedelta(seconds=ahead)
                if ahead == 0:
                    break
    return best


# ---- grammar -------------------------------------------------------------------------------------

def parse_duration(text: str) -> int:
    """Minutes in `30m`, `2h`, `1d`, or a bare unit (`hour` is 60)."""
    text = text.strip().lower()
    match = _DURATION.match(text)
    if not match:
        raise ScheduleError(f"Invalid duration: '{text}'. Use format like '30m', '2h', '1d', "
                            "or a bare unit like 'hour' (defaults to 1).")
    minutes = (int(match[1]) if match[1] else 1) * _UNITS[match[2][0]]
    if not MIN_MINUTES <= minutes <= MAX_MINUTES:
        raise ScheduleError(f"Invalid duration: '{text}'. It must be at least 1 minute and at most 100 years.")
    return minutes


def _clock_time(text: str) -> tuple[int, int] | None:
    t = text.strip().lower().replace(" ", "")
    if t in ("noon", "midday"):
        return 12, 0
    if t == "midnight":
        return 0, 0
    match = _CLOCK.match(t)
    if not match:
        return None
    hour, minute = int(match[1]), int(match[2] or 0)
    if match[3]:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if match[3] == "pm" else 0)
    return (hour, minute) if hour <= 23 and minute <= 59 else None


def _natural_cron(rest: str) -> str | None:
    """`monday 9am`, `weekdays at 9am`, `mon, wed and fri at 18:30` as a cron expression."""
    tokens = rest.lower().replace(",", " ").split()
    if not tokens:
        return None
    dow, at = _DAY_SPECS.get(tokens[0]), 1
    if dow is None:
        days: list[str] = []
        at = len(tokens)
        for i, token in enumerate(tokens):
            if token == "and":
                continue
            if token not in _WEEKDAYS:
                at = i
                break
            if _WEEKDAYS[token] not in days:
                days.append(_WEEKDAYS[token])
        if not days:
            return None
        dow = ",".join(days)
    when = tokens[at:]
    when = when[1:] if when[:1] == ["at"] else when
    clock = _clock_time(" ".join(when)) if when else None
    return None if clock is None else f"{clock[1]} {clock[0]} * * {dow}"


def _once(at: datetime) -> Once:
    return Once(Instant.of(at), at.isoformat(), f"once at {at.strftime('%Y-%m-%d %H:%M')}")


def parse(text: str, zone: tzinfo, now: Instant) -> Schedule:
    """The schedule *text* names. *zone* reads an offset-less timestamp; *now* anchors `in 30m`."""
    original = text = text.strip()
    lower = text.lower()
    every = lower.startswith("every ")
    rest = text[6:].strip() if every else lower
    if (expr := _natural_cron(rest)) is not None:
        return Cron.of(expr, original)
    if every:
        minutes = parse_duration(rest)
        return Every(minutes, f"every {minutes}m")
    parts = text.split()
    if len(parts) >= 5 and all(_CRON_FIELD.match(p) for p in parts[:5]):
        return Cron.of(text)
    if "T" in text or re.match(r"^\d{4}-\d{2}-\d{2}", text):
        try:
            at = datetime.fromisoformat(text)
        except ValueError as error:
            raise ScheduleError(f"Invalid timestamp '{text}': {error}") from None
        # Offset-less: the wall time typed, read with the offset in force before a clock change, as
        # `main` stores it (#51021): `02:30` on a spring-forward day stays `02:30-05:00`, one instant
        # with `03:30-04:00`, and the record and its display keep what the person asked for.
        return _once(at if at.tzinfo else at.replace(tzinfo=zone, fold=0))
    if lower.startswith("in "):
        span = text[3:].strip()
        try:
            minutes = parse_duration(span)
        except ScheduleError:
            raise ScheduleError(f"Invalid duration '{span}' after 'in '. Use e.g. 'in 30m', 'in 2h'.") from None
        at = (now + seconds(minutes * 60.0)).at(zone)
        return Once(Instant.of(at), at.isoformat(), f"once in {span}")
    try:
        minutes = parse_duration(text)
    except ScheduleError:
        raise ScheduleError(_INVALID.format(original)) from None
    return Every(minutes, f"every {minutes}m")


# ---- the stored record (`jobs.json` `schedule`) --------------------------------------------------

def to_stored(schedule: Schedule) -> JsonObject:
    match schedule:
        case Once():
            return {"kind": "once", "run_at": schedule.run_at, "display": schedule.display}
        case Every():
            return {"kind": "interval", "minutes": schedule.minutes, "display": schedule.display}
        case Cron():
            return {"kind": "cron", "expr": schedule.expr, "display": schedule.display}


def kind(schedule: Schedule) -> str:
    """The stored `kind`: `once`, `interval` or `cron`."""
    match schedule:
        case Once():
            return "once"
        case Every():
            return "interval"
        case Cron():
            return "cron"


def from_stored(value: object, zone: tzinfo) -> Schedule:
    """A stored schedule record; `ScheduleError` names what is wrong with it."""
    if not isinstance(value, dict):
        raise ScheduleError(f"schedule is not an object: {type(value).__name__}")
    kind = value.get("kind")
    display = value.get("display")
    display = display if isinstance(display, str) else ""
    if kind == "interval":
        minutes = value.get("minutes")
        if type(minutes) is not int:
            raise ScheduleError(f"interval minutes is not an integer: {minutes!r}")
        return Every(minutes, display or f"every {minutes}m")
    if kind == "cron":
        expr = value.get("expr")
        if not isinstance(expr, str):
            raise ScheduleError(f"cron expr is not a string: {expr!r}")
        return Cron.of(expr, display or expr)
    if kind == "once":
        run_at = value.get("run_at")
        if not isinstance(run_at, str):
            raise ScheduleError(f"one-shot run_at is not a string: {run_at!r}")
        try:
            at = parse_instant(run_at, zone)
        except ValueError as error:
            raise ScheduleError(str(error)) from None
        return Once(at, run_at, display or f"once at {run_at}")
    raise ScheduleError(f"unknown schedule kind: {kind!r}")
