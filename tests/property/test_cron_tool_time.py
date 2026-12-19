"""Time in cron jobs the tool writes: one timestamp string, one instant (CRON-2); an accepted
schedule always has a next run after its base (CRON-3)."""

import json
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.registry.types import ConversationState, ToolContext
from hermes.tools.scheduling.tool import schedule as _schedule
from hermes.tools.scheduling.tool.manage import cronjob_manage

ZONES = ["UTC", "Asia/Tokyo", "America/New_York", "Europe/London", "Australia/Lord_Howe", "Asia/Kolkata",
         "America/St_Johns", "Pacific/Chatham"]


def _ctx(home: Path, environ: dict[str, str]) -> ToolContext:
    return ToolContext(home=Home.at(home), cwd=home, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                       session_id="s", platform="cli", state=ConversationState())


def _call(ctx: ToolContext, **args: Any) -> dict[str, Any]:
    return json.loads(cronjob_manage(args, ctx))


def _jobs(home: Path) -> list[dict[str, Any]]:
    return json.loads((home / "cron" / "jobs.json").read_text())["jobs"]


@settings(max_examples=60, deadline=None)
@given(zone=st.sampled_from(ZONES), host=st.sampled_from(ZONES), pinned=st.none() | st.sampled_from(ZONES),
       days=st.integers(2, 3000), minute=st.integers(0, 24 * 60 - 1))
@example(zone="Asia/Tokyo", host="UTC", pinned=None, days=1269, minute=9 * 60)  # 2030-06-01T09:00 wall
@example(zone="UTC", host="UTC", pinned="America/New_York", days=94, minute=150)  # 2027-03-14T02:30: skipped
@example(zone="Europe/London", host="Asia/Tokyo", pinned=None, days=108, minute=60)  # 2027-03-28T01:00: skipped
@example(zone="America/New_York", host="UTC", pinned=None, days=332, minute=90)  # 2027-11-07T01:30: shown twice
def test_cron2_an_offset_less_timestamp_is_one_instant(zone: str, host: str, pinned: str | None, days: int,
                                                       minute: int) -> None:
    """CRON-2. `2026-06-01T09:00` with TZ=UTC and HERMES_TIMEZONE=Asia/Tokyo was 09:00 Tokyo when
    parsed and 18:00 Tokyo when `main` read it back, so a one-shot fired 9 hours late. Created
    through the tool, an offset-less one-shot is that wall time in the job's zone (pinned, else the
    profile's), and every reader of the stored value gets the same instant.

    A wall time the zone's clock skips or shows twice is read with the offset in force before the
    change (`fold=0`) and stored spelled as typed, as `main` stores it (the differential
    test_cron_tool_vs_main.py, `c-iso-gap`). Instants are compared as epoch seconds: Python never
    finds a ZoneInfo datetime in a gap or fold equal to one with another tzinfo (PEP 495)."""
    where = ZoneInfo(pinned or zone)
    wall = (datetime(2026, 12, 10) + timedelta(days=days, minutes=minute)).replace(second=0, microsecond=0)
    if wall.replace(tzinfo=where) <= datetime.now(UTC) + timedelta(minutes=5):
        return
    text = wall.isoformat(timespec="minutes")
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        ctx = _ctx(home, {"HOME": tmp, "TZ": host, "HERMES_TIMEZONE": zone})
        args = {"timezone": pinned} if pinned else {}
        answer = _call(ctx, action="create", schedule=text, prompt="Ping", **args)
        assert answer["success"] is True, answer
        (job,) = _jobs(home)
    expected = wall.replace(tzinfo=where, fold=0)
    assert job["schedule"]["run_at"] == job["next_run_at"] == expected.isoformat()
    assert datetime.fromisoformat(job["schedule"]["run_at"]).timestamp() == expected.timestamp()
    stored = _schedule.instant(text, where)
    assert stored is not None
    assert stored.timestamp() == expected.timestamp()


