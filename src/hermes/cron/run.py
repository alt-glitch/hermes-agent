"""One occurrence's work: the agent turn the job asks for, its run document, and its delivery.

The model is sent the run's `prompt.Message`: its `cron-run` notice (`main`'s cron hint and the
run's wall time in the job's zone) in front of the job's text (`cron/scheduler_prompt.py:274-375`).
The turn runs in a fresh session on the `cron` surface, joined to its delegated children, with
nobody to answer questions. The document goes
to `cron/output/<job>/<YYYY-mm-dd_HH-MM-SS>.md` in `main`'s layout, which `context_from` and
`hermes cron` read back.
"""
import logging
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from hermes.core import fs
from hermes.core.clock import Instant
from hermes.core.home import Home
from hermes.core.owner import Background, Stop
from hermes.core.units import seconds
from hermes.cron import deliver as delivery
from hermes.cron.failure import Cause, Failure
from hermes.cron.ledger import Delivery
from hermes.cron.prompt import Message
from hermes.cron.record import Job
from hermes.model.cancel import Stop as Halt
from hermes.model.cancel import StopIssuer
from hermes.model.errors import Classified
from hermes.tools.scheduling.replies import NO_RESPONSE

log = logging.getLogger("hermes.cron")


@dataclass(frozen=True, slots=True)
class Result:
    """What the turn produced: the answer (empty when none) or why it failed."""

    text: str
    failure: Failure | None = None
    session: str | None = None    # the run's own conversation (the Inbox files it)

    @property
    def ok(self) -> bool:
        return self.failure is None

    @property
    def error(self) -> str | None:
        return self.failure.error if self.failure is not None else None


Turn = Callable[[Job, Message, Mapping[str, str], threading.Event], Result]
"""(job, the run's message, the session's environment, lost) -> the turn's result."""


def session_environ(environ: Mapping[str, str], job: Job, targets: list[delivery.Target],
                    execution: str = "") -> dict[str, str]:
    """`main`'s variables for a cron session: tools (send_message, cronjob) and the prompt's delivery
    hint read where the result will land."""
    env = {k: v for k, v in environ.items() if not k.startswith("HERMES_CRON_AUTO_DELIVER_")}
    env["HERMES_CRON_SESSION"] = "1"
    if execution:
        env["HERMES_CRON_EXECUTION_ID"] = execution
    if targets:
        env["HERMES_CRON_AUTO_DELIVER_PLATFORM"] = targets[0].platform
        env["HERMES_CRON_AUTO_DELIVER_CHAT_ID"] = targets[0].chat_id
        if targets[0].thread_id:
            env["HERMES_CRON_AUTO_DELIVER_THREAD_ID"] = targets[0].thread_id
    return env


def agent_turn(home: Home, cwd: Path) -> Turn:
    """The turn as `hermes.agent` runs it."""

    def turn(job: Job, message: Message, environ: Mapping[str, str], lost: threading.Event) -> Result:
        from hermes.agent import EndReason, Session, SessionOptions

        execution = environ.get("HERMES_CRON_EXECUTION_ID")
        usable = bool(job.workdir) and Path(job.workdir).is_dir()
        where = Path(job.workdir) if usable else cwd
        if job.workdir and not usable:
            log.warning("Job '%s': configured workdir '%s' no longer exists — running without it", job.id, job.workdir)
        options = SessionOptions(
            source="cron", platform="cron", oneshot=True, detached_results=False,
            cron=(job.id, execution) if execution else None,
            model=job.pin.model or None, provider=job.pin.provider or None, reasoning=job.pin.reasoning or None,
            toolsets=job.toolsets,
            # the project's context files only in a configured workdir (`main` #9441: a job without one ran in the
            # home and relayed its AGENTS.md); SOUL.md always
            project_files=usable)
        with Session.open(home, environ=environ, cwd=where, options=options) as session, \
                Background("cron-run") as watch:  # the watcher ends with the run (it used to wait forever)
            if lost.is_set():
                return Result("", Failure(Cause.ERROR, "Run stopped before the first turn"))
            watch.thread("claim-watch", _interrupt_when, lost, session)
            try:
                result = session.run_turn(message.text, ahead=(message.notice,))
            finally:
                stored = session.end("cron_complete")
            ran = session.id if stored else None
        if result.reason in (EndReason.ANSWER, EndReason.ERROR):   # `main` delivers its internal-error words
            text = result.text or ""
            if text.lstrip().startswith("[CRON_FAILURE]"):
                said = text.lstrip()[len("[CRON_FAILURE]"):].strip() or "the run reported [CRON_FAILURE]"
                return Result(text, Failure(Cause.DECLARED, said), ran)
            return Result(text, session=ran)
        error = result.error or f"the turn ended: {result.reason.value}"
        cause = classify(result.reason.value, result.api_calls, result.failure, error)
        return Result(result.text or "", cause, ran)

    return turn


def classify(end: str, api_calls: int, failure: Classified | None, error: str) -> Failure:
    """The cause of a failed turn: unreachable (no model call completed, no answer from the provider),
    a closed usage window (a subscription's limit with a reset time), a provider error, or other."""
    if end != "model_error" or failure is None:
        return Failure(Cause.ERROR, error)
    reason = failure.reason.value
    if api_calls == 0 and failure.status is None and reason in ("timeout", "overloaded", "server_error", "unknown"):
        return Failure(Cause.UNREACHABLE, error, reason)
    if reason in ("rate_limit", "billing") and failure.retry_after and not failure.fallback:
        return Failure(Cause.QUOTA, error, reason, hold=float(failure.retry_after))
    return Failure(Cause.PROVIDER, error, reason)


