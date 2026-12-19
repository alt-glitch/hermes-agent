"""The conversation catalog on a real `state.db` file: listing pages, lineages that span
compression, message pages, search, rename, delete and branch, written through `SessionStore`
and the schema's own triggers."""

import base64
import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from hermes.store.catalog import Catalog, SessionExists, SessionRow, TitleTaken
from hermes.store.db import Database
from hermes.store.queries import (
    Archived,
    BadCursor,
    Cursor,
    MessageMatch,
    SearchRole,
    SessionQuery,
    Sources,
    Span,
    Title,
    pinned_first,
    query,
)
from hermes.store.records import MessageRecord, SessionRecord, UsageAnchor, UsageDelta
from hermes.store.sessions import SessionStore, open_state


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = open_state(tmp_path)
    yield database
    database.close()


def test_usage_tracks_only_committed_model_rows_through_undo_and_compaction(db: Database) -> None:
    store = SessionStore(db)
    store.track_usage("chat", ())
    store.create(SessionRecord("chat", "cli", "m", 1, None, "default", None, "system", "[]", "p", "",
                               model_config={"keep": "other settings"}), MessageRecord("user", "question", 1))
    store.append("chat", MessageRecord("assistant", "display only", 2, display_kind="failed_turn"))
    store.append("chat", MessageRecord("user", "try again", 3, uid="retry"))
    usage = UsageDelta(1, 1040, 7)
    reply = MessageRecord("assistant", "reply", 4)
    db.write(lambda c: c.execute("CREATE TRIGGER reject_anchor BEFORE UPDATE OF model_config ON sessions "
                                "BEGIN SELECT RAISE(ABORT, 'disk full'); END"))
    with pytest.raises(sqlite3.IntegrityError, match="disk full"):
        store.append("chat", reply, usage)
    snapshot = store.load("chat")
    assert snapshot and len(snapshot.messages) == 3 and snapshot.usage_anchor is None
    db.write(lambda c: c.execute("DROP TRIGGER reject_anchor"))
    store.append("chat", reply, usage)
    snapshot = store.load("chat")
    # The failed turn's notice is in the priced prefix: main sends it (8f0322da5b) and its anchor counts what it sent.
    assert snapshot and snapshot.usage_anchor == UsageAnchor(1040, 7, 4)
    assert store.rewind("chat", "retry") == 2
    snapshot = store.load("chat")
    assert snapshot and snapshot.usage_anchor is None
    store.append("chat", MessageRecord("assistant", "replacement", 5), UsageDelta(1, 800, 1))
    snapshot = store.load("chat")
    assert snapshot and snapshot.usage_anchor == UsageAnchor(800, 1, 3)
    store.replace_active("chat", [MessageRecord("user", "summary", 6, summary=True)], "updated", "[]")
    snapshot = store.load("chat")
    assert snapshot and snapshot.usage_anchor is None
    store.append("chat", reply, usage)
    snapshot = store.load("chat")
    assert snapshot and snapshot.usage_anchor == UsageAnchor(1040, 7, 2)
    assert db.read(lambda c: c.execute("SELECT json_extract(model_config, '$.keep') FROM sessions").fetchone()[0]
                   ) == "other settings"
    db.write(lambda c: c.execute("UPDATE messages SET content = 'edited' WHERE active AND role = 'assistant'"))
    snapshot = store.load("chat")
    assert snapshot and snapshot.usage_anchor is None


def _create(db: Database, ident: str, at: float, text: str = "hello", *, source: str = "cli",
            model: str = "model-a") -> None:
    record = SessionRecord(ident, source, model, at, "/work", "default", None, "system prompt", "[]", "custom",
                           "http://127.0.0.1:1/v1")
    SessionStore(db).create(record, MessageRecord("user", text, at))


def _raw(db: Database, sql: str, params: tuple[object, ...] = ()) -> None:
    db.write(lambda conn: conn.execute(sql, params))


