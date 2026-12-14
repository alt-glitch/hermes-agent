"""A steer that carries files joins the running turn with them (harness invariant 31), through the real server
(`python -m hermes.rpc --stdio`) with `tests/e2e/fake_provider.py` as the model. Whatever happens to the turn, the
files are never lost: they reach the model at the next tool boundary, or the steer runs (or waits, after a Stop) as
an input of its own with them.

main's agent takes a steer as text only, so its surfaces queue a media-carrying steer rather than drop the photo
(gateway 01c3262c4e; the desktop sends files only to the queue, 5f60810669; the terminal UI falls back to the
queue). The operator asked for better steering: here the picture joins the turn (REASONS.md). Before: the turn took
the steer's text at its next tool boundary and the file was dropped; then (8ecdbfac0d) it was queued instead."""

import base64
import json
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared

# 1x1 PNG
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")
TOOL = {"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 1; echo slept"}}]}
LONG = {"delay": 3.0, "text": "A long answer that never arrives."}


def _bodies(log: Path) -> list[dict[str, Any]]:
    return [body for line in log.read_text().splitlines() if (body := json.loads(line)["body"]).get("tools")]


def _started(peer: Any) -> list[str]:
    return [e["event"]["request"] for e in peer.events if e["event"]["kind"] == "turn.started"]


def _outcomes(peer: Any) -> list[str]:
    return [e["event"]["outcome"] for e in peer.events if e["event"]["kind"] == "turn.finished"]


def _picture(peer: Any, tmp_path: Path) -> str:
    picture = tmp_path / "shot.png"
    picture.write_bytes(PNG)
    return peer.call("attachments.add_path", {"path": str(picture)})["id"]


def _users(peer: Any, session: str) -> list[dict[str, Any]]:
    return [m for m in peer.call("sessions.messages", {"session": session})["messages"] if m["role"] == "user"]


def _attached(message: dict[str, Any]) -> list[str]:
    return [part["name"] for part in message["parts"] if part["kind"] == "attachment"]


def test_a_steer_with_a_picture_joins_the_running_turn_with_it(stdio: Any, tmp_path: Path) -> None:
    peer, log = stdio([TOOL, {"text": "Done, and I see the picture."}])
    peer.call("session.follow", {"session": "p"})
    peer.call("turn.send", {"session": "p", "request": "a", "text": "Sleep.", "create": {}})
    peer.until("tool.started")
    steered = peer.call("turn.send", {"session": "p", "request": "b", "text": "Look at this picture.",
                                      "mode": "steer", "attachments": [_picture(peer, tmp_path)]})
    assert steered["status"] == "steered"
    peer.pump(lambda: _outcomes(peer) == ["answered"], timeout=60)
    peer.call("ping", {})
    assert _started(peer) == ["a"]                       # it joined the turn, never a turn of its own
    first, second = _bodies(log)
    steer = second["messages"][-1]
    assert steer["role"] == "user" and second["messages"][-2]["role"] == "tool"
    sent = json.dumps(steer["content"])
    assert "Look at this picture." in sent
    assert "shot.png" in sent or "image_url" in sent     # the picture (or the route's words for it) reached the model
    assert "shot.png" not in json.dumps(first["messages"])
    users = _users(peer, "p")
    assert [m["id"] for m in users] == ["a", "b"]
    assert users[1]["display_kind"] == "steer" and _attached(users[1]) == ["shot.png"]
    assert "Look at this picture." in json.dumps(users[1]["parts"])


def test_a_steer_with_a_file_runs_next_with_it_when_the_turn_ends_first(stdio: Any) -> None:
    peer, _log = stdio([{"delay": 2.0, "text": "First done."}, {"text": "Read the notes."}])
    peer.call("session.follow", {"session": "f"})
    peer.call("turn.send", {"session": "f", "request": "a", "text": "start", "create": {"source": "tui"}})
    peer.until("turn.started")
    upload = peer.call("attachments.put", {"name": "notes.txt", "mime": "text/plain",
                                           "data": base64.b64encode(b"pnpm, not npm").decode()})
    peer.call("turn.send", {"session": "f", "request": "b", "text": "and read this", "mode": "steer",
                            "attachments": [upload["id"]]})
    peer.pump(lambda: _outcomes(peer) == ["answered", "answered"], timeout=60)
    started = [e["event"] for e in peer.events if e["event"]["kind"] == "turn.started"]
    assert [s["request"] for s in started] == ["a", "b"]
    assert [part["kind"] for part in started[1]["message"]["parts"]].count("attachment") == 1
    users = _users(peer, "f")
    assert [m["id"] for m in users] == ["a", "b"] and _attached(users[1]) == ["notes.txt"]


