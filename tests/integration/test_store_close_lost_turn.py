"""`SessionStore.close_lost_turn` (harness 34, `main`'s close_discarded_turn) on a real state.db: the boundary lands on
the conversation's newest segment, whichever of its ids the lost admission named."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from hermes.core.ids import SessionId
from hermes.store.db import Database
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = open_state(tmp_path)
    yield database
    database.close()


def _record(ident: str, parent: str | None = None) -> SessionRecord:
    return SessionRecord(ident, "cli", "model-a", 100.0, "/work", "default", None, "system prompt", "[]", "custom",
                         "http://127.0.0.1:1/v1", parent_session_id=parent)


def _rows(db: Database, ident: str) -> list[tuple[str, str]]:
    return db.read(lambda conn: conn.execute("SELECT role, content FROM messages WHERE session_id = ? ORDER BY id",
                                             (ident,)).fetchall())


BOUNDARY = MessageRecord("assistant", "closed", 200.0, display_kind="failed_turn")


def test_a_lost_turn_in_a_compacted_conversation_is_closed_in_its_newest_segment(db: Database) -> None:
    store = SessionStore(db)
    store.create(_record("root"), MessageRecord("user", "first", 100.0))
    store.append("root", MessageRecord("assistant", "answered", 101.0))
    store.end(SessionId("root"), "compression", 150.0)
    store.create(_record("tip", parent="root"), MessageRecord("user", "lost words", 160.0))
    assert store.close_lost_turn(SessionId("root"), BOUNDARY)
    assert _rows(db, "tip") == [("user", "lost words"), ("assistant", "closed")]
    assert _rows(db, "root") == [("user", "first"), ("assistant", "answered")]


def test_a_conversation_whose_newest_row_is_an_answer_is_left_alone(db: Database) -> None:
    store = SessionStore(db)
    store.create(_record("s"), MessageRecord("user", "hi", 100.0))
    store.append("s", MessageRecord("assistant", "hello", 101.0))
    assert not store.close_lost_turn(SessionId("s"), BOUNDARY)
    assert _rows(db, "s") == [("user", "hi"), ("assistant", "hello")]
