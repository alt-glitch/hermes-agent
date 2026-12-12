"""Each occurrence runs at most once and none is lost silently (CRON-5, CRON-6, CRON-8, CRON-9, CRON-10).

A Hypothesis state machine drives two schedulers on one home (separate SQLite connections, separate
owners, as two processes would be) over generated schedules in a DST zone, with a fake clock that
jumps forward (sleep, outage) and back (NTP), crashes at generated points (a claim never started, a
run that dies mid-way), restarts, pause/resume, run-now and a duplicate job record. Interleaving
happens at the steps where two processes really interleave: tick (book + claim), start, finish.

Invariants after every step:
- `OneRunPerOccurrence`: no `(job, scheduled instant)` has two side effects;
- `ReclaimedOwnerNeverRuns`: a side effect happens only under the execution row the ledger holds
  for that occurrence at that moment, by its holder;
- paused means no side effect, and a job with `repeat: N` runs at most N scheduled times;
- after a live scheduler's tick, every occurrence up to now is booked (run, claimed or missed):
  the ledger's latest booked instant is at least the latest occurrence due (nothing dropped silently).

Counterexamples from `main` kept as explicit cases: the duplicate record (formal/cron_occurrence
`CronOccurrenceOld.cfg`) and the live queued dispatch whose slot a second ticker took
(`CronOccurrenceOld_ReclaimDouble.cfg`).
"""

import json
import shutil
import tempfile
import threading
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import Bundle, RuleBasedStateMachine, initialize, invariant, rule

from hermes.core import proc
from hermes.core.clock import Instant
from hermes.core.home import Home
from hermes.cron.ledger import Owner, Status
from hermes.cron.record import decode_all
from hermes.cron.run import Result
from hermes.cron.scheduler import Fire, Outcome, Plan, Scheduler, Settings
from hermes.store.cron import open_executions
from hermes.tools.scheduling import jobs as jobfile
from hermes.tools.scheduling.schedule import Once, occurrences

ZONE = ZoneInfo("America/New_York")
START = Instant(datetime(2026, 3, 7, 12, 0, tzinfo=UTC).timestamp())   # a day before spring-forward
TMP = Path("/home/dev/workspaces/_refs/tmp/cron") if Path("/home/dev/workspaces/_refs/tmp").is_dir() else None

SCHEDULES = [
    {"kind": "interval", "minutes": 30, "display": "every 30m"},
    {"kind": "interval", "minutes": 7, "display": "every 7m"},
    {"kind": "cron", "expr": "30 2 * * *", "display": "30 2 * * *"},
    {"kind": "cron", "expr": "*/20 * * * *", "display": "*/20 * * * *"},
    {"kind": "cron", "expr": "0 9 * * 1-5", "display": "0 9 * * 1-5"},
]


def _record(job_id: str, schedule: dict, created: Instant, **extra: object) -> dict:
    return {"id": job_id, "name": job_id, "prompt": "p", "schedule": schedule,
            "repeat": {"times": None, "completed": 0},
            "enabled": True, "state": "scheduled", "paused_at": None, "created_at": created.isoformat(ZONE),
            "next_run_at": None, "deliver": "local", **extra}


