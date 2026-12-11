"""What a messaging host gives a conversation besides its messages, on a real session (real home,
`state.db`, the scripted provider over real HTTP): the session-context block it renders rides with
every request after the pinned prompt and ahead of the personality (as `main`'s ephemeral system
prompt does) and is never stored; the chat a new conversation belongs to lands in its `sessions` row."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from tests.integration.test_agent_session import bodies, provider

from hermes.agent import ChatColumns, Session, SessionOptions

BLOCK = "## Current Session Context\n\n**Source:** Telegram (DM with Ada)"


def test_the_context_rides_each_request_and_is_never_stored(tmp_path: Path) -> None:
    chat = ChatColumns(session_key="agent:main:telegram:dm:42", chat_id="42", chat_type="dm",
                       display_name="Ada", origin={"platform": "telegram", "chat_id": "42"})
    options = SessionOptions(source="telegram", platform="telegram", context=BLOCK, user_id="7", chat=chat)
    config = "display:\n  personality: concise\n"
    with provider(tmp_path, [{"text": "one"}, {"text": "two"}], config) as (home, environ, log):
        with Session.open(home, environ=environ, cwd=tmp_path, options=options) as session:
            session.run_turn("hi")
            session.set_context(BLOCK + " — renamed")
            session.run_turn("again")
            session_id, pinned = session.id, session.transcript.system
        first, second = (b["messages"][0]["content"] for b in bodies(log))
        with sqlite3.connect(home.path / "state.db") as db:
            row = db.execute("SELECT user_id, session_key, chat_id, chat_type, thread_id, display_name, origin_json,"
                             " system_prompt FROM sessions WHERE id = ?", (session_id,)).fetchone()
            stored = db.execute("SELECT prompt FROM system_prompts").fetchall()
    assert first.startswith(pinned + "\n\n" + BLOCK + "\n\n") and len(first) > len(pinned + BLOCK) + 4
    assert second.startswith(pinned + "\n\n" + BLOCK + " — renamed\n\n")
    assert first.removeprefix(pinned + "\n\n" + BLOCK) == second.removeprefix(pinned + "\n\n" + BLOCK + " — renamed")
    assert row[:6] == ("7", "agent:main:telegram:dm:42", "42", "dm", None, "Ada")
    assert json.loads(row[6]) == {"platform": "telegram", "chat_id": "42"}
    assert not any(BLOCK in prompt for (prompt,) in stored)


def test_without_a_context_the_request_is_the_pinned_prompt(tmp_path: Path) -> None:
    with provider(tmp_path, [{"text": "one"}]) as (home, environ, log), \
            Session.open(home, environ=environ, cwd=tmp_path) as session:
        session.run_turn("hi")
        assert bodies(log)[0]["messages"][0]["content"] == session.transcript.system
