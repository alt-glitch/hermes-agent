"""The terminal UI's slash commands that read and write `state.db`, on a real file through its server: `/resume`
numbers the recent conversations at this terminal newest started first (not the current one, never a one-shot),
resolves a number, an id or a title, and says how many messages it brings back (the handler on the terminal UI's
table, `rpc.handlers.slash.RpcHost`); `/title` renames a stored conversation and refuses a title another one holds
(the server's own `/title`, over `commands.run` as the terminal UI sends it). Moved from the classic prompt's table
when it was deleted (SPEC W3); its own `/history` words went with it."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_rpc_settings import Client

from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.rpc import assembly
from hermes.rpc.handlers.slash import TABLE, RpcHost
from hermes.rpc.types import SessionId
from hermes.slash import Effect, dispatch
from hermes.store import MessageRecord, SessionRecord, SessionStore, open_state


def _store(home: Path, session_id: str, source: str, started: float, texts: tuple[str, ...], title: str | None = None,
           ) -> None:
    db = open_state(home)
    try:
        store = SessionStore(db)
        record = SessionRecord(id=session_id, source=source, model="m", started_at=started, cwd=str(home),
                               profile_name="default", user_id=None, system_prompt="sys", tool_surface="[]",
                               billing_provider="custom", billing_base_url="http://x")
        roles = ("user", "assistant")
        store.create(record, MessageRecord(roles[0], texts[0], started))
        for number, text in enumerate(texts[1:], start=1):
            store.append(session_id, MessageRecord(roles[number % 2], text, started + number))
        if title:
            store.rename(session_id, title)
    finally:
        db.close()


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    (path / "config.yaml").write_text("model:\n  provider: custom\n  default: m\n  base_url: http://127.0.0.1:9/v1\n")
    _store(path, "20260101_000000_aaaaaa", "cli", 1_000.0, ("first question", "first answer"), "Older")
    _store(path, "20260102_000000_bbbbbb", "cli", 2_000.0, ("second question", "second answer", "more"))
    _store(path, "20260103_000000_cccccc", "oneshot", 3_000.0, ("one shot",))
    _store(path, "20260104_000000_dddddd", "cli", 4_000.0, ("current",))
    return path


@pytest.fixture
def server(home: Path) -> Iterator[Any]:
    app = assembly.start(Home.at(home))
    yield app
    app.close()


def test_resume_lists_numbers_and_switches(home: Path, server: Any) -> None:
    host = RpcHost(server.services, SessionId("20260104_000000_dddddd"), {"HOME": str(home.parent)}, {},
                   Strings.for_profile(home, {}, {}))
    listing = dispatch("/resume", host, TABLE).plain().splitlines()
    rows = [line for line in listing if line.startswith(("  1 ", "  2 ", "  3 "))]
    assert [row.split()[-1] for row in rows] == ["20260102_000000_bbbbbb", "20260101_000000_aaaaaa"]
    assert "Older" in rows[1] and "second question" in rows[0]
    picked = dispatch("/resume 2", host, TABLE)
    assert (picked.effect, picked.payload) == (Effect.RESUME, "20260101_000000_aaaaaa")
    assert picked.plain() == '  ↻ Resumed session 20260101_000000_aaaaaa "Older" (1 user message, 2 total)'
    by_title = dispatch("/resume <Older>", host, TABLE)
    assert by_title.payload == "20260101_000000_aaaaaa"
    assert dispatch("/resume 20260104_000000_dddddd", host, TABLE).plain() == "  Already on that session."
    assert dispatch("/resume 3", host, TABLE).effect is Effect.NONE


def test_title_renames_a_stored_conversation_and_refuses_a_taken_one(home: Path) -> None:
    client = Client(home)
    try:
        def title(line: str, session: str) -> dict[str, Any]:
            return client.call("commands.run", {"request": f"t{client.next_id}", "line": line, "session": session})

        named = title("/title  New   name ", "20260102_000000_bbbbbb")
        assert named["result"]["output"] == "Session titled **New name**."
        assert title("/title", "20260102_000000_bbbbbb")["result"]["output"] == "Title: **New name**"
        taken = title("/title Older", "20260102_000000_bbbbbb")
        assert taken["error"]["message"] == "Title 'Older' is already in use by session 20260101_000000_aaaaaa"
        assert client.ok("sessions.get", {"session": "20260102_000000_bbbbbb"})["title"] == "New name"
    finally:
        client.close()


def test_resume_refuses_a_conversation_whose_messages_are_missing_and_keeps_this_one(home: Path, server: Any) -> None:
    """Rows removed behind Hermes (`HistoryMissing`): `/resume` says so in the store's words and does not switch."""
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(home / "state.db")) as conn, conn:
        conn.execute("DELETE FROM messages WHERE id = (SELECT MIN(id) FROM messages WHERE session_id = ?)",
                     ("20260102_000000_bbbbbb",))
    host = RpcHost(server.services, SessionId("20260104_000000_dddddd"), {"HOME": str(home.parent)}, {},
                   Strings.for_profile(home, {}, {}))
    reply = dispatch("/resume 20260102_000000_bbbbbb", host, TABLE)
    assert reply.effect is Effect.NONE
    assert "Session 20260102_000000_bbbbbb was not resumed: state.db holds 2 of its 3 messages" in reply.plain()
    assert dispatch("/resume 20260101_000000_aaaaaa", host, TABLE).effect is Effect.RESUME  # a whole one switches
