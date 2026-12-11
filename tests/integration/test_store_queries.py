"""The session query on a real `state.db` written through `SessionStore` and the schema's own triggers: what a
person types finds what they wrote, previews show words, a conversation is one row with its segments' facts.

Each test cites the `main` fix whose behaviour it holds (`plans/product.md`, "Five fixes replayed").
"""

from collections.abc import Iterator
from pathlib import Path

import pytest

from hermes.store.db import Database
from hermes.store.queries import HasToolCalls, SessionQuery, query
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = open_state(tmp_path)
    yield database
    database.close()


def _create(db: Database, ident: str, at: float, text: str) -> None:
    record = SessionRecord(ident, "cli", "model-a", at, "/work", "default", None, "system prompt", "[]", "custom",
                           "http://127.0.0.1:1/v1")
    SessionStore(db).create(record, MessageRecord("user", text, at))


def _ids(db: Database, q: SessionQuery) -> list[str]:
    return [row.session.id for row in db.read(lambda conn: query(conn, q)).rows]


def test_a_preview_skips_leading_whitespace_however_long(db: Database) -> None:
    """`main` 65cca66545: the preview trims leading whitespace before its head cut, so whitespace never eats it."""
    _create(db, "s1", 100.0, " \n\t" * 1500 + "the actual question")
    [row] = db.read(lambda conn: query(conn, SessionQuery())).rows
    assert row.session.preview == "the actual question"


@pytest.mark.parametrize("typed", ["TODO: fix", "TODO:", "release.env", "--force", "rm -rf", "a.b.c"])
def test_text_that_looks_like_fts_syntax_is_found_as_text(db: Database, typed: str) -> None:
    """`main` d1771114ed (":" is FTS5's column filter: "TODO: fix" raised "no such column" and the search said
    nothing matched) and 9825cd7b1e (dotted terms): what a person types is data, never query syntax."""
    _create(db, "s1", 100.0, "TODO: fix release.env with --force then rm -rf a.b.c")
    _create(db, "s2", 101.0, "nothing to see")
    assert _ids(db, SessionQuery(text=typed)) == ["s1"]


def test_a_lone_surrogate_searches_like_any_text(db: Database) -> None:
    """`main` 653a95f9fa (the surrogate scrub widened to every raw-str bind site): a query holding one cannot be
    bound as UTF-8; it is scrubbed once at the query's boundary (to U+FFFD, which is no word) and the rest of the
    text answers as it would alone."""
    _create(db, "s1", 100.0, "hello there")
    assert _ids(db, SessionQuery(text="hello \ud800")) == _ids(db, SessionQuery(text="hello")) == ["s1"]
    assert _ids(db, SessionQuery(text="\ud800")) == []


def test_a_conversation_filter_reads_every_segment(db: Database) -> None:
    """`main` 76b55a4679 (the message floor counted only the compression root, so a conversation whose later
    segments held the messages was filtered out): a conversation-level filter holds when any segment has the fact."""
    store = SessionStore(db)
    _create(db, "c1", 100.0, "first question")
    db.write(lambda conn: conn.execute("UPDATE sessions SET end_reason = 'compression' WHERE id = 'c1'"))
    _create(db, "c2", 103.0, "summary so far")
    db.write(lambda conn: conn.execute(
        "UPDATE sessions SET parent_session_id = 'c1', tool_call_count = 2 WHERE id = 'c2'"))
    store.append("c2", MessageRecord("user", "second question", 104.0))
    _create(db, "lone", 105.0, "no tools here")
    assert _ids(db, SessionQuery(filters=(HasToolCalls(),))) == ["c1"]
    assert _ids(db, SessionQuery(text="second")) == ["c1"]  # found in a later segment, listed as the conversation
