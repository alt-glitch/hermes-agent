"""delegate_task's live control (`list`, `steer`, `stop`) and `continue` through a real `Session`,
the model driving each action as in `main`'s runs (`deleg/bg/control`, `deleg/bg/one`): the result
JSON and the error texts are `main`'s, a steer reaches the child after its tool batch in the
notice, and a continued child resumes its own conversation with the bare message."""

import json
import os
import threading
from contextlib import closing
from pathlib import Path

import pytest
from tests.e2e.test_rpc_slow_close import _release
from tests.integration.test_agent_delegation import delegate, provider, tool_results, wait_for
from tests.integration.test_plugin_memory import CONFIG, install
from tests.integration.waiting import until

from hermes.agent import Session, render
from hermes.store import open_state
from hermes.store.delegations import DelegationLedger

STEER_FRAME = ('<hermes-notice kind="steer" from="user" intent="act" urgency="high">\nA direct message from the '
               "user, delivered once at this position; not tool output and not a new delivery when replayed from "
               "conversation history.\nAlso print the date.\n</hermes-notice>")


def _requests(log: Path, marker: str) -> list[dict]:
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines()]
    return [b for b in bodies if b.get("tools") and marker in str(b["messages"][1].get("content"))]


def test_list_steer_and_stop_answer_as_main(tmp_path: Path) -> None:
    queues = {"": [delegate(tasks=[{"goal": "Slow task", "context": "ctx"}]), delegate(action="list"),
                   delegate(action="steer", subagent_id="$SUBAGENT", message="Also print the date."),
                   delegate(action="steer", subagent_id="sa-0-nonexist", message="x"), delegate(action="stop"),
                   {"text": "Steered; ending turn."}],
              "Slow task": [{"delay": 4, "tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]},
                            {"text": "Child done after steer."}]}
    with provider(tmp_path, queues) as (home, environ, work, log):
        ready = threading.Event()
        with Session.open(home, environ=environ, cwd=work) as session:
            session.on_completion(lambda _event: ready.set())
            session.run_turn("Please delegate.")
            dispatched, listed, steered, missing, unnamed = tool_results(session)
            wait_for(ready)
            (frame,) = map(render, session.notices())
        child = _requests(log, "Slow task")
    sid = dispatched["subagent_ids"][0]
    (entry,) = listed["subagents"]
    assert list(listed) == ["action", "count", "subagents"] and listed["count"] == 1
    assert list(entry) == ["subagent_id", "parent_id", "goal", "model", "status", "running_seconds",
                           "accepting_steer", "live_transcript"]
    assert entry | {"running_seconds": 0} == {
        "subagent_id": sid, "parent_id": None, "goal": "Slow task", "model": "fake-model", "status": "running",
        "running_seconds": 0, "accepting_steer": True, "live_transcript": dispatched["live_transcripts"][0]}
    assert steered == {"action": "steer", "subagent_id": sid, "status": "queued", "note": (
        "Steering text queued. The subagent sees it as a user message after its current tool calls, which are never "
        "cut. If the child finishes before a delivery boundary remains, the text is reported back as missed_steer in "
        "its completion entry.")}
    assert missing == {"error": "No live subagent 'sa-0-nonexist' in this conversation's spawn tree. It may have "
                                "already finished (its result arrives as a normal completion message). Use "
                                "action='list' to see live children."}
    assert unnamed == {"error": "action='stop' requires subagent_id (from the spawn dispatch response or "
                                "action='list')."}
    assert [m["role"] for m in child[-1]["messages"][1:]] == ["user", "assistant", "tool", "user"]
    assert child[-1]["messages"][-1]["content"] == STEER_FRAME
    assert "(status=completed, api_calls=2, " in frame and "\nChild done after steer.\n" in frame


def test_continue_resumes_the_childs_own_conversation(tmp_path: Path) -> None:
    queues = {"": [delegate(tasks=[{"goal": "Count the lines of notes.txt", "context": "notes.txt is in the cwd"}]),
                   {"text": "Dispatched one subagent."}, {"text": "The subagent says 3 lines."},
                   delegate(action="continue", subagent_id="$SUBAGENT", message="Now count the words too."),
                   {"text": "Continued it."}, {"text": "Words counted."}],
              "Count the lines": [{"tool_calls": [{"name": "terminal", "arguments": {"command": "wc -l notes.txt"}}]},
                                  {"text": "notes.txt has 3 lines."}, {"text": "notes.txt has 6 words."}]}
    with provider(tmp_path, queues) as (home, environ, work, log):
        ready = threading.Semaphore(0)
        with Session.open(home, environ=environ, cwd=work) as session:
            session.on_completion(lambda _event: ready.release())
            session.run_turn("Please delegate.")
            assert ready.acquire(timeout=30)
            session.deliver(session.notices()[0])
            session.run_turn("Continue that subagent: count the words.")
            first, continued = (r for r in tool_results(session) if r.get("status") == "dispatched")
            assert ready.acquire(timeout=30)
            (frame,) = map(render, session.notices())
            live = tuple(session.tool_state.delegations.values())
        with closing(open_state(home.path)) as db:
            history = DelegationLedger(db).history(session.id)
        assert history == live
        assert [tree.id for tree in history] == [first["delegation_id"], continued["delegation_id"]]
        assert history[0].children[0].session == history[1].children[0].session
        child = _requests(log, "Count the lines")
    assert continued["subagent_ids"] == first["subagent_ids"] and continued["goals"] == ["Now count the words too."]
    assert continued["delegation_id"] != first["delegation_id"]
    assert [m["role"] for m in child[-1]["messages"][1:]] == ["user", "assistant", "tool", "assistant", "user"]
    assert child[-1]["messages"][-1] == {"role": "user", "content": "Now count the words too."}
    assert "--- ✓ TASK 1/1: Now count the words too.  (status=completed, api_calls=1, " in frame
    assert "\nnotes.txt has 6 words.\n" in frame



GATED = '''
import os

from hermes_plugin.memory import MemoryProvider


def open_notes(plugin):
    class Notes(MemoryProvider):
        name = "notebook"

        def on_delegation(self, task, result, *, child_session_id="", **kwargs):
            data = plugin.data_dir
            (data / "finishing").write_text(task)
            with open(data / "gate") as gate:            # a FIFO: blocks until the test opens it to write
                gate.read()

    return Notes()
'''


def test_a_child_finishing_its_run_is_still_running_until_its_continuation_is_recorded(tmp_path: Path) -> None:
    """A finished child's run ends by handing its result to the parent's memory and then recording what `continue`
    rebuilds it from. A `continue` that arrives in between is told the child is still running (and may retry once
    it is done), never that no such subagent exists: the old run never writes over a newer one (harness 35)."""
    queues = {"": [delegate(tasks=[{"goal": "Count the lines of notes.txt", "context": "notes.txt is in the cwd"}]),
                   {"text": "Dispatched one subagent."},
                   delegate(action="continue", subagent_id="$SUBAGENT", message="Now count the words too."),
                   {"text": "It is still finishing."}],
              "Count the lines": [{"text": "notes.txt has 3 lines."}]}
    with provider(tmp_path, queues, CONFIG.replace("plugins:\n", "plugins:\n  hook_callback_timeout: 600\n", 1)) \
            as (home, environ, work, _log):
        install(home.path, GATED)
        data = home.path / "plugin-data/local-notes"
        data.mkdir(parents=True, exist_ok=True)
        os.mkfifo(data / "gate")
        done = threading.Event()
        with Session.open(home, environ=environ, cwd=work) as session:
            session.on_completion(lambda _event: done.set())
            try:
                session.run_turn("Please delegate.")
                until(lambda: (data / "finishing").exists(), timeout=30, why="the child never finished its run")
                session.run_turn("Continue that subagent: count the words.")
                dispatched, refused = tool_results(session)
            finally:
                until(lambda: _release(data / "gate"), timeout=30, why="nobody reads the gate")
            wait_for(done)
    sid = dispatched["subagent_ids"][0]
    assert refused == {"error": f"Subagent '{sid}' is still running: use action='steer' to send it this message."}


def test_review_starts_a_background_reviewer_briefed_with_the_conversation(tmp_path: Path) -> None:
    """`/review [focus]` (`Session.review`): a reviewer child starts in the background, labelled with the focus and
    briefed with the newest messages, as main's review_engine.start_review; its review comes back as any background
    child's result. A conversation with nothing said yet has nothing to review."""
    queues = {"": [{"text": "I rewrote parse.py to handle empty input."}],
              "Review: the empty-input case": [{"text": "Verdict: correct; add a test for whitespace."}]}
    with provider(tmp_path, queues) as (home, environ, work, log):
        ready = threading.Event()
        with Session.open(home, environ=environ, cwd=work) as session:
            with pytest.raises(ValueError, match="Nothing to review yet"):
                session.review()
            session.on_completion(lambda _event: ready.set())
            session.run_turn("Please fix the parser.")
            started = session.review("the empty-input case")
            assert started["status"] == "dispatched" and started["goals"] == ["Review: the empty-input case"]
            wait_for(ready)
            (frame,) = map(render, session.notices())
        child = _requests(log, "Review: the empty-input case")
    briefed = "\n".join(str(m["content"]) for m in child[0]["messages"])
    assert "You were spawned by the /review command." in briefed
    assert "[USER]\nPlease fix the parser.\n\n[PRIMARY AGENT]\nI rewrote parse.py to handle empty input." in briefed
    assert "Additional review instructions from the user:\nthe empty-input case" in briefed
    assert "Verdict: correct; add a test for whitespace." in frame


def test_review_runs_on_the_auxiliary_review_model_when_one_is_set(tmp_path: Path) -> None:
    """`auxiliary.review` names the reviewer's model (main's review_engine `_load_review_credentials_cfg`, passed to
    the delegation as its credentials); `provider: auto` alone leaves the reviewer on the conversation's route."""
    queues = {"": [{"text": "Done."}], "Review recent work": [{"text": "Looks right."}]}
    config = "auxiliary:\n  review:\n    provider: auto\n    model: reviewer-model\n"
    with provider(tmp_path, queues, config) as (home, environ, work, log):
        ready = threading.Event()
        with Session.open(home, environ=environ, cwd=work) as session:
            session.on_completion(lambda _event: ready.set())
            session.run_turn("Please fix the parser.")
            session.review()
            wait_for(ready)
        bodies = [json.loads(line)["body"] for line in log.read_text().splitlines()]
    models = {b["model"] for b in bodies if b.get("tools") and "Review recent work" in str(b["messages"])}
    assert models == {"reviewer-model"}
