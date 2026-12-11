"""TS14: a background process's completion is published exactly once, with the first terminal
outcome, whichever observer sees the end first.

Real processes on the local backend, real racing observers: the monitor thread, `poll`, `wait`,
`kill`, `list` and the conversation's close, each on its own thread. Every answer that reports an
end must report the same end; each process leaves one receipt; a process started with notify yields
exactly one completion notice unless a wait, log or kill consumed it. The bug-class notes record no
baseline counterexample (not exercised in `main`); the `@example` is the race `main` fixed in
0724a6a0fd (a kill landing while the reader finalises the exit).
"""

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.core.units import EpochSeconds
from hermes.tools.exec import completions, next_completion
from hermes.tools.exec.completion import Completion
from hermes.tools.exec.environment import existing_processes
from hermes.tools.exec.process import (
    Exited,
    Finished,
    Lost,
    Process,
    Running,
    Signalled,
    completion_reason,
    exit_code,
)
from hermes.tools.exec.processes_tool import process_manage
from hermes.tools.exec.terminal import terminal
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = pytest.mark.platforms("posix")
OBSERVERS = ("poll", "wait", "kill", "list", "close", "ack")


def _ctx(tmp: Path) -> ToolContext:
    (tmp / "home").mkdir()
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp), "TMPDIR": str(tmp)}
    home = Home.at(tmp / "home")
    return ToolContext(home=home, cwd=tmp, environ=environ, session_id="ts14", platform="cli",
                       config=ConfigStore(Path(os.fspath(home))).load(lookup=environ.get), state=ConversationState())


def _observe(kind: str, sid: str, ctx: ToolContext) -> list[dict[str, Any]]:
    if kind == "close":
        ctx.state.close()
        return [json.loads(process_manage({"action": "poll", "session_id": sid}, ctx))]
    if kind == "list":
        rows = json.loads(process_manage({"action": "list"}, ctx))["processes"]
        return [r for r in rows if r["session_id"] == sid]
    args: dict[str, Any] = {"action": "poll" if kind == "ack" else kind, "session_id": sid, "timeout": 5}
    if kind == "ack":
        args["acknowledge"] = True
    return [json.loads(process_manage(args, ctx))]


def _end(answer: dict[str, Any]) -> tuple[int, str] | None:
    if answer.get("status") in ("exited", "killed", "already_exited") and "completion_reason" in answer:
        return answer.get("exit_code", -15), answer["completion_reason"]
    return None


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.integers(0, 3), st.sampled_from([0, 0.02, 0.1, 0.3]),
       st.lists(st.sampled_from(OBSERVERS), min_size=2, max_size=5), st.booleans())
@example(2, 0.02, ["kill", "poll", "wait"], True)
def test_one_completion_with_the_first_outcome(code: int, delay: float, observers: list[str], notify: bool) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        ctx = _ctx(Path(tmp))
        sid = json.loads(terminal({"command": f"sleep {delay}; exit {code}", "background": True,
                                   "notify": notify}, ctx))["session_id"]
        procs = existing_processes(ctx.state)
        assert procs is not None
        told: list[Process] = []
        procs.observe = told.append  # the value every surface is told, from here on
        answers: list[dict[str, Any]] = []
        lock = threading.Lock()

        def run(kind: str) -> None:
            seen = _observe(kind, sid, ctx)
            with lock:
                answers.extend(seen)
        threads = [threading.Thread(target=run, args=(kind,)) for kind in observers]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        announced = []
        if notify and set(observers) <= {"poll", "list", "close"}:     # nobody consumed the result
            announced = [n for n in [next_completion(ctx.state, 15)] if n is not None and n.kind == "completion"]
            assert len(announced) == 1 and announced[0].session_id == sid
        final = json.loads(process_manage({"action": "wait", "session_id": sid, "timeout": 10}, ctx))
        ends = {e for a in [*answers, final] if (e := _end(a)) is not None}
        assert len(ends) == 1, ends
        assert ends <= {(code, "exited"), (-15, "killed")}
        # The value: one terminal state, the same every observer reported, told to the observer once.
        proc = procs.find(sid)
        assert proc is not None
        value = procs.value(proc)
        assert not isinstance(value.state, Running) and value.output.receipt is not None
        assert ends == {(exit_code(value.state), completion_reason(value.state))}
        assert isinstance(value.state, Exited) or (isinstance(value.state, Signalled)
                                                   and value.state.stopped_by in ("model", "session_close"))
        assert [p.state for p in told if p.finished] in ([], [value.state])
        receipts = list((Path(tmp) / "home" / "logs" / "process-results").glob("proc_*.json"))
        assert [r.stem for r in receipts] == [sid]
        notices = [n for n in completions(ctx.state) if n.kind == "completion"]
        assert len(notices) + len(announced) <= 1
        ctx.state.close()


@settings(max_examples=200, deadline=None)
def _finished(code: int, kind: str) -> Finished:
    at = EpochSeconds(0.0)
    match kind:
        case "lost":
            return Lost(cause="backend_gone", at=at)
        case "killed":
            return Signalled(signal=15, code=-15, stopped_by="model", at=at)
    return Exited(code=code, at=at)


@settings(max_examples=200, deadline=None)
@given(st.lists(st.tuples(st.integers(-20, 3), st.sampled_from(["exited", "killed", "lost"])), min_size=2, max_size=8))
def test_the_cell_publishes_once_under_racing_writers(outcomes: list[tuple[int, str]]) -> None:
    """The cell alone, because the system test above cannot tell it from the locking around it
    (`Processes` also serializes its observers): racing `set_once` calls publish exactly one outcome,
    every reader sees that one, and each subscriber hears it once."""
    cell, heard, wins = Completion(), [], []
    cell.subscribe(heard.append)
    barrier = threading.Barrier(len(outcomes))

    def write(code: int, kind: str) -> None:
        barrier.wait()
        outcome = _finished(code, kind)
        if cell.set_once(outcome):
            wins.append(outcome)
    threads = [threading.Thread(target=write, args=pair) for pair in outcomes]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    late: list[Finished] = []
    cell.subscribe(late.append)
    assert len(wins) == 1 and heard == wins and late == wins and cell.get() is wins[0]
