"""Serving one profile's jobs: the scheduler loop with its collaborators built from the home.

The gateway hosts it, one per served profile (as `main`'s gateway ticks cron), and passes itself as
the courier. Settings read here: `timezone` (and `HERMES_TIMEZONE`), `cron.catch_up_missed`,
`cron.wrap_response`, `cron.output_retention`.
"""
import logging
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Any

from hermes.core import clock, scalars
from hermes.core.clock import Instant
from hermes.core.config.store import Config as ProfileConfig
from hermes.core.home import Home
from hermes.cron import archive, monitor, notepad, prompt, script, skills
from hermes.cron import deliver as delivery
from hermes.cron import jobs as jobfile
from hermes.cron import run as turns
from hermes.cron.deliver import Courier
from hermes.cron.ledger import Delivery, Execution, Ledger, Status
from hermes.cron.record import Job
from hermes.cron.scheduler import MAX_KEPT, Outcome, Scheduler, Settings, this_process
from hermes.store.cron import open_executions
from hermes.tools.exec._env import child_environ

log = logging.getLogger("hermes.cron")


@dataclass(frozen=True, slots=True)
class Config:
    zone: tzinfo
    catch_up_missed: bool = True
    wrap_response: bool = True
    output_retention: int = 50
    script_timeout: int = script.DEFAULT_TIMEOUT
    env_passthrough: tuple[str, ...] = ()

    @classmethod
    def of(cls, tree: Mapping[str, Any], environ: Mapping[str, str]) -> Config:
        named = environ.get("HERMES_TIMEZONE") or tree.get("timezone")
        zone = clock.zone_or_host(named if isinstance(named, str) else None, environ=environ)[0]
        section = tree.get("cron")
        cron: Mapping[str, Any] = section if isinstance(section, dict) else {}
        terminal = tree.get("terminal")
        grants = terminal.get("env_passthrough") if isinstance(terminal, dict) else None
        return cls(zone, cron.get("catch_up_missed") is not False,
                   scalars.parse_bool(cron.get("wrap_response"), True),
                   scalars.parse_int(cron.get("output_retention"), 50),
                   script.timeout(environ, cron.get("script_timeout_seconds")),
                   tuple(str(g) for g in grants) if isinstance(grants, list) else ())


