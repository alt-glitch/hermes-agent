"""delegate_task through a real `Session`: real homes, real `state.db`, real child processes, the
scripted provider (one script per conversation) over real HTTP.

Covers what the `-z` differential cannot: the background path (the dispatch payload, the result
re-entering between turns as `main`'s frame, exactly once), stopping a child, closing the parent,
recovering a unit whose owner process died, and interrupting a parent that joins its children.
"""

import contextlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path

import psutil
from tests.differential import routed_provider
from tests.differential.intended import translate
from tests.integration.waiting import until

from hermes.agent import CompletionReady, EndReason, Session, SessionOptions, render
from hermes.core.delegation import ChildInterrupted, ChildRunning, Delegation
from hermes.core.home import Home
from hermes.store import open_state
from hermes.store.delegations import DelegationLedger

ONE_SHOT = SessionOptions(source="oneshot", oneshot=True)

# main's frame for one finished child (delegation spec section 3, verified run `deleg/bg/one`), with
# the run's ids, times and paths as placeholders.
MAIN_FRAME = """[ASYNC DELEGATION BATCH COMPLETE — {id}]
A background fan-out unit you dispatched earlier — 1 subagent(s) — has finished; its consolidated results are \
below. Any other units from the same delegate_task call report separately as they finish. You may have moved on \
since dispatching — act on these or re-dispatch if things have changed. If you are still waiting on siblings, end \
your turn after acting on this one.

Dispatched: {stamp} ({age} ago)
Role: leaf   Model: fake-model   Total duration: {total}s

--- ✓ TASK 1/1: Count the lines of notes.txt  (status=completed, api_calls=2, {duration}s) ---
notes.txt has 3 lines.
Full live transcript (complete tool/assistant trace): {transcript}"""

MAIN_DISPATCH_NOTE = (
    "Subagent is running in the background; its full result re-enters the conversation as a new message when it "
    "finishes. Results are delivered only after you END YOUR TURN: do anything that does not depend on it, then stop "
    "with a one-line status. Do not poll its transcript or artifacts to wait for it.")


@contextmanager
def provider(tmp_path: Path, queues: dict[str, list[dict]], config: str = "") -> Generator[
        tuple[Home, dict[str, str], Path, Path]]:
    home_dir, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home_dir.mkdir(exist_ok=True)
    work.mkdir(exist_ok=True)
    (work / "notes.txt").write_text("one two\nthree four\nfive six\n")
    server = routed_provider.serve(queues, log)
    try:
        (home_dir / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n" + config)
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home_dir),
                   "TZ": "UTC"}
        yield Home.at(home_dir), environ, work, log
    finally:
        server.shutdown()
        server.server_close()


def delegate(**arguments: object) -> dict:
    return {"tool_calls": [{"name": "delegate_task", "arguments": arguments}]}


def tool_results(session: Session) -> list[dict]:
    return [json.loads(row["content"]) for row in session.transcript.messages if row.get("role") == "tool"]


def wait_for(event: threading.Event, seconds: float = 30.0) -> None:
    assert event.wait(seconds), "the background delegation never finished"


