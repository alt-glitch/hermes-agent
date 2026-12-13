"""`hermes pause` holds an interactive client's new turns (`main` GW-1, #134889: every local turn is a gateway
turn; `tests/gateway/test_estop_interactive_turns.py`), through the real server over stdio.

A turn running when the pause lands finishes; a prompt queued behind it is held when its turn comes (a
warning notice with `main`'s words, its admission finished so no restart runs it); a new prompt is refused
with the same words and the model is not asked; after `hermes resume` the next prompt runs.
"""

import json
import threading
from typing import Any

from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared

NOTICE = "⏸️ Hermes is paused (maintenance window). New work is on hold; run `hermes resume` to pick things back up."


def test_a_paused_server_finishes_running_work_and_holds_new_prompts(stdio: Any) -> None:
    release = threading.Event()
    peer, log = stdio([{"text": "First answer.", "until": release}, {"text": "After resume."}])
    home = log.parent / "home"
    try:
        peer.call("session.follow", {"session": "chat-p"})
        peer.call("turn.send", {"session": "chat-p", "request": "a", "text": "first", "create": {"source": "tui"}})
        peer.until("turn.started")
        (home / "ESTOP").write_text(json.dumps({"engaged_at": "2026-12-13T00:00:00+00:00",
                                                "reason": "maintenance window"}))
        queued = peer.call("turn.send", {"session": "chat-p", "request": "b", "text": "second", "mode": "queue"})
        assert queued["status"] == "queued"
        mark = len(peer.events)
        release.set()
        finished = peer.until("turn.finished", since=mark)["event"]
        assert (finished["request"], finished["outcome"]) == ("a", "answered")
        notice = peer.until("notice", since=mark)["event"]
        assert (notice["level"], notice["text"]) == ("warning", NOTICE)
        assert peer.until("queue.changed", since=mark)["event"]["queue"] == []

        refused = peer.request("turn.send", {"session": "chat-p", "request": "c", "text": "third"})
        peer.pump(lambda: refused in peer.replies)
        error = peer.replies[refused]["error"]
        assert (error["message"], error["data"]["kind"], error["data"]["paused"]) == (NOTICE, "conflict", True)
        assert conversation.chat_requests(log) == 1

        (home / "ESTOP").unlink()
        mark = len(peer.events)
        assert peer.call("turn.send", {"session": "chat-p", "request": "d", "text": "fourth"})["status"] == "started"
        assert peer.until("turn.finished", since=mark)["event"]["outcome"] == "answered"
        stored = [m["id"] for m in peer.call("sessions.messages", {"session": "chat-p"})["messages"]
                  if m["role"] == "user"]
        assert stored == ["a", "d"]
        assert conversation.chat_requests(log) == 2
    finally:
        release.set()
