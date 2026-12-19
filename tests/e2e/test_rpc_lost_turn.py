"""A person's turn lost with the server is shown to a client that reopens the conversation, until the person lets it
go (harness 34; desktop-v1's 09:30 report), through the real server (`python -m hermes.rpc --stdio`) killed with
SIGKILL mid-turn, with `tests/e2e/fake_provider.py` as the model.

main keeps such an input as an `unknown` admission that the session's resume lists (`pending`, status `unknown`)
until `prompt.resolve_unknown` ends it interrupted, never running it again (gateway/session_authority.py
`resolve_unknown`). Before, the rewrite kept the loss only in memory for the messaging gateway: a reopening client
read the turn's stored user row, so nothing said the turn was lost or offered to run it again."""

import json
import signal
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