def test_a_steer_with_a_picture_left_at_a_stop_is_held_with_it(stdio: Any, tmp_path: Path) -> None:
    peer, log = stdio([LONG, {"text": "Now I see it."}])
    peer.call("session.follow", {"session": "s"})
    first = peer.call("turn.send", {"session": "s", "request": "a", "text": "first", "create": {}})
    peer.until("turn.started")
    peer.call("turn.send", {"session": "s", "request": "b", "text": "this one", "mode": "steer",
                            "attachments": [_picture(peer, tmp_path)]})
    assert peer.call("turn.interrupt", {"session": "s", "turn": first["turn"]})["turn"] == first["turn"]
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "interrupted"
    peer.call("ping", {})
    assert _started(peer) == ["a"]
    held = [e["event"] for e in peer.events if e["event"]["kind"] == "queue.changed"][-1]
    assert held["held"] and [q["request"] for q in held["queue"]] == ["b"]
    mark = len(peer.events)
    assert peer.call("turn.resume", {"session": "s"})["turn"] is not None
    assert peer.until("turn.finished", since=mark, timeout=30)["event"]["outcome"] == "answered"
    assert "shot.png" in json.dumps(_bodies(log)[-1]["messages"][-1]["content"]) or \
        "image_url" in json.dumps(_bodies(log)[-1]["messages"][-1]["content"])
    users = _users(peer, "s")
    assert [m["id"] for m in users] == ["a", "b"] and _attached(users[1]) == ["shot.png"]


def test_a_steer_whose_file_is_gone_is_not_sent_bare_and_says_why(stdio: Any, tmp_path: Path) -> None:
    peer, log = stdio([TOOL, {"text": "Done."}])
    peer.call("session.follow", {"session": "g"})
    peer.call("turn.send", {"session": "g", "request": "a", "text": "Sleep.", "create": {}})
    peer.until("tool.started")
    peer.call("turn.send", {"session": "g", "request": "b", "text": "Look at this picture.", "mode": "steer",
                            "attachments": [_picture(peer, tmp_path)]})
    for stored in (log.parent / "home" / "attachments").rglob("*"):
        if stored.is_file():
            stored.unlink()                              # the file goes before the turn reaches its tool boundary
    peer.pump(lambda: len(_outcomes(peer)) == 2, timeout=60)
    assert _outcomes(peer)[0] == "answered"
    assert "Look at this picture." not in json.dumps(_bodies(log))   # never the words without their picture
    ended = [e["event"] for e in peer.events if e["event"]["kind"] == "turn.finished"][-1]
    assert ended["request"] == "b" and ended["outcome"] != "answered"
    assert "Attach the file again" in json.dumps(ended)


def test_corrections_sent_together_during_one_command_land_together_in_order(stdio: Any) -> None:
    """Harness 32: three steers sent while one command runs all join the turn at its next boundary, in the order
    sent, in one row (main joins buffered steers with newlines, interrupt_control.py:128). Before, one steer was
    taken per finished tool: the first joined, the other two ran as turns of their own though each was told
    `steered`."""
    peer, log = stdio([{"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 2; echo slept"}}]},
                       {"text": "Using c, and logging it."}, {"text": "never asked"}, {"text": "never asked"}])
    peer.call("session.follow", {"session": "q"})
    peer.call("turn.send", {"session": "q", "request": "r-1", "text": "Run it with a.", "create": {}})
    peer.until("tool.started")
    for request, text in (("r-2", "no, use b"), ("r-3", "no, use c"), ("r-4", "and log it")):
        assert peer.call("turn.send", {"session": "q", "request": request, "text": text,
                                       "mode": "steer"})["status"] == "steered"
    peer.pump(lambda: _outcomes(peer) == ["answered"], timeout=60)
    peer.call("ping", {})
    assert _started(peer) == ["r-1"]
    bodies = _bodies(log)
    assert len(bodies) == 2
    steer = json.dumps(bodies[1]["messages"][-1]["content"])
    assert steer.index("no, use b") < steer.index("no, use c") < steer.index("and log it")
    assert [m["id"] for m in _users(peer, "q")] == ["r-1", "r-2"]   # one row, under the first steer's id
