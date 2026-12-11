"""One occurrence's work: the agent turn the job asks for, its run document, and its delivery.

The model is sent `main`'s cron user message: the cron hint, the run's wall time in the job's zone,
then the job's prompt (`cron/scheduler_prompt.py:274-375`). The turn runs in a fresh session on the
`cron` surface, joined to its delegated children, with nobody to answer questions. The document goes
to `cron/output/<job>/<YYYY-mm-dd_HH-MM-SS>.md` in `main`'s layout, which `context_from` and
`hermes cron` read back.
"""
from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core import fs
from hermes.core.clock import Instant
from hermes.core.home import Home
from hermes.cron import deliver as delivery
from hermes.cron.ledger import Delivery
from hermes.cron.record import Job

if TYPE_CHECKING:
    from hermes.agent import Notice

# What a cron run tells the model ahead of the job's prompt, as a `cron-run` notice (`hermes.agent.notices`).
CRON_NOTE = (
    "You are running as a scheduled cron job. "
    "DELIVERY: Your final response will be automatically delivered "
    "to the user — do NOT use send_message or try to deliver "
    "the output yourself. Just produce your report/output as your "
    "final response and the system handles the rest. "
    "SILENT: If there is genuinely nothing new to report, respond "
    "with exactly \"[SILENT]\" (nothing else) to suppress delivery. "
    "[SILENT] is a literal ASCII control token — never translate or "
    "rephrase it, whatever language the rest of your answer uses. "
    "Never combine [SILENT] with content — either report your "
    "findings normally, or say [SILENT] and nothing more. "
    "FAILURE: If a delegated child fails and this cron run must be "
    "recorded as failed, put [CRON_FAILURE] on the first line by itself, "
    "then explain the child failure on following lines. "
    "RECURSION: This is a run of an EXISTING scheduled job — execute "
    "the task now. NEVER create or update a cron job because of "
    "recurring or future-schedule language in the task prompt below; "
    "treat phrasing like \"each Monday\" or \"every day at 9\" as "
    "context for this run, not as a request to schedule another job."
)
NO_RESPONSE = "(No response generated)"


@dataclass(frozen=True, slots=True)
class Result:
    """What the turn produced: the answer (empty when none) or why it failed."""

    ok: bool
    text: str
    error: str | None = None
    session: str | None = None    # the run's own conversation (the Inbox files it)


Turn = Callable[[Job, str, Mapping[str, str], threading.Event], Result]
"""(job, user message, the session's environment, lost) -> the turn's result."""


def run_time_line(now: datetime) -> str:
    offset = now.strftime("%z")
    zone = f" (UTC{offset[:3]}:{offset[3:]})" if offset else ""
    return f"Current run time: {now.strftime('%A, %Y-%m-%d %H:%M %Z').strip()}{zone}."


def user_message(job: Job, now: Instant, extra: str | None = None, notepad: str = "") -> str:
    """*extra*: the run-now request's own context (`hermes cron run`, `cronjob(action='run')`);
    *notepad*: the job's notepad section (`notepad.section`), empty when it has none."""
    from hermes.agent import Kind, Notice, render  # the agent package is heavy: imported when a job runs

    prompt = f"{job.prompt}\n\n## Run Context\n{extra}" if extra else job.prompt
    notice = render(Notice(Kind.CRON, f"{CRON_NOTE}\n\n{run_time_line(now.at(job.zone))}"))
    return f"{notice}\n\n{notepad}{prompt}"


def _ahead(message: str) -> tuple[tuple[Notice, ...], str]:
    """The run's notice `user_message` put ahead of the job's text, and that text."""
    from hermes.agent import parse

    head, close, rest = message.partition("</hermes-notice>")
    notice = parse(head + close) if close else None
    return ((notice,), rest.removeprefix("\n\n")) if notice is not None else ((), message)


def session_environ(environ: Mapping[str, str], job: Job, targets: list[delivery.Target]) -> dict[str, str]:
    """`main`'s variables for a cron session: tools (send_message, cronjob) and the prompt's delivery
    hint read where the result will land."""
    env = {k: v for k, v in environ.items() if not k.startswith("HERMES_CRON_AUTO_DELIVER_")}
    env["HERMES_CRON_SESSION"] = "1"
    if targets:
        env["HERMES_CRON_AUTO_DELIVER_PLATFORM"] = targets[0].platform
        env["HERMES_CRON_AUTO_DELIVER_CHAT_ID"] = targets[0].chat_id
        if targets[0].thread_id:
            env["HERMES_CRON_AUTO_DELIVER_THREAD_ID"] = targets[0].thread_id
    return env


