"""Serving one profile's jobs: the scheduler loop with its collaborators built from the home.

The gateway hosts it, one per served profile (as `main`'s gateway ticks cron), and passes itself as
the courier. Settings read here: `timezone` (and `HERMES_TIMEZONE`), `cron.catch_up_missed`,
`cron.wrap_response`, `cron.output_retention`.
"""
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
from hermes.cron import deliver as delivery
from hermes.cron import jobs as jobfile
from hermes.cron import notepad, prompt, skills
from hermes.cron import run as turns
from hermes.cron.deliver import Courier
from hermes.cron.ledger import Delivery, Execution, Status
from hermes.cron.record import Job
from hermes.cron.scheduler import Outcome, Scheduler, Settings, this_process
from hermes.store.cron import open_executions


@dataclass(frozen=True, slots=True)
class Config:
    zone: tzinfo
    catch_up_missed: bool = True
    wrap_response: bool = True
    output_retention: int = 50

    @classmethod
    def of(cls, tree: Mapping[str, Any], environ: Mapping[str, str]) -> Config:
        named = environ.get("HERMES_TIMEZONE") or tree.get("timezone")
        zone = clock.zone_or_host(named if isinstance(named, str) else None, environ=environ)[0]
        section = tree.get("cron")
        cron: Mapping[str, Any] = section if isinstance(section, dict) else {}
        return cls(zone, cron.get("catch_up_missed") is not False,
                   scalars.parse_bool(cron.get("wrap_response"), True),
                   scalars.parse_int(cron.get("output_retention"), 50))


@dataclass(frozen=True, slots=True)
class Work:
    """The scheduler's runner and deliverer for one home."""

    home: Home
    environ: Mapping[str, str]
    config: Config
    courier: Courier | None
    turn: turns.Turn
    profile: ProfileConfig = field(default_factory=lambda: ProfileConfig({}))

    def message(self, job: Job, now: Instant, manual: bool) -> str:
        load = skills.loader(self.home, self.profile, self.environ, job.name) if job.skills else None
        parts = prompt.Parts(
            prompt=job.prompt, now=now.at(job.zone), skills=tuple(load(name) for name in job.skills) if load else (),
            notepad=notepad.section(self.home.path / "cron" / "notepad.db", job.id),
            extra=job.manual_prompt if manual else None)
        return prompt.message(parts)

    def run(self, job: Job, execution: Execution, lost: threading.Event) -> Outcome:
        now = Instant.now()
        targets = delivery.resolve(job, self.courier.homes() if self.courier else {})[0]
        message = self.message(job, now, manual=execution.scheduled is None)
        try:
            result = self.turn(job, message, turns.session_environ(self.environ, job, targets), lost)
        except Exception as error:  # a failed setup is this run's failure, recorded like any other
            result = turns.Result(False, "", f"{type(error).__name__}: {error}")
        turns.write_document(self.home.path / "cron" / "output" / job.id, turns.document(job, message, result, now),
                           now, job, self.config.output_retention)
        return Outcome(Status.COMPLETED if result.ok else Status.FAILED, result.error, result.text)

    def deliver(self, job: Job, outcome: Outcome) -> tuple[Delivery, tuple[str, ...]]:
        result = turns.Result(outcome.status is Status.COMPLETED, outcome.text, outcome.error)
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
    work = Work(home, environ, config, courier, turn or turns.agent_turn(home, Path(home.path)), ProfileConfig(tree))
    try:
        sched.serve(work.run, stop, wake, deliverer=work.deliver)
    finally:
        sched.ledger.close()
