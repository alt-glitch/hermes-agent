"""Cron expressions: five fields (minute hour day month weekday), an optional sixth for seconds.

Accepts what users write in practice and what croniter (the library `main` used) accepts for it:
lists, ranges (a reversed range wraps: `5-1` in weekdays is Fri..Mon), steps, `JAN`-`DEC` and
`SUN`-`SAT` names, `7` as Sunday and `L` (last day) in the day field. When both the day and the
weekday field restrict, a day matching either fires (Vixie cron's rule). An expression that can
never fire is refused here, so every accepted one has a next run.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
# (low, high, names offset by low) per field, in written order.
_FIELDS: tuple[tuple[int, int, tuple[str, ...]], ...] = (
    (0, 59, ()), (0, 23, ()), (1, 31, ()), (1, 12, _MONTHS), (0, 7, _DAYS), (0, 59, ()))
_LAST = 32  # the day field's `L`
_ATOM = re.compile(r"^(\*|[a-z0-9]+(?:-[a-z0-9]+)?)(?:/(\d+))?$")
# Leap days on a given weekday recur within 28 years; past that, no day matches.
_SEARCH_DAYS = 366 * 29


class CronSyntaxError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class CronExpr:
    seconds: frozenset[int]
    minutes: frozenset[int]
    hours: frozenset[int]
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
        seconds = sets[5] if len(sets) == 6 else frozenset({0})
        weekdays = frozenset(d % 7 for d in sets[4])
        parsed = cls(seconds, sets[0], sets[1], sets[2], sets[3], weekdays,
                     any_day=sets[2] >= frozenset(range(1, 32)), any_weekday=len(weekdays) == 7)
        if parsed.next_after(datetime(2000, 1, 1)) is None:
            raise CronSyntaxError("failed to find next date")
        return parsed

    def _day_matches(self, day: date) -> bool:
        if day.month not in self.months:
            return False
        last = calendar.monthrange(day.year, day.month)[1]
        by_day = day.day in self.days or (_LAST in self.days and day.day == last)
        by_weekday = (day.weekday() + 1) % 7 in self.weekdays
        if self.any_day or self.any_weekday:
            return by_day and by_weekday
        return by_day or by_weekday

    def next_after(self, wall: datetime) -> datetime | None:
        """The first wall-clock time strictly after *wall* (naive) the expression matches."""
        start = wall.replace(microsecond=0) + timedelta(seconds=1)
        day = start.date()
        for _ in range(_SEARCH_DAYS):
            if self._day_matches(day):
                floor = start.time() if day == start.date() else time(0)
                if (hit := self._time_on(floor)) is not None:
                    return datetime.combine(day, hit)
            day += timedelta(days=1)
        return None

    def _time_on(self, floor: time) -> time | None:
        for hour in sorted(h for h in self.hours if h >= floor.hour):
            for minute in sorted(self.minutes):
                for second in sorted(self.seconds):
                    if time(hour, minute, second) >= floor:
                        return time(hour, minute, second)
        return None


def _field(text: str, index: int, expr: str) -> frozenset[int]:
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
            first, last = low, high if index != 4 else 6
        else:
            ends = [_value(v, low, names, expr) for v in span.split("-")]
            first, last = ends[0], ends[-1]
            if match[2] and len(ends) == 1:
                last = high
            if any(not low <= v <= high for v in ends):
                raise CronSyntaxError(f"[{expr}] is not acceptable, out of range")
        values.update(_walk(first, last, step, low, high))
    return frozenset(values)


def _value(token: str, low: int, names: tuple[str, ...], expr: str) -> int:
    if token.isdigit():
        return int(token)
    if token[:3] in names and len(token) == 3:
        return names.index(token[:3]) + low
    raise CronSyntaxError(f"[{expr}] is not acceptable")


def _walk(first: int, last: int, step: int, low: int, high: int) -> list[int]:
    """`first..last` by *step*; a reversed range runs to the top of the field and wraps."""
    if first <= last:
        return list(range(first, last + 1, step))
    span = list(range(first, high + 1)) + list(range(low, last + 1))
    return span[::step]
