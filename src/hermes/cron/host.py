"""Serving one profile's jobs: the scheduler loop with its collaborators built from the home.

The gateway hosts it, one per served profile (as `main`'s gateway ticks cron), and passes itself as
the courier. Settings read here: `timezone` (and `HERMES_TIMEZONE`), `cron.catch_up_missed`,
`cron.wrap_response`, `cron.output_retention`.
"""
import logging
import sqlite3
import threading
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from pathlib import Path

from hermes.core import clock, scalars
from hermes.core.clock import Instant
from hermes.core.config.store import Config as ProfileConfig
from hermes.core.estop import Estop, Gate
from hermes.core.home import Home
from hermes.core.ids import JobId
from hermes.core.json import JsonMapping, JsonObject
from hermes.core.profiles import ownership
from hermes.core.redact import Mode, Redactor
from hermes.core.units import Seconds, seconds
from hermes.cron import archive, failure, monitor, notepad, prompt, script, skills
from hermes.cron import deliver as delivery
from hermes.cron import run as turns
from hermes.cron.deliver import Courier
from hermes.cron.failure import Cause, Failure
from hermes.cron.ledger import Delivery, Execution, Ledger, Status
from hermes.cron.record import Job
from hermes.cron.scheduler import INFLIGHT_FLOOR, MAX_KEPT, Inflight, Outcome, Scheduler, Settings, this_process
from hermes.store.admissions import run_session
from hermes.store.cron import Incident, Incidents, open_executions
from hermes.store.sessions import open_state_reader
from hermes.tools.exec import child_environ
from hermes.tools.scheduling import jobs as jobfile
from hermes.tools.scheduling.schedule import Cron, next_after

log = logging.getLogger("hermes.cron")


@dataclass(frozen=True, slots=True)
class Config:
    zone: tzinfo
    catch_up_missed: bool = True
    wrap_response: bool = True
    output_retention: int = 50
    script_timeout: int = script.DEFAULT_TIMEOUT
    env_passthrough: tuple[str, ...] = ()
    failures: failure.Settings = field(default_factory=failure.Settings)
    inflight_floor: Seconds = INFLIGHT_FLOOR

    @classmethod
    def of(cls, tree: JsonMapping, environ: Mapping[str, str]) -> Config:
        named = environ.get("HERMES_TIMEZONE") or tree.get("timezone")
        zone = clock.zone_or_host(named if isinstance(named, str) else None, environ=environ)[0]
        section = tree.get("cron")
        cron: JsonMapping = section if isinstance(section, dict) else {}
        terminal = tree.get("terminal")
        grants = terminal.get("env_passthrough") if isinstance(terminal, dict) else None
        return cls(zone, cron.get("catch_up_missed") is not False,
                   scalars.parse_bool(cron.get("wrap_response"), True),
                   scalars.parse_int(cron.get("output_retention"), 50),
                   script.timeout(environ, cron.get("script_timeout_seconds")),
                   tuple(str(g) for g in grants) if isinstance(grants, list) else (), failure.Settings.of(cron),
                   _inflight_floor(cron, environ))


def _inflight_floor(cron: JsonMapping, environ: Mapping[str, str]) -> Seconds:
    """`main`'s `_inflight_min_allowance_minutes`: `cron.inflight_max_minutes`, else
    `HERMES_CRON_INFLIGHT_MAX_MINUTES`, each only when above zero; else 30 minutes."""
    for value in (cron.get("inflight_max_minutes"), environ.get("HERMES_CRON_INFLIGHT_MAX_MINUTES")):
        minutes = scalars.parse_float(value, 0.0)
        if minutes > 0:
            return seconds(minutes * 60.0)
    return INFLIGHT_FLOOR


@dataclass(frozen=True, slots=True)
class Books:
    """What happened, durably: the execution ledger and the failure incidents beside it."""

    ledger: Ledger
    incidents: Incidents


