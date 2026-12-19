"""What the terminal UI leaves in `state.db` when a person leaves a conversation, through the real `hermes` in a
pseudo-terminal with `fake_provider.py` as the model. It files its conversations as `main`'s chat at this terminal
(`cli`), so it ends them with that prompt's stamps: `/new` ends the one it leaves with `new_session`, `/resume`
another one with `resumed_other`, and quitting ends the one on screen with `cli_close` (`main` hermes_cli
cli_session_mixin, cli_commands_mixin, cli_tui_runtime_mixin; its gateway ends a conversation no other viewer
holds). Before, every row stayed open (end_reason NULL), so `hermes sessions list` and `main`'s history showed each
terminal chat as still running."""

import sqlite3
from pathlib import Path

import pytest
from tests.e2e.test_cli_tui_prompts import TURN_ENDED, chat

pytestmark = pytest.mark.platforms("posix")


def _ids(home: Path) -> list[str]:
    with sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True) as conn:
        return [row[0] for row in conn.execute("SELECT id FROM sessions ORDER BY started_at")]


def _ended(home: Path) -> list[tuple[str, str | None, bool]]:
    with sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True) as conn:
        rows = conn.execute("SELECT source, end_reason, ended_at IS NOT NULL FROM sessions ORDER BY started_at")
        return [(source, reason, bool(ended)) for source, reason, ended in rows]


def test_new_then_quit_end_each_conversation_with_mains_reasons(tmp_path: Path) -> None:
    for session in chat(tmp_path, [{"text": "Hello there, friend."}, {"text": "Second answer."}]):
        term = session.term
        session.send("hello")
        term.wait_text(TURN_ENDED, timeout=60, screen_only=True)
        session.send("/new")
        term.wait_text("Start a new session?", timeout=30, screen_only=True)
        term.type("y")
        term.wait_text("new session started", timeout=30, screen_only=True)
        session.send("and again")
        term.wait_text("Second answer.", timeout=60, screen_only=True)
        term.wait_text(TURN_ENDED, timeout=30, screen_only=True)
        session.send("/quit")
        assert term.wait_exit(30) == 0
    assert _ended(tmp_path / "home") == [("cli", "new_session", True), ("cli", "cli_close", True)]


@pytest.mark.xfail(strict=True, reason="main reopens the conversation /resume opens (cli_commands_mixin "
                   "`reopen_session`), so leaving it again stamps it again; this server reopens a row only when "
                   "its next message runs (plans/terminal-v1.md, asked of core)")
def test_resume_then_quit_stamps_the_one_left_and_reopens_the_one_resumed(tmp_path: Path) -> None:
    for session in chat(tmp_path, [{"text": "Hello there, friend."}, {"text": "Second answer."}]):
        term = session.term
        session.send("hello")
        term.wait_text(TURN_ENDED, timeout=60, screen_only=True)
        session.send("/new")
        term.wait_text("Start a new session?", timeout=30, screen_only=True)
        term.type("y")
        term.wait_text("new session started", timeout=30, screen_only=True)
        session.send("and again")
        term.wait_text("Second answer.", timeout=60, screen_only=True)
        term.wait_text(TURN_ENDED, timeout=30, screen_only=True)
        first = _ids(tmp_path / "home")[0]
        session.send(f"/resume {first}")
        term.wait_text("Hello there, friend.", timeout=60, screen_only=True)
        session.send("/quit")
        assert term.wait_exit(30) == 0
    assert _ended(tmp_path / "home") == [("cli", "cli_close", True), ("cli", "resumed_other", True)]


def test_a_conversation_resumed_after_quitting_is_open_again_while_it_runs(tmp_path: Path) -> None:
    """The stamp is not a lock: the next message in the same conversation clears it (core's rule), and quitting
    again stamps it again."""
    for session in chat(tmp_path, [{"text": "Hello there, friend."}, {"text": "Second answer."}]):
        session.send("hello")
        session.term.wait_text(TURN_ENDED, timeout=60, screen_only=True)
        session.send("/quit")
        assert session.term.wait_exit(30) == 0
    (sid,) = _ids(tmp_path / "home")
    assert _ended(tmp_path / "home") == [("cli", "cli_close", True)]
    for session in chat(tmp_path, [{"text": "Second answer."}], argv=("--resume", sid)):
        session.send("and again")
        session.term.wait_text("Second answer.", timeout=60, screen_only=True)
        assert _ended(tmp_path / "home") == [("cli", None, False)]
        session.term.wait_text(TURN_ENDED, timeout=30, screen_only=True)
        session.send("/quit")
        assert session.term.wait_exit(30) == 0
    assert _ended(tmp_path / "home") == [("cli", "cli_close", True)]
