"""A profile's identity in `state.db` (`hermes.store.identity`), as `hermes profile rename` and
`hermes profile delete` move and settle it: real files, rows written as `main`'s gateway writes them.

- A rename moves every shape of the identity (owner tags, the `agent:<name>:` key namespace, a stored
  origin's `profile`, routing entries, session receipts and the frozen credential reference of the
  renamed home's own receipts) and nothing of another profile; a repeat moves nothing more.
- A rename onto a name that already holds the same route or topic row is refused before any write.
- Tables the gateway creates lazily, and their older shapes, are moved where present and skipped where not.
- A cell another program wrote as garbage, as non-UTF-8 bytes or with a lone surrogate never stops the move.
- A delete removes routing, heartbeats and topic rows, abandons pending deliveries, keeps sessions.
"""

import json
import sqlite3
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes.store import IdentityCollision, SchemaMismatch, open_existing_state, purge_profile, rekey_profile
from hermes.store.identity import API_BINDING_PREFIX, CONFIG_REFERENCE_PREFIX, POLICY_PREFIX
from hermes.store.sessions import open_state

OBLIGATIONS = """CREATE TABLE delivery_obligations (
    obligation_id TEXT PRIMARY KEY, session_key TEXT NOT NULL, platform TEXT NOT NULL, chat_id TEXT NOT NULL,
    thread_id TEXT, content TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL, updated_at REAL NOT NULL, owner_pid INTEGER, owner_started_at INTEGER,
    last_error TEXT{extra})"""
TOPIC_MODE = """CREATE TABLE telegram_dm_topic_mode (
    {extra}chat_id TEXT NOT NULL, user_id TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
    activated_at REAL NOT NULL, updated_at REAL NOT NULL)"""
TOPIC_BINDINGS = """CREATE TABLE telegram_dm_topic_bindings (
    {extra}chat_id TEXT NOT NULL, thread_id TEXT NOT NULL, user_id TEXT NOT NULL, session_key TEXT NOT NULL,
    session_id TEXT NOT NULL, managed_mode TEXT NOT NULL DEFAULT 'auto', linked_at REAL NOT NULL,
    updated_at REAL NOT NULL)"""


def _sql(path: Path, *statements: tuple[str, tuple] | str) -> None:
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        for statement in statements:
            sql, args = (statement, ()) if isinstance(statement, str) else statement
            conn.execute(sql, args)
    finally:
        conn.close()


def _rows(path: Path, sql: str, args: tuple = ()) -> list[tuple]:
    conn = sqlite3.connect(path)
    conn.text_factory = bytes
    try:
        return [tuple(c.decode("utf-8", "surrogateescape") if isinstance(c, bytes) else c for c in r)
                for r in conn.execute(sql, args)]
    finally:
        conn.close()


def _lazy_tables(path: Path, *, current: bool = True) -> None:
    """The gateway's lazily created tables: *current* shapes, or the ones from before their owner columns
    (an open of the file would add the missing `delivery_obligations` column: an older gateway changed it since)."""
    _sql(path, "DROP TABLE delivery_obligations", OBLIGATIONS.format(extra=", adapter_profile TEXT" if current else ""),
         TOPIC_MODE.format(extra="profile_name TEXT NOT NULL DEFAULT 'default', " if current else ""),
         TOPIC_BINDINGS.format(extra="profile_name TEXT NOT NULL DEFAULT 'default', " if current else ""))


def _session(path: Path, sid: str, profile: str, key: str | None, origin: object = None) -> None:
    raw = origin if isinstance(origin, (str, bytes)) or origin is None else json.dumps(origin)
    _sql(path, ("INSERT INTO sessions (id, source, started_at, profile_name, session_key, origin_json) "
                "VALUES (?, 'telegram', 1.0, ?, ?, ?)", (sid, profile, key, raw)))


def _route(path: Path, scope: str, key: str, entry: object) -> None:
    raw = entry if isinstance(entry, (str, bytes)) else json.dumps(entry)
    _sql(path, ("INSERT INTO gateway_routing (scope, session_key, entry_json, updated_at) VALUES (?, ?, ?, 1.0)",
                (scope, key, raw)))


def _meta(path: Path, key: str, value: object) -> None:
    raw = value if isinstance(value, (str, bytes)) or value is None else json.dumps(value)
    _sql(path, ("INSERT INTO state_meta (key, value) VALUES (?, ?)", (key, raw)))


