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


def test_a_tool_round_that_only_reasons_stores_no_reasoning_as_its_text(stdio: Any) -> None:
    """An inline-thinking model's ordinary tool round: reasoning, then calls. main stores "" with the reasoning
    extracted; the rewrite stored and resent the tags."""
    peer, log = stdio([{"text": "<think>run echo first</think>",
                        "tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]},
                       {"text": "Done."}])
    peer.call("session.follow", {"session": "r"})
    peer.call("turn.send", {"session": "r", "request": "a", "text": "go", "create": {}})
    assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
    streamed = "".join(e["event"]["text"] for e in peer.events if e["event"]["kind"] == "text.delta")
    assert "echo first" not in streamed
    with sqlite3.connect(Path(log).parent / "home" / "state.db") as db:
        assert db.execute("SELECT content, reasoning FROM messages WHERE role = 'assistant' ORDER BY id").fetchall() \
            == [("", "run echo first"), ("Done.", None)]
    bodies = [json.loads(line)["body"] for line in Path(log).read_text().splitlines()]
    called = next(m for m in [b for b in bodies if b.get("tools")][-1]["messages"] if m.get("tool_calls"))
    assert "think" not in json.dumps(called.get("content"))


def test_a_reply_cut_inside_its_reasoning_is_continued_without_it(stdio: Any) -> None:
    peer, log = stdio([{"text": "<think>a long plan that the output cap cuts", "finish": "length"},
                       {"text": "Final answer."}])
    peer.call("session.follow", {"session": "c"})
    peer.call("turn.send", {"session": "c", "request": "a", "text": "go", "create": {}})
    assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
    streamed = "".join(e["event"]["text"] for e in peer.events if e["event"]["kind"] == "text.delta")
    assert "plan" not in streamed and "Final answer." in streamed
    with sqlite3.connect(Path(log).parent / "home" / "state.db") as db:
        replies = [row[0] for row in db.execute("SELECT content FROM messages WHERE role = 'assistant' ORDER BY id")]
    assert replies == ["Final answer."]
    bodies = [json.loads(line)["body"] for line in Path(log).read_text().splitlines()]
    assert "a long plan" not in json.dumps([b for b in bodies if b.get("tools")][-1]["messages"])
