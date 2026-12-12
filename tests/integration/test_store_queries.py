"""The session query on a real `state.db` written through `SessionStore` and the schema's own triggers: what a
person types finds what they wrote, previews show words, a conversation is one row with its segments' facts.

Each test cites the `main` fix whose behaviour it holds (`plans/product.md`, "Five fixes replayed").
"""

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from hermes.plugins.runtime.sessions import StoredSessions
from hermes.store.db import Database
from hermes.store.queries import (
    BadCursor,
    Cursor,
    Delegated,
    HasToolCalls,
    Hidden,
    IdentifierMatch,
    MessageMatch,
    MinMessages,
    SessionQuery,
    Sources,
    Standalone,
    Title,
    count,
    query,
    select,
)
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


@pytest.mark.parametrize("text", ["needle", "eedl"])
def test_discovery_pages_skip_hidden_and_rewound_rows_but_show_compacted_ones(db: Database, text: str) -> None:
    for name in ("early", "hidden", "later", "rewound", "protected", "archived"):
        _create(db, name, 100.0, f"needle {name}")
    _raw(db, "UPDATE messages SET active = 0, compacted = 1 WHERE session_id = 'early'")
    _raw(db, "UPDATE messages SET active = 0 WHERE session_id = 'rewound'")
    _raw(db, "UPDATE messages SET display_kind = 'hidden' WHERE session_id = 'hidden'")
    _raw(db, "UPDATE sessions SET hidden = 1 WHERE id = 'protected'")
    _raw(db, "UPDATE sessions SET archived = 1 WHERE id = 'archived'")
    q = SessionQuery(text=text, limit=1)
    page = db.read(lambda conn: query(conn, q))
    assert [row.session.id for row in page.rows] == ["later"]
    assert page.next is not None
    second = db.read(lambda conn: query(conn, replace(q, after=page.next)))
    assert [row.session.preview for row in second.rows] == ["needle early"]
    assert second.next is None
    assert _ids(db, replace(q, offset=1)) == ["early"]
    assert _ids(db, replace(q, filters=(Hidden(True),))) == ["protected"]
    listed = db.read(lambda conn: query(conn, SessionQuery()))
    assert {row.session.id: row.session.preview for row in listed.rows} == {
        "early": "needle early", "later": "needle later", "hidden": "", "rewound": ""}


def test_search_never_combines_a_hit_with_replacement_text_from_another_writer(db: Database) -> None:
    _create(db, "one", 100.0, "visible sentence")
    with closing(sqlite3.connect(db.path, isolation_level=None)) as writer:
        def search_during_update(conn: sqlite3.Connection) -> str:
            def update(sql: str) -> None:
                if "page(id, ord)" in sql:
                    writer.execute("UPDATE messages SET content = 'private replacement', display_kind = 'hidden'")

            conn.set_trace_callback(update)
            try:
                [row] = query(conn, SessionQuery(text="visible")).rows
                assert isinstance(row.match, MessageMatch)
                assert row.session.preview == "visible sentence"
                return row.match.snippet
            finally:
                conn.set_trace_callback(None)

        assert db.read(search_during_update) == "visible sentence"
        assert writer.total_changes > 0
    assert _ids(db, SessionQuery(text="visible")) == []
    assert _ids(db, SessionQuery(text="private")) == []


def test_search_respects_a_callers_rollback_and_releases_its_own_failed_read(db: Database) -> None:
    _create(db, "one", 100.0, "visible sentence")
    q = SessionQuery(text="visible")
    with pytest.raises(BadCursor):
        db.read(lambda conn: query(conn, replace(q, after=Cursor("invalid"))))

    def cancel(conn: sqlite3.Connection) -> None:
        conn.execute("UPDATE messages SET active = 0")
        assert query(conn, q).rows == ()
        raise ValueError("cancel write")

    with pytest.raises(ValueError, match="cancel write"):
        db.write(cancel)
    assert _ids(db, q) == ["one"]


@pytest.mark.parametrize("limit", [1, 2, 3, 4, 5, 6, 7])
def test_discovery_cursor_crosses_identifiers_messages_and_titles_once(db: Database, limit: int) -> None:
    # Some conversations match by more than one field. The most recent occurrence
    # is in message text, while the oldest conversation is an exact identifier.
    for i, name in enumerate(("bug", "bug-next", "xbug", "ybug", "first", "second", "named", "last")):
        _create(db, name, 100.0 + i, "bug reproduction" if name in {"bug", "first", "second"} else "other")
    _raw(db, "UPDATE sessions SET title = 'BUG ' || id WHERE id IN ('bug-next', 'first', 'named', 'last')")
    expected = ["bug", "bug-next", "ybug", "xbug", "second", "first", "last", "named"]
    q = SessionQuery(sort="discovery", text="BUG", limit=limit)
    seen = []
    while True:
        page = db.read(lambda conn, request=q: query(conn, request))
        ids = [row.session.id for row in page.rows]
        assert ids == expected[len(seen):len(seen) + limit]
        assert _ids(db, replace(q, after=None, offset=len(seen))) == ids
        for row in page.rows:
            hit = row.match
            assert hit is not None
            assert isinstance(hit, IdentifierMatch) == ("bug" in row.session.id)
            assert hit.snippet[hit.ranges[0].start:hit.ranges[0].end].lower() == "bug"
        seen.extend(ids)
        if page.next is None:
            break
        assert ids and len(seen) < len(expected)
        q = replace(q, after=page.next)
    assert seen == expected


