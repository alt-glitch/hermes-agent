"""The one truth table for scalars read from config files, environment variables and wire params.

A value that does not parse means *default*, never a guess: `"disabled"` is False, `"maybe"` is
the default, `True` is not the integer 1, and `"3"` is the integer 3.
"""

from __future__ import annotations

import math
import re
from typing import Final

from hermes.core.units import Seconds

TRUE_WORDS: Final = frozenset({"1", "true", "yes", "on", "y", "enable", "enabled"})
FALSE_WORDS: Final = frozenset({"0", "false", "no", "off", "n", "disable", "disabled"})

# Generous but finite: a duration past this is a typo, and datetime arithmetic overflows near it.
MAX_DURATION_SECONDS: Final = 100 * 366 * 86400

_UNITS: Final = {
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
    "d": 86400, "day": 86400, "days": 86400,
    "w": 604800, "week": 604800, "weeks": 604800,
}
_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)\s*([a-z]+)?")


def parse_bool(value: object, default: bool = False) -> bool:
    """`bool` as itself; a number is true unless zero (NaN is *default*); a word from
    `TRUE_WORDS`/`FALSE_WORDS` in any case and spacing; anything else (None, `""`, an unknown
    word, a list) is *default*."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, float):
        return default if math.isnan(value) else value != 0
    if isinstance(value, str):
        word = value.strip().lower()
        if word in TRUE_WORDS:
            return True
        if word in FALSE_WORDS:
            return False
    return default


def parse_int(value: object, default: int, *, lo: int | None = None, hi: int | None = None) -> int:
    """An integer from an int, an integral finite float, or decimal text (`" +3 "`); `bool`,
    other text, other types, and values outside `[lo, hi]` are *default*."""
    if isinstance(value, bool):
        return default
    integral_float = isinstance(value, float) and math.isfinite(value) and value.is_integer()
    decimal_text = isinstance(value, str) and re.fullmatch(r"\s*[+-]?[0-9]+\s*", value, re.ASCII) is not None
    if not (isinstance(value, int) or integral_float or decimal_text):
        return default
    number = int(value)
    if (lo is not None and number < lo) or (hi is not None and number > hi):
        return default
    return number


def parse_float(value: object, default: float, *, lo: float | None = None, hi: float | None = None) -> float:
    """A finite float from a number or decimal text; `bool`, NaN, infinities, other text and
    values outside `[lo, hi]` are *default*."""
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return default
    else:
        return default
    if not math.isfinite(number) or (lo is not None and number < lo) or (hi is not None and number > hi):
        return default
    return number


def parse_duration(text: object, *, unit: str = "s") -> Seconds:
    """Seconds from `"90"`, `"30s"`, `"5 min"`, `"1h30m"`, `"1.5h"`, `"2 days"`. A bare number is in
    *unit*. Raises `ValueError` for anything else, and for a total of zero, a negative value, or
    more than `MAX_DURATION_SECONDS` (callers that allow zero catch it explicitly)."""
    if isinstance(text, bool) or not isinstance(text, (str, int, float)):
        raise ValueError(f"not a duration: {text!r}")
    source = str(text).strip().lower()
    position, total = 0, 0.0
    while position < len(source):
        match = _DURATION_PART.match(source, position)
        if match is None:
            raise ValueError(f"not a duration: {text!r}")
        name = match[2] or unit
        if name not in _UNITS:
            raise ValueError(f"unknown duration unit {name!r} in {text!r}")
        total += float(match[1]) * _UNITS[name]
        position = match.end()
        while position < len(source) and source[position] in " ,":
            position += 1
    if not source or not 0 < total <= MAX_DURATION_SECONDS:
        raise ValueError(f"duration out of range: {text!r}")
    return Seconds(total)
