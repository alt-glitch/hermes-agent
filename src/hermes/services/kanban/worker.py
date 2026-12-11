"""The worker of one kanban claim (`python -m hermes.services.kanban.worker`, started by the dispatcher).

It is the claim holder: it records itself on the claim (so a dispatcher that dies right after starting
it loses nothing), runs the assignee's agent on the task (`hermes ... chat -q "work kanban task <id>"`
in the task's workspace, its output in the task's log), keeps the claim alive by heartbeat while the
agent works, and when the agent exits without ending the run itself (`kanban_complete`, `kanban_block`)
books that exit as `main` does: rc 0 is a protocol violation, any other exit a crash, each counted
toward the failure breaker. A claim it can no longer hold (expired, reclaimed by a person) stops the
agent: whatever it would still write is refused anyway. The agent dies with this process (Linux:
the parent-death signal), so a killed worker never leaves an agent running beside the next one.
"""

import contextlib
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from hermes.core.units import EpochSeconds, Seconds, epoch_seconds, seconds
from hermes.services.kanban.spawn import Assignment
from hermes.services.kanban.workers import GRACE, fingerprint
from hermes.store.kanban import Task, TaskStatus, open_board
from hermes.store.kanban_claims import ClaimWriter
from hermes.store.kanban_transaction import Claim, ClaimLost, claim_of

PROTOCOL_LIMIT: Final = 3  # `main`'s _PROTOCOL_VIOLATION_FAILURE_LIMIT: a clean exit usually did the work
PROTOCOL_VIOLATION: Final = (
    "worker exited cleanly (rc=0) without kanban_complete, kanban_block or kanban_request_review — protocol "
    "violation. If the prior run already did the work, verify it and report it via kanban_complete (or "
    "kanban_request_review); a run without a terminal kanban call counts as failed no matter what it did."
)
EXIT_NOT_HELD: Final = 3


def _now() -> EpochSeconds:
    return epoch_seconds(time.time())


def agent_argv(task: Task, prompt: str, environ: Mapping[str, str]) -> list[str]:
    """`main`'s worker command before owner admission (5aeba055f2's parent): `$HERMES_BIN` when set (as
    `main`'s `_resolve_hermes_argv`), else this interpreter's `hermes`; hooks accepted (no one is there to
    approve them), the task's skills and model pin, then one quiet `chat -q`."""
    chosen = environ.get("HERMES_BIN", "").strip()
    hermes = (
        [chosen]
        if chosen
        else [sys.executable, "-c", "import sys; from hermes.cli.entry import main; sys.exit(main())"]
    )
    argv = [*hermes, "--accept-hooks"]
    for skill in task.skills or ():
        argv += ["--skills", skill]
    if task.model_override:
        argv += ["-m", task.model_override]
        if task.provider_override:
            argv += ["--provider", task.provider_override]
    if task.reasoning_effort:
        argv += ["--reasoning", task.reasoning_effort]
    return [*argv, "chat", "-q", prompt, "-Q"]


def _die_with_parent() -> None:
    """In the agent, before exec: a SIGTERM when this worker dies (Linux `PR_SET_PDEATHSIG`)."""
    with contextlib.suppress(Exception):
        import ctypes

        ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGTERM)


def _stop(agent: subprocess.Popen[bytes]) -> bool:
    """SIGTERM, a grace, then SIGKILL; True when it took the SIGKILL."""
    if agent.poll() is not None:
        return False
    agent.terminate()
    try:
        agent.wait(GRACE)
    except subprocess.TimeoutExpired:
        agent.kill()
        agent.wait()
        return True
    return False


@dataclass(frozen=True, slots=True)
class Watch:
    """What the keeper watches besides the claim: the agent, and the task's runtime limit (None: none)."""

    agent: subprocess.Popen[bytes]
    started: float  # `time.monotonic()` when the agent started
    limit: Seconds | None
    failure_limit: int


