"""What a conversation's background work leaves for it comes back as a turn of its own (harness invariant 37):
a background delegation's result and a background process's completion (`notify_on_complete`) re-enter the
conversation once the person's turn is over, through the real server (`python -m hermes.rpc --stdio`) and the real
agent and tools, with `tests/e2e/fake_provider.py` as the model. main puts each in the session's queue and runs it
as a turn (`agent/completion_notices`; the frame's words are main's, in this build's notice envelope). Before: no
host ran them; the result waited forever and the model never heard it."""

import json
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def _turns(peer: Any) -> list[dict[str, Any]]:
    return [e["event"] for e in peer.events if e["event"]["kind"] == "turn.finished"]


def _requests(log: Any) -> list[dict[str, Any]]:
    return [body for line in log.read_text().splitlines() if (body := json.loads(line)["body"]).get("tools")]


def test_a_background_delegations_result_runs_as_the_parents_next_turn(world: Any, stdio: Any) -> None:
    _home, log = world([
        {"when": "Survey the notes", "tool_calls": [{"name": "delegate_task",
                                                     "arguments": {"goal": "Count the lines of notes.txt"}}]},
        {"when": "Survey the notes", "text": "One subagent is on it."},
        {"when": "Count the lines", "text": "notes.txt has 3 lines."},
        {"when": "Survey the notes", "text": "The subagent counted 3 lines."}])
    peer, _ = stdio(None)
    peer.call("session.follow", {"session": "bg"})
    peer.call("turn.send", {"session": "bg", "request": "bg-1", "text": "Survey the notes.",
                            "create": {"source": "tui"}})
    peer.pump(lambda: len(_turns(peer)) >= 2, timeout=90)
    first, second = _turns(peer)[:2]
    assert first["request"] == "bg-1" and first["outcome"] == "answered"
    assert second["outcome"] == "answered" and second["request"] != "bg-1"
    started = [e["event"] for e in peer.events if e["event"]["kind"] == "turn.started"]
    assert [s["request"] for s in started] == ["bg-1", second["request"]]
    delivered = started[1]["message"]
    assert delivered["role"] == "user" and "notes.txt has 3 lines." in json.dumps(delivered)
    last = _requests(log)[-1]["messages"]
    assert last[-1]["role"] == "user" and "A background fan-out unit you dispatched" in last[-1]["content"]
    assert "notes.txt has 3 lines." in last[-1]["content"]
    history = peer.call("sessions.messages", {"session": "bg"})["messages"]
    assert [m["role"] for m in history][-2:] == ["user", "assistant"]
    assert history[-1]["parts"][0]["text"] == "The subagent counted 3 lines."


def test_a_background_process_completion_runs_as_the_next_turn(stdio: Any) -> None:
    peer, log = stdio([
        {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo finished-in-background",
                                                           "background": True, "notify_on_complete": True}}]},
        {"text": "Started it."},
        {"text": "It printed finished-in-background."}])
    peer.call("session.follow", {"session": "proc"})
    peer.call("turn.send", {"session": "proc", "request": "p-1", "text": "Run it in the background.",
                            "create": {"source": "tui"}})
    peer.pump(lambda: len(_turns(peer)) >= 2, timeout=60)
    assert [t["outcome"] for t in _turns(peer)] == ["answered", "answered"]
    last = _requests(log)[-1]["messages"]
    assert last[-1]["role"] == "user" and "finished-in-background" in last[-1]["content"]


