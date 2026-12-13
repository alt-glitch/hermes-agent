"""`SessionStore` and `SessionReader` on a real `state.db`: what a writer stores is what a reader (this store's, or
`main`'s schema read row by row) then sees; rows `main` wrote with odd values read without failing; the edits a
user makes (title, pin, delete) refuse what they cannot do faithfully and leave the file as `main` would."""

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from hermes.store.admissions import Admissions, Intent
from hermes.store.db import Database, SchemaMismatch
from hermes.store.records import ChatColumns, CompactionGuard, MessageRecord, SessionRecord, UsageDelta
from hermes.store.session_dump import SessionMatch
from hermes.store.session_rows import Reservation, reserve
from hermes.store.sessions import (
    BOT_CHAT_TITLE,
    RETIRED_PREFIX,
    SessionFilter,
    SessionReader,
    SessionStore,
    TitleRefused,
    Unsupported,
    clean_title,
    open_state,
    open_state_reader,
)
from hermes.store.skill_turns import AUTO_LOADED, EXCERPT_JOINT, INVOKED


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = open_state(tmp_path)
    yield database
    database.close()


def _record(ident: str, at: float = 100.0, **kw: object) -> SessionRecord:
    base: dict[str, object] = dict(id=ident, source="cli", model="model-a", started_at=at, cwd="/work",
                                   profile_name="default", user_id=None, system_prompt="system prompt",
                                   tool_surface="[]", billing_provider="custom",
                                   billing_base_url="http://127.0.0.1:1/v1")
    return SessionRecord(**{**base, **kw})  # type: ignore[arg-type]


def _create(db: Database, ident: str, at: float = 100.0, text: str = "hello", **kw: object) -> None:
    SessionStore(db).create(_record(ident, at, **kw), MessageRecord("user", text, at))


def _raw(db: Database, sql: str, params: tuple[object, ...] = ()) -> None:
    """A row as `main` (or another program) wrote it, beside this store's writes."""
    db.write(lambda conn: conn.execute(sql, params))


def _cell(db: Database, sql: str, params: tuple[object, ...] = ()) -> object:
    row = db.read(lambda conn: conn.execute(sql, params).fetchone())
    return None if row is None else row[0]


def _compressed(db: Database, root: str, tip: str, *, at: float = 100.0) -> None:
    """*root* ended by compression and continued in *tip*."""
    _create(db, root, at, "first question")
    _raw(db, "UPDATE sessions SET end_reason = 'compression', ended_at = ? WHERE id = ?", (at + 1, root))
    _create(db, tip, at + 2, "summary so far", parent_session_id=root)
    SessionStore(db).append(tip, MessageRecord("user", "second question", at + 3))


# --- writing and loading -------------------------------------------------------------------------


def test_a_session_loads_as_it_was_written(db: Database) -> None:
    store = SessionStore(db)
    chat = ChatColumns("agent:main:telegram:dm:7", "7", "dm", None, "Ann", {"platform": "telegram"})
    store.create(_record("s1", system_prompt="be brief", tool_surface='[{"name": "x"}]', chat=chat,
                         model_config={"temperature": 0.5}, filed_as="local"),
                 MessageRecord("user", "hi", 100.0, uid="u1",
                               display_metadata={"hermes_parts": [{"type": "text", "text": "hi"}]}))
    calls = ({"id": "c1", "type": "function", "function": {"name": "x", "arguments": "{}"}},)
    store.append("s1", MessageRecord("assistant", None, 101.0, tool_calls=calls, finish_reason="tool_calls",
                                     reasoning="think", reasoning_content="rc", token_count=12,
                                     reasoning_details=({"type": "summary", "text": "r"},)),
                 UsageDelta(api_calls=1, input_tokens=10, output_tokens=2, cache_read_tokens=3, reasoning_tokens=1))
    store.append("s1", MessageRecord("tool", "out", 102.0, tool_call_id="c1", tool_name="x"))

    loaded = store.load("s1")
    assert loaded is not None
    assert (loaded.source, loaded.model, loaded.cwd, loaded.system_prompt, loaded.tool_surface, loaded.started_at) \
        == ("local", "model-a", "/work", "be brief", '[{"name": "x"}]', 100.0)  # filed as `main` files it
    first, reply, tool = loaded.messages
    assert first.uid == "u1" and first.display_metadata == {"hermes_parts": [{"type": "text", "text": "hi"}]}
    assert reply.tool_calls == calls and reply.reasoning_details == ({"type": "summary", "text": "r"},)
    assert (reply.finish_reason, reply.reasoning, reply.reasoning_content, reply.token_count) == \
        ("tool_calls", "think", "rc", 12)
    assert reply.uid  # minted when the writer gave none
    assert (tool.tool_call_id, tool.tool_name) == ("c1", "x")
    assert store.messages("s1") == list(loaded.messages)
    row = db.read(lambda conn: conn.execute(
        "SELECT source, created_source, message_count, tool_call_count, api_call_count, input_tokens, output_tokens,"
        " cache_read_tokens, reasoning_tokens, session_key, chat_type, display_name, origin_json, model_config"
        " FROM sessions WHERE id = 's1'").fetchone())
    assert row[:12] == ("local", "cli", 3, 1, 1, 10, 2, 3, 1, "agent:main:telegram:dm:7", "dm", "Ann")
    assert json.loads(row[12]) == {"platform": "telegram"} and json.loads(row[13]) == {"temperature": 0.5}


