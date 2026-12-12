"""A machine asleep through ten occurrences: when it wakes, the job runs once (or not at all when it
does not catch up), and the slots it slept through are one `missed xN` row in `main`'s words, never ten
runs and never silence (CRON-6; `main`'s policy, `_refs/tmp/cron/r2/survey-failures.md` section 6).

Real files, a real `executions.db`, the scheduler's own tick with the clock moved."""
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from hermes.core.clock import Instant
from hermes.core.home import Home
from hermes.core.units import seconds
from hermes.cron.ledger import Owner, Status
from hermes.cron.scheduler import Scheduler, Settings
from hermes.store.cron import open_executions
from hermes.tools.scheduling import jobs as jobfile

START = Instant(datetime(2026, 12, 11, 9, 0, tzinfo=UTC).timestamp())


def _home(tmp: Path, **extra: object) -> Path:
    (tmp / "cron").mkdir(parents=True)
    job = {"id": "a1b2c3d4e5f6", "name": "every-half-hour", "prompt": "p", "deliver": "local", "enabled": True,
           "schedule": {"kind": "interval", "minutes": 30, "display": "every 30m"}, "created_at": START.isoformat(UTC),
           "next_run_at": (START + seconds(1800.0)).isoformat(UTC), "repeat": {"times": None, "completed": 0}, **extra}
    (tmp / "cron" / "jobs.json").write_text(json.dumps({"jobs": [job]}))
    return tmp


@pytest.mark.parametrize(("extra", "runs", "missed"), [
    ({}, 1, "missed \u00d79 (collapsed into one catch-up run)"),
    ({"catch_up": False}, 0, "missed \u00d710 (skipped, catch-up off; next run "),
])
def test_ten_slots_asleep(tmp_path: Path, extra: dict, runs: int, missed: str) -> None:
    home = _home(tmp_path, **extra)
    # Slots 09:30 ... 14:00 all passed while asleep; it wakes 20 minutes after the last, past its grace.
    woke = START + seconds(1800.0 * 10 + 1200.0)
    ledger = open_executions(home)
    try:
        sched = Scheduler(jobfile.Store(Home.at(home), lambda: woke.at(UTC)), ledger, Owner("me", 1, 1), UTC,
                          Settings(), clock=lambda: woke)
        fires, _ = sched.tick(woke)
        assert len(fires) == runs
        rows = ledger.history("a1b2c3d4e5f6", 50)
        booked = [r for r in rows if r.status is Status.MISSED]
        assert len(booked) == 1 and (booked[0].error or "").startswith(missed), booked
        again, _ = sched.tick(woke + seconds(5.0))   # waking again changes nothing
        assert again == [] and len(ledger.history("a1b2c3d4e5f6", 50)) == len(rows)
    finally:
        ledger.close()


@pytest.mark.parametrize(("late", "kind"), [(10.0, "on_time"), (420.0, "late"), (1200.0, "catch_up")])
def test_the_dispatch_says_how_late_it_ran(tmp_path: Path, late: float, kind: str) -> None:
    """`main`'s `last_dispatch` (#99879), which `hermes cron list` and `cron status` show: within 5 minutes
    `on_time`, within the job's grace (15 minutes for every 30m) `late`, past it `catch_up`."""
    home = _home(tmp_path)
    slot = START + seconds(1800.0)
    woke = slot + seconds(late)
    ledger = open_executions(home)
    try:
        sched = Scheduler(jobfile.Store(Home.at(home), lambda: woke.at(UTC)), ledger, Owner("me", 1, 1), UTC,
                          Settings(), clock=lambda: woke)
        fires, _ = sched.tick(woke)
        assert len(fires) == 1
        stored = json.loads((home / "cron" / "jobs.json").read_text())["jobs"][0]
        assert stored["last_dispatch"] == {"scheduled_at": slot.isoformat(UTC), "dispatched_at": woke.isoformat(UTC),
                                           "lateness_seconds": late, "kind": kind}
    finally:
        ledger.close()
