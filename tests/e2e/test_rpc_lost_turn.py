"""A person's turn lost with the server is shown to a client that reopens the conversation, until the person lets it
go (harness 34; desktop-v1's 09:30 report), through the real server (`python -m hermes.rpc --stdio`) killed with
SIGKILL mid-turn, with `tests/e2e/fake_provider.py` as the model.

main keeps such an input as an `unknown` admission that the session's resume lists (`pending`, status `unknown`)
until `prompt.resolve_unknown` ends it interrupted, never running it again (gateway/session_authority.py
`resolve_unknown`). Before, the rewrite kept the loss only in memory for the messaging gateway: a reopening client
read the turn's stored user row, so nothing said the turn was lost or offered to run it again."""

import json
import signal
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation
from tests.e2e.test_rpc_stop_holds import _serve

pytestmark = pytest.mark.platforms("linux")
world = conversation.world
PARTIAL = ("This turn did not complete. Some actions may already have run; verify their effects before "
           "resending.")   # main's session_rules/turns.py PARTIAL_FAILED_TURN_NOTICE


def _state(peer: Any) -> dict[str, Any]:
    peer.call("session.follow", {"session": "lost"})
    return peer.until("reset", since=0)["event"]["state"]


def test_a_turn_lost_with_the_server_is_listed_until_the_person_lets_it_go(world: Any) -> None:
    home, log = world([{"delay": 8.0, "text": "never arrives"}, {"text": "Answered after the loss."}])
    server, peer = _serve(home)
    try:
        peer.call("session.follow", {"session": "lost"})
        peer.call("turn.send", {"session": "lost", "request": "l-1", "text": "Slow one.", "create": {}})
        peer.until("turn.started")
    finally:
        server.send_signal(signal.SIGKILL)
        server.wait(timeout=10)
    for _restart in range(2):                         # it stays listed across a clean restart too
        server, peer = _serve(home)
        try:
            state = _state(peer)
            assert state["lost"] == [{"request": "l-1", "text": "Slow one.", "attachments": []}]
            assert state["turn"] is None and state["queue"] == []
        finally:
            server.kill()
            server.wait(timeout=10)
    server, peer = _serve(home)
    try:
        _state(peer)
        assert peer.call("turn.unqueue", {"session": "lost", "request": "l-1"})["removed"] is True
        changed = [e["event"] for e in peer.events if e["event"]["kind"] == "queue.changed"][-1]
        assert changed["lost"] == []
        assert peer.call("turn.unqueue", {"session": "lost", "request": "l-1"})["removed"] is False
    finally:
        server.kill()
        server.wait(timeout=10)
    server, peer = _serve(home)                       # let go, then a restart, then the next message
    try:
        assert _state(peer)["lost"] == []             # acknowledged for good
        peer.call("turn.send", {"session": "lost", "request": "l-2", "text": "Next one."})
        assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
    finally:
        server.kill()
        server.wait(timeout=10)
    bodies = [json.loads(line)["body"] for line in Path(log).read_text().splitlines()]
    sent = [(m["role"], m["content"]) for m in [b for b in bodies if b.get("tools")][-1]["messages"]
            if m["role"] != "system"]
    # Never merged into the lost turn's words: main's hedged boundary closes that turn (close_discarded_turn), once,
    # however many restarts came before the next message.
    assert sent[-3:] == [("user", "Slow one."), ("assistant", PARTIAL), ("user", "Next one.")]
    assert [content for _role, content in sent].count(PARTIAL) == 1


def test_a_turn_lost_while_its_command_ran_leaves_a_well_formed_conversation(world: Any) -> None:
    """The usual crash is mid-tool: the reply's calls are stored, their results never are. The next message's
    request must still pair every call with a result and not resend the lost words as the person's."""
    home, log = world([{"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 30; echo late"}}]},
                       {"text": "Answered after the loss."}])
    server, peer = _serve(home)
    try:
        peer.call("session.follow", {"session": "lost"})
        peer.call("turn.send", {"session": "lost", "request": "l-1", "text": "Run it.", "create": {}})
        peer.until("tool.started")
    finally:
        server.send_signal(signal.SIGKILL)
        server.wait(timeout=10)
    server, peer = _serve(home)
    try:
        assert [lost["request"] for lost in _state(peer)["lost"]] == ["l-1"]
        peer.call("turn.send", {"session": "lost", "request": "l-2", "text": "Next one."})
        assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
    finally:
        server.kill()
        server.wait(timeout=10)
    bodies = [json.loads(line)["body"] for line in Path(log).read_text().splitlines()]
    messages = [m for m in [b for b in bodies if b.get("tools")][-1]["messages"] if m["role"] != "system"]
    calls = [c["id"] for m in messages if m["role"] == "assistant" for c in m.get("tool_calls") or ()]
    answered = [m["tool_call_id"] for m in messages if m["role"] == "tool"]
    assert sorted(calls) == sorted(answered)             # every call has its result, none dangles
    assert messages[-1] == {"role": "user", "content": "Next one."}
    assert [m["content"] for m in messages if m["role"] == "user"].count("Run it.") == 1


def test_a_second_server_on_the_home_never_takes_a_running_turn_for_lost(world: Any) -> None:
    """A server that starts while another one's turn runs (a second desktop window's backend, `hermes -z` beside a
    gateway) must not list that turn as lost or close it: only a turn whose server died is lost."""
    home, _log = world([{"delay": 4.0, "text": "Finished by the first server."}])
    first, peer = _serve(home)
    try:
        peer.call("session.follow", {"session": "busy"})
        peer.call("turn.send", {"session": "busy", "request": "b-1", "text": "Slow one.", "create": {}})
        peer.until("turn.started")
        second, other = _serve(home)
        try:
            other.call("session.follow", {"session": "busy"})
            assert other.until("reset", since=0)["event"]["state"]["lost"] == []
        finally:
            second.kill()
            second.wait(timeout=10)
        assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
    finally:
        first.kill()
        first.wait(timeout=10)
    third, later = _serve(home)   # the second server's start left nothing behind that a later one takes for lost
    try:
        later.call("session.follow", {"session": "busy"})
        assert later.until("reset", since=0)["event"]["state"]["lost"] == []
    finally:
        third.kill()
        third.wait(timeout=10)
    with sqlite3.connect(home / "state.db") as db:
        rows = db.execute("SELECT role, content, display_kind FROM messages ORDER BY id").fetchall()
        statuses = db.execute("SELECT status FROM session_admissions").fetchall()
    assert rows == [("user", "Slow one.", None), ("assistant", "Finished by the first server.", None)]
    assert statuses == [("terminal",)]
