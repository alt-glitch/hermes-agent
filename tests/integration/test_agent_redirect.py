"""`Session.redirect` on a real session (real home, `state.db`, the scripted provider over real
HTTP): what it answers in each phase of a turn, what it stores, and what a resumed session sends."""

import json
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from tests.integration.test_agent_session import bodies, provider
from tests.integration.waiting import until

from hermes.agent import EndReason, Event, Kind, MessageStarted, Session, TextDelta, ToolStarted
from hermes.model.cancel import Stop

SLOW_TEXT = {"text": "Using SQLite for this database.", "chunk_delay": 1.5}


def test_no_turn_blank_text_or_a_stopping_turn_refuses(tmp_path: Path) -> None:
    with provider(tmp_path, [{"text": "fine", "delay": 2.0}]) as (home, environ, _log), \
            Session.open(home, environ=environ, cwd=tmp_path) as session:
        assert session.redirect("anything") is False
        answers: list[bool] = []

        def sink(event: Event) -> None:
            if isinstance(event, MessageStarted):
                answers.append(session.redirect("   "))
                session.interrupt(Stop("stop"))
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


@pytest.mark.parametrize("redirect", [False, True])
def test_stopped_repetition_is_never_seeded_into_the_next_request(tmp_path: Path, redirect: bool) -> None:
    """#112764: a redirect and a stop both replay the visible prefix unless the model was looping."""
    steps = [{"text": "I. " * 1000, "chunk_delay": 0.005}, {"text": "Done."}]
    with provider(tmp_path, steps) as (home, env, log), Session.open(home, environ=env, cwd=tmp_path) as session:
        length = 0
        def cut(event: Event) -> None:
            nonlocal length
            if isinstance(event, TextDelta):
                length += len(event.text)
                if length >= 450 > length - len(event.text):
                    if redirect:
                        assert session.redirect("change course")
                    else:
                        session.interrupt()
        result = session.run_turn("start", cut)
        if not redirect:
            assert result.reason is EndReason.INTERRUPTED
            assert "repetition loop" in result.notice
            session.run_turn("change course")
        sent = bodies(log)[-1]["messages"]
        assert sent[-2] == {"role": "assistant", "content": "[interrupt: no assistant output for this turn]"}
        assert "I. I. I." not in sent[-1]["content"]
        if redirect:
            assert "repetition loop" in sent[-1]["content"]


@pytest.mark.parametrize("prefix", [
    "visible <thinking>private thoughts",
    "visible <THINK>private</THINK><reasoning>more private thoughts",
    "\n".join(f"INSERT INTO results (description, status, value) VALUES ('a result', 'ok', {i});" for i in range(9)),
])
def test_interrupted_checkpoint_keeps_distinct_rows_and_omits_unfinished_thoughts(tmp_path: Path, prefix: str) -> None:
    steps = [{"text": prefix + " " * 40, "chunk_delay": 0.01}, {"text": "Finished."}]
    with provider(tmp_path, steps) as (home, env, log), Session.open(home, environ=env, cwd=tmp_path) as session:
        streamed = ""

        def cut(event: Event) -> None:
            nonlocal streamed
            if isinstance(event, TextDelta):
                streamed += event.text
                if len(streamed) >= len(prefix):
                    session.interrupt()

        assert session.run_turn("start", cut).reason is EndReason.INTERRUPTED
        session.run_turn("continue")
        expected = prefix.split("<", 1)[0].strip()
        assert bodies(log)[-1]["messages"][-2] == {"role": "assistant", "content": expected}


def test_a_redirect_while_a_command_runs_hands_it_to_the_background_without_stopping_it(tmp_path: Path) -> None:
    """`main` 463292351f: a message sent while a foreground command runs is not held behind it. The command goes on in
    the background (never killed), the tool returns at once with `yielded_to_background`, the correction joins the
    turn, and the command's end comes back as a notice with its own output only (no wrapper lines)."""
    command = "echo started; sleep 3; echo slow-done"
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": command}}]}, {"text": "On it."}]
    with provider(tmp_path, steps) as (home, environ, log), \
            Session.open(home, environ=environ, cwd=tmp_path) as session:
        def sink(event: Event) -> None:
            if isinstance(event, ToolStarted):
                assert session.redirect("also check the session ids")

        started = time.monotonic()
        result = session.run_turn("watch it", sink)
        took = time.monotonic() - started
        tool, steer = bodies(log)[-1]["messages"][-2:]
        until(lambda: any(n.kind is Kind.PROCESS for n in session.notices()), timeout=15)
        [notice] = [n for n in session.notices() if n.kind is Kind.PROCESS]
    yielded = json.loads(tool["content"])
    assert result.reason is EndReason.ANSWER and took < 3.0, "the turn waited for the command"
    assert yielded["status"] == "yielded_to_background" and yielded["exit_code"] is None
    assert yielded["notify_on_complete"] is True and yielded["session_id"].startswith("proc_")
    assert "also check the session ids" in steer["content"]
    assert "slow-done" in notice.body and "exit code 0" in notice.body and "__HERMES" not in notice.body
