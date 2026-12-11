"""Numbers that carry a unit: durations in seconds or milliseconds, instants as epoch seconds or
epoch milliseconds, sizes in bytes. Each is a `NewType` (free at run time, accepted wherever a
plain number is) made by one function that checks it; only the conversion functions cross units,
so a millisecond count can never be passed where seconds are expected.

Arithmetic on two values of a unit gives a plain number back; brand the result again with the
unit's function (`seconds(a + b)`). For calendar work (zones, wall clocks) use `clock.Instant`.
"""

from __future__ import annotations

import math
from typing import Final, NewType

Seconds = NewType("Seconds", float)
"""An amount of time in seconds (fractions allowed; signed, as an offset may point back)."""
Millis = NewType("Millis", int)
"""An amount of time in whole milliseconds (signed)."""
EpochSeconds = NewType("EpochSeconds", float)
"""An instant: seconds since 1970-01-01 UTC (how `state.db` stores times)."""
EpochMillis = NewType("EpochMillis", int)
"""An instant: milliseconds since 1970-01-01 UTC (how JavaScript clients and kanban store times)."""
ByteCount = NewType("ByteCount", int)
"""A size in bytes."""

# The epoch window an instant may fall in (1970 up to the year 2103): anything outside is a unit
# mistake (milliseconds read as seconds land around the year 50,000).
EPOCH_MAX_SECONDS: Final = 4_200_000_000.0


class UnitError(ValueError):
    """A number that cannot be the quantity it was offered as."""


def _real(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise UnitError(f"{what}: not a number ({type(value).__name__})")
    number = float(value)
    if not math.isfinite(number):
        raise UnitError(f"{what}: not finite ({value!r})")
    return number


def seconds(value: object) -> Seconds:
    """An amount of seconds (signed: an offset may point back); refuses NaN, infinities, booleans
    and non-numbers. A setting that must not be negative says so where it is parsed."""
    return Seconds(_real(value, "seconds"))


def millis(value: object) -> Millis:
    """An amount of milliseconds (signed); a float is rounded to the nearest millisecond."""
    return Millis(round(_real(value, "milliseconds")))


def epoch_seconds(value: object) -> EpochSeconds:
    """An instant in epoch seconds; refuses one outside 1970..2103 (a millisecond value given as
    seconds is the usual cause)."""
    number = _real(value, "epoch seconds")
    if not 0.0 <= number <= EPOCH_MAX_SECONDS:
        raise UnitError(f"epoch seconds: {value!r} is outside 1970..2103 (milliseconds?)")
    return EpochSeconds(number)


def epoch_millis(value: object) -> EpochMillis:
    number = _real(value, "epoch milliseconds")
    if not 0.0 <= number <= EPOCH_MAX_SECONDS * 1000:
        raise UnitError(f"epoch milliseconds: {value!r} is outside 1970..2103")
    return EpochMillis(round(number))


def byte_count(value: object) -> ByteCount:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise UnitError(f"bytes: not a non-negative integer ({value!r})")
    return ByteCount(value)


def to_millis(duration: Seconds) -> Millis:
    return Millis(round(duration * 1000))


def to_seconds(duration: Millis) -> Seconds:
    return Seconds(duration / 1000)


def epoch_to_millis(instant: EpochSeconds) -> EpochMillis:
    return EpochMillis(round(instant * 1000))


def epoch_to_seconds(instant: EpochMillis) -> EpochSeconds:
    return EpochSeconds(instant / 1000)
