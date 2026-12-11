"""Instants and zones.

Three rules remove the time bug classes by construction:

- A zone is always a real IANA zone with its DST rules (`zone()`): the configured name, else the
  host's (`TZ`, `/etc/localtime`, `/etc/timezone`), never the fixed offset `astimezone()` gives,
  which is what made a 9:00 job run at 10:00 after spring-forward.
- A timestamp without an offset is a wall time in the zone the caller names (`parse_instant`,
  `wall_instant`): one rule for every reader, and the host zone never leaks in.
- Durations are arithmetic on an epoch (`Instant`), never on local datetimes, so DST cannot
  stretch or shrink an elapsed interval; expiry within a process uses `deadline_clock()`.
"""

from __future__ import annotations

import os
import re
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, tzinfo
from datetime import time as wall_time
from typing import Final, overload
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from hermes.core.units import EpochMillis, EpochSeconds, Seconds

_ZONEINFO_PART: Final = re.compile(r"/zoneinfo/(.+)$")


class UnknownZone(ValueError):
    """A zone name the tz database does not know."""


def named_zone(name: str) -> ZoneInfo:
    """The IANA zone *name* (`America/New_York`, `UTC`); `UnknownZone` otherwise."""
    try:
        return ZoneInfo(name.strip().removeprefix(":"))
    except (ZoneInfoNotFoundError, ValueError, OSError) as error:
        raise UnknownZone(f"unknown timezone {name!r}") from error


def _zone_from_tz_variable(value: str) -> ZoneInfo | None:
    value = value.strip().removeprefix(":")
    if not value:
        return None
    if value.startswith("/"):
        match = _ZONEINFO_PART.search(value)
        if match:
            try:
                return ZoneInfo(match[1])
            except (ZoneInfoNotFoundError, ValueError, OSError):
                pass
        try:
            with open(value, "rb") as handle:
                return ZoneInfo.from_file(handle, key=value)
        except (OSError, ValueError):
            return None
    try:
        return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


_HOST_MEMO: tuple[str, tzinfo] | None = None


def host_zone(environ: Mapping[str, str] = os.environ) -> tzinfo:
    """The host's zone with its rules: `TZ`, then `/etc/localtime` (by the name its link spells,
    else its own TZif rules), then `/etc/timezone`. Windows without `TZ` and a host with none of
    these get UTC."""
    global _HOST_MEMO
    tz_variable = environ.get("TZ", "")
    memo = _HOST_MEMO
    if memo is not None and memo[0] == tz_variable:
        return memo[1]
    found: tzinfo | None = _zone_from_tz_variable(tz_variable)
    if found is None and sys.platform != "win32":
        found = _zone_from_tz_variable(os.path.realpath("/etc/localtime")) if os.path.exists("/etc/localtime") else None
        if found is None:
            try:
                with open("/etc/timezone", encoding="utf-8") as handle:
                    found = _zone_from_tz_variable(handle.read())
            except (OSError, UnicodeDecodeError):
                found = None
    zone_found = found if found is not None else UTC
    _HOST_MEMO = (tz_variable, zone_found)
    return zone_found


def zone(name: str | None = None, *, environ: Mapping[str, str] = os.environ) -> tzinfo:
    """The configured zone *name* when it names one, else the host zone. An unknown name raises
    `UnknownZone`: the caller decides whether to warn and fall back (`zone_or_host`)."""
    return named_zone(name) if name and name.strip() else host_zone(environ)


def zone_or_host(name: str | None, *, environ: Mapping[str, str] = os.environ) -> tuple[tzinfo, bool]:
    """`(zone, valid)`: the named zone, or the host zone with `valid` False when *name* is set but
    unknown, so a config typo never stops a scheduler."""
    try:
        return zone(name, environ=environ), True
    except UnknownZone:
        return host_zone(environ), False


