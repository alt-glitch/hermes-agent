"""A restart's verdict never misses a cron run claimed while it was being taken (formal/gateway_restart).

The gateway restarts when its work is empty; cron's part of that work is `Inflight`. A pass claims each due
occurrence in `executions.db` and only then hands it to a thread, so a verdict read mid-pass would see the
claim in the ledger and not in the work: the run would be cut by the restart and settled `unknown`.
`Inflight.close` (what the verdict calls first) waits for a claiming pass, and no pass claims after it.

Real files, a real `executions.db`, the scheduler's own `serve` loop on its thread: 120 jobs due at once make
one pass long enough that the close lands inside it.
"""
import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tests.integration.waiting import until

from hermes.core.clock import Instant
from hermes.core.home import Home
from hermes.cron.ledger import Execution
from hermes.cron.record import Job
from hermes.cron.run import Result
from hermes.cron.scheduler import Outcome, Scheduler, Settings, this_process
from hermes.store.cron import open_executions, read_open_executions
from hermes.tools.scheduling import jobs as jobfile

JOBS = 120


def _home(tmp: Path) -> Path:
    (tmp / "cron").mkdir(parents=True)
    due = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=5)
    jobs = [{"id": f"{n:012x}", "name": f"job-{n}", "prompt": "p", "deliver": "local", "enabled": True,
             "schedule": {"kind": "interval", "minutes": 60, "display": "every 60m"},
             "created_at": (due - timedelta(hours=1)).isoformat(), "next_run_at": due.isoformat(),
             "repeat": {"times": None, "completed": 0}} for n in range(1, JOBS + 1)]
    (tmp / "cron" / "jobs.json").write_text(json.dumps({"jobs": jobs}))
    return tmp


def test_every_claim_made_before_the_close_is_awaited_and_none_after(tmp_path: Path) -> None:
    home = _home(tmp_path)
    release, stop, wake = threading.Event(), threading.Event(), threading.Event()

    def runner(job: Job, row: Execution, lost: threading.Event) -> Outcome:
        release.wait(60)
        return Outcome(Result("done"), execution=row.id)

    ledger = open_executions(home)
    sched = Scheduler(jobfile.Store(Home.at(home), lambda: datetime.now(UTC)), ledger, this_process(), UTC,
                      Settings())
    loop = threading.Thread(target=sched.serve, args=(runner, stop, wake), daemon=True)
    loop.start()
    try:
        until(lambda: read_open_executions(home), timeout=30, why="no occurrence was ever claimed")
        sched.inflight.close()   # inside the pass that is claiming the 120
        claimed = {row.id for row in read_open_executions(home)}
        awaited = {fire.execution.id for fire in sched.inflight.awaited(Instant.now())}
        assert claimed and claimed <= awaited, f"{len(claimed - awaited)} claimed runs the restart would not wait for"
        wake.set()      # as the gateway's close does: the loop's next pass sees it closed and ends
        loop.join(30)
        assert not loop.is_alive()
        assert {row.id for row in read_open_executions(home)} <= awaited
    finally:
        release.set()
        stop.set()
        loop.join(30)
        ledger.close()