def test_a_background_result_reenters_as_mains_frame_exactly_once(tmp_path: Path) -> None:
    queues = {"": [delegate(tasks=[{"goal": "Count the lines of notes.txt", "context": "notes.txt is in the cwd"}]),
                   {"text": "Dispatched one subagent; will report when it lands."},
                   {"text": "The subagent says 3 lines."}],
              "Count the lines": [{"tool_calls": [{"name": "terminal", "arguments": {"command": "wc -l notes.txt"}}]},
                                  {"text": "notes.txt has 3 lines."}]}
    with provider(tmp_path, queues) as (home, environ, work, log):
        ready = threading.Event()
        heard: list[CompletionReady] = []
        with Session.open(home, environ=environ, cwd=work) as session:
            def listener(event: CompletionReady) -> None:
                heard.append(event)
                ready.set()

            session.on_completion(listener)
            first = session.run_turn("Please delegate.")
            (payload,) = tool_results(session)
            wait_for(ready)
            frames = [render(n) for n in session.notices()]
            (tree,) = session.tool_state.delegations.values()
            (offered,) = session.notices()   # an offer claims nothing
            second = session.deliver(offered)
            again = session.notices()
            assert second is not None and session.deliver(offered) is None   # already in the conversation
            last_request = [json.loads(line)["body"] for line in log.read_text().splitlines()][-1]
    assert first.reason is EndReason.ANSWER and second.text == "The subagent says 3 lines."
    # Its two model calls' usage, summed (terminal request R4: tokens per child); the provider reports 10 each.
    assert tree.children[0].tokens.calls == 2 and tree.children[0].tokens.input == 20
    assert list(payload) == ["status", "mode", "count", "delegation_id", "goals", "note", "subagent_ids",
                             "control_hint", "live_transcripts", "live_transcripts_hint"]
    assert payload["status"] == "dispatched" and payload["note"] == MAIN_DISPATCH_NOTE
    assert re.fullmatch(r"deleg_[0-9a-f]{8}", payload["delegation_id"])
    assert re.fullmatch(r"sa-0-[0-9a-f]{8}", payload["subagent_ids"][0])
    assert [e.delegation_id for e in heard] == [payload["delegation_id"]] and again == []
    (frame,) = frames
    stamp = re.search(r"Dispatched: (\S+ \S+) \((\d+s) ago\)", frame)
    total = re.search(r"Total duration: ([0-9.]+)s", frame)
    duration = re.search(r"api_calls=2, ([0-9.]+)s\)", frame)
    assert stamp and total and duration
    assert frame == translate(MAIN_FRAME.format(id=payload["delegation_id"], stamp=stamp[1], age=stamp[2],
                                                total=total[1], duration=duration[1],
                                                transcript=payload["live_transcripts"][0]))
    assert last_request["messages"][-1] == {"role": "user", "content": frame}


def test_stopping_a_child_still_delivers_its_partial_result(tmp_path: Path) -> None:
    stop = {**delegate(action="stop", subagent_id="$SUBAGENT"), "delay": 2}
    queues = {"": [delegate(tasks=[{"goal": "Long task to stop"}]), stop, {"text": "Stopped it."},
                   {"text": "Ack stop result."}],
              "Long task": [{"text": "Partial thinking so far",
                             "tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 20; echo slept"}}]},
                            {"text": "should not be reached"}]}
    with provider(tmp_path, queues) as (home, environ, work, _log):
        ready = threading.Event()
        with Session.open(home, environ=environ, cwd=work) as session:
            session.on_completion(lambda _event: ready.set())
            session.run_turn("Please delegate, then stop it.")
            dispatched, stopped = tool_results(session)
            wait_for(ready)
            (frame,) = map(render, session.notices())
            (live,) = session.tool_state.delegations.values()
        with closing(open_state(home.path)) as store:
            (tree,) = DelegationLedger(store).history(session.id)
            assert tree == live and tree.children[0].state.kind == "interrupted"
            assert tree.children[0].state.by == "parent"   # the parent agent asked (R3); the ledger keeps it
            assert tree.children[0].tokens.calls == 1
    assert stopped == {
        "action": "stop", "subagent_id": dispatched["subagent_ids"][0], "status": "interrupt_requested",
        "note": "The subagent stops at its next iteration boundary (in-flight tool calls are asked to cancel). Its "
                "partial result still re-enters the conversation as a completion message — do not wait or poll."}
    assert "--- ✗ TASK 1/1: Long task to stop  (status=interrupted, api_calls=1, " in frame
    assert "\nPartial output:\nPartial thinking so far\n" in frame


def _wait_running(home: Home, subagent_id: str) -> None:
    """Until the child's terminal command is running (its tool row is not there yet)."""
    deadline = time.time() + 20
    while time.time() < deadline:
        log = next(iter((home.path / "cache" / "delegation" / "live").glob("*/task-0.log")), None)
        if log is not None and "-> terminal(" in log.read_text():
            return
        time.sleep(0.05)
    raise AssertionError(f"{subagent_id} never started its command")


