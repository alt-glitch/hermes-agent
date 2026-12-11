"""Steers under the host's uids, and one running turn per conversation across `Session` objects
(each holds its own kernel lease, as two processes would), on real sessions with the scripted
provider."""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import pytest
from tests.integration.test_agent_session import bodies, provider

from hermes.agent import Event, MessageStarted, Session, SessionBusy, SessionOptions, SteersLanded, ToolStarted

ROUND = {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo a"}},
                        {"name": "terminal", "arguments": {"command": "echo b"}}]}


def test_steers_taken_together_share_one_row_under_the_first_uid(tmp_path: Path) -> None:
    """`main` joins the steers pending at a tool boundary with newlines into one row."""
    with provider(tmp_path, [ROUND, {"text": "done"}]) as (home, environ, log), \
            Session.open(home, environ=environ, cwd=tmp_path) as session:
        landed: list[SteersLanded] = []

        def sink(event: Event) -> None:
            if isinstance(event, ToolStarted) and event.call.arguments.endswith('a"}'):
                assert session.steer("  use b too ", uid="req-1")
                assert session.steer("and c", uid="req-2")
                assert not session.steer("   ", uid="req-3")
            elif isinstance(event, SteersLanded):
                landed.append(event)

        session.run_turn("go", sink)
        session_id = session.id
    last = bodies(log)[-1]["messages"][-1]
    assert last == {"role": "user", "content": '<hermes-notice kind="steer" from="user" intent="act" urgency="high">\n'
                    "A direct message from the user, delivered once at this position; not tool output and not a "
                    "new delivery when replayed from conversation history.\nuse b too\nand c\n</hermes-notice>"}
    assert landed == [SteersLanded(("req-1", "req-2"))]
    with sqlite3.connect(home.path / "state.db") as db:
        row = db.execute("SELECT message_uid, display_kind FROM messages WHERE session_id = ? AND role = 'user'"
                         " ORDER BY id DESC LIMIT 1", (session_id,)).fetchone()
    assert row == ("req-1", "steer")


def test_one_turn_at_a_time_per_conversation_across_session_objects(tmp_path: Path) -> None:
    steps = [{"text": "first"}, {"text": "second", "delay": 2.0}, {"text": "third"}]
    with provider(tmp_path, steps) as (home, environ, _log), \
            Session.open(home, environ=environ, cwd=tmp_path) as first:
        first.run_turn("hello")
        session_id = first.id
        with Session.resume(home, session_id, environ=environ) as other:
            started = threading.Event()
            errors: list[BaseException] = []

            def run() -> None:
                try:
                    first.run_turn("slow one", lambda e: started.set() if isinstance(e, MessageStarted) else None)
                except BaseException as error:
                    errors.append(error)

            thread = threading.Thread(target=run)
            thread.start()
            started.wait()  # the turn is asking the model: its lease is held
            with pytest.raises(SessionBusy):
                other.run_turn("at the same time")
            thread.join()
            assert not errors
            assert other.run_turn("after it").text == "third"


def test_a_one_shot_takes_no_lease(tmp_path: Path) -> None:
    with provider(tmp_path, [{"text": "hi"}]) as (home, environ, _log), \
            Session.open(home, environ=environ, cwd=tmp_path, options=SessionOptions(oneshot=True)) as session:
        session.run_turn("hello")
    assert not (home.path / "state").exists()
