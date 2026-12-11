"""`Session.redirect` on a real session (real home, `state.db`, the scripted provider over real
HTTP): what it answers in each phase of a turn, what it stores, and what a resumed session sends."""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

from tests.integration.test_agent_session import bodies, provider

from hermes.agent import EndReason, Event, MessageStarted, Session, TextDelta, ToolStarted

SLOW_TEXT = {"text": "Using SQLite for this database.", "chunk_delay": 1.5}


def test_no_turn_blank_text_or_a_stopping_turn_refuses(tmp_path: Path) -> None:
    with provider(tmp_path, [{"text": "fine", "delay": 2.0}]) as (home, environ, _log), \
            Session.open(home, environ=environ, cwd=tmp_path) as session:
        assert session.redirect("anything") is False
        answers: list[bool] = []

        def sink(event: Event) -> None:
            if isinstance(event, MessageStarted):
                answers.append(session.redirect("   "))
                session.interrupt("stop")
                answers.append(session.redirect("too late"))

        result = session.run_turn("go", sink)
    assert answers == [False, False]
    assert result.reason is EndReason.INTERRUPTED


def test_a_redirect_cuts_the_stream_and_the_turn_answers_it(tmp_path: Path) -> None:
    """The cut request stops at once (not when the provider finishes), its words stay as the reply,
    the correction is stored as the user typed it with what the model was sent beside it."""
    with provider(tmp_path, [SLOW_TEXT, {"text": "Postgres it is."}]) as (home, environ, log), \
            Session.open(home, environ=environ, cwd=tmp_path) as session:
        said: list[str] = []

        def sink(event: Event) -> None:
            if isinstance(event, TextDelta):
                said.append(event.text)
                if len(said) == 1:
                    threading.Thread(target=lambda: session.redirect("Use Postgres.", uid="req-7")).start()

        started = time.monotonic()
        result = session.run_turn("Set up the database.", sink)
        elapsed = time.monotonic() - started
        session_id = session.id
    assert result.reason is EndReason.ANSWER and result.text == "Postgres it is."
    assert elapsed < 6.0, "the redirect waited for the cut stream to finish"  # the full stream takes ~9 s
    retry = bodies(log)[-1]["messages"][1:]
    assert retry[1] == {"role": "assistant", "content": "Using S"}
    assert retry[2]["content"].startswith('<hermes-notice kind="redirect" from="user" intent="act">\n')
    assert retry[2]["content"].endswith(
        "Visible response before the interruption:\n\nUsing S\n</hermes-notice>\n\nUse Postgres.")
    with sqlite3.connect(home.path / "state.db") as db:
        rows = db.execute("SELECT role, content, api_content, message_uid FROM messages WHERE session_id = ?"
                          " ORDER BY id", (session_id,)).fetchall()
    assert rows[1][:3] == ("assistant", "Using S", None)
    assert rows[2][:2] == ("user", "Use Postgres.") and rows[2][2] == retry[2]["content"] and rows[2][3] == "req-7"


def test_a_cut_before_any_word_leaves_a_hidden_placeholder_a_resume_sends(tmp_path: Path) -> None:
    steps = [{"text": "", "delay": 2.0}, {"text": "Postgres it is."}, {"text": "ok"}]
    with provider(tmp_path, steps) as (home, environ, log):
        with Session.open(home, environ=environ, cwd=tmp_path) as session:
            started: list[str] = []

            def sink(event: Event) -> None:
                if isinstance(event, MessageStarted):
                    started.append(event.uid)
                    if len(started) == 1:
                        threading.Timer(0.5, lambda: session.redirect("Use Postgres.")).start()

            session.run_turn("Set up the database.", sink)
            session_id, sent = session.id, bodies(log)[-1]["messages"][1:]
        with sqlite3.connect(home.path / "state.db") as db:
            hidden = db.execute("SELECT content, api_content, display_kind FROM messages WHERE session_id = ?"
                                " AND role = 'assistant' ORDER BY id LIMIT 1", (session_id,)).fetchone()
        with Session.resume(home, session_id, environ=environ, cwd=tmp_path) as again:
            again.run_turn("thanks")
        resumed = bodies(log)[-1]["messages"][1:]
    assert sent[1] == {"role": "assistant", "content": "[interrupt: no assistant output for this turn]"}
    assert hidden == ("", "[interrupt: no assistant output for this turn]", "hidden")
    assert resumed[:len(sent) + 1] == [*sent, {"role": "assistant", "content": "Postgres it is."}]


def test_while_tools_run_a_redirect_is_a_steer(tmp_path: Path) -> None:
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 1; echo hi"}}]}, {"text": "done"}]
    with provider(tmp_path, steps) as (home, environ, log), \
            Session.open(home, environ=environ, cwd=tmp_path) as session:
        answers: list[bool] = []

        def sink(event: Event) -> None:
            if isinstance(event, ToolStarted):
                answers.append(session.redirect("also print the date"))

        result = session.run_turn("say hi", sink)
    assert answers == [True] and result.reason is EndReason.ANSWER
    last = bodies(log)[-1]["messages"][-1]
    assert last["role"] == "user" and "also print the date" in last["content"]
    assert last["content"].startswith('<hermes-notice kind="steer"')
