"""The terminal UI leaving a conversation for good ends it as `main`'s does: `session.unfollow {end_reason}` stamps
`sessions.end_reason` (`tui_close` at /new or a switch, `tui_shutdown` at exit) once no other client follows it and
nothing runs in it (main: ui-tui useSessionLifecycle.ts `detachCanonical`, tui_gateway `session.detach`; "the owner
applies it once no other viewer remains"). Through the real server over websockets (two clients) and stdio, with
`tests/e2e/fake_provider.py` as the model; the row is read from `state.db` as `main` and `hermes sessions` read it.
"""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio, websocket = conversation.world, conversation.stdio, conversation.websocket


def _ended(home: Path, session: str) -> tuple[str | None, bool]:
    with closing(sqlite3.connect(home / "state.db")) as db:
        reason, at = db.execute("SELECT end_reason, ended_at FROM sessions WHERE id = ?", (session,)).fetchone()
    return reason, at is not None


def _chat(peer: Any, session: str, source: str) -> str:
    peer.call("session.follow", {"session": session})
    peer.call("turn.send", {"session": session, "request": f"{session}-1", "text": "Hello there.",
                            "create": {"source": source}})
    peer.until("turn.finished", timeout=60)
    return session


def test_the_terminal_ui_leaving_ends_its_conversation_with_its_reason(stdio: Any, tmp_path: Path) -> None:
    peer, _log = stdio([{"text": "Hi."}, {"text": "Welcome back."}])
    sid = _chat(peer, "tui-chat", "tui")
    assert _ended(tmp_path / "home", sid) == (None, False)
    peer.call("session.unfollow", {"session": "tui-chat", "end_reason": "tui_close"})
    assert _ended(tmp_path / "home", sid) == ("tui_close", True)
    peer.call("session.unfollow", {"session": "tui-chat", "end_reason": "tui_shutdown"})   # the first reason stays
    assert _ended(tmp_path / "home", sid) == ("tui_close", True)
    # resumed by a new message, it is a live conversation again (main reopens an ended row on resume)
    peer.call("session.follow", {"session": "tui-chat"})
    peer.call("turn.send", {"session": "tui-chat", "request": "tui-chat-2", "text": "Again."})
    peer.pump(lambda: [e["event"]["kind"] for e in peer.events].count("turn.finished") >= 2, timeout=60)
    assert _ended(tmp_path / "home", sid) == (None, False)


def test_a_conversation_another_client_still_follows_stays_open(websocket: Any, tmp_path: Path) -> None:
    dial, _log = websocket([{"text": "Hi."}])
    first, first_socket = dial()
    second, second_socket = dial()
    try:
        sid = _chat(first, "shared", "tui")
        second.call("session.follow", {"session": "shared"})
        first.call("session.unfollow", {"session": "shared", "end_reason": "tui_close"})
        assert _ended(tmp_path / "home", sid) == (None, False)
        second.call("session.unfollow", {"session": "shared", "end_reason": "tui_shutdown"})
        assert _ended(tmp_path / "home", sid) == ("tui_shutdown", True)
    finally:
        first_socket.close()
        second_socket.close()


def test_a_desktop_or_unended_reason_leaves_the_row_alone(stdio: Any, tmp_path: Path) -> None:
    peer, _log = stdio([{"text": "Hi."}])
    sid = _chat(peer, "desk", "desktop")
    peer.call("session.unfollow", {"session": "desk", "end_reason": "tui_close"})   # not the terminal UI's
    peer.call("session.follow", {"session": "desk"})
    peer.call("session.unfollow", {"session": "desk"})                              # leaving without a reason
    assert _ended(tmp_path / "home", sid) == (None, False)


def test_a_chat_at_this_terminal_takes_the_prompts_reasons_and_only_those(stdio: Any, tmp_path: Path) -> None:
    """The terminal UI files its conversations as `main`'s chat at this terminal (`cli`), so it leaves them with
    that prompt's stamps (`main` hermes_cli: `new_session` at /new, `resumed_other` at /resume, `cli_close` at
    exit); a `tui` stamp on a `cli` row, or a `cli` stamp on a `tui` row, leaves the row alone."""
    peer, _log = stdio([{"text": "Hi."}, {"text": "Hello."}])
    chat = _chat(peer, "local-chat", "cli")
    peer.call("session.unfollow", {"session": "local-chat", "end_reason": "tui_close"})   # the other kind's
    assert _ended(tmp_path / "home", chat) == (None, False)
    peer.call("session.follow", {"session": "local-chat"})
    peer.call("session.unfollow", {"session": "local-chat", "end_reason": "new_session"})
    assert _ended(tmp_path / "home", chat) == ("new_session", True)
    ink = _chat(peer, "ink-chat", "tui")
    peer.call("session.unfollow", {"session": "ink-chat", "end_reason": "cli_close"})
    assert _ended(tmp_path / "home", ink) == (None, False)


def test_a_chat_opened_again_and_left_takes_the_new_stamp_and_no_other_mark_is_replaced(
        stdio: Any, tmp_path: Path) -> None:
    """`main`'s prompt reopens a conversation /resume opens (cli_commands_mixin `reopen_session`), so leaving it
    again writes the new stamp; here opening is a read until a message runs, so the leave replaces the old stamp.
    Only a stamp of the same terminal kind is replaced: a mark written for any other reason stays."""
    peer, _log = stdio([{"text": "Hi."}, {"text": "Hello."}])
    home = tmp_path / "home"
    chat = _chat(peer, "left-chat", "cli")
    peer.call("session.unfollow", {"session": "left-chat", "end_reason": "new_session"})
    assert _ended(home, chat) == ("new_session", True)
    peer.call("session.follow", {"session": "left-chat"})                   # /resume: opened, nothing sent
    assert _ended(home, chat) == ("new_session", True)
    peer.call("session.unfollow", {"session": "left-chat", "end_reason": "cli_close"})
    assert _ended(home, chat) == ("cli_close", True)
    other = _chat(peer, "marked-chat", "cli")
    peer.call("session.unfollow", {"session": "marked-chat"})
    with closing(sqlite3.connect(home / "state.db")) as db, db:
        db.execute("UPDATE sessions SET end_reason = 'user_exit', ended_at = 1 WHERE id = ?", (other,))
    peer.call("session.follow", {"session": "marked-chat"})
    peer.call("session.unfollow", {"session": "marked-chat", "end_reason": "cli_close"})
    assert _ended(home, other) == ("user_exit", True)