@dataclass(frozen=True, slots=True)
class Work:
    """The scheduler's runner and deliverer for one home."""

    home: Home
    environ: Mapping[str, str]
    config: Config
    courier: Courier | None
    turn: turns.Turn
    profile: ProfileConfig = field(default_factory=lambda: ProfileConfig({}))
    books: Books | None = None              # the execution ledger and the incidents; None in a dry run
    clock: Callable[[], Instant] = Instant.now
    redactor: Redactor = field(default_factory=Redactor)

    def last_outcome(self, job_id: JobId) -> str | None:
        """The delivery outcome of the job's latest run that had a message to deliver."""
        if self.books is None:
            return None
        for row in self.books.ledger.history(job_id, MAX_KEPT):
            if row.delivery not in (None, Delivery.SUPPRESSED.value, "suppressed_acked"):
                return row.delivery
        return None

    @property
    def output_root(self) -> Path:
        return self.home.path / "cron" / "output"

    def output_shown(self, job: Job) -> str:
        """Where the job's documents are, as `main` names them to the user (`~/...` under HOME)."""
        path = self.output_root / job.id
        user = self.environ.get("HOME")
        if user and path.is_relative_to(user):
            return f"~/{path.relative_to(user).as_posix()}/"
        return f"{path}/"

    def scripts(self) -> script.Runner:
        env = child_environ(self.environ, self.config.env_passthrough)
        env["HERMES_HOME"] = str(self.home.path)
        return script.Runner(self.home.path / "scripts", env, self.config.script_timeout)

    def message(self, job: Job, now: Instant, manual: bool, data: prompt.Block | None = None,
                watched: str | None = None) -> prompt.Message | prompt.Blocked:
        load = (skills.loader(self.home, self.profile, self.environ, job.name, workdir=job.workdir)
                if job.skills else None)
        parts = prompt.Parts(
            prompt=job.prompt, now=now.at(job.zone), skills=tuple(load(name) for name in job.skills) if load else (),
            notepad=notepad.section(self.home.path / "cron" / "notepad.db", job.id), script=data,
            context=archive.blocks(job, self.output_root, self.last_outcome),
            extra=job.manual_prompt or "" if manual else "", monitor=watched or "")
        return prompt.screened(parts, prompt.message(parts))

    def run(self, job: Job, execution: Execution, lost: threading.Event) -> Outcome:
        now = self.clock()
        if job.no_agent and job.script:
            result, doc = self._no_agent(job, job.script, now, lost)
        else:
            result, doc = self._agent(job, now, execution, lost)
        written = turns.write_document(self.output_root / job.id, doc, now, job, self.config.output_retention)
        return Outcome(result, manual=execution.scheduled is None, document=str(written), execution=execution.id)

    def _no_agent(self, job: Job, name: str, now: Instant, lost: threading.Event) -> tuple[turns.Result, str]:
        """The script is the job: its output is what is delivered; no model is called."""
        head = turns.header(job, now, "no_agent (script)")
        got = self.scripts().run(name, job.workdir, job.interpreter, lost)
        if isinstance(got, script.Failed):
            log.warning("cron: job %s: script failed: %s", job.id, got.text)
            failed = Failure(Cause.SOURCE, got.text, notice=got.notice(job.name, job.id, self.output_shown(job)))
            return turns.Result("", failed), f"{head}**Status:** script failed\n\n{got.text}\n"
        if not script.wakes(got.output):
            return turns.Result(""), f"{head}**Status:** silent (wakeAgent=false)\n"
        if not got.output.strip():
            return turns.Result(""), f"{head}**Status:** silent (empty output)\n"
        return turns.Result(got.output), f"{head}\n---\n\n{got.output}\n"

    def _watch(self, job: Job, now: Instant, lost: threading.Event) -> tuple[turns.Result, str] | str:
        """The monitor gate: the run's end (failed, unchanged) or the change report for the prompt."""
        head = turns.header(job, now, "monitor")
        seen = monitor.watch(job, self.output_root / job.id, self.scripts(), self.profile, self.environ,
                             job.monitor_hash, lost)
        match seen.verdict:
            case monitor.Verdict.FAILED:
                failed = seen.failure or script.Failed(script.Why.ERROR, "monitor source failed")
                log.error("cron: job %s: monitor source failed: %s", job.id, failed.text)
                told = failed.notice(job.name, job.id, self.output_shown(job))
                cause = Failure(Cause.SOURCE, failed.text, notice=told)
                document = f"{head}**Status:** monitor source failed\n\n{failed.text}\n"
                return turns.Result("", cause), document
            case monitor.Verdict.UNCHANGED:
                return turns.Result(""), f"{head}**Status:** no_change (agent run suppressed)\n"
            case monitor.Verdict.CHANGED:
                self._store_hash(job, seen.digest, now)
                return seen.context

    def _store_hash(self, job: Job, value: str, now: Instant) -> None:
        """Before the model runs: a failed run must not alert again on the same content."""
        store = jobfile.Store(self.home, lambda: now.at(job.zone))
        with store.editing() as entries:
            current = entries.find(job.id)
            if current is not None:
                entries.put({**current, "monitor_state": {"last_output_hash": value,
                                                          "last_changed_at": now.at(job.zone).isoformat()}})

    def _agent(self, job: Job, now: Instant, execution: Execution, lost: threading.Event) -> tuple[turns.Result, str]:
        data: prompt.Block | None = None
        watched: str | None = None
        if job.monitor is not None:
            gate = self._watch(job, now, lost)
            if not isinstance(gate, str):
                return gate
            watched = gate
        if job.script:
            got = self.scripts().run(job.script, job.workdir, job.interpreter, lost)
            if isinstance(got, script.Ran) and not script.wakes(got.output):
                return turns.Result(""), turns.gate_document(job, now)
            if isinstance(got, script.Ran) and not got.output:
                log.info("cron: job %s: script produced no output, skipping AI call", job.id)
                return turns.Result(""), ""
            if isinstance(got, script.Failed):
                log.warning("cron: job %s: pre-run script failed: %s", job.id, got.text)
            data = (prompt.Block(*prompt.SCRIPT_OUTPUT, got.output) if isinstance(got, script.Ran)
                    else prompt.Block(*prompt.SCRIPT_ERROR, got.summary()))
        targets = delivery.resolve(job, self.courier.homes() if self.courier else {})[0]
        message = self.message(job, now, execution.scheduled is None, data, watched)
        if isinstance(message, prompt.Blocked):
            log.warning("cron: job %s (%s): blocked by the prompt-injection scan: %s", job.name, job.id,
                        message.reason)
            failed = turns.Result("", Failure(Cause.ERROR, message.reason))
            return failed, turns.blocked_document(job, message.reason, now)
        try:
            result = self.turn(job, message, turns.session_environ(self.environ, job, targets, execution.id), lost)
        except Exception as error:  # a failed setup is this run's failure, recorded like any other
            result = turns.Result("", Failure(Cause.ERROR, f"{type(error).__name__}: {error}"))
        return result, turns.document(job, message, result, now)

    def recover(self, job: Job, row: Execution) -> Outcome | None:
        """What a run a dead process finished would have delivered, from the document it wrote."""
        if row.started_at is None or row.finished_at is None:
            return None
        folder = self.output_root / job.id
        start, end = row.started_at.epoch - 1, row.finished_at.epoch + 1
        written = [f for f in folder.glob("*.md") if start <= f.stat().st_mtime <= end]
        session = None
        if not job.no_agent and (db := open_state_reader(self.home.path)) is not None:
            with closing(db):
                session = run_session(db, job.id, row.id)
        if row.status is Status.COMPLETED:
            if not written:
                return None
            text = archive.answer(max(written, key=lambda f: f.stat().st_mtime).read_text(encoding="utf-8")) or ""
            return Outcome(turns.Result(text, session=session), execution=row.id)
        return Outcome(turns.Result("", Failure(Cause.ERROR, row.error or "the run failed"), session),
                       manual=row.scheduled is None, execution=row.id)

    def deliver(self, job: Job, outcome: Outcome) -> tuple[Delivery, tuple[str, ...]]:
        """The result to its targets; a failure to exactly one verdict (`failure.decide`): a silent
        re-run recorded in the job, a notice, or nothing because the user was already told."""
        now = self.clock()
        result = outcome.result
        failed = result.failure
        if failed is None:
            self._recovered(job, now)
            got = turns.deliver(job, result, self.courier, self.config.wrap_response, execution=outcome.execution)
            return got.outcome, got.errors
        natural = next_after(job.schedule, job.zone, now, job.phase)
        rung = failure.next_rung(job, failed, now, natural, outcome.manual, self.config.failures)
        if rung is not None:
            log.info("cron: job %s: the model was unreachable with zero calls — automatic re-run %d/%d at %s",
                     job.id, rung.attempt, len(failure.LADDER), rung.at.isoformat())
            self._patch(job, {"unreachable_retry": {"attempt": rung.attempt, "at": rung.at.at(job.zone).isoformat(),
                                                    "expr": _expr(job), "cause": rung.cause}})
            return Delivery.SUPPRESSED, ()
        incident = self._incident(job, failed, now, outcome.document)
        verdict = failure.decide(job, failed, now, natural, outcome.manual, self.config.failures, incident,
                                 self.output_shown(job), self._backup_phrase(job))
        self._patch(job, {}, drop=("unreachable_retry",))
        match verdict:
            case failure.Withheld():
                return Delivery.SUPPRESSED_ACKED, ()
            case failure.Retry():   # decided above; kept for the exhaustive match
                return Delivery.SUPPRESSED, ()
            case failure.Alert(text, key, held):
                if held is not None:
                    self._patch(job, {"quota_hold_until": held.at(job.zone).isoformat()})
                got = turns.deliver(job, result, self.courier, self.config.wrap_response, notice=text,
                                    execution=outcome.execution)
                if key is not None and self.books is not None and got.outcome in (Delivery.DELIVERED,
                                                                                  Delivery.NOT_CONFIGURED):
                    self.books.incidents.alerted(key, self.clock())
                return got.outcome, got.errors

    def _incident(self, job: Job, failed: Failure, now: Instant, document: str) -> Incident | None:
        """The job's incident for this failure, opened or refreshed; None when the store fails (then the
        notice is told: an unreadable store never silences a failure)."""
        if self.books is None:
            return None
        sig = failure.signature(job.id, failed.error)
        try:
            return self.books.incidents.record(failure.incident_key(job.id, sig), job.id, sig,
                                         str(self.redactor.redact(failed.error, Mode(force=True)))[:500],
                                         failure.failure_type(failed), now, document or None)
        except (sqlite3.Error, OSError):
            log.warning("cron: job %s: the incident store failed; the failure is told", job.id, exc_info=True)
            return None

    def _recovered(self, job: Job, now: Instant) -> None:
        """A good run: open incidents resolved, the re-run ladder and any hold cleared."""
        if self.books is not None:
            try:
                self.books.incidents.resolve(job.id, now)
            except (sqlite3.Error, OSError):
                log.warning("cron: job %s: could not resolve its incidents", job.id, exc_info=True)
        if job.rung is not None or job.hold_until is not None:
            self._patch(job, {}, drop=("unreachable_retry", "quota_hold_until", "quota_hold_cron_expr"))

    def _backup_phrase(self, job: Job) -> str:
        if job.pin.model or job.pin.provider:
            return (f"This job is pinned to its own provider/model, so it does not fall back to `fallback_providers`; "
                    f"`hermes cron edit {job.id} --unpin` lets it follow the main model and its fallback chain.")
        if self.profile.get("fallback_providers"):
            return "No backup provider succeeded either."
        return ("No backup provider is configured — add one with `hermes fallback add`, or set a cron-wide default via "
                "`cron.model` + `cron.model_provider` in config.yaml.")

    def _patch(self, job: Job, updates: JsonObject, drop: tuple[str, ...] = ()) -> None:
        """Write the job's failure state, unless its schedule changed or it was removed meanwhile."""
        store = jobfile.Store(self.home, lambda: datetime.now(job.zone))
        with store.editing() as entries:
            current = entries.find(job.id)
            if current is None or current.get("schedule") != job.stored_schedule:
                return
            merged = {k: v for k, v in {**current, **updates}.items() if k not in drop}
            if merged != current:
                entries.put(merged)