@dataclass(frozen=True, slots=True)
class Work:
    """The scheduler's runner and deliverer for one home."""

    home: Home
    environ: Mapping[str, str]
    config: Config
    courier: Courier | None
    turn: turns.Turn
    profile: ProfileConfig = field(default_factory=lambda: ProfileConfig({}))
    ledger: Ledger | None = None

    def last_outcome(self, job_id: str) -> str | None:
        """The delivery outcome of the job's latest run that had a message to deliver."""
        if self.ledger is None:
            return None
        for row in self.ledger.history(job_id, MAX_KEPT):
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
                watched: str | None = None) -> str:
        load = skills.loader(self.home, self.profile, self.environ, job.name) if job.skills else None
        parts = prompt.Parts(
            prompt=job.prompt, now=now.at(job.zone), skills=tuple(load(name) for name in job.skills) if load else (),
            notepad=notepad.section(self.home.path / "cron" / "notepad.db", job.id), script=data,
            context=archive.blocks(job, self.output_root, self.last_outcome),
            extra=job.manual_prompt if manual else None, monitor=watched)
        return prompt.message(parts)

    def run(self, job: Job, execution: Execution, lost: threading.Event) -> Outcome:
        now = Instant.now()
        if job.no_agent and job.script:
            result, doc = self._no_agent(job, job.script, now, lost)
        else:
            result, doc = self._agent(job, now, execution.scheduled is None, lost)
        turns.write_document(self.output_root / job.id, doc, now, job, self.config.output_retention)
        return Outcome(Status.COMPLETED if result.ok else Status.FAILED, result.error, result.text, result.notice)

    def _no_agent(self, job: Job, name: str, now: Instant, lost: threading.Event) -> tuple[turns.Result, str]:
        """The script is the job: its output is what is delivered; no model is called."""
        head = turns.header(job, now, "no_agent (script)")
        got = self.scripts().run(name, job.workdir, job.interpreter, lost)
        if isinstance(got, script.Failed):
            log.warning("cron: job %s: script failed: %s", job.id, got.text)
            return (turns.Result(False, "", got.text, got.notice(job.name, job.id, self.output_shown(job))),
                    f"{head}**Status:** script failed\n\n{got.text}\n")
        if not script.wakes(got.output):
            return turns.Result(True, ""), f"{head}**Status:** silent (wakeAgent=false)\n"
        if not got.output.strip():
            return turns.Result(True, ""), f"{head}**Status:** silent (empty output)\n"
        return turns.Result(True, got.output), f"{head}\n---\n\n{got.output}\n"

    def _watch(self, job: Job, now: Instant, lost: threading.Event) -> tuple[turns.Result, str] | str:
        """The monitor gate: the run's end (failed, unchanged) or the change report for the prompt."""
        head = turns.header(job, now, "monitor")
        seen = monitor.watch(job, self.output_root / job.id, self.scripts(), self.profile, self.environ,
                             job.monitor_hash, lost)
        match seen.verdict:
            case monitor.Verdict.FAILED:
                failed = seen.failure or script.Failed(script.Why.ERROR, "monitor source failed")
                log.error("cron: job %s: monitor source failed: %s", job.id, failed.text)
                notice = failed.notice(job.name, job.id, self.output_shown(job))
                document = f"{head}**Status:** monitor source failed\n\n{failed.text}\n"
                return turns.Result(False, "", failed.text, notice), document
            case monitor.Verdict.UNCHANGED:
                return turns.Result(True, ""), f"{head}**Status:** no_change (agent run suppressed)\n"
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

    def _agent(self, job: Job, now: Instant, manual: bool, lost: threading.Event) -> tuple[turns.Result, str]:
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
                return turns.Result(True, ""), turns.gate_document(job, now)
            if isinstance(got, script.Ran) and not got.output:
                log.info("cron: job %s: script produced no output, skipping AI call", job.id)
                return turns.Result(True, ""), ""
            if isinstance(got, script.Failed):
                log.warning("cron: job %s: pre-run script failed: %s", job.id, got.text)
            data = (prompt.Block(*prompt.SCRIPT_OUTPUT, got.output) if isinstance(got, script.Ran)
                    else prompt.Block(*prompt.SCRIPT_ERROR, got.summary()))
        targets = delivery.resolve(job, self.courier.homes() if self.courier else {})[0]
        message = self.message(job, now, manual, data, watched)
        try:
            result = self.turn(job, message, turns.session_environ(self.environ, job, targets), lost)
        except Exception as error:  # a failed setup is this run's failure, recorded like any other
            result = turns.Result(False, "", f"{type(error).__name__}: {error}")
        return result, turns.document(job, message, result, now)

    def deliver(self, job: Job, outcome: Outcome) -> tuple[Delivery, tuple[str, ...]]:
        result = turns.Result(outcome.status is Status.COMPLETED, outcome.text, outcome.error, outcome.notice)
        got = turns.deliver(job, result, self.courier, self.config.wrap_response)
        return got.outcome, got.errors


def scheduler(home: Home, environ: Mapping[str, str], tree: Mapping[str, Any]) -> tuple[Scheduler, Config]:
    config = Config.of(tree, environ)
    store = jobfile.Store(home, lambda: datetime.now(config.zone))
    ledger = open_executions(Path(home.path))
    settings = Settings(catch_up_missed=config.catch_up_missed)
    return Scheduler(store, ledger, this_process(), config.zone, settings), config


def serve(home: Home, environ: Mapping[str, str], tree: Mapping[str, Any], courier: Courier | None,
          stop: threading.Event, wake: threading.Event | None = None, turn: turns.Turn | None = None) -> None:
    """Run the profile's jobs until *stop* is set. Blocks; call it on a thread of its own."""
    sched, config = scheduler(home, environ, tree)
    work = Work(home, environ, config, courier, turn or turns.agent_turn(home, Path(home.path)), ProfileConfig(tree),
                sched.ledger)
    try:
        sched.serve(work.run, stop, wake, deliverer=work.deliver)
    finally:
        sched.ledger.close()