def test_discovery_expands_to_substrings_when_an_id_and_a_title_also_match(db: Database) -> None:
    _create(db, "one", 100, "old message")
    _create(db, "two", 101, "prefixsuffix")
    _create(db, "fix", 102, "unrelated")
    _raw(db, "UPDATE sessions SET title = 'Fix order' WHERE id = 'one'")
    assert _ids(db, SessionQuery(text="fix", sort="discovery")) == ["fix", "two", "one"]
    assert _ids(db, SessionQuery(text="fix", sort="activity")) == ["one"]


def test_discovery_full_identifier_page_advances_to_title_only_results(db: Database) -> None:
    for name in ("ticket", "ticket-next", "one", "two", "three"):
        _create(db, name, 100, "unrelated body")
    _raw(db, "UPDATE sessions SET title = 'Ticket ' || id")
    q = SessionQuery(text="ticket", sort="discovery", limit=2)
    first = db.read(lambda conn: query(conn, q))
    assert [row.session.id for row in first.rows] == ["ticket", "ticket-next"]
    assert first.next is not None
    second = db.read(lambda conn: query(conn, replace(q, after=first.next)))
    assert [row.session.id for row in second.rows] == ["two", "three"]
    assert second.next is not None
    last = db.read(lambda conn: query(conn, replace(q, after=second.next)))
    assert [row.session.id for row in last.rows] == ["one"]
    assert last.next is None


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


def _raw(db: Database, sql: str) -> None:
    db.write(lambda conn: conn.execute(sql))


def test_the_filters_every_list_asks_for_are_the_one_querys(db: Database) -> None:
    """The rules each surface had in its own SQL (`plans/product.md`, round 2) are filters of the one query."""
    for n, ident in enumerate(["plain", "titled", "delegated", "child", "local-tui", "hidden", "big"]):
        _create(db, ident, 100.0 + n, f"message {ident}")
    _raw(db, "UPDATE sessions SET title = 'Release 100% done' WHERE id = 'titled'")
    _raw(db, """UPDATE sessions SET model_config = '{"_delegate_from": "plain"}', parent_session_id = 'plain'
                WHERE id = 'delegated'""")
    _raw(db, "UPDATE sessions SET parent_session_id = 'plain' WHERE id = 'child'")
    _raw(db, "UPDATE sessions SET source = 'local', created_source = 'tui' WHERE id = 'local-tui'")
    _raw(db, "UPDATE sessions SET hidden = 1 WHERE id = 'hidden'")
    _raw(db, "UPDATE sessions SET message_count = 9 WHERE id = 'big'")
    everything = ["big", "local-tui", "child", "delegated", "titled", "plain"]
    assert _ids(db, SessionQuery()) == everything
    assert _ids(db, SessionQuery(filters=(Title("100%"),))) == ["titled"]
    assert _ids(db, SessionQuery(filters=(Title("100_"),))) == []
    assert _ids(db, SessionQuery(filters=(Delegated(False),))) == ["big", "local-tui", "child", "titled", "plain"]
    assert _ids(db, SessionQuery(filters=(Standalone(),))) == ["big", "local-tui", "titled", "plain"]
    assert _ids(db, SessionQuery(filters=(Sources(("tui",)),))) == []
    assert _ids(db, SessionQuery(filters=(Sources(("tui",), local=True),))) == ["local-tui"]
    assert _ids(db, SessionQuery(filters=(Hidden(None),)))[:2] == ["big", "hidden"]
    assert _ids(db, SessionQuery(filters=(MinMessages(5),))) == ["big"]
    with_hidden = SessionQuery(filters=(Hidden(None),), limit=2, rows="segments")
    pages = [db.read(lambda conn, k=k: select(conn, replace(with_hidden, offset=k))) for k in (0, 2, 4, 6)]
    assert [list(page.ids) for page in pages] == [["big", "hidden"], ["local-tui", "child"],
                                                  ["delegated", "titled"], ["plain"]]
    assert [page.more for page in pages] == [True, True, True, False]
    assert db.read(lambda conn: count(conn, SessionQuery(filters=(Standalone(),)))) == 4


def test_a_plugin_reads_the_newest_conversation_through_the_query(db: Database, tmp_path: Path) -> None:
    """`Plugin.sessions.latest` (hermes_plugin): every conversation, hidden and archived too, newest first."""
    _create(db, "old", 100.0, "first")
    _create(db, "new", 200.0, "second")
    _raw(db, "UPDATE sessions SET hidden = 1, archived = 1 WHERE id = 'new'")
    stored = StoredSessions(tmp_path)
    assert stored.latest() == "new"
    assert stored.latest(("cli",)) == "new"
    assert stored.latest(("cli",), resumable=True) == "old"
    assert stored.latest(resumable=True) == "old"
    assert stored.latest(("telegram",)) is None
