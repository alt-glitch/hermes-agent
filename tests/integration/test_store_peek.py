"""`hermes.store.peek` on real `state.db` files: what plugin code (`Plugin.sessions`) is told about a session,
its conversation and the newest one, and that a missing, locked, foreign or odd file answers nothing instead of
raising (a plugin's read must never stop a launch or a tool call)."""

import json
import sqlite3
from pathlib import Path

from hermes.store.db import Database
from hermes.store.peek import Peek, SessionHead
from hermes.store.records import ChatColumns, MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state


def _create(db: Database, ident: str, at: float, *, source: str = "cli", parent: str | None = None,
            config: dict[str, object] | None = None, chat: ChatColumns | None = None) -> None:
    record = SessionRecord(ident, source, "model-a", at, "/work", "default", None, "prompt", "[]", "custom",
                           "http://127.0.0.1:1/v1", model_config=config or {}, parent_session_id=parent, chat=chat)
    SessionStore(db).create(record, MessageRecord("user", f"hello from {ident}", at))


def _raw(db: Database, sql: str) -> None:
    db.write(lambda conn: conn.execute(sql))


def _home(tmp_path: Path) -> Path:
    """c1 compressed into c2; a subagent row d1 delegated from c2; a telegram chat t1 named "Family"."""
    db = open_state(tmp_path)
    try:
        _create(db, "c1", 100.0)
        _raw(db, "UPDATE sessions SET end_reason = 'compression', ended_at = 101 WHERE id = 'c1'")
        _create(db, "c2", 102.0, parent="c1")
        _create(db, "d1", 103.0, source="subagent", parent="c2", config={"_delegate_from": "c2"})
        _create(db, "t1", 90.0, source="telegram", chat=ChatColumns(session_key="k", chat_id="42", chat_type="group",
                                                                    display_name="Family"))
    finally:
        db.close()
    return tmp_path


def test_a_sessions_head_its_conversation_and_the_newest(tmp_path: Path) -> None:
    peek = Peek(_home(tmp_path))
    assert peek.head("c2") == SessionHead(id="c2", source="cli", client="cli", title="", cwd="/work", parent="c1",
                                          delegated=False, started_at=102.0)
    child = peek.head("d1")
    assert child is not None and child.delegated and child.parent == "c2"
    assert peek.head("nope") is None
    assert peek.lineage("c1") == ("c1", "c2") == peek.lineage("c2")
    assert peek.lineage("nope") == ()
    assert peek.resolve("c1") == "c2"              # an id names its conversation's live tip
    assert peek.resolve("Family") == "t1"          # a chat's name, as the platform gave it
    assert peek.resolve("t") == "t1"               # a unique prefix
    assert peek.resolve("") is None and peek.resolve("zzz") is None
    assert peek.latest() == "d1"
    assert peek.latest(("telegram",)) == "t1"
    assert peek.latest(("discord",)) is None


def test_a_tool_row_with_a_parent_is_delegated_without_the_stamp(tmp_path: Path) -> None:
    db = open_state(tmp_path)
    try:
        _create(db, "p", 1.0)
        _create(db, "x", 2.0, source="tool", parent="p")
        _create(db, "y", 3.0, parent="p", config={"_delegate_from": "someone-else"})
    finally:
        db.close()
    peek = Peek(tmp_path)
    assert [h.delegated for h in (peek.head("x"), peek.head("y")) if h] == [True, False]


def test_a_missing_foreign_locked_or_odd_file_answers_nothing(tmp_path: Path) -> None:
    missing = Peek(tmp_path / "nowhere")
    assert (missing.head("a"), missing.lineage("a"), missing.resolve("a"), missing.latest()) == (None, (), None, None)

    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "state.db").write_bytes(b"not a database at all" * 100)
    peek = Peek(foreign)
    assert (peek.head("a"), peek.lineage("a"), peek.resolve("a"), peek.latest()) == (None, (), None, None)

    other = tmp_path / "other"
    other.mkdir()
    with sqlite3.connect(other / "state.db") as conn:
        conn.execute("CREATE TABLE sessions (id TEXT)")   # another schema: the columns asked for are not there
    assert Peek(other).head("a") is None and Peek(other).latest() is None

    home = _home(tmp_path / "locked")
    holder = sqlite3.connect(home / "state.db", isolation_level=None)
    try:
        holder.execute("PRAGMA locking_mode=EXCLUSIVE")
        holder.execute("BEGIN EXCLUSIVE")
        assert Peek(home).head("c2") is None          # waited out its timeout, then nothing
    finally:
        holder.execute("ROLLBACK")
        holder.close()

    odd = _home(tmp_path / "odd")
    with sqlite3.connect(odd / "state.db") as conn:
        conn.execute("UPDATE sessions SET id = ? WHERE id = 't1'", ("bad\x00id",))
        conn.execute("UPDATE sessions SET model_config = ? WHERE id = 'd1'", (json.dumps([1, 2]),))
    peek = Peek(odd)
    assert peek.latest(("telegram",)) is None         # a row whose id no session id can be is no answer
    child = peek.head("d1")
    assert child is not None and not child.delegated  # a config that is not an object stamps nothing