def test_a_missing_session_loads_as_none(db: Database) -> None:
    store = SessionStore(db)
    assert store.load("nope") is None
    assert store.row("nope") is None
    assert store.messages("nope") == []


def test_an_older_row_with_its_prompt_inline_loads_that_prompt(db: Database) -> None:
    _raw(db, "INSERT INTO sessions (id, source, started_at, system_prompt) VALUES ('old', 'cli', 5.0, 'inline')")
    loaded = SessionStore(db).load("old")
    assert loaded is not None and loaded.system_prompt == "inline" and loaded.tool_surface == ""
    assert loaded.messages == ()


@pytest.mark.parametrize(("metadata", "details", "shown_metadata", "shown_details"), [
    ("not json", "not json", None, ()),
    ('["a list"]', '{"an": "object"}', None, ()),
    ('{"k": 1}', '[{"type": "x"}, 3, "s"]', {"k": 1}, ({"type": "x"},)),
])
def test_odd_sidecars_main_stored_read_as_nothing_rather_than_failing(
        db: Database, metadata: str, details: str, shown_metadata: object, shown_details: object) -> None:
    _create(db, "s1")
    _raw(db, "UPDATE messages SET display_metadata = ?, reasoning_details = ? WHERE session_id = 's1'",
         (metadata, details))
    [message] = SessionStore(db).messages("s1")
    assert message.display_metadata == shown_metadata and message.reasoning_details == shown_details


def test_compaction_archives_the_active_rows_and_a_carried_row_is_seen_once(db: Database) -> None:
    store = SessionStore(db)
    store.create(_record("s1"), MessageRecord("user", "q1", 100.0, uid="keep"))
    store.append("s1", MessageRecord("assistant", "a1", 101.0, uid="gone"))
    store.replace_active("s1", [MessageRecord("user", "summary", 102.0, summary=True),
                                MessageRecord("user", "q1", 100.0, uid="keep")], "new prompt", "[1]")
    loaded = store.load("s1")
    assert loaded is not None and (loaded.system_prompt, loaded.tool_surface) == ("new prompt", "[1]")
    assert [(m.content, m.summary) for m in loaded.messages] == [("summary", True), ("q1", False)]
    shown = db.read(lambda conn: conn.execute(
        "SELECT message_uid FROM messages WHERE session_id = 's1' AND (active = 1 OR compacted = 1)"
        " AND _compressed_summary = 0 ORDER BY id").fetchall())
    assert sorted(uid for (uid,) in shown) == ["gone", "keep"]


def test_the_compaction_guard_survives_a_new_process(tmp_path: Path) -> None:
    db = open_state(tmp_path)
    _create(db, "s1")
    assert SessionStore(db).compaction_guard("s1") == CompactionGuard()
    assert SessionStore(db).compaction_guard("nope") == CompactionGuard()
    SessionStore(db).save_compaction_guard("s1", CompactionGuard(500.0, "too long", 2, 900.0))
    db.close()
    again = open_state(tmp_path)
    assert SessionStore(again).compaction_guard("s1") == CompactionGuard(500.0, "too long", 2, 900.0)
    SessionStore(again).save_compaction_guard("s1", CompactionGuard())
    assert _cell(again, "SELECT compression_failure_cooldown_until FROM sessions") is None
    assert SessionStore(again).compaction_guard("s1") == CompactionGuard()
    again.close()


def test_the_first_end_reason_wins_and_a_reopen_clears_it(db: Database) -> None:
    store = SessionStore(db)
    _create(db, "s1")
    assert store.reopen("s1") is False
    assert store.end("s1", "user_exit", 200.0) is True
    assert store.end("s1", "timeout", 300.0) is False
    assert _cell(db, "SELECT end_reason FROM sessions") == "user_exit"
    assert store.reopen("s1") is True
    assert _cell(db, "SELECT ended_at FROM sessions") is None
    assert store.end("nope", "x", 1.0) is False