def _interrupt_when(stop: Stop, lost: threading.Event, session: Any) -> None:
    """A run whose claim was taken over stops: another process now owns the occurrence."""
    while not lost.wait(_WATCH_EVERY):
        if stop.stopped:
            return
    while not stop.stopped and not session.interrupt(Halt.by(StopIssuer.CRON, "cron run stopped")):
        # Cancellation may have raced the turn installing its interrupt handle.
        stop.wait(seconds(0.05))


_WATCH_EVERY: Final = 0.5  # seconds between looks at whether the run itself is over


def document(job: Job, message: Message, result: Result, now: Instant) -> str:
    stamp = now.at(job.zone).strftime("%Y-%m-%d %H:%M:%S")
    shown = job.display or "N/A"
    prompt = _lf(message.shown())
    if result.ok:
        answer = _lf(result.text or NO_RESPONSE)
        return (f"# Cron Job: {job.name}\n\n**Job ID:** {job.id}\n**Run Time:** {stamp}\n**Schedule:** {shown}\n\n"
                f"**Prompt Characters:** {len(prompt)}\n## Prompt\n\n{prompt}\n\n"
                f"**Response Characters:** {len(answer)}\n## Response\n\n{answer}\n")
    return (f"# Cron Job: {job.name} (FAILED)\n\n**Job ID:** {job.id}\n**Run Time:** {stamp}\n**Schedule:** {shown}\n\n"
            f"## Prompt\n\n{prompt}\n\n## Error\n\n```\n{result.error or 'failed'}\n```\n")


def _lf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def header(job: Job, now: Instant, mode: str) -> str:
    """The head of a document for a run that is not an agent turn (`no_agent`, monitor)."""
    stamp = now.at(job.zone).strftime("%Y-%m-%d %H:%M:%S")
    return f"# Cron Job: {job.name}\n\n**Job ID:** {job.id}\n**Run Time:** {stamp}\n**Mode:** {mode}\n"


def blocked_document(job: Job, reason: str, now: Instant) -> str:
    """The run's message tripped the injection scan: the model was not called (`main`'s words)."""
    stamp = now.at(job.zone).strftime("%Y-%m-%d %H:%M:%S")
    return (f"# Cron Job: {job.name}\n\n**Job ID:** {job.id}\n**Run Time:** {stamp}\n**Status:** BLOCKED\n\n"
            "The assembled prompt (job prompt, plus any skill content or run data) tripped the cron injection "
            "scanner and the agent was NOT run.\n\n"
            f"**Scanner result:** {reason}\n\n"
            "Edit the job prompt, or audit the skill(s) attached to this job, for the pattern named above or "
            "invisible-unicode markers. If the content is legitimate and the match is a false positive, rephrase "
            "it to avoid the threat pattern (`cron/prompt_scan.py`).")


def gate_document(job: Job, now: Instant) -> str:
    """The pre-run script said `wakeAgent: false`: the model was not called."""
    stamp = now.at(job.zone).strftime("%Y-%m-%d %H:%M:%S")
    return (f"# Cron Job: {job.name}\n\n**Job ID:** {job.id}\n**Run Time:** {stamp}\n\n"
            "Script gate returned `wakeAgent=false` — agent skipped.\n")


def write_document(output_dir: Path, text: str, now: Instant, job: Job, keep: int) -> Path:
    """Atomically, owner-only; the newest *keep* documents stay (`cron.output_retention`, 0 keeps all)."""
    output_dir.mkdir(parents=True, exist_ok=True)
    with_dir = output_dir / f"{now.at(job.zone).strftime('%Y-%m-%d_%H-%M-%S')}.md"
    fs.atomic_write(with_dir, text, mode=0o600)
    if keep > 0:
        for old in sorted(output_dir.glob("*.md"))[:-keep]:
            old.unlink(missing_ok=True)
    return with_dir


@dataclass(frozen=True, slots=True)
class Delivered:
    outcome: Delivery
    errors: tuple[str, ...]


def deliver(job: Job, result: Result, courier: delivery.Courier | None, wrap_default: bool,
            notice: str = "", execution: str | None = None) -> Delivered:
    """Send the answer where the job asked; a failed run sends *notice* (the failure verdict's text)
    to `failure_deliver`, wrapped as `main` wraps every cron message. *execution*: the run's execution
    id, which makes a lane delivery's identity."""
    homes = courier.homes() if courier is not None else {}
    targets, skipped = delivery.resolve(job, homes, for_failure=not result.ok,
                                        missing_run=execution is not None and result.session is None)
    if result.ok:
        if not result.text.strip() or delivery.silent(result.text):
            return Delivered(Delivery.SUPPRESSED, tuple(skipped))
        text = delivery.wrap(job, result.text, wrap_default)
    else:
        text = delivery.wrap(job, notice or result.error or "the run failed", wrap_default)
    if not targets:
        # A result for a `local` job is meant to stay in its document; a failure notice with nowhere
        # to go was not sent, which `not_configured` says (never `suppressed`, the re-run's outcome).
        quiet = result.ok and not job.wants_delivery
        return Delivered(Delivery.FAILED if skipped else Delivery.SUPPRESSED if quiet else Delivery.NOT_CONFIGURED,
                         tuple(skipped))
    output = result.text if result.ok else notice or result.error or "the run failed"
    report = delivery.Report(job.id, job.name, execution, result.session, output, failure=not result.ok)
    outcome, errors = delivery.send_all(courier, targets, text, report)
    return Delivered(outcome, (*skipped, *errors))

