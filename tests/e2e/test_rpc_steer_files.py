"""A steer joins the running turn as text, so a steer that carries files is queued with them instead (harness
invariant 31), through the real server (`python -m hermes.rpc --stdio`) with `tests/e2e/fake_provider.py` as the
model. main queues a media-carrying steer rather than dropping the photo (gateway 01c3262c4e; the desktop sends files
only to the queue, 5f60810669; the terminal UI falls back to the queue). Before: the turn took the steer's text at
its next tool boundary and the file was lost."""

import base64
import json
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def test_a_steer_with_a_file_is_queued_with_it_and_runs_next(stdio: Any) -> None:
    peer, _log = stdio([{"delay": 2.0, "tool_calls": [{"name": "terminal", "arguments": {"command": "echo one"}}]},
                       {"text": "First done."}, {"text": "Read the notes."}])
    peer.call("session.follow", {"session": "f"})
    peer.call("turn.send", {"session": "f", "request": "a", "text": "start", "create": {"source": "tui"}})
    peer.until("turn.started")
    upload = peer.call("attachments.put", {"name": "notes.txt", "mime": "text/plain",
                                           "data": base64.b64encode(b"pnpm, not npm").decode()})
    receipt = peer.call("turn.send", {"session": "f", "request": "b", "text": "and read this", "mode": "steer",
                                      "attachments": [upload["id"]]})
    assert receipt["status"] == "queued"
    peer.pump(lambda: [e["event"]["outcome"] for e in peer.events
                       if e["event"]["kind"] == "turn.finished"] == ["answered", "answered"], timeout=60)
    started = [e["event"] for e in peer.events if e["event"]["kind"] == "turn.started"]
    assert [s["request"] for s in started] == ["a", "b"]
    assert [part["kind"] for part in started[1]["message"]["parts"]].count("attachment") == 1
    stored = peer.call("sessions.messages", {"session": "f"})["messages"]
    users = [m for m in stored if m["role"] == "user"]
    assert [m["id"] for m in users] == ["a", "b"] and "attachment" in json.dumps(users[1]["parts"])
