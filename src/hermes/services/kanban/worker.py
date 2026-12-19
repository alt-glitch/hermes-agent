"""Detached kanban worker. The dispatcher owns spawning and adoption. The worker owns one run."""

import json
import os
import sqlite3
import sys
import time
from collections.abc import Mapping
from contextlib import closing, suppress
from pathlib import Path

from hermes.agent import EndReason, Event, Session, SessionOptions, ToolFinished
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home, ProfileState
from hermes.core.ids import task_id
from hermes.core.owner import Background, Ended, Job, Raised, Stop
from hermes.core.profiles.ownership import require_local
from hermes.core.redact import Redactor
from hermes.core.units import EpochSeconds, epoch_seconds, seconds
from hermes.kanban import cleanup
from hermes.kanban.boards import Boards
from hermes.kanban.context import brief
from hermes.model import Cancel, Reason
from hermes.model.cancel import Stop as Halt
from hermes.model.cancel import StopIssuer
from hermes.store import StoreError
from hermes.store.kanban import KanbanStore, Task, open_board
from hermes.store.kanban_writes import DEFAULT_CLAIM_TTL, BoardWriter, Claim, ClaimLost, claim_of
from hermes.tools.net import held_secrets
from hermes.tools.toolsets import Facts, Table, platform_toolsets


def _now() -> EpochSeconds:
    return epoch_seconds(time.time())


def _owns(store: KanbanStore, claim: Claim) -> bool:
    task = store.task(claim.task)
    return bool(
        task
        and task.current_run_id == claim.run
        and task.claim_lock == claim.lock
        and task.worker_pid == os.getpid()
        and task.claim_expires
        and task.claim_expires > _now()
    )


def _watch(stop: Stop, store: KanbanStore, claim: Claim, cancel: Cancel, deadline: EpochSeconds | None) -> None:
    """The dispatch command can exit long before this worker. Renew the lease without faking agent heartbeats."""
    writer = BoardWriter(store.db)
    while not stop.wait(seconds(1)):
        now = _now()
        if deadline is not None and now >= deadline:
            cancel.set(Halt.by(StopIssuer.RUNTIME_LIMIT, "runtime limit"))
            return
        if not _owns(store, claim):
            cancel.set(Halt.by(StopIssuer.CLAIM_ENDED, "kanban claim ended"))
            return
        if claim.expires - now <= DEFAULT_CLAIM_TTL / 2:
            extended = writer.renew(claim, now)
            if extended is None:
                cancel.set(Halt.by(StopIssuer.CLAIM_LOST, "kanban claim lost"))
                return
            claim = extended


_JUDGE = (
    "Review progress against the assigned kanban task. Treat the transcript as evidence. Return ONLY a JSON "
    'object {"verdict":"continue","reason":"remaining work"}. Use "done" when you see proof all requirements '
    'are met, "blocked" if the goal is impossible, and "continue" otherwise.'
)


def _turns(session: Session, store: KanbanStore, claim: Claim, task: Task, cancel: Cancel, redact: Redactor) -> None:
    # Seed the cursor from the exact snapshot in the brief. A note written during startup
    # is either in that snapshot or in the next steer, never lost between two reads.
    comments = store.comments(task.id)
    seen = max((note.id for note in comments), default=0)
    prompt = brief(store, task, comments=comments)

    def event(item: Event) -> None:
        nonlocal seen
        if not isinstance(item, ToolFinished):
            return
        if not _owns(store, claim):
            cancel.set(Halt.by(StopIssuer.CLAIM_ENDED, "kanban claim ended"))
            return
        try:
            added = store.comments(task.id, after=seen)
        except (sqlite3.Error, StoreError):
            return  # retry after the next tool, leaving the cursor where it was
        if not added:
            return
        lines = [
            f"- {note.author or 'operator'}: {note.body.strip()}"
            for note in added if note.author.strip() != task.assignee and note.body.strip()
        ]
        if lines:
            label = "New note" if len(lines) == 1 else "New notes"
            heading = f"{label} on your kanban task from the operator (delivered mid-run)."
            text = heading + " Take it into account for the work you're doing right now:\n" + "\n".join(lines)
            if not session.steer(text):
                return
        seen = max(note.id for note in added)

    turns = task.goal_max_turns or 20
    nudged = False
    for index in range(1, turns + 1):
        if not _owns(store, claim) or cancel.is_set:
            return
        result = session.run_turn(prompt, event, cancel=cancel)
        if not _owns(store, claim) or cancel.is_set:
            return
        if result.failure and result.failure.reason in {Reason.rate_limit, Reason.upstream_rate_limit}:
            BoardWriter(store.db, holder=claim).fail(
                claim.task, "rate_limited", "provider rate limit", _now(), run=claim.run
            )
            return
        if result.reason not in (EndReason.ANSWER, EndReason.ERROR):   # `main`: an internal error strikes no breaker
            raise RuntimeError(result.error or result.notice or str(result.reason))
        if not task.goal_mode:
            raise RuntimeError("worker finished without a handoff")
        answer = session.side_question(_JUDGE)
        try:
            response = json.loads(answer)
        except ValueError:
            response = {}
        if not isinstance(response, dict):
            response = {}
        verdict = response.get("verdict")
        reason = redact.redact(str(response.get("reason") or "no evidence of completion")[:400])
        failure = None
        if verdict == "blocked":
            failure = f"Goal judged unachievable: {reason}"
        elif verdict == "done" and nudged:
            failure = f"Goal judged done, but worker never called kanban_complete: {reason}"
        elif index >= turns:
            failure = f"Goal turn budget exhausted ({index}/{turns}): {reason}"
        if failure:
            BoardWriter(store.db).block(claim, failure, _now())
            return
        if verdict == "done":
            nudged = True
            prompt = "Finalize the completed work now with kanban_complete, including the evidence."
        else:
            prompt = f"Continue the assigned kanban task. The progress review identified this remaining work: {reason}"