def _expr(job: Job) -> str | None:
    match job.schedule:
        case Cron(expr):
            return expr
        case _:
            return None


def scheduler(home: Home, environ: Mapping[str, str], tree: JsonMapping,
              inflight: Inflight | None = None) -> tuple[Scheduler, Config, Incidents]:
    """The profile's scheduler; *inflight*: where its runs are counted (the gateway's restart wait reads it)."""
    config = Config.of(tree, environ)
    store = jobfile.Store(home, lambda: datetime.now(config.zone))
    ledger = open_executions(Path(home.path))
    settings = Settings(catch_up_missed=config.catch_up_missed)
    gate = Gate(Estop.of(home), "cron", log)
    if inflight is not None:
        inflight.floor = config.inflight_floor
    sched = Scheduler(store, ledger, this_process(), config.zone, settings, inflight=inflight or Inflight(), gate=gate)
    return sched, config, Incidents(ledger.db)


def serve(home: Home, environ: Mapping[str, str], tree: JsonMapping, courier: Courier | None,
          stop: threading.Event, wake: threading.Event | None = None, turn: turns.Turn | None = None,
          inflight: Inflight | None = None) -> None:
    """Run the profile's jobs until *stop* is set. Blocks; call it on a thread of its own."""
    if ownership.marker(home):
        return
    sched, config, incidents = scheduler(home, environ, tree, inflight)
    work = Work(home, environ, config, courier, turn or turns.agent_turn(home, Path(home.path)), ProfileConfig(tree),
                Books(sched.ledger, incidents))
    try:
        sched.serve(work.run, stop, wake, deliverer=work.deliver, recover=work.recover)
    finally:
        sched.ledger.close()


