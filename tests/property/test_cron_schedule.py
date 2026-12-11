"""The schedule's occurrence function (CRON-1 DST, CRON-2 one naive rule, CRON-3 next strictly after).

Two oracles, each independent of `hermes.cron.schedule`'s search:

- a brute-force walk over every wall minute the generated hour/minute/weekday sets name, around
  the instant asked about, each resolved with `fold=0` in the zone: the definition of a cron
  occurrence written out longhand (`schedule.py` docstring), checked across generated DST
  transitions in zones with gaps, folds, half-hour and negative DST and a skipped day;
- croniter 6.2.4 (what `main` scheduled with) for the expression grammar, in UTC.
"""
from __future__ import annotations

import functools
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from croniter import croniter
from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.clock import Instant, parse_instant
from hermes.cron import schedule as sch

_DST_ZONES = ("America/New_York", "Europe/London", "Europe/Dublin", "Australia/Lord_Howe", "Pacific/Apia",
              "America/Santiago", "Asia/Tehran", "Pacific/Chatham", "America/St_Johns", "Africa/Casablanca",
              "Europe/Berlin", "Australia/Sydney", "America/Havana")
_OTHER_ZONES = ("UTC", "Asia/Kolkata", "Asia/Tokyo", "America/Los_Angeles")
_ALL_DAYS = frozenset(range(7))
_EPOCHS = st.integers(int(datetime(2015, 1, 1, tzinfo=UTC).timestamp()),
                      int(datetime(2030, 1, 1, tzinfo=UTC).timestamp()))


def _utc(*parts: int) -> Instant:
    return Instant(datetime(*parts, tzinfo=UTC).timestamp())


@functools.cache
def _transitions(name: str) -> tuple[int, ...]:
    """Epoch seconds of each offset change of zone *name*, 2010-2031 (hourly scan, then minute)."""
    where = ZoneInfo(name)
    found = []
    t = int(datetime(2010, 1, 1, tzinfo=UTC).timestamp())
    end = int(datetime(2031, 1, 1, tzinfo=UTC).timestamp())
    prev = datetime.fromtimestamp(t, where).utcoffset()
    while t < end:
        nxt = datetime.fromtimestamp(t + 3600, where).utcoffset()
        if nxt != prev:
            m = t
            while datetime.fromtimestamp(m, where).utcoffset() == prev:
                m += 60
            found.append(m)
            prev = nxt
        t += 3600
    return tuple(found)


@st.composite
def zone_and_instant(draw: st.DrawFn) -> tuple[str, Instant]:
    name = draw(st.sampled_from(_DST_ZONES + _OTHER_ZONES))
    edges = _transitions(name)
    if edges and draw(st.booleans()):
        base = draw(st.sampled_from(edges)) + draw(st.integers(-3 * 86400, 3 * 86400))
    else:
        base = draw(st.integers(int(datetime(2012, 1, 1, tzinfo=UTC).timestamp()),
                                int(datetime(2030, 1, 1, tzinfo=UTC).timestamp())))
    return name, Instant(float(base))


# Hours near transitions (0-4) weighted in, so gap and fold wall times come up often.
hour_sets = st.sets(st.one_of(st.integers(0, 4), st.integers(0, 23)), min_size=1, max_size=4)
minute_sets = st.one_of(st.sets(st.sampled_from([0, 15, 30, 45]), min_size=1, max_size=4),
                        st.sets(st.integers(0, 59), min_size=1, max_size=3))
weekday_sets = st.one_of(st.just(frozenset(range(7))), st.frozensets(st.integers(0, 6), min_size=1))


def _expr(minutes: set[int], hours: set[int], weekdays: frozenset[int]) -> str:
    dow = "*" if len(weekdays) == 7 else ",".join(str(d) for d in sorted(weekdays))
    return f"{','.join(map(str, sorted(minutes)))} {','.join(map(str, sorted(hours)))} * * {dow}"


def _oracle(minutes: set[int], hours: set[int], weekdays: frozenset[int], name: str, after: Instant) -> Instant:
    where = ZoneInfo(name)
    day = after.at(where).date() - timedelta(days=2)
    best = None
    for offset in range(14):
        d = day + timedelta(days=offset)
        if (d.weekday() + 1) % 7 not in weekdays:
            continue
        for h in hours:
            for m in minutes:
                t = datetime(d.year, d.month, d.day, h, m, tzinfo=where, fold=0).timestamp()
                if t > after.epoch and (best is None or t < best):
                    best = t
    assert best is not None
    return Instant(best)


