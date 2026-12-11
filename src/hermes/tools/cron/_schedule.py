"""When a job runs: the schedule grammar, the stored schedule record, and the next run.

One rule for timestamps without an offset (CRON-2): they are wall time in the job's pinned zone,
else in the profile's zone. Parsing a schedule, reading a stored `run_at` and reading a stored
`next_run_at` all use it, so one string never means two instants.

Every accepted recurring schedule has a next run strictly after any base (CRON-3): an interval is
at least a minute and at most a century, and a cron expression that never fires is refused.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any

from hermes.tools.cron._cronexpr import CronExpr, CronSyntaxError

_UNITS = {"m": 1, "h": 60, "d": 1440}
_DURATION = re.compile(r"^(\d*)\s*(m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)$")
_MAX_MINUTES = 100 * 366 * 1440
_WEEKDAYS = {"sunday": "0", "sun": "0", "monday": "1", "mon": "1", "tuesday": "2", "tue": "2", "tues": "2",
             "wednesday": "3", "wed": "3", "weds": "3", "thursday": "4", "thu": "4", "thur": "4", "thurs": "4",
             "friday": "5", "fri": "5", "saturday": "6", "sat": "6"}
_DAY_SPECS = {"day": "*", "daily": "*", "everyday": "*", "weekday": "1-5", "weekdays": "1-5",
              "weekend": "0,6", "weekends": "0,6"}
_CLOCK = re.compile(r"^(\d{1,2})(?::(\d{2}))?(am|pm)?$")
_CRON_FIELD = re.compile(r"^[A-Za-z\d*\-,/]+$")
ONESHOT_GRACE_SECONDS = 120
_INVALID = ("Invalid schedule '{0}'. Use:\n"
            "  - Interval: '30m', 'every 30m', 'every 2h' (recurring)\n"
            "  - One-shot delay: 'in 30m', 'in 2h' (fires once)\n"
            "  - Weekly/daily: 'every monday 9am', 'weekdays at 9am' (recurring)\n"
            "  - Cron: '0 9 * * *' (cron expression)\n"
            "  - Timestamp: '2026-02-03T14:00:00' (one-shot at time)")


@dataclass(frozen=True, slots=True)
class Schedule:
    """`kind` is `once` (`run_at`), `interval` (`minutes`) or `cron` (`expr`)."""

    kind: str
    display: str
    minutes: int = 0
    expr: str = ""
    run_at: str = ""

    def to_json(self) -> dict[str, Any]:
        value: Any = {"once": self.run_at, "interval": self.minutes, "cron": self.expr}[self.kind]
        key = {"once": "run_at", "interval": "minutes", "cron": "expr"}[self.kind]
        return {"kind": self.kind, key: value, "display": self.display}

    @classmethod
    def from_json(cls, value: Any) -> Schedule | None:
        """A stored schedule, or None when the record is not one this build can compute."""
        if not isinstance(value, dict):
            return None
        kind, display = value.get("kind"), str(value.get("display") or "")
        minutes, expr, run_at = value.get("minutes"), value.get("expr"), value.get("run_at")
        if kind == "interval" and type(minutes) is int and 1 <= minutes <= _MAX_MINUTES:
            return cls("interval", display, minutes=minutes)
        if kind == "cron" and isinstance(expr, str):
            return cls("cron", display, expr=expr)
        if kind == "once" and isinstance(run_at, str):
            return cls("once", display, run_at=run_at)
        return None


def parse_duration(text: str) -> int:
    """Minutes in `30m`, `2h`, `1d` or a bare unit (`hour` is 60)."""
    text = text.strip().lower()
    match = _DURATION.match(text)
    if not match:
        raise ValueError(f"Invalid duration: '{text}'. Use format like '30m', '2h', '1d', "
                         "or a bare unit like 'hour' (defaults to 1).")
    minutes = (int(match[1]) if match[1] else 1) * _UNITS[match[2][0]]
    if not 1 <= minutes <= _MAX_MINUTES:
        raise ValueError(f"Invalid duration: '{text}'. It must be at least 1 minute and at most 100 years.")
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
            days += [] if _WEEKDAYS[token] in days else [_WEEKDAYS[token]]
        if not days:
            return None
        dow = ",".join(days)
    when = tokens[at:]
    when = when[1:] if when[:1] == ["at"] else when
    clock = _clock_time(" ".join(when)) if when else None
    return None if clock is None else f"{clock[1]} {clock[0]} * * {dow}"


def _cron(expr: str, display: str, invalid: str) -> Schedule:
    try:
        CronExpr.parse(expr)
    except CronSyntaxError as error:
        raise ValueError(f"Invalid {invalid} '{display}': {error}") from None
    return Schedule("cron", display, expr=expr)


def parse(text: str, zone: tzinfo, now: datetime) -> Schedule:
    """The schedule *text* names. *zone* reads an offset-less timestamp; *now* anchors `in 30m`."""
    original = text = text.strip()
    lower = text.lower()
    every = lower.startswith("every ")
    rest = text[6:].strip() if every else lower
    if (expr := _natural_cron(rest)) is not None:
        return _cron(expr, original, "schedule")
    if every:
        minutes = parse_duration(rest)
        return Schedule("interval", f"every {minutes}m", minutes=minutes)
    parts = text.split()
    if len(parts) >= 5 and all(_CRON_FIELD.match(p) for p in parts[:5]):
        return _cron(text, text, "cron expression")
    if "T" in text or re.match(r"^\d{4}-\d{2}-\d{2}", text):
        try:
            at = datetime.fromisoformat(text)
        except ValueError as error:
            raise ValueError(f"Invalid timestamp '{text}': {error}") from None
        at = at if at.tzinfo else at.replace(tzinfo=zone)
        return Schedule("once", f"once at {at.strftime('%Y-%m-%d %H:%M')}", run_at=at.isoformat())
    if lower.startswith("in "):
        span = text[3:].strip()
        try:
            minutes = parse_duration(span)
        except ValueError:
            raise ValueError(f"Invalid duration '{span}' after 'in '. Use e.g. 'in 30m', 'in 2h'.") from None
        at = (now.astimezone(UTC) + timedelta(minutes=minutes)).astimezone(now.tzinfo)
        return Schedule("once", f"once in {span}", run_at=at.isoformat())
    try:
        minutes = parse_duration(text)
    except ValueError:
        raise ValueError(_INVALID.format(original)) from None
    return Schedule("interval", f"every {minutes}m", minutes=minutes)


def instant(value: Any, zone: tzinfo) -> datetime | None:
    """A stored timestamp as an aware datetime; an offset-less one is wall time in *zone*."""
    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=zone)


def next_run(schedule: Schedule, zone: tzinfo, now: datetime, last_run: datetime | None = None) -> str | None:
    """The next run after *last_run* (else *now*) as stored, or None: a one-shot more than the
    grace window in the past, or one that already ran."""
    if schedule.kind == "once":
        at = instant(schedule.run_at, zone)
        if last_run is not None or at is None or (now - at).total_seconds() > ONESHOT_GRACE_SECONDS:
            return None
        return schedule.run_at
    base = last_run or now
    if schedule.kind == "interval":
        # In UTC, so an interval keeps its length across an offset change.
        return (base.astimezone(UTC) + timedelta(minutes=schedule.minutes)).astimezone(base.tzinfo).isoformat()
    expr = CronExpr.parse(schedule.expr)
    wall = expr.next_after(base.astimezone(zone).replace(tzinfo=None))
    while wall is not None:
        # A wall time in a repeated (fall-back) hour has two instants: take the first after base.
        for fold in (0, 1):
            candidate = wall.replace(tzinfo=zone, fold=fold)
            if candidate.timestamp() > base.timestamp():
                return candidate.isoformat()
        wall = expr.next_after(wall)
    return None


def first_run(schedule: Schedule, zone: tzinfo, now: datetime) -> str | None:
    """`next_run`, refusing a one-shot outside the grace window: stored, it would never fire."""
    nxt = next_run(schedule, zone, now)
    if nxt is None and schedule.kind == "once":
        raise ValueError(f"Requested one-shot time {schedule.run_at} is more than {ONESHOT_GRACE_SECONDS}s in the "
                         "past and cannot be scheduled.")
    return nxt