def test_closing_the_parent_interrupts_its_children_and_records_their_result(tmp_path: Path) -> None:
    queues = {"": [delegate(tasks=[{"goal": "Slow task for close"}]), {"text": "Dispatched."}],
              "Slow task": [{"text": "Started the slow part.",
                             "tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 30"}}]}]}
    with provider(tmp_path, queues) as (home, environ, work, _log):
        session = Session.open(home, environ=environ, cwd=work)
        session.run_turn("Please delegate.")
        _wait_running(home, "")
        started = time.monotonic()
        session.close()
        closed_in = time.monotonic() - started
        (live,) = session.tool_state.delegations.values()
        with Session.resume(home, session.id, environ=environ) as again:
            (notice,) = again.notices()
            frame = render(notice)
    assert closed_in < 15
    assert live.children[0].state.kind == "interrupted" and live.children[0].state.by == "session_close"
    assert "(status=interrupted" in frame and "Partial output:\nStarted the slow part." in frame


_CRASH = """
import os, sys, time
from pathlib import Path
from hermes.agent import Session, SessionOptions
from hermes.core.home import Home
from hermes.store import open_state
from hermes.store.delegations import DelegationLedger
home, work = Home.at(Path(sys.argv[1])), Path(sys.argv[2])
session = Session.open(home, environ=dict(os.environ), cwd=work)
session.run_turn("Please delegate.")
print(session.id, flush=True)
deadline = time.time() + 20
while time.time() < deadline:
    logs = list((home.path / "cache" / "delegation" / "live").glob("*/task-0.log"))
    if logs and "-> terminal(" in logs[0].read_text():
        break
    time.sleep(0.05)
os._exit(9)
"""


def test_a_unit_whose_owner_died_is_recovered_as_unknown_on_the_next_open(tmp_path: Path) -> None:
    queues = {"": [delegate(tasks=[{"goal": "Crash-test task"}]), {"text": "Dispatched; ending turn."}],
              "Crash-test": [{"text": "Working on it",
                              "tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 30"}}]}]}
    with provider(tmp_path, queues) as (home, environ, work, _log):
        proc = subprocess.run([sys.executable, "-c", _CRASH, str(home.path), str(work)], env=environ,
                              capture_output=True, text=True, timeout=120)
        _end_orphans(home.path)   # the dead owner's subagent was still running `sleep 30`
        session_id = proc.stdout.strip()
        state = sqlite3.connect(home.path / "state.db").execute("SELECT state FROM async_delegations").fetchone()
        with Session.resume(home, session_id, environ=environ) as session:
            (frame,) = map(render, session.notices())
    assert proc.returncode == 9 and state == ("running",)
    assert "Last persisted unit status: running (before owner exit; not current liveness)." in frame
    assert ("--- ERROR ---\nThe batch did not complete successfully: Delegation owner exited before recording a "
            "terminal result; outcome unknown. Its subagents can be continued") in frame
    assert "Task index 0 transcript (may be incomplete): " in frame and "-> terminal(sleep 30)" in frame


def test_interrupt_at_child_start_never_reaches_the_provider(tmp_path: Path) -> None:
    """Stop in the gap between announcing a running child and entering its turn."""
    queues = {"": [delegate(goal="NO-REQUEST: report the date")], "NO-REQUEST": [{"text": "Too late."}]}
    with (
        provider(tmp_path, queues) as (home, environ, work, log),
        Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session,
    ):
        seen: list[Delegation] = []

        def observe(tree: Delegation) -> None:
            seen.append(tree)
            if isinstance(tree.children[0].state, ChildRunning):
                session.interrupt()

        session.tool_state.observe_delegation = observe
        result = session.run_turn("Delegate the date check.")
        assert result.reason is EndReason.INTERRUPTED
        assert any(isinstance(tree.children[0].state, ChildRunning) for tree in seen)
        assert "NO-REQUEST" not in log.read_text()
        assert isinstance(seen[-1].children[0].state, ChildInterrupted)