def _reference(home: str, profile: str) -> str:
    return CONFIG_REFERENCE_PREFIX + json.dumps({"home": home, "profile": profile, "fingerprint": "f1"}, sort_keys=True)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """A renamed profile's home (`<profiles>/new`) with its `state.db`."""
    at = tmp_path / "profiles" / "new"
    at.mkdir(parents=True)
    open_state(at).close()
    return at


def test_a_rename_moves_every_shape_of_the_identity_and_nothing_else(home: Path) -> None:
    path, old_home = home / "state.db", str(home.with_name("old"))
    _lazy_tables(path)
    _session(path, "mine", "old", "agent:old:telegram:dm:1", {"platform": "telegram", "profile": "old"})
    _session(path, "theirs", "keep", "agent:keep:telegram:dm:2", {"platform": "telegram", "profile": "keep"})
    _session(path, "odd", "keep", None, "not json")
    _sql(path, "INSERT INTO gateway_heartbeats VALUES ('b1', 1, 1.0, 1.0, 'old', 'h')",
         "INSERT INTO gateway_heartbeats VALUES ('b2', 2, 1.0, 1.0, 'keep', 'h')",
         "INSERT INTO delivery_obligations (obligation_id, session_key, platform, chat_id, content, state, created_at,"
         " updated_at, adapter_profile)"
         " VALUES ('o1', 'agent:old:telegram:dm:1', 't', '1', 'hi', 'pending', 1, 1, 'old')",
         "INSERT INTO telegram_dm_topic_mode VALUES ('old', '1', 'u', 1, 1.0, 1.0)",
         "INSERT INTO telegram_dm_topic_bindings VALUES ('old', '1', '9', 'u', 'agent:old:telegram:dm:1', 'mine', "
         "'auto', 1.0, 1.0)")
    entry = {"session_id": "mine", "session_key": "agent:old:telegram:dm:1", "origin": {"profile": "old"}}
    _route(path, "/s", "agent:old:telegram:dm:1", entry)
    _route(path, "/s", "agent:old:telegram:dm:3", "{garbage")
    _route(path, "/s", "agent:keep:telegram:dm:2", {"session_id": "theirs", "origin": {"profile": "keep"}})
    receipt = {"route": "agent:old:telegram:dm:1", "entry": dict(entry), "policy": {
        "config_secret_ref": _reference(old_home, old_home)}}
    _meta(path, API_BINDING_PREFIX + "a", dict(receipt))
    _meta(path, POLICY_PREFIX + "p", receipt)
    _meta(path, POLICY_PREFIX + "elsewhere", {"policy": {"config_secret_ref": _reference("/other", "/other")}})
    _meta(path, POLICY_PREFIX + "unread", {"policy": {"config_secret_ref": CONFIG_REFERENCE_PREFIX + "[1"}})
    _meta(path, POLICY_PREFIX + "plain", {"policy": {"config_secret_ref": "env:KEY"}})
    _meta(path, POLICY_PREFIX + "number", 7)

    db = open_existing_state(home)
    assert db is not None
    try:
        rekey_profile(db, "old", "new", home=home)
    finally:
        db.close()

    assert _rows(path, "SELECT id, profile_name, session_key, origin_json FROM sessions ORDER BY id") == [
        ("mine", "new", "agent:new:telegram:dm:1", json.dumps({"platform": "telegram", "profile": "new"})),
        ("odd", "keep", None, "not json"),
        ("theirs", "keep", "agent:keep:telegram:dm:2", json.dumps({"platform": "telegram", "profile": "keep"}))]
    heartbeats = _rows(path, "SELECT backend_id, profile FROM gateway_heartbeats ORDER BY 1")
    assert heartbeats == [("b1", "new"), ("b2", "keep")]
    assert _rows(path, "SELECT session_key, adapter_profile FROM delivery_obligations") == [
        ("agent:new:telegram:dm:1", "new")]
    assert _rows(path, "SELECT profile_name FROM telegram_dm_topic_mode") == [("new",)]
    assert _rows(path, "SELECT profile_name, session_key FROM telegram_dm_topic_bindings") == [
        ("new", "agent:new:telegram:dm:1")]
    routes = dict(_rows(path, "SELECT session_key, entry_json FROM gateway_routing"))
    assert json.loads(routes["agent:new:telegram:dm:1"]) == {
        "session_id": "mine", "session_key": "agent:new:telegram:dm:1", "origin": {"profile": "new"}}
    assert routes["agent:new:telegram:dm:3"] == "{garbage"   # moved under the new key, its text kept
    assert json.loads(routes["agent:keep:telegram:dm:2"])["origin"] == {"profile": "keep"}
    meta = {k: v for k, v in _rows(path, "SELECT key, value FROM state_meta")}
    binding, policy = json.loads(meta[API_BINDING_PREFIX + "a"]), json.loads(meta[POLICY_PREFIX + "p"])
    assert binding["route"] == policy["route"] == "agent:new:telegram:dm:1"
    assert binding["entry"]["session_key"] == policy["entry"]["session_key"] == "agent:new:telegram:dm:1"
    assert binding["entry"]["origin"] == {"profile": "new"}
    assert binding["policy"]["config_secret_ref"] == _reference(old_home, old_home)  # bindings carry no credential
    assert policy["policy"]["config_secret_ref"] == _reference(str(home), str(home))
    elsewhere = json.loads(meta[POLICY_PREFIX + "elsewhere"])
    assert elsewhere["policy"]["config_secret_ref"] == _reference("/other", "/other")
    assert json.loads(meta[POLICY_PREFIX + "unread"])["policy"]["config_secret_ref"] == CONFIG_REFERENCE_PREFIX + "[1"
    assert meta[POLICY_PREFIX + "number"] == "7"


