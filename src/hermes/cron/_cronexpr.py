"""Cron expressions as sets of wall-clock values.

Five fields (minute hour day month weekday) and an optional sixth for seconds, read the way
croniter (the library `main` scheduled with) reads what users write: lists, ranges (a reversed
range wraps: `5-1` in weekdays is Fri..Mon), steps, `JAN`-`DEC` and `SUN`-`SAT` names, `7` as
Sunday, `L` (last day of the month) in the day field. When both the day and the weekday field
restrict, a day matching either fires (Vixie cron's rule). An expression that can never fire is
refused, so every accepted one has a next match.

Everything here is naive wall time; turning a match into an instant is the schedule's job.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
# (low, high, names counted from low) per field, in written order; the sixth is seconds.
_FIELDS: tuple[tuple[int, int, tuple[str, ...]], ...] = (
    (0, 59, ()), (0, 23, ()), (1, 31, ()), (1, 12, _MONTHS), (0, 7, _DAYS), (0, 59, ()))
_LAST = 32
_ATOM = re.compile(r"^(\*|[a-z0-9]+(?:-[a-z0-9]+)?)(?:/(\d+))?$")
# A leap day on a given weekday recurs within 28 years; a search past that finds nothing.
_SEARCH_DAYS = 366 * 29


class CronSyntaxError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class CronExpr:
    seconds: tuple[int, ...]
    minutes: tuple[int, ...]
    hours: tuple[int, ...]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]
    any_day: bool
    any_weekday: bool

    @classmethod
    def parse(cls, expr: str) -> CronExpr:
        parts = expr.split()
        if len(parts) not in (5, 6):
            raise CronSyntaxError(f"[{expr}] is not acceptable: expected 5 or 6 fields")
        sets = [_field(part.lower(), index, expr) for index, part in enumerate(parts)]
        weekdays = frozenset(d % 7 for d in sets[4])
        parsed = cls(tuple(sorted(sets[5] if len(sets) == 6 else {0})), tuple(sorted(sets[0])),
                     tuple(sorted(sets[1])), frozenset(sets[2]), frozenset(sets[3]), weekdays,
                     any_day=frozenset(sets[2]) >= frozenset(range(1, 32)), any_weekday=len(weekdays) == 7)
        if parsed.next_after(datetime(2000, 1, 1)) is None:
            raise CronSyntaxError("failed to find next date")
        return parsed

    def day_matches(self, day: date) -> bool:
        if day.month not in self.months:
            return False
        by_day = day.day in self.days or (_LAST in self.days and day.day == calendar.monthrange(day.year, day.month)[1])
        by_weekday = (day.weekday() + 1) % 7 in self.weekdays
        if self.any_day or self.any_weekday:
            return by_day and by_weekday
        return by_day or by_weekday

    def matches(self, wall: datetime) -> bool:
        return (self.day_matches(wall.date()) and wall.hour in self.hours and wall.minute in self.minutes
                and wall.second in self.seconds)

    def next_after(self, wall: datetime) -> datetime | None:
        """The first wall time strictly after *wall* (naive) the expression matches."""
        start = wall.replace(microsecond=0) + timedelta(seconds=1)
        day = start.date()
        for _ in range(_SEARCH_DAYS):
            if self.day_matches(day):
                hit = self._first_time_from(start.time() if day == start.date() else time(0))
                if hit is not None:
                    return datetime.combine(day, hit)
            day += timedelta(days=1)
        return None

    def _first_time_from(self, floor: time) -> time | None:
        for hour in self.hours:
            if hour < floor.hour:
                continue
            for minute in self.minutes:
                for second in self.seconds:
                    candidate = time(hour, minute, second)
                    if candidate >= floor:
                        return candidate
        return None


def _field(text: str, index: int, expr: str) -> set[int]:
    low, high, names = _FIELDS[index]
    values: set[int] = set()
    for atom in text.split(","):
        if index == 2 and atom == "l":
            values.add(_LAST)
            continue
        match = _ATOM.match(atom)
        if match is None:
            raise CronSyntaxError(f"[{expr}] is not acceptable")
        span, step = match[1], int(match[2]) if match[2] else 1
        if step == 0:
            raise CronSyntaxError(f"[{expr}] step '0' in field {index} is not acceptable")
        if span == "*":
            first, last = low, (6 if index == 4 else high)
        else:
            ends = [_value(v, low, names, expr) for v in span.split("-")]
            if any(not low <= v <= high for v in ends):
                raise CronSyntaxError(f"[{expr}] is not acceptable, out of range")
            first, last = ends[0], (high if match[2] and len(ends) == 1 else ends[-1])
        values.update(_walk(first, last, step, low, high))
    return values


def _value(token: str, low: int, names: tuple[str, ...], expr: str) -> int:
    if token.isdigit():
        return int(token)
    if len(token) == 3 and token in names:
        return names.index(token) + low
    raise CronSyntaxError(f"[{expr}] is not acceptable")


def _walk(first: int, last: int, step: int, low: int, high: int) -> list[int]:
    if first <= last:
        return list(range(first, last + 1, step))
    return (list(range(first, high + 1)) + list(range(low, last + 1)))[::step]
