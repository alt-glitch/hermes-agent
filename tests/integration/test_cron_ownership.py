"""Handoff between scans, or between the plan, claim, run and delivery of a scheduled occurrence."""

import os
import time
from contextlib import closing
from datetime import UTC
from pathlib import Path
from unittest.mock import Mock

from tests.integration import test_rpc_settings as rpc
from tests.integration.test_cron_sleep import START, _home
from tests.integration.test_profile_ownership import _mark

from hermes.core.home import Home
from hermes.core.units import seconds
from hermes.cron import host
from hermes.cron.ledger import Delivery, Owner, Status
from hermes.cron.run import Result
from hermes.cron.scheduler import Outcome, Scheduler
from hermes.store.cron import open_executions
from hermes.tools.scheduling.jobs import Store

home, client = rpc.home, rpc.client

NOW = START + seconds(1800)


def test_marked_tick_skips_even_opening_the_ledger(tmp_path: Path) -> None:
    _home(tmp_path, no_agent=True, script="report.py")
    _mark(tmp_path, "default")
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert host.serve_once(Home.at(tmp_path), {}, {}, agent_jobs=False) == 0
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


def test_transfer_invalidates_a_pending_schedule_until_release(tmp_path: Path) -> None:
    store = Store(Home.at(_home(tmp_path, no_agent=True, script="report.py")), lambda: NOW.at(UTC))
    with closing(open_executions(tmp_path)) as ledger:
        sched = Scheduler(store, ledger, Owner("me", 1, 1), UTC, clock=lambda: NOW)
        plans, _ = sched.plan(NOW)
        assert len(plans) == 1 and plans[0].run == NOW
        before = store.path.read_bytes()
        marker = _mark(tmp_path, "default")
        assert sched.commit(plans, NOW) == []
        assert sched.tick(NOW) == ([], None)
        assert sched.plan(NOW) == ([], None)
        sched._heartbeat(success=True)
        assert not (store.cron_dir / "ticker_heartbeat").exists()
        assert not ledger.history() and store.path.read_bytes() == before
        marker.unlink()
        assert len(sched.tick(NOW)[0]) == 1


def test_a_transferred_claim_never_starts_a_script_or_strands_the_slot(tmp_path: Path) -> None:
    store = Store(Home.at(_home(tmp_path, no_agent=True, script="report.py")), lambda: NOW.at(UTC))
    with closing(open_executions(tmp_path)) as ledger:
        sched = Scheduler(store, ledger, Owner("me", 1, 1), UTC, clock=lambda: NOW)
        [fire], _ = sched.tick(NOW)
        marker = _mark(tmp_path, "default")
        runner = Mock(return_value=Outcome(Result("ran")))
        assert sched.execute(fire, runner) is None
        runner.assert_not_called()
        assert ledger.history()[0].status is Status.MISSED
        assert not ledger.open_rows()
        marker.unlink()
        assert not sched.tick(NOW)[0]
        assert len(sched.tick(NOW + seconds(1800))[0]) == 1


def test_only_the_current_backend_can_begin_delivery(tmp_path: Path) -> None:
    store = Store(Home.at(_home(tmp_path)), lambda: NOW.at(UTC))
    with closing(open_executions(tmp_path)) as ledger:
        sched = Scheduler(store, ledger, Owner("me", 1, 1), UTC, clock=lambda: NOW)
        [fire], _ = sched.tick(NOW)
        outcome = Outcome(Result("done"))

        def transfer(*_args: object) -> Outcome:
            _mark(tmp_path, "default")
            return outcome

        deliver = Mock(return_value=(Delivery.DELIVERED, ()))
        assert sched.execute(fire, transfer, deliver) is outcome
        deliver.assert_not_called()
        assert ledger.history()[0].status is Status.COMPLETED
        later = NOW + seconds(120)
        recover = Mock(return_value=outcome)
        assert sched.redeliver(later, recover, deliver) == 0
        recover.assert_not_called()
        (tmp_path / "profiles_run_elsewhere/default.json").unlink()
        assert sched.redeliver(later, recover, deliver) == 1
        assert sched.redeliver(later, recover, deliver) == 0
        deliver.assert_called_once()


def test_manual_routine_cannot_be_queued_with_an_old_heartbeat(home: Path, client: rpc.Client) -> None:
    job = client.ok("cron.save", {"id": None, "name": "Report", "schedule": "every 5m", "prompt": "check",
                                  "enabled": False})
    ref = {"id": job["id"], "revision": client.ok("cron.list")["options"][0]["revision"], "resume": True}
    before = (home / "cron/jobs.json").read_bytes()
    (home / "cron/ticker_heartbeat").write_text(f"{time.time()} {os.getpid()}")
    marker = _mark(home, "default")
    assert "runs elsewhere" in client.call("cron.run", ref)["error"]["message"]
    assert (home / "cron/jobs.json").read_bytes() == before
    marker.unlink()
    assert client.ok("cron.run", ref) == {"session": None}
