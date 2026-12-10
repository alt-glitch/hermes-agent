"""Time (CRON-1 a real zone always, CRON-2 one naive rule, CRON-15 elapsed time): a wall-clock
schedule keeps its wall time across DST, and an offset-less timestamp means one instant."""

from __future__ import annotations

import os
import time
from datetime import UTC, date, datetime, timedelta
from datetime import time as wall_time
from zoneinfo import ZoneInfo, available_timezones

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core import clock

_DST_ZONES = sorted(z for z in ("America/New_York", "Europe/London", "Europe/Berlin", "Australia/Sydney",
                                "America/Santiago", "Pacific/Auckland", "Asia/Tehran", "Australia/Lord_Howe",
                                "America/Havana", "Europe/Dublin") if z in available_timezones())
_ALL_ZONES = sorted(z for z in available_timezones() if "/" in z and not z.startswith(("Etc/", "SystemV/")))
zones = st.one_of(st.sampled_from(_DST_ZONES), st.sampled_from(_ALL_ZONES))
days = st.dates(min_value=date(2020, 1, 1), max_value=date(2035, 12, 31))


def _transitions() -> list[int]:
    """Epoch seconds a day before each offset change of the DST zones, 2024-2028."""
    found = []
    for name in _DST_ZONES:
        where = ZoneInfo(name)
        day = datetime(2024, 1, 1, tzinfo=UTC)
        while day.year < 2029:
            nxt = day + timedelta(days=1)
            if day.astimezone(where).utcoffset() != nxt.astimezone(where).utcoffset():
                found.append(int(day.timestamp()))
            day = nxt
    return found


instants = st.one_of(
    st.integers(int(datetime(2020, 1, 1, tzinfo=UTC).timestamp()),
                int(datetime(2035, 12, 31, tzinfo=UTC).timestamp())),
    st.tuples(st.sampled_from(_transitions()), st.integers(-86400, 86400)).map(sum),
).map(clock.Instant)


@settings(max_examples=200, deadline=None)
@given(zones, instants)
@example("America/New_York", clock.Instant(datetime(2026, 3, 8, 14, tzinfo=UTC).timestamp()))
def test_an_unset_zone_is_the_hosts_real_zone_with_its_rules(name: str, instant: clock.Instant) -> None:
    host = clock.zone(None, environ={"TZ": name})
    assert instant.at(host).utcoffset() == instant.at(ZoneInfo(name)).utcoffset()
    assert clock.zone(f":{name}", environ={}) == ZoneInfo(name)


def test_this_hosts_zone_is_a_zone_with_rules_not_a_fixed_offset() -> None:
    assert isinstance(clock.host_zone({}), ZoneInfo)


@settings(max_examples=300, deadline=None)
@given(zones, days, st.integers(0, 23), st.sampled_from([0, 15, 30, 45]))
@example("America/New_York", date(2026, 3, 7), 9, 0)   # 9:00 ran at 10:00 EDT on 03-08 with the zone unset
@example("America/New_York", date(2026, 3, 7), 2, 30)  # the skipped hour
@example("America/New_York", date(2026, 10, 31), 1, 30)  # the repeated hour
def test_a_daily_wall_clock_schedule_fires_once_per_local_day_at_its_time(name: str, start: date, hour: int,
                                                                        minute: int) -> None:
    where = ZoneInfo(name)
    at = wall_time(hour, minute)
    fires = [clock.wall_on(start + timedelta(days=n), at, where) for n in range(4)]
    for n, fire in enumerate(fires):
        local = fire.at(where)
        assert local.date() == start + timedelta(days=n)
        naive = datetime.combine(local.date(), at)
        exists = clock.Instant.of(naive.replace(tzinfo=where)).at(where).replace(tzinfo=None) == naive
        if exists:
            assert local.time() == at  # at its wall time, first occurrence on a repeated hour
            assert local.fold == 0
        else:
            assert local.time() > at  # a skipped time fires just after the gap, the same day
    assert fires == sorted(set(fires))


@settings(max_examples=200, deadline=None)
@given(st.datetimes(min_value=datetime(2020, 1, 1), max_value=datetime(2035, 1, 1)), zones,
       st.sampled_from(["UTC", "America/New_York", "Asia/Tokyo", "Europe/Berlin"]))
@example(datetime(2026, 6, 1, 9, 0), "Asia/Tokyo", "UTC")  # one reader gave 09:00+09:00, another 18:00+09:00
def test_an_offset_less_timestamp_is_a_wall_time_in_the_named_zone_on_every_path(naive: datetime, name: str,
                                                                               host_tz: str) -> None:
    where = ZoneInfo(name)
    saved = os.environ.get("TZ")
    os.environ["TZ"] = host_tz
    time.tzset()
    try:
        from_text = clock.parse_instant(naive.isoformat(), where)
        from_datetime = clock.parse_instant(naive, where)
        from_wall = clock.wall_instant(naive, where)
    finally:
        if saved is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = saved
        time.tzset()
    assert from_text == from_datetime == from_wall == clock.parse_instant(naive.isoformat(), where)
    aware = naive.replace(tzinfo=where, fold=0)
    assert from_text == clock.Instant(aware.timestamp())
    # An explicit offset is that instant whatever zone the caller names.
    stamped = clock.parse_instant(aware.astimezone(UTC).isoformat().replace("+00:00", "Z"), ZoneInfo("Asia/Kolkata"))
    assert stamped == from_text


@settings(max_examples=300, deadline=None)
@given(instants, st.sampled_from(_DST_ZONES), st.integers(0, 10 * 86400))
@example(clock.Instant(datetime(2026, 3, 7, 17, tzinfo=UTC).timestamp()), "America/New_York", 86400)
def test_elapsed_time_is_epoch_arithmetic_across_transitions(start: clock.Instant, name: str, seconds: int) -> None:
    where = ZoneInfo(name)
    later = start + seconds
    assert later - start == seconds
    assert clock.Instant.of(start.at(where)) == start  # a zone round trip keeps the instant, fold and all
    assert clock.Instant.of(later.at(where)) == later


def test_the_deadline_clock_never_goes_back() -> None:
    readings = [clock.deadline_clock() for _ in range(1000)]
    assert readings == sorted(readings)