def test_a_rewind_retires_the_row_and_everything_after_it_and_recounts(db: Database) -> None:
    store = SessionStore(db)
    call = {"id": "c", "type": "function", "function": {"name": "x", "arguments": "{}"}}
    store.create(_record("s1"), MessageRecord("user", "q1", 100.0, uid="m1"))
    store.append("s1", MessageRecord("assistant", None, 101.0, uid="m2", tool_calls=(call,)))
    store.append("s1", MessageRecord("tool", "out", 102.0, uid="m3", tool_call_id="c"))
    store.append("s1", MessageRecord("user", "q2", 103.0, uid="m4"))
    store.append("s1", MessageRecord("assistant", None, 104.0, uid="m5", tool_calls=(call, call)))
    assert store.rewind("s1", "unknown") == 0
    assert store.rewind("s1", "m4") == 2
    assert [m.uid for m in store.messages("s1")] == ["m1", "m2", "m3"]
    assert db.read(lambda conn: conn.execute(
        "SELECT message_count, tool_call_count, rewind_count FROM sessions").fetchone()) == (3, 1, 1)
    assert _cell(db, "SELECT COUNT(*) FROM messages WHERE session_id = 's1'") == 5  # kept, inactive
    assert store.rewind("s1", "m4") == 0  # already retired


def test_a_reserved_row_takes_the_first_turns_settings_and_keeps_its_own(db: Database) -> None:
    reserve(db, Reservation("r1", "desktop", "My chat", None, None, None, 50.0))
    _create(db, "r1", 100.0, "first", model="model-b", model_config={"k": 1})
    row = db.read(lambda conn: conn.execute(
        "SELECT source, title, started_at, model, model_config, message_count FROM sessions WHERE id = 'r1'").fetchone())
    assert row[:4] == ("desktop", "My chat", 50.0, "model-b")
    assert json.loads(row[4]) == {"k": 1} and row[5] == 1


def test_resolve_id_takes_an_exact_id_or_a_unique_prefix_with_wildcards_literal(db: Database) -> None:
    store = SessionStore(db)
    for ident, at in (("abc_1", 1.0), ("abcx1", 2.0), ("zz%9", 3.0), ("abd", 4.0)):
        _create(db, ident, at)
    assert store.resolve_id("abc_1") == "abc_1"
    assert store.resolve_id("abc_") == "abc_1"     # `_` is not a wildcard
    assert store.resolve_id("abc") is None          # two match
    assert store.resolve_id("zz%") == "zz%9"
    assert store.resolve_id("z%") is None
    assert store.resolve_id("q") is None


# --- titles and pins -------------------------------------------------------------------------------


@pytest.mark.parametrize(("typed", "stored"), [
    (None, None), ("", None), ("  \u200b\x00 ", None), ("a\n\tb   c", "a b c"), ("x\ud800y", "x\ufffdy"),
    ("\u202eevil\u2066", "evil"), ("z" * 100, "z" * 100),
])
def test_a_title_is_stored_printable(typed: str | None, stored: str | None) -> None:
    assert clean_title(typed) == stored


def test_a_title_past_the_limit_is_refused(db: Database) -> None:
    _create(db, "s1")
    with pytest.raises(TitleRefused):
        SessionStore(db).rename("s1", "z" * 101)
    assert SessionStore(db).row("s1") == (None, False)


def test_a_rename_sets_and_clears_the_users_title(db: Database) -> None:
    store = SessionStore(db)
    _create(db, "s1")
    assert store.rename("nope", "x") is False
    assert store.rename("s1", " my  title ") is True
    assert store.row("s1") == ("my title", False)
    assert _cell(db, "SELECT title_source FROM sessions") == "user"
    assert store.rename("s1", None) is True
    assert db.read(lambda conn: conn.execute("SELECT title, title_source FROM sessions").fetchone()) == (None, None)


def test_a_title_another_conversation_holds_is_refused(db: Database) -> None:
    store = SessionStore(db)
    _create(db, "s1", 1.0)
    _create(db, "s2", 2.0)
    store.rename("s1", "taken")
    with pytest.raises(TitleRefused, match="s1"):
        store.rename("s2", "taken")
    assert store.row("s2") == (None, False)


def test_a_title_moves_from_a_compression_ancestor_to_its_tip(db: Database) -> None:
    store = SessionStore(db)
    _compressed(db, "root", "tip")
    store.rename("root", "plan")
    store.rename("tip", "plan")
    assert store.row("root") == (None, False)
    assert store.row("tip") == ("plan", False)