@settings(max_examples=60, deadline=None)
@given(zone=st.sampled_from(ZONES), host=st.sampled_from(ZONES), minutes_ago=st.integers(1, 600))
@example(zone="Asia/Tokyo", host="UTC", minutes_ago=30)
def test_cron2_a_hand_written_next_run_is_read_in_the_profile_zone(zone: str, host: str, minutes_ago: int) -> None:
    """CRON-2 on the resume path: a paused recurring job whose hand-written, offset-less next run
    is already past (in the profile's zone) keeps that slot due on resume. `main` read it as host
    time: with TZ=UTC and Asia/Tokyo, 30 minutes ago became 8.5 hours ahead and the slot was lost."""
    where = ZoneInfo(zone)
    wall = (datetime.now(where) - timedelta(minutes=minutes_ago)).replace(tzinfo=None, microsecond=0)
    record = {"id": "handedit0001", "name": "Hand", "prompt": "x", "schedule": {"kind": "interval", "minutes": 60,
              "display": "every 60m"}, "schedule_display": "every 60m", "repeat": {"times": None, "completed": 0},
              "enabled": False, "state": "paused", "paused_at": wall.isoformat(), "next_run_at": wall.isoformat()}
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        (home / "cron").mkdir()
        (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": [record]}))
        answer = _call(_ctx(home, {"HOME": tmp, "TZ": host, "HERMES_TIMEZONE": zone}), action="resume",
                       job_id="Hand")
        assert answer["success"] is True, answer
        assert _jobs(home)[0]["next_run_at"] == wall.isoformat()


UNITS = ["m", "min", "mins", "minute", "minutes", "h", "hr", "hrs", "hour", "hours", "d", "day", "days"]
numbers = st.one_of(st.integers(0, 120), st.integers(0, 10**12)).map(str) | st.just("")
durations = st.builds(lambda n, sp, u: f"{n}{sp}{u}", numbers, st.sampled_from(["", " "]), st.sampled_from(UNITS))
days_words = st.sampled_from(["monday", "mon", "tues", "weds", "thurs", "sun", "sat", "day", "daily", "weekdays",
                              "weekend", "everyday"])
clocks = st.one_of(st.builds(lambda h, m, ap: f"{h}{m}{ap}", st.integers(0, 30).map(str),
                             st.sampled_from(["", ":00", ":30", ":61"]), st.sampled_from(["", "am", "pm"])),
                   st.sampled_from(["noon", "midnight", "midday"]))
naturals = st.builds(lambda every, ds, at, c: f"{every}{' '.join(ds)}{at}{c}", st.sampled_from(["every ", ""]),
                     st.lists(days_words, min_size=1, max_size=3), st.sampled_from([" ", " at ", ", "]), clocks)
atoms = st.one_of(st.just("*"), st.integers(0, 70).map(str), st.sampled_from(["mon", "JAN", "fri", "L", "sun"]),
                  st.builds(lambda a, b: f"{a}-{b}", st.integers(0, 61), st.integers(0, 61)),
                  st.builds(lambda a, s: f"{a}/{s}", st.sampled_from(["*", "0", "1-31", "5"]), st.integers(0, 40)))
fields = st.lists(atoms, min_size=1, max_size=3).map(",".join)
crons = st.lists(fields, min_size=5, max_size=6).map(" ".join)
schedules = st.one_of(durations, durations.map("every {}".format), durations.map("in {}".format), naturals, crons,
                      st.text(max_size=20))
bases = st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2090, 1, 1),
                     timezones=st.sampled_from([ZoneInfo(z) for z in ZONES]))


@settings(max_examples=400, deadline=None)
@given(text=schedules, base=bases, zone=st.sampled_from(ZONES))
@example(text="every 0m", base=datetime(2026, 6, 1, 9, tzinfo=UTC), zone="UTC")
@example(text="0m", base=datetime(2026, 6, 1, 9, tzinfo=UTC), zone="UTC")
@example(text="every 999999999d", base=datetime(2026, 6, 1, 9, tzinfo=UTC), zone="UTC")
@example(text="0 0 31 2 *", base=datetime(2026, 6, 1, 9, tzinfo=UTC), zone="UTC")
@example(text="30 2 * * *", base=datetime(2026, 3, 8, 1, 59, tzinfo=ZoneInfo("America/New_York")),
         zone="America/New_York")
@example(text="30 1 * * *", base=datetime(2026, 11, 1, 1, 45, fold=1, tzinfo=ZoneInfo("America/New_York")),
         zone="America/New_York")
def test_cron3_an_accepted_schedule_runs_strictly_after_its_base(text: str, base: datetime, zone: str) -> None:
    """CRON-3. `main` accepted `every 0m` as a 0-minute interval whose next run equalled its base
    (a fire on every tick), and `every 999999999d` raised OverflowError instead of a refusal. A
    schedule is refused with ValueError or has a next run strictly after any base, and its stored
    display parses back to the same schedule."""
    where = ZoneInfo(zone)
    try:
        schedule = _schedule.parse(text, where, base)
    except ValueError:
        return
    if isinstance(schedule, _schedule.Once):
        return
    nxt = _schedule.next_run(schedule, where, base, base)
    assert nxt is not None and datetime.fromisoformat(nxt) > base
    again = _schedule.parse(schedule.display, where, base)
    assert again == schedule or (type(again), getattr(again, "minutes", None), getattr(again, "expr", None)) == (
        type(schedule), getattr(schedule, "minutes", None), getattr(schedule, "expr", None))