@dataclass(frozen=True, slots=True, order=True)
class Instant:
    """A point in time: seconds since the Unix epoch. Adding seconds measures elapsed real time."""

    epoch: float

    @classmethod
    def now(cls) -> Instant:
        return cls(time.time())

    @classmethod
    def of(cls, moment: datetime) -> Instant:
        """An aware datetime's instant; a naive one raises `ValueError` (name its zone with
        `wall_instant`)."""
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise ValueError(f"naive datetime {moment.isoformat()} has no zone")
        return cls(moment.timestamp())

    def at(self, where: tzinfo = UTC) -> datetime:
        return datetime.fromtimestamp(self.epoch, where)

    def isoformat(self, where: tzinfo = UTC) -> str:
        return self.at(where).isoformat()

    @classmethod
    def from_epoch_millis(cls, ms: EpochMillis) -> Instant:
        return cls(ms / 1000)

    @property
    def epoch_seconds(self) -> EpochSeconds:
        return EpochSeconds(self.epoch)

    @property
    def epoch_millis(self) -> EpochMillis:
        return EpochMillis(round(self.epoch * 1000))

    def __add__(self, duration: Seconds) -> Instant:
        """The instant *duration* later. Only `Seconds` add: a bare number has no unit."""
        return Instant(self.epoch + duration)

    @overload
    def __sub__(self, other: Instant) -> float: ...
    @overload
    def __sub__(self, other: Seconds) -> Instant: ...
    def __sub__(self, other: Instant | Seconds) -> float | Instant:
        """`a - b`: seconds from instant *b* to *a* (negative when *b* is later); `a - Seconds`:
        the instant that much earlier."""
        if isinstance(other, Instant):
            return self.epoch - other.epoch
        return Instant(self.epoch - other)


def wall_instant(local: datetime, where: tzinfo) -> Instant:
    """The instant a wall clock in *where* shows *local* (naive). A time skipped by a forward
    transition is read with the offset in force before it, which lands as far past the gap as
    it was into it; a repeated time is its first occurrence."""
    if local.tzinfo is not None:
        raise ValueError("wall_instant takes a naive datetime")
    return Instant(local.replace(tzinfo=where, fold=0).timestamp())


def wall_on(day: date, at: wall_time, where: tzinfo) -> Instant:
    """`wall_instant` of *day* at *at*: the occurrence of a daily wall-clock schedule."""
    return wall_instant(datetime.combine(day, at.replace(tzinfo=None)), where)


def parse_instant(value: object, where: tzinfo) -> Instant:
    """An instant from an ISO 8601 string (`Z` or an offset: that instant; none: a wall time in
    *where*), an aware or naive datetime (same rule), or epoch seconds (int or float). Raises
    `ValueError` for anything else."""
    if isinstance(value, bool):
        raise ValueError(f"not a timestamp: {value!r}")
    if isinstance(value, (int, float)):
        return Instant(float(value))
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip())
        except ValueError as error:
            raise ValueError(f"not an ISO 8601 timestamp: {value!r}") from error
    if isinstance(value, datetime):
        return Instant.of(value) if value.tzinfo is not None else wall_instant(value, where)
    raise ValueError(f"not a timestamp: {value!r}")


def now(where: tzinfo | None = None) -> datetime:
    """The current time, aware, in *where* (default: the host zone)."""
    return datetime.now(where if where is not None else host_zone())


# Linux CLOCK_BOOTTIME and Darwin CLOCK_MONOTONIC count suspend (Python's monotonic() does not on
# Darwin); Windows' monotonic already does. Chosen once so a deadline never changes clock domain.
_DEADLINE_CLOCK: Final = time.CLOCK_MONOTONIC if sys.platform == "darwin" else getattr(time, "CLOCK_BOOTTIME", None)


def deadline_clock() -> float:
    """Seconds on a process-local clock that counts host suspend. The epoch is unspecified:
    never persist it or compare it with another clock."""
    return time.clock_gettime(_DEADLINE_CLOCK) if _DEADLINE_CLOCK is not None else time.monotonic()


_SURROGATE: Final = re.compile(r"[\ud800-\udfff]")
_ESCAPED_BYTES: Final = re.compile(r"[\x00-\x7f\udc80-\udcff]*")


def _repair_surrogates(text: str, encoding: str | None = None) -> str:
    """Locale text made UTF-8 safe; the same object when it already is. Windows returns zone names
    in the ANSI code page, which a UTF-8 locale decodes into lone surrogates: recover those bytes
    with *encoding* (default: the locale codec), else replace each surrogate with U+FFFD."""
    if text.isascii() or not _SURROGATE.search(text):
        return text
    if _ESCAPED_BYTES.fullmatch(text):
        import locale

        try:
            return text.encode("ascii", "surrogateescape").decode(encoding or locale.getencoding())
        except (LookupError, UnicodeError):
            pass
    return _SURROGATE.sub("\ufffd", text)


def safe_strftime(value: datetime, fmt: str) -> str:
    """`value.strftime(fmt)` that never raises over locale text and never returns lone surrogates.
    Byte-identical to `strftime` for valid text (the system prompt embeds it and must stay
    cache-stable); a zone name that cannot be encoded is rendered from its repaired form."""
    try:
        return _repair_surrogates(value.strftime(fmt))
    except UnicodeEncodeError:
        name = _repair_surrogates(value.tzname() or "").replace("%", "%%")
        return _repair_surrogates(value.strftime(re.sub(r"%([%Z])", lambda m: name if m[1] == "Z" else "%%", fmt)))