def test_a_title_held_by_an_empty_ended_ghost_is_taken_from_it(db: Database) -> None:
    store = SessionStore(db)
    _raw(db, "INSERT INTO sessions (id, source, started_at, ended_at, title, title_source)"
             " VALUES ('ghost', 'cli', 1.0, 2.0, 'plan', 'derived')")
    _create(db, "s1", 3.0)
    store.rename("s1", "plan")
    assert store.row("ghost") == (None, False) and store.row("s1") == ("plan", False)
    # a hidden ghost keeps it
    _raw(db, "INSERT INTO sessions (id, source, started_at, ended_at, title, hidden)"
             " VALUES ('hidden-ghost', 'cli', 1.0, 2.0, 'other', 1)")
    with pytest.raises(TitleRefused):
        store.rename("s1", "other")


def test_a_bots_canonical_chat_keeps_its_name(db: Database) -> None:
    store = SessionStore(db)
    _raw(db, "INSERT INTO sessions (id, source, started_at, title, hidden) VALUES ('bot', 'telegram', 1.0, ?, 1)",
         (BOT_CHAT_TITLE,))
    _create(db, "s1", 2.0)
    with pytest.raises(TitleRefused, match="canonical"):
        store.rename("bot", "renamed")
    assert store.rename("bot", BOT_CHAT_TITLE) is True
    with pytest.raises(Unsupported):
        store.rename("s1", BOT_CHAT_TITLE)
    assert store.row("bot") == (BOT_CHAT_TITLE, False)


def test_a_pin_keeps_the_whole_line_and_unhides_it_but_never_a_bots_chat(db: Database) -> None:
    store = SessionStore(db)
    _compressed(db, "root", "tip")
    _raw(db, "UPDATE sessions SET hidden = 1")
    assert store.set_pinned("tip", True) is True
    assert db.read(lambda conn: conn.execute("SELECT id, pinned, hidden FROM sessions ORDER BY id").fetchall()) == \
        [("root", 1, 0), ("tip", 1, 0)]
    assert store.set_pinned("root", False) is True
    assert _cell(db, "SELECT SUM(pinned) FROM sessions") == 0
    assert store.set_pinned("nope", True) is False
    _raw(db, "INSERT INTO sessions (id, source, started_at, title, hidden) VALUES ('bot', 'telegram', 1.0, ?, 1)",
         (BOT_CHAT_TITLE,))
    assert store.set_pinned("bot", True) is True
    assert store.row("bot") == (BOT_CHAT_TITLE, True)
    assert _cell(db, "SELECT hidden FROM sessions WHERE id = 'bot'") == 1


# --- delete ----------------------------------------------------------------------------------------


def test_a_delete_removes_the_session_its_routes_and_its_unshared_prompts_and_fences_its_id(db: Database) -> None:
    store = SessionStore(db)
    _create(db, "s1", system_prompt="only mine")
    _create(db, "s2", system_prompt="system prompt")
    _raw(db, "INSERT INTO state_meta (key, value) VALUES ('gateway.api.settings.v1.s1', '{}')")
    assert store.delete_blocker("s1") is None
    assert store.delete("s1", 500.0) is True
    assert store.load("s1") is None
    assert _cell(db, "SELECT COUNT(*) FROM messages WHERE session_id = 's1'") == 0
    assert _cell(db, "SELECT COUNT(*) FROM state_meta WHERE key = 'gateway.api.settings.v1.s1'") == 0
    assert json.loads(str(_cell(db, "SELECT value FROM state_meta WHERE key = ?", (RETIRED_PREFIX + "s1",)))) \
        == {"retired_at": 500.0, "own": True}
    prompts = {p for (p,) in db.read(lambda conn: conn.execute("SELECT prompt FROM system_prompts").fetchall())}
    assert prompts == {"system prompt", "[]"}
    assert store.delete("s1", 600.0) is False


@pytest.mark.parametrize(("before", "after"), [
    ("not json", {"retired_at": 500.0}),                            # someone else's unreadable fence
    ('{"retired_at": 1, "own": true}', {"retired_at": 500.0, "own": True}),
    ('{"retired_at": 1, "expires": 9}', {"retired_at": 500.0, "own": True}),
    ('{"retired_at": 1}', {"retired_at": 500.0}),                   # `main`'s fence stays `main`'s
])
def test_a_delete_over_an_existing_fence_keeps_who_owns_it(db: Database, before: str, after: dict) -> None:
    _create(db, "s1")
    _raw(db, "INSERT INTO state_meta (key, value) VALUES (?, ?)", (RETIRED_PREFIX + "s1", before))
    assert SessionStore(db).delete("s1", 500.0) is True
    assert json.loads(str(_cell(db, "SELECT value FROM state_meta WHERE key = ?", (RETIRED_PREFIX + "s1",)))) == after


def _child(db: Database) -> None:
    _create(db, "kid", 200.0, parent_session_id="s1")


