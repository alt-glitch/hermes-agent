"""A person's Stop ends the turn, and nothing they typed starts a turn by itself afterwards unless they asked for
the queue to run on (harness invariant 33), through the real server (`python -m hermes.rpc --stdio`) with
`tests/e2e/fake_provider.py` as the model.

main: a steer left over when the person stops is never run as a new turn (#159085; 34f2ce4cbd, 58d380ced5,
833918ade8); the desktop's Stop holds the queue until new input or Resume (`session.interrupt {hold_queue}`,
26f5606838, c8e16b4d52: a duplicate send does not release it); the terminal UI's Stop lets the queue run
(`turn.interrupt` without `hold`, tests/e2e/test_rpc_conversation.py keeps that case)."""

from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared

LONG = {"delay": 3.0, "text": "A long answer that never arrives."}


def _started(peer: Any) -> list[str]:
    return [e["event"]["request"] for e in peer.events if e["event"]["kind"] == "turn.started"]


def _queue(peer: Any) -> dict[str, Any]:
    return [e["event"] for e in peer.events if e["event"]["kind"] == "queue.changed"][-1]


def test_a_steer_left_over_at_a_stop_waits_and_runs_only_when_resumed(stdio: Any) -> None:
    peer, _log = stdio([LONG, {"text": "Now with the correction."}])
    peer.call("session.follow", {"session": "s"})
    first = peer.call("turn.send", {"session": "s", "request": "a", "text": "first", "create": {}})
    peer.until("turn.started")
    assert peer.call("turn.send", {"session": "s", "request": "b", "text": "use pnpm", "mode": "steer"})
    assert peer.call("turn.interrupt", {"session": "s"})["turn"] == first["turn"]
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "interrupted"
    peer.call("ping", {})
    assert _started(peer) == ["a"]                       # the person's Stop is not followed by a turn they never sent
    held = _queue(peer)
    assert held["held"] and [q["request"] for q in held["queue"]] == ["b"]
    assert peer.call("session.follow", {"session": "s", "epoch": "stale"})["head"] >= 1
    assert peer.events[-1]["event"]["state"]["held"] is True   # a client joining now draws it paused
    mark = len(peer.events)
    resumed = peer.call("turn.resume", {"session": "s"})
    assert resumed["turn"] is not None
    assert peer.until("turn.finished", since=mark, timeout=30)["event"]["outcome"] == "answered"
    assert _started(peer) == ["a", "b"] and _queue(peer)["held"] is False


def test_a_stop_that_holds_keeps_the_queue_until_new_input_which_runs_after_it(stdio: Any) -> None:
    peer, _log = stdio([LONG, {"text": "Second answer."}, {"text": "Third answer."}])
    peer.call("session.follow", {"session": "h"})
    first = peer.call("turn.send", {"session": "h", "request": "a", "text": "first", "create": {}})
    peer.until("turn.started")
    assert peer.call("turn.send", {"session": "h", "request": "b", "text": "second"})["status"] == "queued"
    assert peer.call("turn.interrupt", {"session": "h", "hold": True})["turn"] == first["turn"]
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "interrupted"
    peer.call("ping", {})
    assert _started(peer) == ["a"] and _queue(peer)["held"]
    again = peer.call("turn.send", {"session": "h", "request": "b", "text": "second"})   # a resend is not new input
    assert again["duplicate"] and _started(peer) == ["a"]
    assert peer.call("turn.send", {"session": "h", "request": "c", "text": "third"})["status"] == "queued"
    peer.pump(lambda: [e["event"]["outcome"] for e in peer.events
                       if e["event"]["kind"] == "turn.finished"] == ["interrupted", "answered", "answered"], timeout=60)
    assert _started(peer) == ["a", "b", "c"]
    stored = peer.call("sessions.messages", {"session": "h"})["messages"]
    assert [m["id"] for m in stored if m["role"] == "user"] == ["a", "b", "c"]
