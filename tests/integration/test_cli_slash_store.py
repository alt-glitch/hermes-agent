"""The slash commands that read and write `state.db`, on a real file: `/title` renames a stored
conversation and refuses a title another one holds, `/resume` numbers the recent CLI conversations
newest started first (not the current one, never a one-shot), resolves a number, an id or a title, and
says how many messages it brings back; `/history` before the first message offers the same list."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from hermes.cli.slash import TABLE as TERMINAL
from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.slash import Effect, Surface, dispatch
from hermes.store import MessageRecord, SessionRecord, SessionStore, open_state


class Host:
    surface = Surface.CLI

    def __init__(self, home: Path, session_id: str) -> None:
        self.home = Home.at(home)
        self.config: Mapping[str, Any] = {}
        self.environ: Mapping[str, str] = {"HOME": str(home.parent)}
        self.strings = Strings("en")
        self.cwd = home
        self.busy = False
        self.session_id = session_id
        self.settings: dict[str, Any] = {}

    def messages(self) -> tuple[Mapping[str, Any], ...]:
        return ()

    def setting(self, name: str) -> Any:
        return self.settings.get(name)

    def set_setting(self, name: str, value: Any) -> None:
        self.settings[name] = value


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
    _store(path, "20260101_000000_aaaaaa", "cli", 1_000.0, ("first question", "first answer"), "Older")
    _store(path, "20260102_000000_bbbbbb", "cli", 2_000.0, ("second question", "second answer", "more"))
    _store(path, "20260103_000000_cccccc", "oneshot", 3_000.0, ("one shot",))
    _store(path, "20260104_000000_dddddd", "cli", 4_000.0, ("current",))
    return path


def test_resume_lists_numbers_and_switches(home: Path) -> None:
    host = Host(home, "20260104_000000_dddddd")
    listing = dispatch("/resume", host, TERMINAL).plain().splitlines()
    rows = [line for line in listing if line.startswith("  1 ") or line.startswith("  2 ") or line.startswith("  3 ")]
    assert [row.split()[-1] for row in rows] == ["20260102_000000_bbbbbb", "20260101_000000_aaaaaa"]
    assert "Older" in rows[1] and "second question" in rows[0]
    picked = dispatch("/resume 2", host, TERMINAL)
    assert (picked.effect, picked.payload) == (Effect.RESUME, "20260101_000000_aaaaaa")
    assert picked.plain() == '  ↻ Resumed session 20260101_000000_aaaaaa "Older" (1 user message, 2 total)'
    by_title = dispatch("/resume <Older>", host, TERMINAL)
    assert by_title.payload == "20260101_000000_aaaaaa"
    assert dispatch("/resume 20260104_000000_dddddd", host, TERMINAL).plain() == "  Already on that session."
    assert dispatch("/resume 3", host, TERMINAL).effect is Effect.NONE
    assert dispatch("/history", host, TERMINAL).plain().splitlines()[1].startswith("(._.) No messages in the current chat")


def test_title_renames_a_stored_conversation_and_refuses_a_taken_one(home: Path) -> None:
    host = Host(home, "20260102_000000_bbbbbb")
    assert dispatch("/title  New   name ", host, TERMINAL).plain() == "  Session title set: New name"
    assert dispatch("/title", host, TERMINAL).plain().splitlines()[1] == "  Title: New name"
    taken = "  Title 'Older' is already in use by session 20260101_000000_aaaaaa"
    assert dispatch("/title Older", host, TERMINAL).plain() == taken
    fresh = Host(home, "20260105_000000_eeeeee")  # nothing stored yet: held for the first message
    assert dispatch("/title Later", fresh, TERMINAL).plain() == "  Session title set: Later"
    assert fresh.settings["pending_title"] == "Later"
    assert dispatch("/title Older", fresh, TERMINAL).plain() == taken
    assert dispatch("/new now Older", fresh, TERMINAL).plain().splitlines()[0].startswith("  Title 'Older' is already in use")


def test_resume_refuses_a_conversation_whose_messages_are_missing_and_keeps_this_one(home: Path) -> None:
    """Rows removed behind Hermes (`HistoryMissing`): `/resume` says so in the store's words and does not switch."""
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(home / "state.db")) as conn, conn:
        conn.execute("DELETE FROM messages WHERE id = (SELECT MIN(id) FROM messages WHERE session_id = ?)",
                     ("20260102_000000_bbbbbb",))
    host = Host(home, "20260104_000000_dddddd")
    reply = dispatch("/resume 20260102_000000_bbbbbb", host, TERMINAL)
    assert reply.effect is Effect.NONE
    assert "Session 20260102_000000_bbbbbb was not resumed: state.db holds 2 of its 3 messages" in reply.plain()
    assert dispatch("/resume 20260101_000000_aaaaaa", host, TERMINAL).effect is Effect.RESUME  # a whole one switches