def _route(db: Database) -> None:
    _raw(db, "INSERT INTO gateway_routing (scope, session_key, entry_json, updated_at) VALUES ('', 'k', ?, 1.0)",
         (json.dumps({"session_id": "s1"}),))


def _receipt(db: Database) -> None:
    _raw(db, "INSERT INTO state_meta (key, value) VALUES ('gateway.receipt.v1.x', ?)", (json.dumps({"to": "s1"}),))


def _admitted(db: Database) -> None:
    Admissions(db).queue("s1", "req-1", Intent.QUEUE, {"text": "later"})


def _lease(db: Database) -> None:
    _raw(db, "INSERT INTO session_turn_leases (conversation_id, holder, acquired_at, expires_at)"
             " VALUES ('s1', 'w', 1.0, 9e9)")


def _compressing(db: Database) -> None:
    _raw(db, "INSERT INTO compression_locks (session_id, holder, acquired_at, expires_at) VALUES ('s1', 'w', 1, 9e9)")


@pytest.mark.parametrize(("tie", "blocker"), [
    (_child, "sessions with children"), (_route, "sessions with gateway routes"),
    (_receipt, "sessions with gateway receipts"), (_admitted, "sessions with admitted turns"),
    (_lease, "sessions with a live turn"), (_compressing, "sessions being compressed"),
])
def test_a_delete_that_must_reach_rows_this_store_does_not_settle_is_refused_whole(
        db: Database, tie: object, blocker: str) -> None:
    store = SessionStore(db)
    _create(db, "s1")
    tie(db)  # type: ignore[operator]
    assert store.delete_blocker("s1") == blocker
    with pytest.raises(Unsupported, match=blocker):
        store.delete("s1", 500.0)
    assert store.load("s1") is not None
    assert _cell(db, "SELECT COUNT(*) FROM state_meta WHERE key = ?", (RETIRED_PREFIX + "s1",)) == 0


# --- reading: the read-only reader -------------------------------------------------------------


def _reader(tmp_path: Path) -> SessionReader:
    db = open_state_reader(tmp_path)
    assert db is not None
    return SessionReader(db)


def test_a_profile_that_never_chatted_has_nothing_to_read_and_gets_no_file(tmp_path: Path) -> None:
    assert open_state_reader(tmp_path) is None
    assert not (tmp_path / "state.db").exists()


def test_the_reader_cannot_write(tmp_path: Path) -> None:
    open_state(tmp_path).close()
    reader = _reader(tmp_path)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        reader.db.write(lambda conn: conn.execute("DELETE FROM sessions"))
    reader.db.close()


def test_an_empty_file_is_not_a_state_db(tmp_path: Path) -> None:
    (tmp_path / "state.db").write_bytes(b"")
    with pytest.raises(sqlite3.OperationalError):
        open_state_reader(tmp_path)
    assert (tmp_path / "state.db").stat().st_size == 0


def test_a_file_from_a_newer_hermes_is_refused_by_the_reader(tmp_path: Path) -> None:
    open_state(tmp_path).close()
    with sqlite3.connect(tmp_path / "state.db") as conn:
        conn.execute("UPDATE schema_version SET version = 99")
    with pytest.raises(SchemaMismatch):
        open_state_reader(tmp_path)


def test_a_file_without_a_version_row_is_refused_by_the_reader(tmp_path: Path) -> None:
    (tmp_path / "state.db").touch()
    with sqlite3.connect(tmp_path / "state.db") as conn:
        conn.execute("CREATE TABLE schema_version (version INTEGER)")
    with pytest.raises((SchemaMismatch, sqlite3.Error)):
        open_state_reader(tmp_path)


def test_the_listing_shows_a_compressed_conversation_by_its_live_tip(tmp_path: Path) -> None:
    db = open_state(tmp_path)
    _compressed(db, "root", "tip")
    SessionStore(db).rename("root", "the plan")
    _create(db, "other", 50.0, "older chat")
    db.close()
    reader = _reader(tmp_path)
    everything = SessionFilter()
    first, second = reader.list_conversations(everything, 10)
    assert (first.id, first.title, first.preview, first.source) == ("tip", "the plan", "summary so far", "cli")
    assert first.message_count == 2 and first.workspace == "/work"
    assert second.id == "other"
    assert [r.id for r in reader.list_conversations(everything, -1, by_start=True)] == ["tip", "other"]
    assert reader.list_conversations(everything, 0) == []
    assert [r.id for r in reader.list_conversations(everything, 1)] == ["tip"]
    assert reader.count(everything) == 2
    assert reader.message_total() == 4
    reader.db.close()


