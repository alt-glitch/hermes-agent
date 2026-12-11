"""session_search over real `state.db` files: the five shapes, profiles, read-only access, and a
store whose word index is gone."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.store import open_state
from hermes.tools.knowledge.session_search.search import session_search
from hermes.tools.registry.types import ConversationState, ToolContext

T0 = 1780000000.0
SECRET = "ghp_" + "Zq7xK2mP9vR4tL8wN3jH6yB1cF5dG0sA1234"


def _store(home: Path, sessions: list[tuple[str, str, str | None]], messages: list[tuple[str, str, str]]) -> Path:
    """`(id, source, parent)` sessions (a parent ended in compression) and `(session, role, text)` messages."""
    open_state(home).close()
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    for n, (sid, source, parent) in enumerate(sessions):
        conn.execute("INSERT INTO sessions (id, source, model, started_at, parent_session_id) VALUES (?, ?, 'm', ?, ?)",
                     (sid, source, T0 + n * 100, parent))
        if parent:
            conn.execute("UPDATE sessions SET end_reason = 'compression', ended_at = ? WHERE id = ?", (T0, parent))
    for n, (sid, role, text) in enumerate(messages):
        conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
                     (sid, role, text, T0 + n))
    conn.close()
    return home / "state.db"


@pytest.fixture
def home(tmp_path: Path) -> Path:
    _store(tmp_path, [("s1", "cli", None), ("s2", "telegram", None), ("s3", "cli", "s2"), ("job", "cron", None)], [
        ("s1", "user", "how do we rotate the deploy key"), ("s1", "assistant", f"use rm -rf .cache then {SECRET}"),
        ("s2", "user", "plan the otter survey"), ("s2", "assistant", "otter survey planned"),
        ("s3", "user", "continue the otter survey"), ("job", "user", "otter digest")])
    return tmp_path


def _call(home: Path, args: dict[str, Any], current: str = "") -> dict[str, Any]:
    h = Home.at(home)
    ctx = ToolContext(home=h, cwd=home, environ={}, config=ConfigStore(h.path).load(lookup={}.get),
                      session_id=current, platform="cli", state=ConversationState())
    return json.loads(session_search(args, ctx))


def test_each_shape_answers_from_the_file(home: Path) -> None:
    found = _call(home, {"query": "otter"})
    assert found["mode"] == "discover" and found["sessions_searched"] == 2  # one result per lineage
    top = found["results"][0]
    assert top["session_id"] in ("s2", "s3") and top["detail"] == "full"
    assert top.get("parent_session_id") == ("s2" if top["session_id"] == "s3" else None)
    assert top["link"] == f"@session:default/{top['session_id']}"
    assert found["results"][1]["detail"] == "compact"  # cron is searchable, ranked last
    inside = _call(home, {"query": "otter", "session_id": "s3"})
    assert {r["match_message_id"] for r in inside["results"]} == {3, 4, 5}
    read = _call(home, {"session_id": "s1"})
    assert read["mode"] == "read" and read["message_count"] == 2 and not read["truncated"]
    scroll = _call(home, {"session_id": "s2", "around_message_id": 4, "window": 1})
    assert [m["id"] for m in scroll["messages"]] == [3, 4] and scroll["messages"][1]["anchor"] is True
    browse = _call(home, {})
    assert [r["session_id"] for r in browse["results"]] == ["job", "s3", "s1"]  # s2 is s3's compressed root


def test_recalled_text_is_redacted_but_an_explicit_read_is_not(home: Path) -> None:
    found = _call(home, {"query": "cache"})
    assert SECRET not in json.dumps(found) and found["count"] == 1
    assert SECRET in json.dumps(_call(home, {"session_id": "s1"}))


def test_fts_syntax_in_a_query_is_searched_as_text(home: Path) -> None:
    """C01 through the whole tool: main answered "no matching sessions" for each of these."""
    for query in ("rm -rf", ".cache", "--force OR rotate", "deploy*", "\"deploy key\"", "key: (rotate)"):
        assert [r["session_id"] for r in _call(home, {"query": query})["results"]] == ["s1"], query


def test_the_asking_session_and_its_live_lineage_are_not_recall(home: Path) -> None:
    found = _call(home, {"query": "otter"}, current="s3")
    assert [r["session_id"] for r in found["results"]] == ["s2", "job"]  # s2 left live context: it was compressed
    rejected = _call(home, {"session_id": "s3", "around_message_id": 5}, current="s3")
    assert rejected["error"].startswith("scroll rejected")


def test_the_tool_never_writes_and_needs_no_write_lock(home: Path) -> None:
    db = home / "state.db"
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    writer = sqlite3.connect(db, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")  # a gateway mid-write
    try:
        assert _call(home, {"query": "otter"})["count"] == 2
        assert _call(home, {})["count"] == 3
    finally:
        writer.execute("ROLLBACK")
        writer.close()
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before


def test_a_store_without_its_word_index_still_finds_messages(home: Path) -> None:
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    for trigger in ("messages_fts_insert", "messages_fts_delete", "messages_fts_update"):
        conn.execute(f"DROP TRIGGER {trigger}")
    conn.execute("DROP TABLE messages_fts")
    conn.close()
    assert [r["session_id"] for r in _call(home, {"query": "rotate deploy"})["results"]] == ["s1"]


def test_another_profile_is_read_through_its_link(home: Path) -> None:
    work = home / "profiles" / "work"
    work.mkdir(parents=True)
    _store(work, [("w1", "cli", None)], [("w1", "user", "otter habitats")])
    read = _call(home, {"session_id": "work/w1"})
    assert read["link"] == "@session:work/w1" and read["messages"][0]["content"] == "otter habitats"
    found = _call(home, {"query": "otter", "profile": "work"}, current="w1")  # the asker lives in another store
    assert [r["link"] for r in found["results"]] == ["@session:work/w1"]
    assert _call(home, {"session_id": "w1"})["error"].startswith("session_id not found in this profile: w1.")
    assert _call(home, {"session_id": "ghost/w1"})["error"] == "profile 'ghost': profile 'ghost' does not exist"


def test_a_missing_or_foreign_file_is_reported_not_created(tmp_path: Path) -> None:
    unavailable = "Hermes can't open its session history right now: the session database could not be opened."
    assert _call(tmp_path, {"query": "x"})["error"].startswith(unavailable)
    assert not (tmp_path / "state.db").exists()
    (tmp_path / "state.db").write_bytes(b"not a database at all" * 100)
    assert _call(tmp_path, {})["error"].startswith(unavailable)