def serve_once(home: Home, environ: Mapping[str, str], tree: JsonMapping, *, agent_jobs: bool,
               courier: Courier | None = None, turn: turns.Turn | None = None) -> int:
    """One pass and the runs it fired, waited for (`hermes cron tick`). Without a gateway serving the
    profile (*agent_jobs* false) only script jobs are planned: an agent job is left for the gateway's
    next pass, booked nothing here, as `main`'s headless tick refuses it (83417552b8)."""
    if ownership.marker(home):
        return 0
    sched, config, incidents = scheduler(home, environ, tree)
    work = Work(home, environ, config, courier, turn or turns.agent_turn(home, Path(home.path)), ProfileConfig(tree),
                Books(sched.ledger, incidents))
    try:
        now = sched.clock()
        paused = sched.paused()   # `hermes pause`: no scheduled occurrence (main's tick returns before dispatch)
        if not paused:
            sched.sweep(now)
        plans, _ = sched.plan(now)
        if not agent_jobs:
            skipped = [p.job.id for p in plans if not p.job.no_agent and (p.run is not None or p.missed)]
            if skipped and not paused:
                log.info("cron tick: %d agent job(s) left for the gateway: %s", len(skipped), ", ".join(skipped))
            plans = [p for p in plans if p.job.no_agent]
        fires = sched.requested(plans, now) if paused else sched.commit(plans, now)
        for fire in fires:
            sched.execute(fire, work.run, work.deliver)
        return len(fires)
    finally:
        sched.ledger.close()