@settings(max_examples=600, deadline=None)
@given(minute_sets, hour_sets, weekday_sets, zone_and_instant())
@example({30}, {2}, _ALL_DAYS, ("America/New_York", _utc(2026, 3, 8, 6, 50)))
@example({15, 30}, {2, 3}, _ALL_DAYS, ("America/New_York", _utc(2026, 3, 8, 6, 50)))
@example({30}, {2}, _ALL_DAYS, ("America/New_York", _utc(2026, 3, 8, 7, 10)))
@example({0, 30}, {1}, _ALL_DAYS, ("America/New_York", _utc(2026, 11, 1, 6, 15)))
@example({0}, {12}, _ALL_DAYS, ("Pacific/Apia", _utc(2011, 12, 29, 12)))
def test_cron_next_is_the_first_wall_time_resolved_once_after_the_instant(
        minutes: set[int], hours: set[int], weekdays: frozenset[int], where: tuple[str, Instant]) -> None:
    """CRON-1. The next occurrence of a wall-clock schedule, for every zone setting and every
    instant around a transition, is the earliest matching local wall time resolved with fold=0
    that lies strictly after the instant."""
    name, after = where
    got = sch.next_after(sch.Cron.of(_expr(minutes, hours, weekdays)), ZoneInfo(name), after)
    assert got == _oracle(minutes, hours, weekdays, name, after), (name, after.isoformat(), got)


@settings(max_examples=150, deadline=None)
@given(st.sampled_from(_DST_ZONES), st.integers(0, 23), st.sampled_from([0, 30]), st.integers(2012, 2029))
@example("America/New_York", 9, 0, 2026)
def test_a_daily_job_fires_once_per_local_date_at_its_wall_time(name: str, hour: int, minute: int, year: int) -> None:
    """CRON-1, the bug class as users met it: `M H * * *` fires once per local day, at local H:M or,
    on the day H:M does not exist, as far past the gap as H:M was into it. Counterexample in `main`
    (`TZ=America/New_York`, no profile zone): the 9:00 job ran at 10:00 EDT on 2026-03-08."""
    where = ZoneInfo(name)
    edges = [e for e in _transitions(name) if datetime.fromtimestamp(e, UTC).year == year] or [
        int(datetime(year, 6, 1, tzinfo=UTC).timestamp())]
    start = Instant(float(edges[0] - 3 * 86400))
    fires = list(sch.occurrences(sch.Cron.of(f"{minute} {hour} * * *"), where, start, start + 6 * 86400.0))
    dates = [f.at(where).date() for f in fires]
    assert len(dates) == len(set(dates))
    assert len(fires) in (5, 6, 7)
    for fire in fires:
        local = fire.at(where)
        wanted = datetime(local.year, local.month, local.day, hour, minute, tzinfo=where, fold=0)
        assert fire.epoch == wanted.timestamp()


cron_atoms = st.one_of(st.just("*"), st.integers(0, 59).map(str),
                       st.tuples(st.integers(0, 20), st.integers(21, 59)).map(lambda r: f"{r[0]}-{r[1]}"),
                       st.integers(1, 15).map(lambda s: f"*/{s}"))


@st.composite
def cron_texts(draw: st.DrawFn) -> str:
    minute = draw(cron_atoms)
    hour = draw(st.one_of(st.just("*"), st.integers(0, 23).map(str), st.integers(1, 6).map(lambda s: f"*/{s}"),
                          st.just("9-17")))
    day = draw(st.one_of(st.just("*"), st.integers(1, 28).map(str), st.just("1,15"), st.just("L")))
    month = draw(st.one_of(st.just("*"), st.integers(1, 12).map(str), st.just("jan-jun"), st.just("*/3")))
    dow = draw(st.one_of(st.just("*"), st.integers(0, 7).map(str), st.just("mon-fri"), st.just("sat,sun"),
                         st.just("5-1")))
    return f"{minute} {hour} {day} {month} {dow}"


@settings(max_examples=400, deadline=None)
@given(cron_texts(), _EPOCHS)
@example("0 9 * * 1-5", int(datetime(2026, 12, 11, 9, 0, tzinfo=UTC).timestamp()))
def test_cron_grammar_means_what_croniter_meant(expr: str, base: int) -> None:
    """The expression grammar agrees with croniter 6.2.4 (`main`'s parser) where there is no DST."""
    ours = sch.next_after(sch.Cron.of(expr), UTC, Instant(float(base)))
    theirs = croniter(expr, datetime.fromtimestamp(base, UTC)).get_next(datetime)
    assert ours is not None and ours.epoch == theirs.timestamp(), (expr, ours, theirs)


