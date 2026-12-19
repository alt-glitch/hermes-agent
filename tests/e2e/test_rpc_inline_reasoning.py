"""Reasoning a model writes inline in its reply never reaches the person as the reply, nor the stored reply, nor the
next request (`main`'s StreamingThinkScrubber, strip_think_blocks and extract_reasoning: #17924, #89647), through
the real server (`python -m hermes.rpc --stdio`) with `tests/e2e/fake_provider.py` as an open model that thinks
inline. Before, the rewrite streamed, stored and resent '<think>secret plan</think>Hello there.  ' as the reply.
tests/differential/test_model_think_vs_main.py compares the three functions with main's."""

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def test_inline_reasoning_is_shown_as_reasoning_and_kept_out_of_the_reply(stdio: Any) -> None:
    peer, log = stdio([{"text": "<think>secret plan</think>Hello there.  "}, {"text": "Again."}])
    peer.call("session.follow", {"session": "t"})
    peer.call("turn.send", {"session": "t", "request": "a", "text": "hi", "create": {}})
    peer.until("turn.finished", timeout=60)
    streamed = "".join(e["event"]["text"] for e in peer.events if e["event"]["kind"] == "text.delta")
    reasoned = "".join(e["event"]["text"] for e in peer.events if e["event"]["kind"] == "reasoning.delta")
    assert "secret" not in streamed and "think>" not in streamed and streamed.strip() == "Hello there."
    assert reasoned == "secret plan"                   # the reasoning pane shows it (main #89647)
    with sqlite3.connect(Path(log).parent / "home" / "state.db") as db:
        assert db.execute("SELECT content, reasoning FROM messages WHERE role = 'assistant'").fetchall() == [
            ("Hello there.", "secret plan")]          # stored as main stores it: no tags, no trailing spaces
    reply = next(m for m in peer.call("sessions.messages", {"session": "t"})["messages"] if m["role"] == "assistant")
    assert [p["text"] for p in reply["parts"] if p["kind"] == "text"] == ["Hello there."]
    since = len(peer.events)
    peer.call("turn.send", {"session": "t", "request": "b", "text": "and?"})
    peer.until("turn.finished", timeout=60, since=since)
    bodies = [json.loads(line)["body"] for line in Path(log).read_text().splitlines()]
    resent = [m for m in [b for b in bodies if b.get("tools")][-1]["messages"] if m["role"] == "assistant"]
    assert resent[0]["content"] == "Hello there."