def test_a_rename_from_another_home_keeps_the_frozen_credential_reference(tmp_path: Path) -> None:
    """Only the renamed profile's own file (its home named the new name) rebinds a reference."""
    home = tmp_path / "launch"
    home.mkdir()
    open_state(home).close()
    old_home = str(tmp_path / "old")
    _meta(home / "state.db", POLICY_PREFIX + "p", {"route": "agent:old:x", "policy": {
        "config_secret_ref": _reference(old_home, old_home)}})
    db = open_state(home)
    try:
        rekey_profile(db, "old", "new", home=home)
    finally:
        db.close()
    receipt = json.loads(_rows(home / "state.db", "SELECT value FROM state_meta WHERE key = ?",
                               (POLICY_PREFIX + "p",))[0][0])
    assert receipt == {"route": "agent:new:x", "policy": {"config_secret_ref": _reference(old_home, old_home)}}


def test_a_repeat_or_an_empty_rename_writes_nothing(home: Path) -> None:
    path = home / "state.db"
    _session(path, "mine", "old", "agent:old:cli:1", {"profile": "old"})
    db = open_state(home)
    try:
        rekey_profile(db, "old", "new")
        after = _rows(path, "SELECT * FROM sessions")
        for old, new in (("old", "new"), ("", "new"), ("new", ""), ("new", "new")):
            rekey_profile(db, old, new)
            assert _rows(path, "SELECT * FROM sessions") == after
    finally:
        db.close()


@pytest.mark.parametrize("taken", ["route", "topic_mode", "topic_binding"])
def test_a_rename_onto_a_name_holding_the_same_identity_is_refused_unwritten(home: Path, taken: str) -> None:
    path = home / "state.db"
    _lazy_tables(path)
    _session(path, "mine", "old", "agent:old:telegram:dm:1")
    _route(path, "/s", "agent:old:telegram:dm:1", {"session_id": "mine"})
    if taken == "route":
        _route(path, "/s", "agent:new:telegram:dm:1", {"session_id": "theirs"})
    elif taken == "topic_mode":
        _sql(path, "INSERT INTO telegram_dm_topic_mode VALUES ('old', '1', 'u', 1, 1.0, 1.0)",
             "INSERT INTO telegram_dm_topic_mode VALUES ('new', '1', 'u', 1, 1.0, 1.0)")
    else:
        _sql(path, "INSERT INTO telegram_dm_topic_bindings VALUES ('old', '1', '9', 'u', 'k', 'mine', 'auto', 1, 1)",
             "INSERT INTO telegram_dm_topic_bindings VALUES ('new', '1', '9', 'u', 'k', 'mine', 'auto', 1, 1)")
    before = {t: _rows(path, f"SELECT * FROM {t}") for t in ("sessions", "gateway_routing", "telegram_dm_topic_mode",
                                                            "telegram_dm_topic_bindings")}
    db = open_state(home)
    try:
        with pytest.raises(IdentityCollision):
            rekey_profile(db, "old", "new")
    finally:
        db.close()
    assert {t: _rows(path, f"SELECT * FROM {t}") for t in before} == before


