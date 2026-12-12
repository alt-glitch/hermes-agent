"""An unattended job never fails silently: every failure of every kind ends in exactly one of a
delivered notice, a silent re-run with its next attempt recorded, or an incident the user was
already told about (or acknowledged). A notice that could not be sent leaves its incident untold,
so the next failure is told (CRON-16; `formal/cron_failure`).

A Hypothesis state machine drives the scheduler's real deliverer (`hermes.cron.host.Work.deliver`)
over a real `jobs.json`, a real `executions.db` with its incidents, a fake clock and a courier that
can refuse, through failures of every cause (unreachable model, provider errors, a closed usage
window, a failing script, a run that declared failure, a crash), recoveries, acknowledgements,
run-nows and time passing. After each failure it checks the verdict:

- RETRIED: nothing delivered, `unreachable_retry` recorded with `at` in the future and before the
  schedule's next occurrence, attempt at most 3; only for an unreachable model on a recurring job
  that is not a run-now;
- DELIVERED: the courier took one notice naming the job;
- TOLD: nothing delivered (`suppressed_acked`) and the incident is acknowledged, or was told within
  `cron.failure_repeat_alert_hours`;
- UNTOLD: the send failed or had nowhere to go, and the incident is not marked told.

"""
import json
import os
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, rule

from hermes.core.clock import Instant
from hermes.core.home import Home
from hermes.core.units import seconds
from hermes.cron.deliver import Sent, Target
from hermes.cron.failure import LADDER, Cause, Failure
from hermes.cron.host import Books, Config, Work
from hermes.cron.ledger import Delivery, Status
from hermes.cron.record import Job, decode
from hermes.cron.run import Result
from hermes.cron.scheduler import Outcome
from hermes.store.cron import Incidents, IncidentState, open_executions
from hermes.tools.scheduling.schedule import next_after

ZONE = UTC
START = Instant(datetime(2026, 12, 11, 9, 0, tzinfo=UTC).timestamp())
TMP = Path("/dev/shm") if Path("/dev/shm").is_dir() else None
HOURS = 6.0
ERRORS = ["connection refused", "HTTP 500 from provider", "token expired: 401 unauthorized",
          "idle for 601s (limit 600s)", "idle for 604s (limit 600s)", "boom"]


class Courier:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.refuse = False

    def homes(self):
        return {"telegram": Target("telegram", "home")}

    def send(self, target: Target, text: str, report: object = None) -> Sent:
        if self.refuse:
            return Sent(False, "chat not found")
        self.sent.append(text)
        return Sent(True)