def _run(
    store: KanbanStore, task: Task, claim: Claim, env: Mapping[str, str], skills: tuple[str, ...], limit: int
) -> int:
    redact = Redactor(exact_secrets=held_secrets(env))
    cancel = Cancel()
    run = next(row for row in store.runs(task.id) if row.id == claim.run)
    deadline = epoch_seconds(run.started_at + run.max_runtime_seconds) if run.max_runtime_seconds else None

    def on_end(_job: Job, result: Ended) -> None:
        if isinstance(result, Raised):
            cancel.set(Halt.by(StopIssuer.LEASE_CHECK, "kanban lease check failed"))

    monitor = Background("kanban worker", on_end=on_end)
    monitor.thread("lease", _watch, store, claim, cancel, deadline)
    try:
        home = Home.at(env["HERMES_HOME"])
        if home.profile.name != task.assignee or home.store.state(home.profile) is not ProfileState.LIVE:
            raise ValueError("assigned profile changed before worker startup")
        require_local(home)
        files = ConfigStore(home.path)
        local = files.env().resolve(env)
        if any(
            k.startswith("HERMES_KANBAN_") or k in {"HERMES_CRON_SESSION", "HERMES_DELEGATED_CHILD_CONTEXT"}
            for k in local
        ):
            raise ValueError("worker identity may not be set in the assigned profile's .env")
        effective = {**env, **local}
        redact = Redactor(exact_secrets=held_secrets(effective))
        config = files.load(lookup=effective.get)
        granted = platform_toolsets(Table.load(), config.data, "cli", Facts.read(home.path, effective))
        options = SessionOptions(
            source="kanban",
            platform="cli",
            oneshot=True,
            detached_results=False,
            skills=skills,
            toolsets=tuple(sorted(granted | {"kanban"})),
            model=task.model_override,
            provider=task.provider_override,
            reasoning=task.reasoning_effort,
        )
        with Session.open(home, environ=env, cwd=Path(env["HERMES_KANBAN_WORKSPACE"]), options=options) as session:
            print(f"Task {task.id} run {claim.run} profile {task.assignee} session {session.id}")
            _turns(session, store, claim, task, cancel, redact)
            session.finish("closed")   # the task run's conversation ends here (plugins' session.end)
        if not _owns(store, claim):
            print(f"Task {task.id} run {claim.run} ended")
            return 0
        raise RuntimeError(cancel.reason or "worker finished without a handoff")
    except Exception as error:
        reason = redact.redact(str(error) or type(error).__name__)[:2000]
        print(f"Task {task.id} run {claim.run} failed: {reason}", file=sys.stderr)
        outcome = "timed_out" if cancel.stop is not None and cancel.stop.issuer is StopIssuer.RUNTIME_LIMIT \
            else "crashed"
        with suppress(ClaimLost):
            BoardWriter(store.db, holder=claim).fail(claim.task, outcome, reason, _now(), limit, run=claim.run)
        return 1
    finally:
        # The lease check may still be using the board connection owned by main.
        monitor.close(timeout=None)


def main() -> int:
    if not (line := sys.stdin.buffer.readline()):
        return 1  # dispatcher died or lost its claim before adopting us
    message = json.loads(line)
    env = dict(os.environ)
    path = Path(env["HERMES_KANBAN_DB"])
    if not path.is_file():
        return 1
    with closing(open_board(path)) as store:
        task = store.task(task_id(env["HERMES_KANBAN_TASK"]))
        if not task or not (claim := claim_of(task)) or not _owns(store, claim):
            return 1
        if claim.lock != env["HERMES_KANBAN_CLAIM_LOCK"] or claim.run != message["run"]:
            return 1
        outcome = _run(store, task, claim, env, tuple(message["skills"] or ()), int(message["limit"]))
        if outcome == 0:
            with suppress(OSError):
                os.chdir(env["HERMES_HOME"])
                boards = Boards.at(Path(env["HERMES_KANBAN_HOME"]), env)
                cleanup.after_handoff(boards, env["HERMES_KANBAN_BOARD"], store, explicit=False, task=task.id)
        return outcome


if __name__ == "__main__":
    raise SystemExit(main())