def test_older_shapes_of_the_lazy_tables_move_what_they_hold(home: Path) -> None:
    path = home / "state.db"
    db = open_state(home)
    _lazy_tables(path, current=False)
    _sql(path, "INSERT INTO delivery_obligations (obligation_id, session_key, platform, chat_id, content, state,"
               " created_at, updated_at) VALUES ('o1', 'agent:old:t:1', 't', '1', 'hi', 'pending', 1, 1)",
         "INSERT INTO telegram_dm_topic_mode VALUES ('1', 'u', 1, 1.0, 1.0)",
         "INSERT INTO telegram_dm_topic_bindings VALUES ('1', '9', 'u', 'agent:old:t:1', 's', 'auto', 1.0, 1.0)")
    try:
        rekey_profile(db, "old", "new")
    finally:
        db.close()
    assert _rows(path, "SELECT session_key FROM delivery_obligations") == [("agent:new:t:1",)]
    assert _rows(path, "SELECT session_key FROM telegram_dm_topic_bindings") == [("agent:new:t:1",)]
    assert _rows(path, "SELECT chat_id FROM telegram_dm_topic_mode") == [("1",)]


def test_a_cell_that_is_not_utf8_or_holds_a_lone_surrogate_never_stops_the_move(home: Path) -> None:
    path = home / "state.db"
    _session(path, "bytes", "old", "agent:old:t:1", b'{"profile": "old", "name": "\xff"}')
    _session(path, "escaped", "old", "agent:old:t:2", '{"profile": "old", "name": "\\udc80"}')
    _route(path, "/s", "agent:old:t:1", b'{"session_id": "bytes", "x": "\xfe"}')
    _meta(path, POLICY_PREFIX + "b", b'{"route": "agent:old:t:1", "x": "\xff"}')
    db = open_state(home)
    try:
        rekey_profile(db, "old", "new")
    finally:
        db.close()
    rows = dict(_rows(path, "SELECT id, origin_json FROM sessions"))
    assert rows["bytes"] == '{"profile": "old", "name": "\udcff"}'  # never rewritten: it is not readable text
    assert json.loads(rows["escaped"]) == {"profile": "new", "name": "\udc80"}  # written back escaped
    assert "\\udc80" in rows["escaped"]
    assert _rows(path, "SELECT session_key, profile_name FROM sessions ORDER BY id") == [
        ("agent:new:t:1", "new"), ("agent:new:t:2", "new")]
    assert _rows(path, "SELECT session_key, entry_json FROM gateway_routing") == [
        ("agent:new:t:1", '{"session_id": "bytes", "x": "\udcfe"}')]
    assert _rows(path, "SELECT value FROM state_meta WHERE key = ?", (POLICY_PREFIX + "b",)) == [
        ('{"route": "agent:old:t:1", "x": "\udcff"}',)]


NAMES = st.sampled_from(["a", "b", "ab", "a:b", "b_1"])


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(st.tuples(NAMES, st.sampled_from(["t:1", "t:2", "dm:x"])), min_size=1, max_size=6, unique=True),
       NAMES, NAMES)
def test_a_rename_moves_exactly_the_old_names_rows(tmp_path_factory: pytest.TempPathFactory,
                                                   rows: list[tuple[str, str]], old: str, new: str) -> None:
    """For any rows of several profiles, a rename gives the old name's rows the new name (key and
    owner) and leaves every other row exactly as it was; a collision changes nothing."""
    home = tmp_path_factory.mktemp("h")
    open_state(home).close()
    path = home / "state.db"
    for i, (owner, tail) in enumerate(rows):
        _session(path, f"s{i}", owner, f"agent:{owner}:{tail}")
        _route(path, "/s", f"agent:{owner}:{tail}", {"session_id": f"s{i}"})
    before = _rows(path, "SELECT id, profile_name, session_key FROM sessions ORDER BY id")
    keys, old_ns = {key for *_, key in before}, f"agent:{old}:"
    db = open_state(home)
    try:
        if old != new and any(k.startswith(old_ns) and f"agent:{new}:{k[len(old_ns):]}" in keys for k in keys):
            with pytest.raises(IdentityCollision):
                rekey_profile(db, old, new)
            expected = before
        else:
            rekey_profile(db, old, new)
            expected = [(sid, new if owner == old else owner,
                         f"agent:{new}:{key[len(f'agent:{old}:'):]}" if key.startswith(f"agent:{old}:") else key)
                        for sid, owner, key in before]
    finally:
        db.close()
    assert _rows(path, "SELECT id, profile_name, session_key FROM sessions ORDER BY id") == expected
    routed = sorted(k for (k,) in _rows(path, "SELECT session_key FROM gateway_routing"))
    assert routed == sorted(k for *_, k in expected)