def test_a_result_that_arrives_while_the_person_is_asked_waits_for_the_answer(world: Any, stdio: Any,
                                                                              tmp_path: Any) -> None:
    """Harness invariant 38: a child that finishes while the parent's turn waits on the person leaves the question
    open and starts nothing; its result runs once, as the turn after the answered one."""
    target = tmp_path / "work" / "victim"
    target.mkdir(parents=True)
    _home, _log = world([
        {"when": "Tidy up", "tool_calls": [{"name": "delegate_task", "arguments": {"goal": "Count the lines"}}]},
        {"when": "Tidy up", "tool_calls": [{"name": "terminal", "arguments": {"command": f"rm -rf {target}"}}]},
        {"when": "Count the lines", "text": "There are 3 lines."},
        {"when": "Tidy up", "text": "Left it alone."},
        {"when": "Tidy up", "text": "The count came back: 3."}])
    peer, _ = stdio(None)
    peer.call("session.follow", {"session": "ask"})
    peer.call("turn.send", {"session": "ask", "request": "ask-1", "text": "Tidy up.", "create": {"source": "tui"}})
    prompt = peer.until("prompt.opened", timeout=60)["event"]["prompt"]
    peer.pump(lambda: any(e["event"]["kind"] == "delegation.changed"
                          and e["event"]["delegation"]["children"][0]["state"]["kind"] == "succeeded"
                          for e in peer.events), timeout=60)
    assert [e["event"]["kind"] for e in peer.events].count("turn.started") == 1
    assert "prompt.closed" not in [e["event"]["kind"] for e in peer.events]
    answer = {"kind": "approval", "decision": "deny"}
    assert peer.call("turn.respond", {"session": "ask", "prompt": prompt["id"], "answer": answer})["accepted"]
    peer.pump(lambda: len(_turns(peer)) >= 2, timeout=60)
    assert [t["outcome"] for t in _turns(peer)] == ["answered", "answered"] and target.exists()
    history = peer.call("sessions.messages", {"session": "ask"})["messages"]
    assert history[-1]["parts"][0]["text"] == "The count came back: 3."


def test_a_result_left_by_a_killed_server_runs_when_the_conversation_is_opened_again(world: Any) -> None:
    """A background child whose server was killed mid-run is recorded `unknown` by the next server, and that result
    runs as the conversation's next turn as soon as the conversation is opened there (no message from the person
    needed). main replays undelivered completions at process start for the session that owns them
    (agent/subagents/background.py `restore_undelivered_completions`, `recover_abandoned_delegations`; #97202, a
    desktop reload). Before: the result waited until something else woke the conversation."""
    from tests.e2e.test_rpc_stop_holds import _serve
    from tests.integration.waiting import until

    home, log = world([
        {"when": "Survey the notes", "tool_calls": [{"name": "delegate_task",
                                                     "arguments": {"goal": "Count the lines of notes.txt"}}]},
        {"when": "Survey the notes", "text": "One subagent is on it."},
        {"when": "Count the lines", "text": "word " * 100, "chunk_delay": 0.2},   # still streaming when killed
        {"when": "Survey the notes", "text": "The subagent was lost; I will count them myself."}])
    server, peer = _serve(home)
    try:
        peer.call("session.follow", {"session": "bg"})
        peer.call("turn.send", {"session": "bg", "request": "bg-1", "text": "Survey the notes.",
                                "create": {"source": "tui"}})
        peer.pump(lambda: [t["outcome"] for t in _turns(peer)] == ["answered"], timeout=60)
        until(lambda: any("Count the lines" in json.dumps(body["messages"]) for body in _requests(log)), timeout=30)
    finally:
        server.kill()
        server.wait(timeout=10)
    server, peer = _serve(home)
    try:
        peer.call("session.follow", {"session": "bg"})
        peer.call("session.info", {"session": "bg"})
        peer.pump(lambda: len(_turns(peer)) >= 1, timeout=60)
        assert [t["outcome"] for t in _turns(peer)] == ["answered"]
        last = _requests(log)[-1]["messages"][-1]
        assert last["role"] == "user" and "outcome unknown" in json.dumps(last["content"])
        history = peer.call("sessions.messages", {"session": "bg"})["messages"]
        assert history[-1]["parts"][0]["text"] == "The subagent was lost; I will count them myself."
    finally:
        server.kill()
        server.wait(timeout=10)