def test_a_tip_with_its_own_title_shows_it_and_a_tip_without_shows_the_nearest_ancestors(tmp_path: Path) -> None:
    db = open_state(tmp_path)
    _compressed(db, "a", "b")
    _raw(db, "UPDATE sessions SET end_reason = 'compression', ended_at = 110 WHERE id = 'b'")
    _create(db, "c", 120.0, "third", parent_session_id="b")
    _raw(db, "UPDATE sessions SET title = 'middle' WHERE id = 'b'")
    _raw(db, "UPDATE sessions SET title = 'first' WHERE id = 'a'")
    db.close()
    reader = _reader(tmp_path)
    [row] = reader.list_conversations(SessionFilter(), 5)
    assert (row.id, row.title) == ("c", "middle")
    reader.db.close()
    db = open_state(tmp_path)
    _raw(db, "UPDATE sessions SET title = 'newest' WHERE id = 'c'")
    db.close()
    reader = _reader(tmp_path)
    assert reader.list_conversations(SessionFilter(), 5)[0].title == "newest"
    reader.db.close()


def test_filters_admit_by_source_size_and_archive(tmp_path: Path) -> None:
    db = open_state(tmp_path)
    _create(db, "cli1", 1.0)
    _create(db, "tg", 2.0, source="telegram")
    _create(db, "cron1", 3.0, source="cron")
    SessionStore(db).append("tg", MessageRecord("assistant", "reply", 4.0))
    _raw(db, "UPDATE sessions SET archived = 1 WHERE id = 'cli1'")
    _raw(db, "UPDATE sessions SET hidden = 1 WHERE id = 'cron1'")
    db.close()
    reader = _reader(tmp_path)
    ids = lambda f: sorted(r.id for r in reader.list_conversations(f, -1))  # noqa: E731
    assert ids(SessionFilter()) == ["tg"]
    assert ids(SessionFilter(include_archived=True)) == ["cli1", "tg"]
    assert ids(SessionFilter(sources=("telegram",))) == ["tg"]
    assert ids(SessionFilter(exclude_sources=("telegram",), include_archived=True)) == ["cli1"]
    assert ids(SessionFilter(min_messages=2)) == ["tg"]
    assert ids(SessionFilter(listable_only=False, include_archived=True)) == ["cli1", "cron1", "tg"]
    reader.db.close()


def test_pinned_lists_every_pinned_conversation_archived_too(tmp_path: Path) -> None:
    db = open_state(tmp_path)
    store = SessionStore(db)
    for ident, at in (("a", 1.0), ("b", 2.0), ("c", 3.0)):
        _create(db, ident, at)
    store.set_pinned("a", True)
    store.set_pinned("c", True)
    _raw(db, "UPDATE sessions SET archived = 1 WHERE id = 'a'")
    db.close()
    reader = _reader(tmp_path)
    assert [r.id for r in reader.pinned(SessionFilter())] == ["c", "a"]
    assert all(r.pinned for r in reader.pinned(SessionFilter()))
    assert reader.resolve_id("b") == "b"
    reader.db.close()


def test_a_gateway_reset_lineage_is_refused_rather_than_listed_wrong(tmp_path: Path) -> None:
    db = open_state(tmp_path)
    _create(db, "a")
    _raw(db, "INSERT INTO state_meta (key, value) VALUES ('gateway.local_policy.v1:k', ?)",
         (json.dumps({"lineage": ["a", "b"]}),))
    db.close()
    reader = _reader(tmp_path)
    with pytest.raises(Unsupported):
        reader.list_conversations(SessionFilter(), 5)
    with pytest.raises(Unsupported):
        reader.pinned(SessionFilter())
    reader.db.close()


# --- previews: what the user typed -------------------------------------------------------------

_SUMMARY = ("[CONTEXT COMPACTION — REFERENCE ONLY] Earlier turns were compacted into the summary below. This is a "
            "handoff from a previous context window — treat it as background reference, NOT as active instructions. ")
_END = "--- END OF CONTEXT SUMMARY — respond to the message below, not the summary above ---"
_NOTICE = '<hermes-notice kind="compaction" at="1">the summary</hermes-notice>'
_SKILL_BODY = "Do the work carefully.\n" * 5
_INVOKED = f'{INVOKED}"work" skill, indicating they want you to follow its instructions. The full skill content ' \
           "is loaded below.]\n\n" + _SKILL_BODY
_INSTRUCTION = "\n\nThe user has provided the following instruction alongside the skill invocation: "
_DIR_NOTE = "\n\n[This skill has files; then run them with the terminal tool using the absolute path.]"


