"""The scheduler under `hermes pause` (the emergency stop, `<home>/ESTOP`), with real files and a real
`executions.db`: while paused a pass books and claims no scheduled occurrence (`main`'s tick returns before
dispatch: cron/scheduler_tick.py), yet a run a person or a webhook asked for still runs (`main` runs those at once,
outside its tick: 95fd5d6816 keeps them an operator's override); after `hermes resume` what fell due meanwhile is
owed once (the catch-up policy decides it, as for a machine that was asleep). Before this nothing in `hermes.cron`
read the sentinel and a paused install kept firing jobs."""

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from hermes.core.clock import Instant
from hermes.core.estop import Estop, Gate
from hermes.core.home import Home
from hermes.core.units import seconds
from hermes.cron.ledger import Owner, Status
from hermes.cron.scheduler import Scheduler, Settings
from hermes.store.cron import open_executions
from hermes.tools.scheduling import jobs as jobfile

START = Instant(datetime(2026, 12, 11, 9, 0, tzinfo=UTC).timestamp())


def _job(ident: str, **extra: object) -> dict[str, object]:
    return {"id": ident, "name": ident, "prompt": "p", "deliver": "local", "enabled": True,
            "schedule": {"kind": "interval", "minutes": 30, "display": "every 30m"}, "created_at": START.isoformat(UTC),
            "next_run_at": (START + seconds(1800.0)).isoformat(UTC), "repeat": {"times": None, "completed": 0},
            **extra}


def test_paused_takes_only_what_a_person_asked_for_and_resume_owes_the_rest_once(tmp_path: Path) -> None:
    home = Home.at(tmp_path)
    (tmp_path / "cron").mkdir()
    asked = (START + seconds(1700.0)).isoformat(UTC)
    jobs = [_job("aaaaaaaaaaaa"), _job("bbbbbbbbbbbb", next_run_at=asked, manual_run_at=asked,
                                       manual_run_restore_at=(START + seconds(1800.0)).isoformat(UTC))]
    (tmp_path / "cron" / "jobs.json").write_text(json.dumps({"jobs": jobs}))
    estop = Estop.of(home)
    estop.sentinel.write_text(json.dumps({"reason": "maintenance"}))
    ledger = open_executions(tmp_path)
    now = START + seconds(1900.0)            # both jobs' 09:30 slot has passed
    try:
        sched = Scheduler(jobfile.Store(home, lambda: now.at(UTC)), ledger, Owner("me", 1, 1), UTC, Settings(),
                          clock=lambda: now, gate=Gate(estop, "cron", logging.getLogger("test")))
        fires, wake = sched.tick(now)
        assert [f.job.id for f in fires] == ["bbbbbbbbbbbb"] and wake is None   # only the asked-for run
        assert ledger.history("aaaaaaaaaaaa", 10) == []                         # nothing booked while paused
        stored = {j["id"]: j for j in json.loads((tmp_path / "cron" / "jobs.json").read_text())["jobs"]}
        assert "manual_run_at" not in stored["bbbbbbbbbbbb"]
        assert sched.tick(now + seconds(60.0))[0] == []                         # and nothing more

        estop.sentinel.unlink()                                                 # `hermes resume`
        later = now + seconds(120.0)
        resumed, _ = sched.tick(later)
        assert [f.job.id for f in resumed] == ["aaaaaaaaaaaa"]   # its slot owed once; b's asked-for run still goes
        assert sched.tick(later + seconds(5.0))[0] == []
        assert all(r.status is not Status.MISSED for r in ledger.history("aaaaaaaaaaaa", 10))
    finally:
        ledger.close()