def test_a_delete_settles_the_bookkeeping_and_keeps_the_sessions(home: Path) -> None:
    path = home / "state.db"
    _lazy_tables(path)
    _session(path, "mine", "gone", "agent:gone:t:1")
    _route(path, "/s", "agent:gone:t:1", {"session_id": "mine"})
    _route(path, "/s", "agent:keep:t:1", {"session_id": "theirs"})
    _sql(path, "INSERT INTO gateway_heartbeats VALUES ('b1', 1, 1.0, 1.0, 'gone', 'h')",
         "INSERT INTO gateway_heartbeats VALUES ('b2', 2, 1.0, 1.0, 'keep', 'h')",
         *(("INSERT INTO delivery_obligations (obligation_id, session_key, platform, chat_id, content, state, "
            "created_at, updated_at, adapter_profile) VALUES (?, ?, 't', '1', 'hi', ?, 1, 1, ?)", row) for row in (
             ("pending-key", "agent:gone:t:1", "pending", None), ("pending-owner", "agent:x:t:1", "pending", "gone"),
             ("delivered", "agent:gone:t:1", "delivered", "gone"), ("theirs", "agent:keep:t:1", "pending", "keep"))),
         "INSERT INTO telegram_dm_topic_mode VALUES ('gone', '1', 'u', 1, 1.0, 1.0)",
         "INSERT INTO telegram_dm_topic_mode VALUES ('keep', '1', 'u', 1, 1.0, 1.0)",
         "INSERT INTO telegram_dm_topic_bindings VALUES ('gone', '1', '9', 'u', 'agent:x:t:1', 's', 'auto', 1, 1)",
         "INSERT INTO telegram_dm_topic_bindings VALUES ('x', '1', '8', 'u', 'agent:gone:t:1', 's', 'auto', 1, 1)",
         "INSERT INTO telegram_dm_topic_bindings VALUES ('keep', '1', '7', 'u', 'agent:keep:t:1', 's', 'auto', 1, 1)")
    db = open_state(home)
    try:
        purge_profile(db, "gone")
        purge_profile(db, "")
    finally:
        db.close()
    assert _rows(path, "SELECT id, profile_name FROM sessions") == [("mine", "gone")]
    assert _rows(path, "SELECT session_key FROM gateway_routing") == [("agent:keep:t:1",)]
    assert _rows(path, "SELECT backend_id FROM gateway_heartbeats") == [("b2",)]
    assert dict(_rows(path, "SELECT obligation_id, state FROM delivery_obligations")) == {
        "pending-key": "abandoned", "pending-owner": "abandoned", "delivered": "delivered", "theirs": "pending"}
    assert _rows(path, "SELECT profile_name FROM telegram_dm_topic_mode") == [("keep",)]
    assert _rows(path, "SELECT profile_name FROM telegram_dm_topic_bindings") == [("keep",)]


def test_a_delete_on_older_lazy_tables_settles_by_key(home: Path) -> None:
    path = home / "state.db"
    db = open_state(home)
    _lazy_tables(path, current=False)
    _sql(path, "INSERT INTO delivery_obligations (obligation_id, session_key, platform, chat_id, content, state,"
               " created_at, updated_at) VALUES ('o1', 'agent:gone:t:1', 't', '1', 'hi', 'pending', 1, 1)",
         "INSERT INTO telegram_dm_topic_mode VALUES ('1', 'u', 1, 1.0, 1.0)",
         "INSERT INTO telegram_dm_topic_bindings VALUES ('1', '9', 'u', 'agent:gone:t:1', 's', 'auto', 1.0, 1.0)",
         "INSERT INTO telegram_dm_topic_bindings VALUES ('1', '8', 'u', 'agent:keep:t:1', 's', 'auto', 1.0, 1.0)")
    try:
        purge_profile(db, "gone")
    finally:
        db.close()
    assert _rows(path, "SELECT state FROM delivery_obligations") == [("abandoned",)]
    assert _rows(path, "SELECT thread_id FROM telegram_dm_topic_bindings") == [("8",)]
    assert _rows(path, "SELECT chat_id FROM telegram_dm_topic_mode") == [("1",)]   # no owner column: not its row


def test_open_existing_state_never_creates_and_refuses_a_foreign_file(tmp_path: Path) -> None:
    assert open_existing_state(tmp_path) is None
    assert not (tmp_path / "state.db").exists()
    (tmp_path / "state.db").write_bytes(b"")
    conn = sqlite3.connect(tmp_path / "state.db")
    conn.executescript("CREATE TABLE schema_version (version INTEGER); INSERT INTO schema_version VALUES (99);")
    conn.close()
    with pytest.raises(SchemaMismatch):
        open_existing_state(tmp_path)