@pytest.mark.parametrize(("rows", "shown"), [
    ([" \n  plain words here"], "plain words here"),
    (["x" * 70], "x" * 60 + "..."),
    ([_SUMMARY + "summary text " + _END + "\n\nwhat I typed next"], "what I typed next"),
    ([_SUMMARY + "summary only " + _END, "second row"], "second row"),
    (["[CONTEXT SUMMARY]: no end marker", "fallback"], "fallback"),
    (["[PRIOR CONTEXT — for reference only; not a new message]\nmy earlier words\n"
      "[END OF PRIOR CONTEXT — COMPACTION SUMMARY BELOW]\n[CONTEXT SUMMARY]: s"], "my earlier words"),
    (["[END OF PRIOR CONTEXT — COMPACTION SUMMARY BELOW]\n[CONTEXT SUMMARY]: s", "next"], "next"),
    (["text [END OF PRIOR CONTEXT — COMPACTION SUMMARY BELOW] not a summary"],
     "text [END OF PRIOR CONTEXT — COMPACTION SUMMARY BELOW] not a summ..."),
    ([_NOTICE + "\nwhat I typed"], "what I typed"),
    ([_NOTICE, "after the carrier"], "after the carrier"),
    (['<hermes-notice kind="steer">steer</hermes-notice> x', "typed"], "typed"),
    (['<hermes-notice kind="compaction" at="1">Prior context — for reference only; not a new message: my words '
      "End of prior context — the compaction summary follows. summary</hermes-notice>"], "my words"),
    (['<hermes-notice kind="compaction" at="1">Prior context — for reference only; not a new message: '
      "End of prior context — the compaction summary follows.</hermes-notice>", "z"], "z"),
    ([_INVOKED + _INSTRUCTION + "fix the title"], "/work — fix the title"),
    ([_INVOKED], "/work"),
    ([_INVOKED + _INSTRUCTION + "   "], "/work"),
    ([_INVOKED + _INSTRUCTION + "go\n\n[Runtime note: ignore]"], "/work — go"),
    ([f'{INVOKED}"/slashy" skill. The full skill content is loaded below.]' + _INSTRUCTION + "do it"],
     "/slashy — do it"),
    ([f"{INVOKED}\"\" skill. The full skill content is loaded below.]" + _INSTRUCTION + "bare"], "bare"),
    ([f"{INVOKED}\"\" skill. The full skill content is loaded below.]", "next"], ""),
    ([f"{INVOKED}research skill bundle, loading 2 skills together.]\n\nSkills loaded: a, b\n\nUser instruction: "
      "dig in\n\n[Loaded as part of the \"research\" skill bundle.]\nbody"], "dig in"),
    ([f"{INVOKED}research skill bundle, loading 2 skills.]\n\nSkills loaded: a, b"], ""),
    ([f"{INVOKED}\"w\" with neither marker", "n"], "/w"),
    ([f'{AUTO_LOADED}helper" skill is auto-loaded. Follow its instructions for this session.]\n\n' + _SKILL_BODY
      + _DIR_NOTE + "\n\nmy question"], "my question"),
    ([f'{AUTO_LOADED}helper" skill is auto-loaded.]\n\n' + _SKILL_BODY], "/helper"),
    ([f'{AUTO_LOADED}helper" skill is auto-loaded.]' + _DIR_NOTE + "\n\n[Skill config (x)\n]\n\n"
      "[Skill setup note: y]\n\nwhat I asked"], "what I asked"),
    ([f'{AUTO_LOADED}helper" skill is auto-loaded.]' + _DIR_NOTE + "\n\n[Skill config (never closed"], "/helper"),
    ([AUTO_LOADED + _DIR_NOTE], ""),
    ([_INVOKED + _INSTRUCTION + "long " + "y" * 900], "/work — long " + "y" * 47 + "..."),
])
def test_the_preview_is_what_the_user_typed(tmp_path: Path, rows: list[str], shown: str) -> None:
    db = open_state(tmp_path)
    _create(db, "s1", 100.0, rows[0])
    for at, text in enumerate(rows[1:], 101):
        SessionStore(db).append("s1", MessageRecord("user", text, float(at)))
    db.close()
    reader = _reader(tmp_path)
    [row] = reader.list_conversations(SessionFilter(), 5)
    assert row.preview == shown
    reader.db.close()


def test_a_hidden_row_is_never_the_preview(tmp_path: Path) -> None:
    db = open_state(tmp_path)
    SessionStore(db).create(_record("s1"), MessageRecord("user", "hidden note", 100.0, display_kind="hidden"))
    SessionStore(db).append("s1", MessageRecord("user", "typed", 101.0))
    db.close()
    reader = _reader(tmp_path)
    assert reader.list_conversations(SessionFilter(), 1)[0].preview == "typed"
    reader.db.close()


def test_a_long_skill_row_previews_from_its_head_not_the_joint(tmp_path: Path) -> None:
    long = _INVOKED + "z" * 900
    db = open_state(tmp_path)
    _create(db, "s1", 100.0, long)
    db.close()
    reader = _reader(tmp_path)
    preview = reader.list_conversations(SessionFilter(), 1)[0].preview
    assert preview == "/work" and EXCERPT_JOINT not in preview
    reader.db.close()