class Occurrences(RuleBasedStateMachine):
    procs = Bundle("procs")

    def __init__(self) -> None:
        super().__init__()
        self.dir = Path(tempfile.mkdtemp(prefix="occ-", dir=TMP))
        (self.dir / "cron").mkdir()
        self.home = Home.at(self.dir)
        self.now = START
        self.alive: set[str] = set()
        self.schedulers: dict[int, Scheduler] = {}
        self.queued: dict[int, list[Fire]] = {}
        self.plans: dict[int, list[Plan]] = {}
        self.effects: Counter[tuple[str, float]] = Counter()
        self.manual = 0
        self.requests = 0
        self.paused_effects: list[str] = []
        self.next_proc = 0
        self.lock = threading.Lock()

    def teardown(self) -> None:
        for s in self.schedulers.values():
            s.ledger.close()  # type: ignore[attr-defined]
        shutil.rmtree(self.dir, ignore_errors=True)

    # --- world ------------------------------------------------------------------------------------

    def _alive(self, owner: Owner) -> proc.Verdict:
        return proc.Verdict.SAME if owner.process_id in self.alive else proc.Verdict.OTHER

    def _spawn(self) -> int:
        k = self.next_proc
        self.next_proc += 1
        owner = Owner(f"proc-{k}", 1000 + k, 1)
        self.alive.add(owner.process_id)
        self.schedulers[k] = Scheduler(
            jobfile.Store(self.home, lambda: self.now.at(ZONE)), open_executions(self.dir), owner, ZONE,
            Settings(beat_every=3600.0), alive=self._alive, clock=lambda: self.now)
        self.queued[k] = []
        return k

    def _write_jobs(self, records: list[dict]) -> None:
        (self.dir / "cron" / "jobs.json").write_text(json.dumps({"jobs": records}))

    def _records(self) -> list[dict]:
        return json.loads((self.dir / "cron" / "jobs.json").read_text())["jobs"]

    def _runner(self, k: int):
        def run(job, row, lost) -> Outcome:
            ledger = self.schedulers[k].ledger
            held = ledger.get(row.id)  # type: ignore[attr-defined]
            assert held is not None and held.status is Status.RUNNING and held.owner == row.owner
            if job.state.value == "paused":
                self.paused_effects.append(job.id)
            if row.scheduled is None:
                self.manual += 1
            else:
                self.effects[(job.id, row.scheduled.epoch)] += 1
            return Outcome(Result(""))
        return run

    # --- rules ------------------------------------------------------------------------------------

    @initialize(target=procs, schedules=st.lists(st.sampled_from(range(len(SCHEDULES))), min_size=1, max_size=3,
                                                   unique=True), once=st.booleans(), repeat=st.sampled_from([None, 2]),
                twin=st.booleans())
    def setup(self, schedules: list[int], once: bool, repeat: int | None, twin: bool):
        records = [_record(f"job{i}", SCHEDULES[i], START) for i in schedules]
        if repeat is not None:
            records[0]["repeat"] = {"times": repeat, "completed": 0}
        if once:
            at = (START + 5400.0).isoformat(ZONE)
            records.append(_record("once", {"kind": "once", "run_at": at, "display": "once"}, START,
                                   repeat={"times": 1, "completed": 0}))
        if twin:  # CRON-5: `main` re-fired a duplicate id on every sweep
            records.append(dict(records[0]))
        self._write_jobs(records)
        self._spawn()
        return self._spawn()

    @rule(seconds=st.one_of(st.integers(1, 900), st.integers(900, 4 * 3600), st.integers(4 * 3600, 3 * 86400)))
    def clock_forward(self, seconds: int):
        self.now = self.now + float(seconds)

    @rule(seconds=st.integers(1, 7200))
    def clock_back(self, seconds: int):
        self.now = self.now + -float(seconds)

    @rule(k=st.integers(0, 3))
    def tick(self, k: int):
        live = sorted(self.schedulers)
        k = live[k % len(live)]
        fires, _ = self.schedulers[k].tick(self.now)
        self.queued[k].extend(fires)
        self._check_nothing_lost(k)

    @rule(k=st.integers(0, 3))
    def plan_only(self, k: int):
        """A process reads and decides, then stalls before writing (descheduled, suspended)."""
        live = sorted(self.schedulers)
        k = live[k % len(live)]
        self.plans[k] = self.schedulers[k].plan(self.now)[0]

    @rule(k=st.integers(0, 3))
    def commit_stale(self, k: int):
        """The stalled process wakes and writes what it decided, whatever happened meanwhile."""
        ready = [p for p in sorted(self.schedulers) if self.plans.get(p)]
        if not ready:
            return
        k = ready[k % len(ready)]
        self.queued[k].extend(self.schedulers[k].commit(self.plans.pop(k), self.now))

    @rule(k=st.integers(0, 3), i=st.integers(0, 5))
    def run_one(self, k: int, i: int):
        live = [p for p in sorted(self.schedulers) if self.queued[p]]
        if not live:
            return
        k = live[k % len(live)]
        fire = self.queued[k].pop(i % len(self.queued[k]))
        self.schedulers[k].execute(fire, self._runner(k))

    @rule(k=st.integers(0, 3), mid_run=st.booleans())
    def crash(self, k: int, mid_run: bool):
        live = sorted(self.schedulers)
        if len(live) == 1:
            self._spawn()
        k = live[k % len(live)]
        sched = self.schedulers.pop(k)
        if mid_run and self.queued[k]:
            fire = self.queued[k][0]
            if sched.ledger.start(fire.execution.id, self.now):
                if fire.execution.scheduled is None:
                    self.manual += 1
                else:
                    self.effects[(fire.job.id, fire.execution.scheduled.epoch)] += 1
        self.queued.pop(k)
        self.plans.pop(k, None)
        self.alive.discard(sched.owner.process_id)
        sched.ledger.close()  # type: ignore[attr-defined]
        self._spawn()

    @rule(index=st.integers(0, 4), pause=st.booleans())
    def pause_or_resume(self, index: int, pause: bool):
        records = self._records()
        record = records[index % len(records)]
        if pause:
            record.update(enabled=False, state="paused", paused_at=self.now.isoformat(ZONE))
        else:
            record.update(enabled=True, state="scheduled" if record.get("state") != "completed" else "completed",
                          paused_at=None)
        self._write_jobs(records)

    @rule(index=st.integers(0, 4))
    def run_now(self, index: int):
        """`hermes cron run` / `cronjob(action='run')` as `main` writes the request (`trigger_job`):
        `next_run_at` and `manual_run_at` stamped now, the replaced slot parked (CRON-7)."""
        records = self._records()
        record = records[index % len(records)]
        stamp = self.now.isoformat(ZONE)
        queued = record.get("manual_run_at") is not None and record.get("manual_run_at") == record.get("next_run_at")
        parked = record.get("manual_run_restore_at") if queued else record.get("next_run_at")
        record.update(next_run_at=stamp, manual_run_at=stamp, manual_run_restore_at=parked)
        self.requests += 1
        self._write_jobs(records)

    # --- invariants -------------------------------------------------------------------------------

    @invariant()
    def one_run_per_occurrence(self):
        assert all(n <= 1 for n in self.effects.values()), self.effects.most_common(3)

    @invariant()
    def a_run_now_runs_at_most_once(self):
        assert self.manual <= self.requests, (self.manual, self.requests)

    @invariant()
    def paused_never_fires(self):
        assert not self.paused_effects

    @invariant()
    def repeat_is_a_ceiling(self):
        for job in decode_all(self._records(), ZONE).jobs.values():
            if job.repeat.times is not None:
                ran = sum(1 for (jid, _), n in self.effects.items() if jid == job.id and n)
                assert ran <= job.repeat.times, (job.id, ran)

    def _check_nothing_lost(self, k: int):
        sched = self.schedulers[k]
        for job in decode_all(self._records(), ZONE).jobs.values():
            if not job.runnable or isinstance(job.schedule, Once) or job.next_run_at is None:
                continue
            since = job.next_run_at + -3 * 86400.0
            since = since if job.created_at is None else max(since, job.created_at)
            due = list(occurrences(job.schedule, ZONE, since, self.now, job.phase))
            booked = sched.ledger.last_scheduled(job.id)
            stored_next = job.next_run_at
            latest_due = max((d for d in due if d < stored_next), default=None)
            if latest_due is not None:
                assert booked is not None and booked >= latest_due, (job.id, latest_due, booked)