def _keep(claims: ClaimWriter, claim: Claim, ttl: Seconds, watch: Watch, done: threading.Event) -> None:
    """Heartbeat every third of the claim's life until the agent exits; stop the agent once the claim is lost,
    and when it outlives the task's `max_runtime_seconds` book it `timed_out` (`main`'s `enforce_max_runtime`)."""
    every = max(0.5, ttl / 3)
    if watch.limit is not None:
        every = min(every, max(0.5, watch.limit / 4))
    while not done.wait(every):
        elapsed = time.monotonic() - watch.started
        if watch.limit is not None and elapsed > watch.limit:
            _time_out(claims, claim, watch, elapsed)
            return
        try:
            claim = claims.heartbeat(claim, _now(), ttl)
        except ClaimLost:
            print("kanban worker: the claim is no longer held; stopping the agent", flush=True)
            _stop(watch.agent)
            return


def _time_out(claims: ClaimWriter, claim: Claim, watch: Watch, elapsed: float) -> None:
    limit = int(watch.limit or 0)
    print(f"kanban worker: the agent ran {int(elapsed)}s, past the task's limit of {limit}s; stopping it", flush=True)
    killed = _stop(watch.agent)
    detail: dict[str, object] = {
        "pid": watch.agent.pid,
        "elapsed_seconds": int(elapsed),
        "limit_seconds": limit,
        "sigkill": killed,
    }
    error = f"elapsed {int(elapsed)}s > limit {limit}s"
    with contextlib.suppress(ClaimLost):
        claims.fail(claim.task, "timed_out", error, _now(), watch.failure_limit, run=claim.run, detail=detail)


def _book(claims: ClaimWriter, claim: Claim, task: Task, pid: int, code: int) -> None:
    """The agent exited and the task still runs under this claim: book the exit as `main` does."""
    detail: dict[str, object] = {"pid": pid, "claimer": claim.lock, "exit_code": code}
    if code == 0:
        error, limit = PROTOCOL_VIOLATION, task.max_retries or PROTOCOL_LIMIT
        detail["protocol_violation"] = True
    elif code < 0:
        error, limit = f"pid {pid} killed by signal {-code}", task.max_retries or 2
        detail.update(exit_kind="signaled", exit_code=-code)
    else:
        error, limit = f"pid {pid} exited with code {code}", task.max_retries or 2
        detail["exit_kind"] = "nonzero_exit"
    with contextlib.suppress(ClaimLost):
        claims.fail(claim.task, "crashed", error, _now(), limit, run=claim.run, detail=detail)


def run(assignment: Assignment) -> int:
    store = open_board(assignment.database)
    try:
        claims = ClaimWriter(store.db)
        task = store.task(assignment.task)
        claim = claim_of(task) if task is not None else None
        if task is None or claim is None or claim.run != assignment.run or claim.lock != assignment.lock:
            print(f"kanban worker: the claim of {assignment.task} run {assignment.run} is not held", flush=True)
            return EXIT_NOT_HELD
        try:
            claims.adopt(claim, os.getpid(), fingerprint(os.getpid()), _now())
        except ClaimLost:
            print(f"kanban worker: the claim of {assignment.task} is no longer held", flush=True)
            return EXIT_NOT_HELD
        agent = subprocess.Popen(
            list(assignment.agent) or agent_argv(task, f"work kanban task {task.id}", os.environ),
            cwd=assignment.workspace,
            stdin=subprocess.DEVNULL,
            preexec_fn=_die_with_parent if sys.platform.startswith("linux") else None,
        )
        done = threading.Event()
        limit = seconds(task.max_runtime_seconds) if task.max_runtime_seconds else None
        watch = Watch(agent, time.monotonic(), limit, task.max_retries or 2)
        keeper = threading.Thread(target=_keep, args=(claims, claim, assignment.ttl, watch, done), daemon=True)
        keeper.start()
        code = agent.wait()
        done.set()
        keeper.join()
        after = store.task(assignment.task)
        held = after is not None and after.status == TaskStatus.RUNNING and after.current_run_id == claim.run
        if held and after is not None:
            _book(claims, claim, after, agent.pid, code)
        return 0
    finally:
        store.close()


def main() -> int:
    try:
        assignment = Assignment.from_environ(os.environ)
    except ValueError as error:
        print(f"kanban worker: {error}", file=sys.stderr, flush=True)
        return 2
    return run(assignment)


if __name__ == "__main__":
    sys.exit(main())


__all__ = ["PROTOCOL_VIOLATION", "agent_argv", "main", "run"]