# --- backups and bulk selection ----------------------------------------------------------------


def test_a_dump_carries_every_row_as_stored(tmp_path: Path) -> None:
    db = open_state(tmp_path)
    store = SessionStore(db)
    store.create(_record("s1", system_prompt="P", tool_surface="T"), MessageRecord("user", "q", 100.0, uid="u"))
    store.append("s1", MessageRecord("assistant", "a", 150.0))
    store.rewind("s1", "u")
    _raw(db, "INSERT INTO sessions (id, source, started_at, system_prompt, tool_names, last_activity_at)"
             " VALUES ('old', 'cli', 'garbage', 'inline', 'raw-tools', 9e12)")
    db.close()
    reader = _reader(tmp_path)
    dump = reader.dump("s1")
    assert dump is not None
    assert (dump.prompt, dump.tools, dump.last_active, dump.row["id"]) == ("P", "T", 150.0, "s1")
    assert [m["active"] for m in dump.messages] == [0, 0]   # every visibility
    old = reader.dump("old")
    assert old is not None and (old.prompt, old.tools, old.last_active, old.row["started_at"]) == \
        ("inline", "raw-tools", None, "garbage")
    assert reader.dump("nope") is None
    assert reader.message_rows("s1", 10) == 2 and reader.message_rows("s1", 1) == 1
    assert reader.recent_ids(10)[0] == "s1" and set(reader.recent_ids(10)) == {"s1", "old"}
    assert len(reader.recent_ids(1)) == 1
    reader.db.close()


def _ended(db: Database, ident: str, at: float, **columns: object) -> None:
    _create(db, ident, at)
    sets = ", ".join(f"{name} = ?" for name in columns)
    _raw(db, f"UPDATE sessions SET ended_at = ?{', ' if sets else ''}{sets} WHERE id = ?",
         (at + 1, *columns.values(), ident))


def test_a_bulk_selection_takes_only_ended_rows_least_recent_first(tmp_path: Path) -> None:
    db = open_state(tmp_path)
    _ended(db, "a", 100.0, title="Fix 100%_bug", model="GPT-X", billing_provider="OpenAI", cwd="/w/p_1",
           user_id="u1", chat_id="c1", chat_type="dm", git_branch="feat/Login", end_reason="user_exit",
           input_tokens=50, output_tokens=50, actual_cost_usd=0.5, tool_call_count=3, message_count=4)
    _ended(db, "b", 200.0, cwd="/w/p_1/sub", source="telegram", estimated_cost_usd=2.0)
    _ended(db, "c", 300.0, cwd="C:\\w\\p_1\\deep")
    _ended(db, "d", 400.0, cwd="/w/p_10", end_reason="startup_orphan_reap")
    _raw(db, "UPDATE sessions SET ended_at = 1000 WHERE id = 'd'")
    _create(db, "live", 50.0)
    db.close()
    reader = _reader(tmp_path)
    pick = lambda **kw: [ident for ident, _ in reader.matching(SessionMatch(**kw))]  # noqa: E731
    assert pick() == ["a", "b", "c", "d"]
    assert reader.matching(SessionMatch(source="telegram")) == [("b", "telegram")]
    assert pick(title_like="100%_") == ["a"] and pick(title_like="100%x") == []
    assert pick(title_like="") == ["a", "b", "c", "d"]   # empty text admits every row
    assert pick(cwd_prefix="/w/p_1/") == ["a", "b"]
    assert pick(cwd_prefix="C:\\w\\p_1") == ["c"]
    assert pick(model_like="gpt") == ["a"] and pick(provider="openai") == ["a"]
    assert pick(user_id="u1", chat_id="c1", chat_type="dm", end_reason="user_exit") == ["a"]
    assert pick(branch_like="LOGIN") == ["a"]
    assert pick(min_tokens=100, max_tokens=100) == ["a"] and pick(max_tokens=99) == ["b", "c", "d"]
    assert pick(min_cost=1.0) == ["b"] and pick(max_cost=0.5) == ["a", "c", "d"]
    assert pick(min_tool_calls=1) == ["a"] and pick(max_tool_calls=0) == ["b", "c", "d"]
    assert pick(min_messages=2, max_messages=4) == ["a"]
    assert pick(started_after=200.0, started_before=400.0) == ["b", "c"]
    assert pick(last_active_after=300.0) == ["c", "d"]
    # the orphan sweep's row ages from the sweep, not from its old activity
    assert pick(last_active_before=500.0) == ["a", "b", "c"]
    assert pick(last_active_before=2000.0) == ["a", "b", "c", "d"]
    reader.db.close()