Occurrences.TestCase.settings = settings(max_examples=150, stateful_step_count=40, deadline=None,
                                         suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much])
TestOccurrences = Occurrences.TestCase


def _two_schedulers(tmp: Path, records: list[dict]) -> tuple[Occurrences, Scheduler, Scheduler]:
    machine = Occurrences()
    machine._write_jobs(records)
    a, b = machine._spawn(), machine._spawn()
    return machine, machine.schedulers[a], machine.schedulers[b]


def test_two_processes_planning_one_occurrence_run_it_once():
    """CRON-5, the counterexample of formal/cron_occurrence `CronOccurrenceOld.cfg`: two tickers read
    the same due occurrence before either writes; `main` fired it from both."""
    machine, a, b = _two_schedulers(TMP, [_record("job0", SCHEDULES[0], START)])
    try:
        machine.now = START + 1900.0
        plan_a, plan_b = a.plan(machine.now)[0], b.plan(machine.now)[0]
        fires = a.commit(plan_a, machine.now) + b.commit(plan_b, machine.now)
        assert len(fires) == 1
        for fire in fires:
            (a if fire.execution.owner == a.owner else b).execute(fire, machine._runner(0))
        assert list(machine.effects.values()) == [1]
    finally:
        machine.teardown()


def test_a_reclaimed_holder_never_starts():
    """CRON-8, `CronOccurrenceOld_ReclaimDouble.cfg`: a claim whose holder went silent is taken over;
    the old holder, waking, must not run the occurrence it no longer holds."""
    machine, a, b = _two_schedulers(TMP, [_record("job0", SCHEDULES[0], START)])
    try:
        machine.now = START + 1900.0
        (stale,) = a.tick(machine.now)[0]
        machine.alive.discard(a.owner.process_id)          # a looks dead to b
        machine.now = machine.now + 120.0
        (fresh,) = b.tick(machine.now)[0]
        assert fresh.execution.scheduled == stale.execution.scheduled and fresh.execution.id != stale.execution.id
        assert a.execute(stale, machine._runner(0)) is None
        b.execute(fresh, machine._runner(1))
        assert list(machine.effects.values()) == [1]
    finally:
        machine.teardown()