@settings(max_examples=400, deadline=None)
@given(st.integers(1, sch.MAX_MINUTES), st.floats(0, 4e9), st.floats(-1e9, 4e9))
def test_an_interval_is_a_fixed_lattice_strictly_after(minutes: int, after: float, phase: float) -> None:
    """CRON-3. The next run of an interval is strictly after the base, at most one period later, and on
    the lattice through its phase, whatever the base and phase."""
    every = sch.Every(minutes, f"every {minutes}m")
    got = sch.next_after(every, UTC, Instant(after), Instant(phase))
    assert got is not None
    assert after < got.epoch <= after + every.seconds + 1e-3
    steps = (got.epoch - phase) / every.seconds
    assert abs(steps - round(steps)) < 1e-6 * max(1.0, abs(steps))


durations = st.tuples(st.sampled_from(["", "every ", "in "]),
                      st.one_of(st.integers(0, 3), st.integers(0, 10**12)).map(str),
                      st.sampled_from(["m", "h", "d", "min", "hours", "days", "s"])).map("".join)
naturals = st.tuples(st.sampled_from(["every ", ""]), st.sampled_from(
    ["monday", "weekdays", "mon, wed and fri", "daily", "weekend", "sun", "fri"]),
    st.sampled_from([" 9am", " at 18:30", " noon", " at 12pm", " 13pm", " 25:00", ""])).map("".join)


@settings(max_examples=500, deadline=None)
@given(st.one_of(durations, naturals, cron_texts(), st.text(max_size=20)), _EPOCHS)
@example("every 0m", 1_780_000_000)
@example("0m", 1_780_000_000)
@example("every 999999999d", 1_780_000_000)
def test_an_accepted_schedule_always_has_a_next_run_and_round_trips(text: str, base: int) -> None:
    """CRON-3. Every text either parses or raises `ScheduleError` (never `OverflowError`); a recurring
    schedule's next run is strictly after any base; the stored record reads back as the same
    schedule. Counterexamples in `main`: `every 0m` was accepted and fired on every tick, and
    `every 999999999d` raised `OverflowError`."""
    where = ZoneInfo("America/New_York")
    now = Instant(float(base))
    try:
        parsed = sch.parse(text, where, now)
    except sch.ScheduleError:
        return
    assert sch.from_stored(sch.to_stored(parsed), where) == parsed
    if not isinstance(parsed, sch.Once):
        for probe in (now, now + 1e7, now + -1e7):
            nxt = sch.next_after(parsed, where, probe, now)
            assert nxt is not None and nxt > probe


@settings(max_examples=300, deadline=None)
@given(st.datetimes(min_value=datetime(2015, 1, 1), max_value=datetime(2035, 1, 1)),
       st.sampled_from(_DST_ZONES + _OTHER_ZONES))
@example(datetime(2026, 6, 1, 9, 0), "Asia/Tokyo")
@example(datetime(2026, 3, 8, 2, 30), "America/New_York")
def test_an_offset_less_timestamp_means_one_instant_on_every_path(naive: datetime, name: str) -> None:
    """CRON-2. A one-shot typed without an offset, the same text stored as `run_at`, and a hand-edited
    `run_at` all mean the wall time in the job's zone. Counterexample in `main` (`TZ=UTC`, profile
    zone Asia/Tokyo): `2026-06-01T09:00` meant 09:00+09:00 to the parser and 18:00+09:00 to the due
    check, so the job fired 9 h late."""
    where = ZoneInfo(name)
    text = naive.replace(microsecond=0).isoformat()
    typed = sch.parse(text, where, Instant(0.0))
    assert isinstance(typed, sch.Once)
    stored_raw = sch.from_stored({"kind": "once", "run_at": text}, where)
    stored_ours = sch.from_stored(sch.to_stored(typed), where)
    assert typed.at == stored_raw.at == stored_ours.at == parse_instant(text, where)


def test_a_one_shot_has_one_occurrence() -> None:
    once = sch.parse("2030-01-02T03:04:00+00:00", UTC, Instant(0.0))
    at = Instant(datetime(2030, 1, 2, 3, 4, tzinfo=UTC).timestamp())
    assert sch.next_after(once, UTC, at + -1.0) == at
    assert sch.next_after(once, UTC, at) is None
    assert list(sch.occurrences(once, UTC, Instant(0.0), at + 1e9)) == [at]
    assert date(2030, 1, 2) == at.at(UTC).date()
