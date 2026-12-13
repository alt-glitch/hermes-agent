"""`/bg` from the terminal UI through the real server: the prompt runs as a conversation of its own (id
`bg_<hex>`, stored like any other) while the first carries on, and its answer arrives later on the first
conversation's stream as a notice in `main`'s terminal-UI form, `[bg <task>] <answer>`."""

import re
from typing import Any

from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def test_bg_runs_a_conversation_of_its_own_and_reports_back(stdio: Any) -> None:
    peer, _log = stdio([{"text": "Hello there."}, {"text": "Background answer."}])
    peer.call("session.follow", {"session": "front"})
    peer.call("turn.send", {"session": "front", "request": "f-1", "text": "hello", "create": {"source": "tui"}})
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"
    assert peer.call("commands.run", {"session": "front", "request": "f-2", "line": "/bg"})["output"] == "/bg <prompt>"
    mark = len(peer.events)
    reply = peer.call("commands.run", {"session": "front", "request": "f-3", "line": "/bg summarize the logs"})
    started = re.fullmatch(r"bg (bg_[0-9a-f]{6}) started", reply["output"])
    assert started, reply["output"]
    task = started.group(1)
    notice = peer.until("notice", since=mark)["event"]
    assert notice["text"] == f"[bg {task}] Background answer."
    side = peer.call("sessions.messages", {"session": task})["messages"]
    assert [m["role"] for m in side][:1] == ["user"] and "summarize the logs" in str(side[0])
    front = peer.call("sessions.messages", {"session": "front"})["messages"]
    assert [m["role"] for m in front] == ["user", "assistant"]   # the first conversation is untouched
