"""Replay old template artifacts without teaching the model to repeat them."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_agent_session import bodies, provider

from hermes.agent import Session, SessionOptions
from hermes.agent.conversation.parts import AssistantMessage, Said


@pytest.mark.parametrize(("text", "expected"), [
    (" [memory] ", ""), ("[skill.save-v2]", ""), ("[memory] retained", "[memory] retained"),
    ("[1bad]", "[1bad]"), ("[read file]", "[read file]"),
])
def test_marker_repair_only_changes_replayed_tool_turns(tmp_path: Path, text: str, expected: str) -> None:
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "printf one"}}]},
             {"text": "[memory]"}, {"text": "Second."}]
    with provider(tmp_path, steps) as (home, environ, log):
        with Session.open(home, environ=environ, cwd=tmp_path / "work", options=SessionOptions(source="cli")) as first:
            assert first.run_turn("[memory]").text == "[memory]"
            sid = first.id
        with closing(sqlite3.connect(home.path / "state.db")) as conn, conn:
            changed = conn.execute("UPDATE messages SET content=? WHERE session_id=? AND role='assistant'"
                                   " AND tool_calls IS NOT NULL", (text, sid))
            assert changed.rowcount == 1
        with Session.resume(home, sid, environ=environ) as resumed:
            assert resumed.transcript.messages[1]["content"] == expected
            reply = resumed.transcript.typed[1]
            assert isinstance(reply, AssistantMessage)
            assert [part.text for part in reply.parts if isinstance(part, Said)] == ([expected] if expected else [])
            assert resumed.run_turn("again").text == "Second."
        messages = bodies(log)[-1]["messages"]
        assert messages[1] == {"role": "user", "content": "[memory]"}
        assert (messages[2]["content"] or "") == expected
        assert messages[2]["tool_calls"][0]["id"] == messages[3]["tool_call_id"]
        assert messages[4] == {"role": "assistant", "content": "[memory]"}
        with closing(sqlite3.connect(home.path / "state.db")) as conn:
            assert conn.execute("SELECT content FROM messages WHERE session_id=? AND role='assistant'"
                                " AND tool_calls IS NOT NULL", (sid,)).fetchall() == [(text,)]


def test_marker_inside_measured_prefix_invalidates_only_changed_api_bytes() -> None:
    from dataclasses import replace

    from hermes.agent.setup import wire
    from hermes.store.records import MessageRecord, StoredSession, UsageAnchor

    user = MessageRecord("user", "[memory]", 1)
    hidden = MessageRecord("assistant", "failure", 2, display_kind="failed_turn")
    marker = MessageRecord("assistant", "[memory]", 3, tool_calls=({"id": "item"},))
    measured = UsageAnchor(120, 4, 3)   # user, the failed turn's notice (sent, as main sends it), marker
    session = StoredSession("one", "cli", "model", None, "", "", (user, hidden, marker), usage_anchor=measured)
    rows, anchor = session.replay()
    assert rows == [user, hidden, replace(marker, content="")]
    assert anchor is None
    assert session.messages[-1].content == "[memory]"
    prefix = replace(measured, rows=1)
    assert replace(session, usage_anchor=prefix).replay() == (rows, prefix)
    exact = replace(marker, api_content="Original API text")
    restored, anchor = replace(session, messages=(user, hidden, exact)).replay()
    assert wire(restored[-1])["content"] == exact.api_content and anchor == measured
    no_calls = replace(marker, tool_calls=())
    assert replace(session, messages=(user, no_calls)).replay() == ([user, no_calls], measured)
