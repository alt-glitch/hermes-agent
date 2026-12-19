"""A reply with nothing visible and no call is asked again as `main` asks (agent/turn_empty_response.py), through the
real server (`python -m hermes.rpc --stdio`) and `tests/e2e/fake_provider.py`: a reminder rides on the next request
only (the stored rows and the cache prefix stay as they were), and a streak that ends empty is stored as `(empty)`
with a line saying why. Before, the rewrite ended the turn on the first such reply: an inline-thinking model's
think-only reply was an empty answer, and an empty reply after tool results ended the task."""

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation
from tests.integration.test_agent_session import provider

from hermes.agent import Kind, Notice, Session, empty_reply

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def _turns(log: str) -> list[list[dict]]:
    bodies = [json.loads(line)["body"] for line in Path(log).read_text().splitlines()]
    return [[m for m in b["messages"] if m["role"] != "system"] for b in bodies if b.get("tools")]


def _stored(log: str) -> list[tuple]:
    with sqlite3.connect(Path(log).parent / "home" / "state.db") as db:
        return db.execute("SELECT role, content FROM messages ORDER BY id").fetchall()


def _run(peer: Any, text: str) -> dict:
    peer.call("session.follow", {"session": "e"})
    peer.call("turn.send", {"session": "e", "request": "a", "text": text, "create": {}})
    return peer.until("turn.finished", timeout=90)["event"]


def test_a_reply_that_only_reasons_is_reminded_to_answer_twice(stdio: Any) -> None:
    peer, log = stdio([{"text": "<think>first</think>"}, {"text": "<think>second</think>"}, {"text": "Answer."}])
    assert _run(peer, "go")["outcome"] == "answered"
    turns = _turns(log)
    assert [t[-1]["content"] for t in turns] == ["go", "go\n\n" + empty_reply.ONLY_REASONING,
                                                 "go\n\n" + empty_reply.ONLY_REASONING]
    assert all(len(t) == 1 for t in turns)            # the reasoning-only replies are never stored or resent
    assert _stored(log) == [("user", "go"), ("assistant", "Answer.")]


def test_an_empty_reply_after_tool_results_is_asked_to_go_on_from_them(stdio: Any) -> None:
    peer, log = stdio([{"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]},
                       {"text": ""}, {"text": "It printed hi."}])
    assert _run(peer, "run it")["outcome"] == "answered"
    turns = _turns(log)
    assert turns[2][-1]["role"] == "tool" and turns[2][-1]["content"].endswith("\n\n" + empty_reply.AFTER_TOOLS)
    assert turns[1][-1]["content"] + "\n\n" + empty_reply.AFTER_TOOLS == turns[2][-1]["content"]
    stored = _stored(log)
    assert stored[-1] == ("assistant", "It printed hi.") and len(stored) == 4
    assert empty_reply.AFTER_TOOLS not in json.dumps(stored)


def test_a_streak_of_empties_the_provider_counted_as_nothing_ends_as_empty(stdio: Any) -> None:
    """Two empties with no output tokens look deterministic: one paid retry, then `(empty)` and why."""
    peer, log = stdio([{"text": "", "output": 0}, {"text": "", "output": 0}, {"text": "never asked"}])
    finished = _run(peer, "hello")
    assert finished["outcome"] == "answered"
    assert "didn't produce a reply this time, even after retries" in (finished["error"] or "")
    assert len(_turns(log)) == 2
    assert _stored(log) == [("user", "hello"), ("assistant", empty_reply.SENTINEL)]
    assert "empty_response" in json.dumps([e for e in peer.events if e["event"]["kind"] == "notice"])


def test_the_turn_says_why_it_ended_empty(tmp_path: Path) -> None:
    """The CLI's and the gateway's reply is the turn's text: `main`'s explainer line in place of `(empty)`."""
    with provider(tmp_path, [{"text": "", "output": 0}, {"text": "", "output": 0}]) as (home, environ, _log), \
            Session.open(home, environ=environ, cwd=tmp_path) as session:
        result = session.run_turn("hello")
    assert result.exit_reason == empty_reply.EXHAUSTED
    assert "didn't produce a reply this time, even after retries" in result.text and "(empty)" not in result.text


def test_an_empty_reply_to_a_background_notice_ends_the_turn_quietly(tmp_path: Path) -> None:
    """main's machinery-turn exit: nothing to add to a finished process is said by saying nothing, at once (no
    reminder, no paid retry, no explainer), and the marker row keeps the next message the person's own."""
    with provider(tmp_path, [{"text": ""}, {"text": "Hi."}]) as (home, environ, log), \
            Session.open(home, environ=environ, cwd=tmp_path) as session:
        result = session.deliver(Notice(Kind.PROCESS, "Background process proc_1 completed (exit 0)."))
        assert result.text == "" and result.exit_reason == empty_reply.NO_REPLY
        assert session.run_turn("hello").text == "Hi."
    turns = _turns(str(log))
    assert len(turns) == 2 and empty_reply.ONLY_REASONING not in json.dumps(turns)
    assert [m["role"] for m in turns[1]] == ["user", "assistant", "user"]
    assert turns[1][1]["content"] == empty_reply.QUIET and turns[1][2]["content"] == "hello"


def test_words_beside_housekeeping_calls_are_the_answer_when_the_next_reply_is_empty(stdio: Any) -> None:
    """main's fallback_prior_turn_content: 'Noted.' written with a memory call was the answer; the empty follow-up
    ends the turn with it (no reminder, no retry) and the closing row carries it."""
    peer, log = stdio([{"text": "Noted, I will remember that.",
                        "tool_calls": [{"name": "memory", "arguments": {"action": "add", "target": "user",
                                                                        "content": "Prefers tea."}}]},
                       {"text": ""}, {"text": "never asked"}])
    assert _run(peer, "I prefer tea.")["outcome"] == "answered"
    assert len(_turns(log)) == 2
    assert _stored(log)[-1] == ("assistant", "Noted, I will remember that.")


def test_each_tool_round_re_arms_the_after_tools_reminder(stdio: Any) -> None:
    echo = {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]}
    peer, log = stdio([echo, {"text": ""}, echo, {"text": ""}, {"text": "Both ran."}])
    assert _run(peer, "run it twice")["outcome"] == "answered"
    tails = [t[-1]["content"] for t in _turns(log)]
    assert [tail.endswith(empty_reply.AFTER_TOOLS) for tail in tails] == [False, False, True, False, True]