def _compressed_lineage(db: Database) -> None:
    """c1 (ended by compression) continued in c2, whose first row is the compression summary."""
    store = SessionStore(db)
    _create(db, "c1", 100.0, "first question")
    store.append("c1", MessageRecord("assistant", "first answer", 101.0), UsageDelta(1, 10, 5, 2, 1))
    _raw(db, "UPDATE sessions SET end_reason = 'compression', ended_at = 102, estimated_cost_usd = 0.5 WHERE id = 'c1'")
    _create(db, "c2", 103.0, "summary of the conversation so far")
    _raw(db, "UPDATE messages SET _compressed_summary = 1 WHERE session_id = 'c2'")
    _raw(db, "UPDATE sessions SET parent_session_id = 'c1', actual_cost_usd = 0.25 WHERE id = 'c2'")
    store.append("c2", MessageRecord("user", "second question", 104.0))
    store.append("c2", MessageRecord("assistant", "second answer", 105.0), UsageDelta(1, 20, 7, 3, 0))


def _page(db: Database, limit: int, *, archived: bool = False, sources: tuple[str, ...] = (),
          title: str | None = None, after: Cursor | None = None) -> tuple[list[SessionRow], Cursor | None]:
    filters = (Archived(archived), *((Sources(sources),) if sources else ()), *((Title(title),) if title else ()))
    q = SessionQuery(filters=filters, limit=limit, after=after)
    return db.read(lambda conn: pinned_first(conn, q))


def _all_pages(db: Database, limit: int, *, archived: bool) -> list[list[SessionRow]]:
    pages: list[list[SessionRow]] = []
    key: Cursor | None = None
    while True:
        rows, key = _page(db, limit, archived=archived, after=key)
        pages.append(rows)
        if key is None:
            return pages