class Failures(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.dir = Path(tempfile.mkdtemp(prefix="fail-", dir=TMP))
        (self.dir / "cron").mkdir()
        self.now = START
        self.courier = Courier()
        self.ledger = open_executions(self.dir)
        self.incidents = Incidents(self.ledger.db)
        self.work = Work(Home.at(self.dir), {}, Config(ZONE), self.courier, lambda *_: Result(""),
                         books=Books(self.ledger, self.incidents), clock=lambda: self.now)
        self.last: tuple[Cause, str, bool, str] | None = None

    def teardown(self) -> None:
        self.ledger.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def _write(self, record: dict) -> None:
        (self.dir / "cron" / "jobs.json").write_text(json.dumps({"jobs": [record]}))

    def _job(self) -> Job:
        raw = json.loads((self.dir / "cron" / "jobs.json").read_text())["jobs"][0]
        job = decode(0, raw, ZONE)
        assert isinstance(job, Job), job
        return job

    def _stored(self) -> dict:
        return json.loads((self.dir / "cron" / "jobs.json").read_text())["jobs"][0]

    @initialize(kind=st.sampled_from(["interval-30", "interval-1440", "cron-hourly", "once"]),
                deliver=st.sampled_from(["telegram", "local"]), script=st.booleans())
    def setup(self, kind: str, deliver: str, script: bool) -> None:
        schedule = {"interval-30": {"kind": "interval", "minutes": 30, "display": "every 30m"},
                    "interval-1440": {"kind": "interval", "minutes": 1440, "display": "every 1440m"},
                    "cron-hourly": {"kind": "cron", "expr": "0 * * * *", "display": "0 * * * *"},
                    "once": {"kind": "once", "run_at": (START + seconds(3600.0)).isoformat(ZONE),
                             "display": "once"}}[kind]
        self._write({"id": "a1b2c3d4e5f6", "name": "watch", "prompt": "p", "schedule": schedule, "deliver": deliver,
                     "script": "collect.sh" if script else None, "enabled": True, "state": "scheduled",
                     "created_at": START.isoformat(ZONE), "repeat": {"times": None, "completed": 0}})

    # --- the world ---------------------------------------------------------------------------------------

    @rule(minutes=st.sampled_from([1, 4, 6, 14, 29, 61, 179, 361, 721]))
    def time_passes(self, minutes: int) -> None:
        self.now = self.now + seconds(minutes * 60.0)

    @rule(refuse=st.booleans())
    def platform(self, refuse: bool) -> None:
        self.courier.refuse = refuse

    @rule()
    def ack_everything(self) -> None:
        for incident in self.incidents.find(self._job().id):
            if incident.state is not IncidentState.CLOSED:
                assert self.incidents.ack(incident.id, self.now)

    @rule()
    def a_good_run(self) -> None:
        job = self._job()
        self.work.deliver(job, Outcome(Result("all fine")))
        stored = self._stored()
        assert "unreachable_retry" not in stored and "quota_hold_until" not in stored
        assert not [i for i in self.incidents.find(job.id) if i.state in (IncidentState.DETECTED, IncidentState.ALERTED)
                    and i.failure_type != "delivery_failed"]

    # --- a failure, and its one verdict ----------------------------------------------------------------------

    @rule(times=st.integers(1, 4), minutes=st.sampled_from([0, 3, 20, 400]))
    def the_same_failure_again(self, times: int, minutes: int) -> None:
        """Most real outages repeat one failure: the ladder, the throttle and the reminder live there."""
        for _ in range(times if self.last is not None else 0):
            self.now = self.now + seconds(minutes * 60.0)
            self.a_failure(*self.last)

    @rule(cause=st.sampled_from(list(Cause)), error=st.sampled_from(ERRORS), manual=st.booleans(),
          reason=st.sampled_from(["timeout", "server_error", "auth", "billing", ""]))
    def a_failure(self, cause: Cause, error: str, manual: bool, reason: str) -> None:
        self.last = (cause, error, manual, reason)
        job = self._job()
        failed = Failure(cause, error, reason, notice="⚠️ Cron 'watch' failed: its script timed out."
                         if cause is Cause.SOURCE else "", hold=3600.0 if cause is Cause.QUOTA else 0.0)
        before = len(self.courier.sent)
        delivery, _errors = self.work.deliver(job, Outcome(Result("", failed), manual=manual))
        sent = self.courier.sent[before:]
        stored = self._stored()
        rung = stored.get("unreachable_retry")
        from hermes.cron.failure import incident_key, signature
        sig = signature(job.id, error)
        found = {i.id: i for i in self.incidents.find(job.id)}.get(incident_key(job.id, sig))
        natural = next_after(job.schedule, job.zone, self.now, job.phase)
        verdicts = []
        if delivery is Delivery.SUPPRESSED:
            verdicts.append("retried")
            assert rung is not None, "suppressed with no re-run recorded: a silent failure"
            at = Instant(datetime.fromisoformat(rung["at"]).timestamp())
            assert self.now < at and (natural is None or at < natural), (rung, natural)
            assert 1 <= rung["attempt"] <= len(LADDER)
            assert cause is Cause.UNREACHABLE and not manual and job.script is None, (cause, manual)
            assert not sent
        if delivery is Delivery.DELIVERED:
            verdicts.append("delivered")
            assert len(sent) == 1 and "watch" in sent[0], sent
            assert found is None or found.state is IncidentState.ALERTED
        if delivery is Delivery.SUPPRESSED_ACKED:
            verdicts.append("told")
            assert found is not None and not sent
            assert found.state is IncidentState.CLOSED or (
                found.state is IncidentState.ALERTED and found.alerted is not None
                and self.now - found.alerted < HOURS * 3600), found
        if delivery in (Delivery.FAILED, Delivery.NOT_CONFIGURED):
            verdicts.append("untold")
            if delivery is Delivery.FAILED:
                assert found is None or found.state is not IncidentState.ALERTED or (
                    found.alerted is not None and found.alerted < self.now), found
            else:   # nowhere to deliver: `main` counts the notice as told (the run document holds it)
                assert found is None or found.state is IncidentState.ALERTED
        assert len(verdicts) == 1, (delivery, verdicts)


Failures.TestCase.settings = settings(max_examples=150, stateful_step_count=30, deadline=None,
                                      suppress_health_check=[HealthCheck.too_slow])
test_every_failure_ends_in_one_verdict = Failures.TestCase


def test_a_retry_is_fired_once_and_spends_no_repeat(tmp_path: Path) -> None:
    """The recorded re-run is claimed once by the scheduler, as a `retry` row that `repeat` does not count."""
    from hermes.core.home import Home as H
    from hermes.cron.ledger import Owner
    from hermes.cron.scheduler import Scheduler, Settings
    from hermes.tools.scheduling import jobs as jobfile

    (tmp_path / "cron").mkdir()
    at = START + seconds(300.0)
    record = {"id": "a1b2c3d4e5f6", "name": "watch", "prompt": "p", "deliver": "local",
              "schedule": {"kind": "interval", "minutes": 60, "display": "every 60m"}, "enabled": True,
              "created_at": START.isoformat(ZONE), "next_run_at": (START + seconds(3600.0)).isoformat(ZONE),
              "repeat": {"times": 2, "completed": 0},
              "unreachable_retry": {"attempt": 1, "at": at.isoformat(ZONE), "expr": None, "cause": "model_unreachable"}}
    (tmp_path / "cron" / "jobs.json").write_text(json.dumps({"jobs": [record]}))
    now = at + seconds(10.0)
    ledger = open_executions(tmp_path)
    try:
        two = [Scheduler(jobfile.Store(H.at(tmp_path), lambda: now.at(ZONE)), ledger, Owner(f"p{i}", i + 1, 1), ZONE,
                         Settings(), clock=lambda: now) for i in range(2)]
        fires = [f for s in two for f in s.tick(now)[0]]
        assert len(fires) == 1 and fires[0].execution.scheduled == at
        assert ledger.runs("a1b2c3d4e5f6") == 0
        # It runs and succeeds: `repeat.completed` is still 0 and the job is not used up (`main`'s c84ef16384).
        two[0].execute(fires[0], lambda *_: Outcome(Result("ok")), lambda *_: (Delivery.SUPPRESSED, ()))
        stored = json.loads((tmp_path / "cron" / "jobs.json").read_text())["jobs"][0]
        assert stored["repeat"]["completed"] == 0 and stored["enabled"] is True
    finally:
        ledger.close()


def _replay(kind: str, steps: list[tuple[str, tuple]]) -> None:
    machine = Failures()
    try:
        machine.setup(kind, "telegram", False)
        for name, args in steps:
            getattr(machine, name)(*args)
    finally:
        machine.teardown()


def test_example_a_rung_never_lands_past_the_next_occurrence() -> None:
    """The machine's explicit counterexample for the ladder's bound: 4 minutes before a 30-minute slot."""
    unreachable = (Cause.UNREACHABLE, "connection refused", False, "")
    _replay("interval-30", [("time_passes", (26,)), ("a_failure", unreachable)])


def test_example_the_ladder_stops_after_three_rungs() -> None:
    """A daily job whose model stays unreachable: three silent re-runs, then the user is told."""
    _replay("interval-1440", [("a_failure", (Cause.UNREACHABLE, "connection refused", False, "")),
                              ("the_same_failure_again", (3, 0))])


def test_a_finished_run_never_sent_is_sent_once(tmp_path: Path) -> None:
    """A process that finished a run and died before its send started: the next pass sends it, once,
    whoever passes first (two schedulers here); a send that may have started (`queued`) or a run whose
    outcome is `unknown` is never sent again (`main`'s promise, survey section 4)."""
    from hermes.cron.ledger import Owner, Source
    from hermes.cron.run import header, write_document
    from hermes.cron.scheduler import Scheduler, Settings
    from hermes.tools.scheduling import jobs as jobfile

    (tmp_path / "cron").mkdir()
    record = {"id": "a1b2c3d4e5f6", "name": "watch", "prompt": "p", "deliver": "telegram", "wrap_response": False,
              "schedule": {"kind": "interval", "minutes": 60, "display": "every 60m"}, "enabled": True,
              "created_at": START.isoformat(ZONE), "repeat": {"times": None, "completed": 0}}
    (tmp_path / "cron" / "jobs.json").write_text(json.dumps({"jobs": [record]}))
    ledger = open_executions(tmp_path)
    try:
        dead = Owner("dead", 99999, 1)
        rows = []
        now = START   # an injected clock: a minute between runs (documents are named by the second)
        for status in (Status.COMPLETED, Status.COMPLETED, Status.FAILED):
            now = now + seconds(60.0)
            got = ledger.claim("a1b2c3d4e5f6", None, Source.MANUAL.value, dead, now, lambda *_: False)
            row = got.execution
            assert ledger.start(row.id, now)
            job = decode(0, record, ZONE)
            assert isinstance(job, Job)
            text = header(job, now, "test") + "\n**Response Characters:** 0\n"
            if status is Status.COMPLETED:   # the document's file time is the run's, as on a real clock
                doc = write_document(tmp_path / "cron" / "output" / job.id, f"answer {len(rows)}", now, job, 0)
                os.utime(doc, (now.epoch, now.epoch))
            done = now + seconds(1.0)
            assert ledger.finish(row.id, status, None if status is Status.COMPLETED else "boom", None, done)
            rows.append(row)
            assert text
        assert ledger.set_delivery(rows[1].id, None, Delivery.QUEUED.value)   # a send that may have happened
        now = now + seconds(60.0)
        lost = ledger.claim("a1b2c3d4e5f6", None, Source.MANUAL.value, dead, now, lambda *_: False).execution
        assert ledger.start(lost.id, now)
        assert ledger.settle(ledger.get(lost.id), "holder died mid-run", now + seconds(1.0))   # `unknown`: never sent
        later = now + seconds(120.0)
        courier = Courier()
        work = Work(Home.at(tmp_path), {}, Config(ZONE), courier, lambda *_: Result(""),
                    books=Books(ledger, Incidents(ledger.db)), clock=lambda: later)
        store = jobfile.Store(Home.at(tmp_path), lambda: later.at(ZONE))
        two = [Scheduler(store, ledger, Owner(f"p{i}", i + 1, 1), ZONE, Settings(), clock=lambda: later)
               for i in range(2)]
        # Both read the orphans before either sends: only the compare-and-set keeps it to one send.
        seen = [s.unsent(later) for s in two]
        sent = sum(s.redeliver_rows(rows_seen, work.recover, work.deliver)
                   for s, rows_seen in zip(two, seen, strict=True))
        assert sent == 2, sent                       # the completed run's answer and the failure's notice
        assert sorted(courier.sent)[0] == "answer 0" and "failed: boom" in sorted(courier.sent)[1], courier.sent
        assert ledger.get(rows[1].id).delivery == Delivery.QUEUED.value   # never sent again
        assert sum(s.redeliver(later, work.recover, work.deliver) for s in two) == 0
    finally:
        ledger.close()


def test_manual_crash_has_one_failure_in_the_ledger_job_and_notice(tmp_path: Path) -> None:
    from hermes.cron.ledger import Owner, Source
    from hermes.cron.scheduler import Fire, Scheduler
    from hermes.tools.scheduling.jobs import Store

    home = Home.at(tmp_path)
    store = Store(home, lambda: START.at(ZONE))
    record = {"id": "a1b2c3d4e5f6", "name": "watch", "prompt": "p", "deliver": "telegram",
              "schedule": {"kind": "interval", "minutes": 60}, "created_at": START.isoformat(ZONE)}
    (tmp_path / "cron").mkdir()
    path = tmp_path / "cron" / "jobs.json"
    path.write_text(json.dumps({"jobs": [record]}))
    ledger = open_executions(tmp_path)
    try:
        owner = Owner("runner", 1, 1)
        scheduler = Scheduler(store, ledger, owner, ZONE, clock=lambda: START)
        job = scheduler.load().jobs[record["id"]]
        row = ledger.claim(job.id, None, Source.MANUAL.value, owner, START, lambda *_: False).execution
        courier = Courier()
        work = Work(home, {}, Config(ZONE), courier, lambda *_: Result(""), clock=lambda: START)

        def crash(*_) -> Outcome:
            raise RuntimeError("runner crashed")

        outcome = scheduler.execute(Fire(job, row), crash, work.deliver)
        assert outcome is not None and outcome.manual and outcome.execution == row.id
        assert outcome.result.failure == Failure(Cause.ERROR, "RuntimeError: runner crashed")
        saved = ledger.get(row.id)
        assert saved.status is Status.FAILED
        stored = json.loads(path.read_text())["jobs"][0]
        assert saved.error == stored["last_error"] == stored["last_failure"]["detail"] == outcome.result.error
        assert stored["last_status"] == "error" and "unreachable_retry" not in stored
        assert len(courier.sent) == 1 and "runner crashed" in courier.sent[0]
    finally:
        ledger.close()