def agent_turn(home: Home, cwd: Path) -> Turn:
    """The turn as `hermes.agent` runs it."""

    def turn(job: Job, message: str, environ: Mapping[str, str], lost: threading.Event) -> Result:
        from hermes.agent import EndReason, Session, SessionOptions

        record = job.record
        toolsets = record.get("enabled_toolsets")
        options = SessionOptions(
            source="cron", platform="cron", oneshot=True, detached_results=False,
            model=_text(record.get("model")), provider=_text(record.get("provider")),
            reasoning=_text(record.get("reasoning_effort")),
            toolsets=tuple(str(t) for t in toolsets) if isinstance(toolsets, list) else None)
        workdir = _text(record.get("workdir"))
        where = Path(workdir) if workdir and Path(workdir).is_dir() else cwd
        with Session.open(home, environ=environ, cwd=where, options=options) as session:
            watcher = threading.Thread(target=_interrupt_when, args=(lost, session), daemon=True)
            watcher.start()
            ahead, text = _ahead(message)
            result = session.run_turn(text, ahead=ahead)
            ran = session.id
        if result.reason is EndReason.ANSWER:
            text = result.text or ""
            failed = text.lstrip().startswith("[CRON_FAILURE]")
            return Result(not failed, text, "the run reported [CRON_FAILURE]" if failed else None, ran)
        return Result(False, result.text or "", result.error or f"the turn ended: {result.reason.value}", ran)

    return turn


def _interrupt_when(lost: threading.Event, session: Any) -> None:
    """A run whose claim was taken over stops: another process now owns the occurrence."""
    if lost.wait():
        session.interrupt("cron claim lost")


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def document(job: Job, message: str, result: Result, now: Instant) -> str:
    stamp = now.at(job.zone).strftime("%Y-%m-%d %H:%M:%S")
    shown = job.record.get("schedule_display") or job.schedule.display or "N/A"
    prompt = _lf(message)
    if result.ok:
        answer = _lf(result.text or NO_RESPONSE)
        return (f"# Cron Job: {job.name}\n\n**Job ID:** {job.id}\n**Run Time:** {stamp}\n**Schedule:** {shown}\n\n"
                f"**Prompt Characters:** {len(prompt)}\n## Prompt\n\n{prompt}\n\n"
                f"**Response Characters:** {len(answer)}\n## Response\n\n{answer}\n")
    return (f"# Cron Job: {job.name} (FAILED)\n\n**Job ID:** {job.id}\n**Run Time:** {stamp}\n**Schedule:** {shown}\n\n"
            f"## Prompt\n\n{prompt}\n\n## Error\n\n```\n{result.error or 'failed'}\n```\n")


def _lf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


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
            execution: str | None = None) -> Delivered:
    """Send the answer where the job asked; a failed run sends `main`'s short notice instead.
    *execution*: the run's execution id, which makes a lane delivery's identity."""
    homes = courier.homes() if courier is not None else {}
    targets, skipped = delivery.resolve(job.record, homes, for_failure=not result.ok)
    if result.ok:
        if not result.text.strip() or delivery.silent(result.text):
            return Delivered(Delivery.SUPPRESSED, tuple(skipped))
        text = delivery.wrap(job.record, result.text, wrap_default)
    else:
        text = (f"⚠️ Cron '{job.name}' failed: {(result.error or 'unknown error')[:180]}. See the full run with "
                f"`hermes cron runs {job.id}`; run it again with `hermes cron run {job.id}`, edit it with "
                f"`hermes cron edit {job.id}`, or pause it with `hermes cron pause {job.id}`.")
    if not targets:
        return Delivered(Delivery.FAILED if skipped else
                         Delivery.SUPPRESSED if not delivery.wants_delivery(job.record) else Delivery.NOT_CONFIGURED,
                         tuple(skipped))
    output = result.text if result.ok else text
    report = delivery.Report(job.id, job.name, execution, result.session, output, failure=not result.ok)
    outcome, errors = delivery.send_all(courier, targets, text, report)
    return Delivered(outcome, (*skipped, *errors))