def test_pages_list_every_live_conversation_once_pinned_first(db: Database) -> None:
    catalog = Catalog(db)
    for i in range(120):
        _create(db, f"s{i:03}", 1000.0 + i // 3)  # triples tie on activity: the id breaks the tie
    _create(db, "sub", 5000.0, source="subagent")
    _create(db, "tool", 5000.0, source="tool")
    for ident in ("s005", "s050", "s100"):
        catalog.update(ident, pinned=True)
    for ident in ("s007", "s060", "s119", "s050"):
        catalog.update(ident, archived=True)
    _raw(db, "UPDATE sessions SET hidden = 1 WHERE id = 's003'")
    catalog.update("s010", title="Release Notes")

    pages = _all_pages(db, 25, archived=False)
    listed = [row.id for page in pages for row in page]
    live = sorted((f"s{i:03}" for i in range(120)), key=lambda ident: (int(ident[1:]) // 3, ident), reverse=True)
    unpinned = [ident for ident in live if ident not in {"s003", "s005", "s050", "s100", "s007", "s060", "s119"}]
    assert listed == ["s100", "s005", *unpinned]
    assert [len(page) for page in pages] == [27, 25, 25, 25, 13]
    assert all(not row.pinned for page in pages[1:] for row in page)

    archived = [row.id for page in _all_pages(db, 2, archived=True) for row in page]
    assert archived == ["s050", "s119", "s060", "s007"]  # pinned leads the archive too
    assert [row.id for row in _page(db, 5, sources=("subagent",))[0]] == ["sub"]
    assert [row.id for row in _page(db, 5, title="release no")[0]] == ["s010"]
    assert _page(db, 5, title="100%")[0] == []


@pytest.mark.parametrize("text", ["", "garbage!", base64.urlsafe_b64encode(b'{"a": 1}').decode(),
                                  base64.urlsafe_b64encode(b'[true, 1.0, "x"]').decode()])
def test_a_page_key_refuses_garbage(db: Database, text: str) -> None:
    with pytest.raises(BadCursor):
        _page(db, 5, after=Cursor(text))


def test_a_conversation_ranks_by_its_newest_segment(db: Database) -> None:
    """A compressed conversation is as fresh as the newest message of any of its rows, its root's
    own stamps aside; nothing in the file keeps that answer, the listing derives it."""
    _compressed_lineage(db)
    _create(db, "other", 104.5, "unrelated")
    rows, _ = _page(db, 1)
    assert [row.id for row in rows] == ["c1"]
    SessionStore(db).append("other", MessageRecord("assistant", "later", 106.0), UsageDelta(1, 1, 1, 0, 0))
    first, key = _page(db, 1)
    rest, _ = _page(db, 1, after=key)
    assert [row.id for row in first + rest] == ["other", "c1"]
    assert rest[0].last_active_at == 105.0


def test_a_compressed_conversation_is_one_entry_under_its_root(db: Database) -> None:
    _compressed_lineage(db)
    catalog = Catalog(db)
    rows, _ = _page(db, 10)
    assert [(row.id, row.tip) for row in rows] == [("c1", "c2")]
    row = rows[0]
    assert catalog.get("c2") == row
    assert (row.message_count, row.input_tokens, row.output_tokens, row.api_calls) == (5, 30, 12, 2)
    assert (row.cache_read_tokens, row.reasoning_tokens, row.cost_usd) == (5, 1, 0.75)
    assert (row.preview, row.last_active_at, row.ended, row.parent) == ("first question", 105.0, False, None)

    messages, older = catalog.messages("c2", before=None, limit=10)
    assert [(m.session_id, m.content) for m in messages] == [
        ("c1", "first question"), ("c1", "first answer"), ("c2", "second question"), ("c2", "second answer")]
    assert older is False
    assert catalog.get("nope") is None


def test_message_pages_cover_the_conversation_once(db: Database) -> None:
    store, catalog = SessionStore(db), Catalog(db)
    _create(db, "m", 1.0, "message 0")
    for i in range(1, 23):
        store.append("m", MessageRecord("assistant" if i % 2 else "user", f"message {i}", 1.0 + i))
    _raw(db, "UPDATE messages SET active = 0 WHERE content = 'message 22'")  # rewound

    seen: list[str] = []
    before = None
    while True:
        page, older = catalog.messages("m", before=before, limit=5)
        seen[:0] = [m.content or "" for m in page]
        if not older:
            break
        before = page[0].uid
    assert seen == [f"message {i}" for i in range(22)]
    with pytest.raises(KeyError):
        catalog.messages("m", before="no-such-uid", limit=5)
    with pytest.raises(KeyError):
        catalog.messages("no-such-session", before=None, limit=5)


def test_structured_content_reads_back_as_text_and_images(db: Database) -> None:
    parts = [{"type": "text", "text": "look at this"}, {"type": "image_url", "image_url": {"url": "data:image/png;x"}},
             {"type": "text", "text": "and this"}]
    _create(db, "img", 1.0, "\x00json:" + json.dumps(parts))
    calls = ({"id": "call_1", "type": "function", "function": {"name": "terminal", "arguments": "{}"}},)
    SessionStore(db).append("img", MessageRecord("assistant", None, 2.0, calls, uid="fixed-uid"))
    first, second = Catalog(db).messages("img", before=None, limit=5)[0]
    assert (first.content, first.images) == ("look at this\nand this", ("data:image/png;x",))
    assert (second.uid, second.content, second.tool_calls) == ("fixed-uid", None, calls)
    row = Catalog(db).get("img")
    assert row is not None and row.preview == "look at this and this"


def test_search_finds_words_survives_query_syntax_and_falls_back_to_substrings(db: Database) -> None:
    _compressed_lineage(db)
    store, catalog = SessionStore(db), Catalog(db)
    _create(db, "k", 200.0, "a kaleidoscope of colours")
    store.append("k", MessageRecord("tool", "kaleidoscope tool output", 201.0, tool_call_id="t1", tool_name="x"))
    _create(db, "hid", 300.0, "a hidden kaleidoscope")
    _raw(db, "UPDATE sessions SET hidden = 1 WHERE id = 'hid'")

    def search(text: str, roles: tuple[SearchRole, ...] = ("user", "assistant")) -> list[tuple[str, str, str, int]]:
        q = SessionQuery(text=text, roles=roles, filters=(Archived(None), Sources((), exclude=True)))
        page = db.read(lambda conn: query(conn, q))
        return [(row.session.id, row.match.role, "".join(_marked(row.match.snippet, row.match.ranges)), row.match.hits)
                for row in page.rows if isinstance(row.match, MessageMatch)]

    assert search("second QUESTION") == [("c1", "user", ">>>second<<< >>>question<<<", 1)]
    assert [(ident, role) for ident, role, _, _ in search("kaleidoscope")] == [("k", "user")]
    assert [hits for *_, hits in search("kaleidoscope", ("user", "tool"))] == [2]
    for text in ['foo"bar', "a OR", "NEAR(", "*", '"', "colours AND -x"]:
        search(text, ("user",))
    assert [(ident, ">>>eidosc<<<" in snippet) for ident, _, snippet, _ in search("eidosc")] == [("k", True)]
    assert search("zz", ("user",)) == []
    del store, catalog


def _marked(snippet: str, ranges: tuple[Span, ...]) -> list[str]:
    out, at = [], 0
    for span in ranges:
        out += [snippet[at:span.start], ">>>", snippet[span.start:span.end], "<<<"]
        at = span.end
    return [*out, snippet[at:]]


def test_update_renames_pins_and_retargets_the_tip(db: Database) -> None:
    _compressed_lineage(db)
    _create(db, "other", 50.0)
    catalog = Catalog(db)
    revision = catalog.revision()
    row = catalog.update("c2", title="Plan", pinned=True, model="model-b", provider="openrouter")
    assert (row.id, row.title, row.pinned, row.model, row.provider) == ("c1", "Plan", True, "model-b", "openrouter")
    assert catalog.revision() > revision
    with pytest.raises(TitleTaken):
        catalog.update("other", title="Plan")
    assert catalog.update("c1", title="").title is None
    assert catalog.update("other", title="Plan").title == "Plan"
    assert catalog.update("c1", archived=True).title is None  # an omitted title is left alone
    with pytest.raises(KeyError):
        catalog.update("missing", pinned=True)


def test_delete_removes_the_lineage_and_detaches_its_branches(db: Database) -> None:
    _compressed_lineage(db)
    catalog = Catalog(db)
    _raw(db, "INSERT INTO session_admissions (admission_id, request_id, principal_id, target_session_id,"
             " lineage_json, payload_json, payload_digest, intent, status)"
             " VALUES ('a1', 'r1', 'p', 'c2', '[]', '{}', 'd', 'queue', 'terminal')")
    _raw(db, "INSERT INTO session_model_usage (session_id, model) VALUES ('c1', 'model-a')")
    branch = catalog.branch("c1", new_id="b1", through=None, title=None, now=500.0)
    assert branch.parent == "c2"

    assert catalog.delete("c1") is True
    assert catalog.get("c1") is None and catalog.get("c2") is None
    survivor = catalog.get("b1")
    assert survivor is not None and survivor.parent is None and survivor.message_count == 4
    counts = db.read(lambda conn: conn.execute(
        "SELECT (SELECT COUNT(*) FROM messages WHERE session_id IN ('c1', 'c2')),"
        " (SELECT COUNT(*) FROM session_admissions), (SELECT COUNT(*) FROM session_model_usage)").fetchone())
    assert counts == (0, 0, 0)
    assert catalog.delete("c1") is False


def test_branch_copies_through_a_message_and_retries_to_the_same_branch(db: Database) -> None:
    _compressed_lineage(db)
    catalog = Catalog(db)
    source, _ = catalog.messages("c1", before=None, limit=10)
    branch = catalog.branch("c1", new_id="b1", through=source[2].uid, title="Fork", now=900.0)
    assert (branch.id, branch.tip, branch.parent, branch.title) == ("b1", "b1", "c2", "Fork")
    assert (branch.message_count, branch.started_at, branch.model, branch.cwd) == (3, 900.0, "model-a", "/work")
    copied, _ = catalog.messages("b1", before=None, limit=10)
    assert [(m.role, m.content, m.timestamp) for m in copied] == [(m.role, m.content, m.timestamp)
                                                                  for m in source[:3]]
    assert not {m.uid for m in copied} & {m.uid for m in source}
    config = db.read(lambda conn: conn.execute("SELECT model_config FROM sessions WHERE id = 'b1'").fetchone()[0])
    assert json.loads(config) == {"_branched_from": "c2", "_fork_after_row_id": copied[-1].rowid}

    assert catalog.branch("c2", new_id="b1", through=None, title=None, now=901.0) == branch
    assert len(catalog.messages("b1", before=None, limit=10)[0]) == 3
    _create(db, "unrelated", 10.0)
    with pytest.raises(SessionExists):
        catalog.branch("c1", new_id="unrelated", through=None, title=None, now=902.0)
    with pytest.raises(TitleTaken):
        catalog.branch("c1", new_id="b2", through=None, title="Fork", now=903.0)
    ids = [row.id for row in _page(db, 10)[0]]
    assert ids == ["b1", "c1", "unrelated"]



@pytest.mark.parametrize("segments", [2, 3, 5])
def test_a_compressed_conversation_reads_as_one_from_any_of_its_segments(tmp_path: Path, segments: int) -> None:
    """main 5e0384bcda: a long lineage's latest page always matches the whole-lineage read. Compression ends a
    segment and carries the conversation on in a child row; the API's message reads (`session_rows`) give the
    messages of every segment, oldest first, whichever segment's id is asked for, and the latest page is the
    tail of that whole read, with the tip's id."""
    import sqlite3

    from hermes.core.ids import session_id
    from hermes.store.session_rows import MessageQuery, read_messages

    db = open_state(tmp_path)
    conn = sqlite3.connect(tmp_path / "state.db")
    ids = [f"seg{i}" for i in range(segments)]
    for i, ident in enumerate(ids):
        conn.execute("INSERT INTO sessions (id, source, started_at, parent_session_id, end_reason)"
                     " VALUES (?, 'cli', ?, ?, ?)", (ident, 100.0 + i * 10, ids[i - 1] if i else None,
                                                   "compression" if i < segments - 1 else None))
        for j in range(3):
            conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, 'user', ?, ?)",
                         (ident, f"{ident}-m{j}", 100.0 + i * 10 + j))
    conn.commit()
    conn.close()
    everything = [f"{ident}-m{j}" for ident in ids for j in range(3)]
    for asked in ids:
        page = read_messages(db, session_id(asked), MessageQuery(limit=500))
        assert [m.content for m in page.rows] == everything and page.session_id == ids[-1]
        latest = read_messages(db, session_id(asked), MessageQuery(limit=4, latest=True))
        assert [m.content for m in latest.rows] == everything[-4:] and latest.more
    db.close()


def test_branch_includes_the_calls_results_and_no_later_reply(db: Database) -> None:
    catalog = Catalog(db)
    store = SessionStore(db)
    _create(db, "src", 1)
    catalog.update("src", title="Review %_")
    calls = tuple({"id": key, "function": {"name": "lookup", "arguments": "{}"}} for key in ("a", "b"))
    store.append("src", MessageRecord("assistant", "", 2, uid="calls", tool_calls=calls))
    store.append("src", MessageRecord("tool", "one", 3, tool_call_id="a"))
    store.append("src", MessageRecord("tool", "two", 4, tool_call_id="b"))
    store.append("src", MessageRecord("assistant", "finished", 5))
    branch = catalog.branch("src", new_id="sub", through="calls", title=None, now=6)
    assert branch.title == "Review %_ #2" and branch.title_source == "derived"
    assert [row.content for row in catalog.messages("sub", before=None, limit=10)[0]] == ["hello", "", "one", "two"]
    child = catalog.branch("sub", new_id="grand", through=None, title=None, now=7)
    assert child.title == "Review %_ #3"
    assert [row.content for row in catalog.messages("src", before=None, limit=10)[0]][-1] == "finished"


def test_branch_at_displayed_boundary_before_after_and_across_in_place_compaction(db: Database) -> None:
    catalog = Catalog(db)
    store = SessionStore(db)
    _create(db, "src", 1, "original")
    store.append("src", MessageRecord("assistant", "original answer", 2, uid="early"))
    store.append("src", MessageRecord("user", "next", 3, uid="next"))
    store.append("src", MessageRecord("assistant", "second answer", 4, uid="carried"))
    store.replace_active("src", [
        MessageRecord("user", "earlier summary", 5, uid="summary", summary=True),
        MessageRecord("assistant", "shortened answer", 6, uid="carried"),
    ], "prompt", "[]")
    store.append("src", MessageRecord("user", "latest", 7))
    shown = ["original", "original answer", "next", "second answer", "latest"]
    for uid, expected in [("early", shown[:2]), ("carried", shown[:4]), (None, shown)]:
        name = "branch-" + (uid or "all")
        branch = catalog.branch("src", new_id=name, through=uid, title=None, now=8)
        assert branch.message_count == len(expected)
        assert [row.content for row in catalog.messages(name, before=None, limit=10)[0]] == expected
    with pytest.raises(KeyError):
        catalog.branch("src", new_id="bad", through="summary", title=None, now=8)
    assert catalog.get("bad") is None


def test_branch_prompt_survives_restamped_history_compaction_and_restart(tmp_path: Path) -> None:
    from contextlib import closing

    with closing(open_state(tmp_path)) as db:
        _create(db, "base", 200, "inherited question")
        catalog = Catalog(db)
        child = catalog.branch("base", new_id="fork", through=None, title=None, now=100)
        assert child.first_branch_message is None
        store = SessionStore(db)
        store.append("fork", MessageRecord("user", "private seed", 101))
        _raw(db, "UPDATE messages SET display_kind = 'hidden' WHERE content = 'private seed'")
        store.append("fork", MessageRecord("user", "summary", 102))
        _raw(db, "UPDATE messages SET _compressed_summary = 1 WHERE content = 'summary'")
        store.append("fork", MessageRecord("user", "first\n new prompt", 90))
        _raw(db, "UPDATE messages SET active = 0, compacted = 1 WHERE timestamp = 90")
        store.append("fork", MessageRecord("user", "later question", 55))
        grandchild = catalog.branch("fork", new_id="again", through=None, title="Chosen", now=300)
        assert grandchild.first_branch_message is None
        store.append("again", MessageRecord("user", "different direction", 301))
    with closing(open_state(tmp_path)) as db:
        by_id = {row.id: row for row in _page(db, 10)[0]}
        assert by_id["base"].first_branch_message is None
        assert by_id["fork"].first_branch_message == "first new prompt"
        assert by_id["again"].first_branch_message == "different direction"
        assert (by_id["again"].title, by_id["again"].title_source) == ("Chosen", "user")
        catalog = Catalog(db)
        assert catalog.get("fork") == by_id["fork"]
        _raw(db, "UPDATE messages SET compacted = 0 WHERE timestamp = 90")
        updated = catalog.get("fork")
        assert updated and updated.first_branch_message == "later question"


def test_legacy_branch_prompt_uses_creation_time_when_no_boundary_was_stored(db: Database) -> None:
    _create(db, "base", 1)
    catalog = Catalog(db)
    catalog.branch("base", new_id="legacy", through=None, title=None, now=10)
    SessionStore(db).append("legacy", MessageRecord("user", "new question", 11))
    for config in ('{"_branched_from":"base"}', '{"_branched_from":"base","_fork_after_row_id":false}'):
        _raw(db, "UPDATE sessions SET model_config = ? WHERE id = 'legacy'", (config,))
        row = catalog.get("legacy")
        assert row and row.first_branch_message == "new question"


def test_empty_branch_can_have_a_prompt_before_its_creation_time(db: Database) -> None:
    _raw(db, "INSERT INTO sessions(id,source,started_at) VALUES('blank','desktop',1)")
    catalog = Catalog(db)
    fork = catalog.branch("blank", new_id="branch", through=None, title=None, now=10)
    assert fork.first_branch_message is None and fork.message_count == 0
    config = db.read(lambda conn: conn.execute("SELECT model_config FROM sessions WHERE id = 'branch'").fetchone()[0])
    assert json.loads(config) == {"_branched_from": "blank", "_fork_after_row_id": 0}
    SessionStore(db).append("branch", MessageRecord("user", "new history", 3))
    row = catalog.get("branch")
    assert row and row.first_branch_message == "new history"