def test_interrupting_a_joining_parent_interrupts_its_children(tmp_path: Path) -> None:
    queues = {"": [delegate(tasks=[{"goal": "SLEEPER-ONE: wait a while"}, {"goal": "SLEEPER-TWO: wait as well"}])],
              "SLEEPER-ONE": [{"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 30"}}]}],
              "SLEEPER-TWO": [{"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 30"}}]}]}
    with provider(tmp_path, queues) as (home, environ, work, _log):
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            threading.Timer(3.0, session.interrupt).start()
            started = time.monotonic()
            result = session.run_turn("Delegate two sleepers.")
            took = time.monotonic() - started
        rows = _ended_children(home)
    assert result.reason is EndReason.INTERRUPTED and took < 15
    assert rows == [("subagent", session.id, "agent_close")] * 2


def _ended_children(home: Home) -> list[tuple]:
    """The children's rows once both ended (an interrupted child closes itself on its own thread)."""
    deadline = time.time() + 15
    while True:
        rows = sqlite3.connect(home.path / "state.db").execute(
            "SELECT source, parent_session_id, end_reason FROM sessions WHERE source = 'subagent'").fetchall()
        if (len(rows) == 2 and all(r[2] for r in rows)) or time.time() > deadline:
            return rows
        time.sleep(0.1)


def test_joined_children_leave_rows_records_and_transcripts_as_main(tmp_path: Path) -> None:
    queues = {"": [delegate(tasks=[{"goal": "ALPHA-GOAL: report the notes", "context": "ALPHA-CONTEXT"},
                                   {"goal": "BETA-GOAL: say hello back"}]), {"text": "Parent final."}],
              "ALPHA-GOAL": [{"text": "ALPHA done."}], "BETA-GOAL": [{"text": "BETA done."}]}
    with provider(tmp_path, queues) as (home, environ, work, _log):
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Delegate two.")
            (result,) = tool_results(session)
            (live,) = session.tool_state.delegations.values()
        with closing(open_state(home.path)) as store:
            (tree,) = DelegationLedger(store).history(session.id)
            assert tree == live and tree.mode == "sync" and tree.settled
            assert [child.index for child in tree.children] == [0, 1]
        db = sqlite3.connect(home.path / "state.db")
        children = db.execute("SELECT source, created_source, parent_session_id, end_reason, model_config FROM sessions"
                              " WHERE source = 'subagent' ORDER BY started_at").fetchall()
        records = dict(db.execute("SELECT subagent_id, state FROM resumable_subagents").fetchall())
        async_rows = db.execute("SELECT COUNT(*) FROM async_delegations").fetchone()
    manifest = json.loads((Path(result["live_transcripts"][0]).parent / "manifest.json").read_text())
    log = Path(result["live_transcripts"][0]).read_text()
    assert [c[:4] for c in children] == [("subagent", "subagent", session.id, "agent_close")] * 2
    assert {json.loads(c[4])["_subagent_id"] for c in children} == {e["subagent_id"] for e in result["results"]}
    assert all(json.loads(c[4])["max_iterations"] == 9223372036854775807 for c in children)
    assert records == {e["subagent_id"]: "completed" for e in result["results"]} and async_rows == (0,)
    assert [t["status"] for t in manifest["tasks"]] == ["completed", "completed"] and manifest["completed"]
    assert log.startswith("=== Hermes subagent live transcript ===\ndelegation: " + result["delegation_id"])
    assert "| kickoff: ALPHA-GOAL: report the notes | context: ALPHA-CONTEXT\n" in log
    assert log.rstrip().endswith("final    | end status=completed exit_reason=completed")


def _end_orphans(home: Path) -> None:
    """End what a simulated crash left running on *home* (a real crash leaves it too)."""
    orphans = []
    for process in psutil.process_iter():
        with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            if process.environ().get("HERMES_HOME") == str(home):
                orphans.append(process)
                process.kill()

    def gone() -> bool:   # not our children: watch them end instead of waiting on them
        return not any(p.is_running() and p.status() != psutil.STATUS_ZOMBIE for p in orphans)

    until(gone, timeout=5)
