"""`main`'s own upgrades of `state.db` (schema 1 to 35), as steps of `migrate`.

A file any released `main` wrote ends, after these steps, holding the rows `main`'s newest code
leaves when it opens the same file: the same tables and columns (in `main`'s order), the same
rows rewritten by `main`'s data migrations, the same healed shapes. The target is `main` itself
(`tests/differential/test_store_upgrade_vs_main.py` compares the rows), and the order is the order
`main` opens a file in: shape first (tables, columns, key rebuilds, heals, indexes, triggers), then
the data migrations each gated on the version they introduced, then the unique title index, the
message uid backfill, the full-text index, the final stamp.

Each data step stamps its own version in its transaction, so a file an interrupted upgrade left
says truthfully, to `main` as to this store, which of `main`'s migrations it holds. What `main`
treats as best effort (a statement a malformed `model_config` makes fail) is best effort here too:
the statement is skipped and the version still advances, as `main` does it.

The shapes come from `schema/state.sql` (the file `main` creates): one source for a fresh file and
an upgraded one.
"""

import contextlib
import hashlib
import json
import re
import sqlite3
from collections.abc import Callable, Generator
from functools import cache
from pathlib import Path

from hermes.store import ddl
from hermes.store.migrate import Step, UpgradeRefused
from hermes.store.titles import next_title_in_lineage

MAIN_VERSION = 35
UID_DONE, UID_CURSOR = "message_uid_backfill", "message_uid_backfill_id"
UID_CHUNK = 20_000  # rows per transaction: a short write lock even on a 5 GB file
_FTS_PREFIX = "messages_fts"
_TITLE_INDEX = "idx_sessions_title_unique"
_RESET_REASONS = ("session_reset", "session_switch", "idle", "daily", "suspended", "resume_pending_expired")


def version(conn: sqlite3.Connection) -> int | None:
    """The version the file says it has; None when it says none (no row, or no table yet)."""
    if "schema_version" not in _present(conn, "table"):
        return None
    # A conflicting stamp may be the newer one. Neither its row order nor
    # coercion of a fractional SQLite value can authorize an upgrade.
    rows = conn.execute("SELECT DISTINCT version FROM schema_version LIMIT 2").fetchall()
    if not rows:
        return None
    stamp = rows[0][0]
    if len(rows) != 1 or not isinstance(stamp, int):
        path = conn.execute("PRAGMA database_list").fetchone()[2]
        raise UpgradeRefused(f"{path} has an invalid or conflicting schema version. Check the file before retrying.")
    return stamp


def _behind(conn: sqlite3.Connection, n: int) -> bool:
    found = version(conn)
    return found is None or found < n


def _schema() -> dict[str, str]:
    return ddl.definitions("state.sql")


def _trigram_current(conn: sqlite3.Connection) -> bool:
    """The substring index is the current external-content one (FTS layout 3)."""
    return ddl.same(_stored_sql(conn, "messages_fts_trigram"), _schema()["messages_fts_trigram"])


# --- the declared shape --------------------------------------------------------------------------

@cache
def _declared() -> tuple[dict[str, list[tuple[str, str]]], dict[str, tuple[str, str]]]:
    """Columns per table as `main`'s reconciler adds them (`name`, `type [NOT NULL] [DEFAULT x]`),
    and every other object (index, trigger) by name: (kind, statement). Read from a scratch
    in-memory copy of the schema, never by parsing column text."""
    definitions = _schema()
    scratch = sqlite3.connect(":memory:")
    try:
        for statement in definitions.values():
            if statement.startswith("CREATE TABLE "):
                scratch.execute(statement)
        columns = {}
        # SQLite's own tables (`sqlite_sequence`, made by the first AUTOINCREMENT table) are not declared:
        # a file that lacks one gets it from SQLite when its table is created.
        tables = scratch.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND sql LIKE 'CREATE TABLE %'"
                                 " AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\'")
        for (table,) in tables.fetchall():
            if table.startswith(_FTS_PREFIX):
                continue
            declared = []
            for _cid, name, kind, notnull, default, pk in scratch.execute(f'PRAGMA table_info("{table}")'):
                parts = [kind] if kind else []
                if notnull and not pk:
                    parts.append("NOT NULL")
                if default is not None:
                    parts.append(f"DEFAULT {default}")
                declared.append((name, " ".join(parts)))
            columns[table] = declared
    finally:
        scratch.close()
    others = {}
    for name, statement in definitions.items():
        kind = "index" if " INDEX " in statement.split("(", 1)[0] else "trigger" if statement.startswith(
            "CREATE TRIGGER") else None
        if kind and name != _TITLE_INDEX and not name.startswith(_FTS_PREFIX):
            others[name] = (kind, statement)
    return columns, others


def _present(conn: sqlite3.Connection, kind: str) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = ?", (kind,))}


def _live_columns(conn: sqlite3.Connection, table: str) -> list[tuple]:
    return conn.execute(f'PRAGMA table_info("{table}")').fetchall()


def _tables_missing(conn: sqlite3.Connection) -> list[str]:
    present = _present(conn, "table")
    return [t for t in _declared()[0] if t not in present]


def _live_column_names(conn: sqlite3.Connection) -> dict[str, set[str]]:
    """The declared tables' column names as the file has them, read in one statement (an up-to-date file is checked
    on every open). Only the declared tables: reading a full-text table's columns would connect it."""
    live: dict[str, set[str]] = {}
    names = json.dumps(list(_declared()[0]))
    for table, column in conn.execute("SELECT j.value, p.name FROM json_each(?) j, pragma_table_info(j.value) p",
                                      (names,)):
        live.setdefault(table, set()).add(column)
    return live


def _create_tables(conn: sqlite3.Connection) -> None:
    for table in _tables_missing(conn):
        conn.execute(_schema()[table])


def _columns_missing(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    missing = []
    live = _live_column_names(conn)
    for table, declared in _declared()[0].items():
        have = live.get(table, set())
        missing += [(table, name, kind) for name, kind in declared if have and name not in have]
    return missing


def history_columns_present(conn: sqlite3.Connection) -> bool:
    """Lists, counts and exports do not need the gateway's lazily created tables or indexes."""
    declared, _ = _declared()
    live = _live_column_names(conn)
    return all(name in live.get(table, set()) for table in ("sessions", "messages", "state_meta", "system_prompts",
                                                            "session_model_usage") for name, _ in declared[table])


def _add_columns(conn: sqlite3.Connection) -> None:
    for table, name, kind in _columns_missing(conn):
        conn.execute(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {kind}')


def _objects_missing(conn: sqlite3.Connection) -> list[str]:
    present = _present(conn, "index") | _present(conn, "trigger")
    return [name for name in _declared()[1] if name not in present]


def _create_objects(conn: sqlite3.Connection) -> None:
    for name in _objects_missing(conn):  # indexes come before triggers in the schema text
        conn.execute(_declared()[1][name][1])


def _number(conn: sqlite3.Connection) -> None:
    # A file that says no version is taken as the oldest: every data step of `main` runs on it.
    conn.execute("INSERT INTO schema_version (version) VALUES (0)")


# --- primary keys SQLite cannot alter ------------------------------------------------------------

def _key(conn: sqlite3.Connection, table: str) -> list[str] | None:
    rows = _live_columns(conn, table)
    return [r[1] for r in sorted((r for r in rows if r[5]), key=lambda r: r[5])] if rows else None


def _rebuild(conn: sqlite3.Connection, table: str, copy: str) -> None:
    """The table again from its declaration, its rows copied by *copy* (reads `old`), its indexes back."""
    conn.execute(f'ALTER TABLE "{table}" RENAME TO "{table}_before_rekey"')
    conn.execute(_schema()[table])
    conn.execute(copy.format(old=f'"{table}_before_rekey"'))
    conn.execute(f'DROP TABLE "{table}_before_rekey"')
    for name, (kind, statement) in _declared()[1].items():
        if kind == "index" and re.search(rf"\bON {table}\b", statement) and name not in _present(conn, "index"):
            conn.execute(statement)


def _routing_key_due(conn: sqlite3.Connection) -> bool:
    key = _key(conn, "gateway_routing")
    return key is not None and key != ["scope", "session_key"]


def _rekey_routing(conn: sqlite3.Connection) -> None:
    # The newest row wins a session key two scopes collapsed onto.
    _rebuild(conn, "gateway_routing", "INSERT OR REPLACE INTO gateway_routing (scope, session_key, entry_json, "
             "updated_at) SELECT COALESCE(scope, ''), session_key, entry_json, updated_at FROM {old} "
             "ORDER BY updated_at ASC")


_USAGE_COLUMNS = ("api_call_count, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, "
                  "reasoning_tokens, estimated_cost_usd, actual_cost_usd, cost_status, cost_source, first_seen, "
                  "last_seen")


def _usage_key_due(conn: sqlite3.Connection) -> bool:
    key = _key(conn, "session_model_usage")
    return key is not None and "task" not in key


def _rekey_usage(conn: sqlite3.Connection) -> None:
    _rebuild(conn, "session_model_usage", "INSERT OR IGNORE INTO session_model_usage (session_id, model, "
             f"billing_provider, billing_base_url, billing_mode, task, {_USAGE_COLUMNS}) SELECT session_id, model, "
             "COALESCE(billing_provider, ''), COALESCE(billing_base_url, ''), COALESCE(billing_mode, ''), "
             f"COALESCE(task, ''), {_USAGE_COLUMNS} FROM {{old}}")


# --- heals `main` runs on every open -------------------------------------------------------------

def _marker(alias: str, key: str) -> str:
    column = f"{alias}.model_config" if alias else "model_config"
    return f"json_extract(CASE WHEN json_valid({column}) THEN {column} ELSE json_object() END, '$.{key}')"


# A chat's /new continuation that also carries a delegate marker: the marker hides the chat.
_STRAY = (f"session_key IS NOT NULL AND session_key != '' AND json_valid(model_config) "
          f"AND {_marker('', '_delegate_from')} IS NOT NULL AND {_marker('', '_reset_from')} IS NOT NULL")


def _stray_due(conn: sqlite3.Connection) -> bool:
    return conn.execute(f"SELECT 1 FROM sessions WHERE {_STRAY} LIMIT 1").fetchone() is not None


def _heal_stray(conn: sqlite3.Connection) -> None:
    ids = [r[0] for r in conn.execute(f"SELECT id FROM sessions WHERE {_STRAY}")]
    conn.execute(f"UPDATE sessions SET model_config = json_remove(model_config, '$._delegate_from') WHERE {_STRAY}")
    if _trigram_current(conn):  # the marker kept their rows out of the substring index
        marks = ", ".join("?" * len(ids))
        conn.execute("INSERT INTO messages_fts_trigram(rowid, content, tool_name) SELECT v.id, v.content, v.tool_name"
                     f" FROM messages_fts_trigram_src v JOIN messages m ON m.id = v.id WHERE m.session_id IN ({marks})"
                     " AND NOT EXISTS (SELECT 1 FROM messages_fts_trigram_docsize d WHERE d.id = v.id)", ids)


def _inactive_due(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM messages WHERE active IS NULL LIMIT 1").fetchone() is not None


def _heal_inactive(conn: sqlite3.Connection) -> None:
    # An older reconciler added `active` without its default; `active = 1` readers hid those rows.
    conn.execute("UPDATE messages SET active = 1 WHERE active IS NULL")


# --- data migrations, gated on the version that introduced them -----------------------------------

@contextlib.contextmanager
def _best_effort() -> Generator[None]:
    """`main` skips a data statement SQLite refuses (malformed JSON in one row) and still advances."""
    with contextlib.suppress(sqlite3.OperationalError):
        yield


def _branch_child(a: str) -> str:
    return (f"({_marker(a, '_branched_from')} IS NOT NULL OR EXISTS (SELECT 1 FROM sessions p WHERE p.id = "
            f"{a}.parent_session_id AND p.end_reason = 'branched' AND {a}.started_at >= p.ended_at))")


def _compression_child(a: str) -> str:
    return f"EXISTS (SELECT 1 FROM sessions p WHERE p.id = {a}.parent_session_id AND p.end_reason = 'compression')"


def _reset_child(a: str) -> str:
    reasons = ", ".join(f"'{r}'" for r in _RESET_REASONS)
    return (f"({_marker(a, '_reset_from')} IS NOT NULL OR EXISTS (SELECT 1 FROM sessions p WHERE p.id = "
            f"{a}.parent_session_id AND p.end_reason IN ({reasons}) AND {a}.session_key IS NOT NULL AND "
            f"{a}.session_key != '' AND {a}.session_key = p.session_key))")


def _not_a_continuation(child: str, parent: str) -> str:
    """Clauses that hold when *child* is a fork of *parent* (branch, delegate, reset, tool), not its
    compression continuation: a continuation copies `model_config` verbatim, so only a marker that
    names the parent itself makes a fork."""
    markers = "".join(f" AND COALESCE({_marker(child, m)}, '') != {parent}"
                      for m in ("_branched_from", "_delegate_from", "_reset_from"))
    return f"{markers} AND COALESCE({child}.source, '') != 'tool'"


def _v16(conn: sqlite3.Connection) -> None:
    # Delegate children (and their orphans) are tagged, so pickers hide them after the parent goes.
    # One unit, as in `main`: when the first statement fails, the second is not run.
    with _best_effort():
        conn.execute("UPDATE sessions SET model_config = json_set(COALESCE(model_config, '{}'), '$._delegate_from', "
                     "parent_session_id) WHERE parent_session_id IS NOT NULL AND "
                     f"{_marker('sessions', '_delegate_from')} IS NULL AND (sessions.parent_session_id IS NOT NULL "
                     f"AND NOT {_branch_child('sessions')} AND NOT ({_compression_child('sessions')}) "
                     f"AND NOT {_reset_child('sessions')})")
        conn.execute("UPDATE sessions SET model_config = json_set(COALESCE(model_config, '{}'), '$._delegate_from', "
                     f"'__orphaned__') WHERE parent_session_id IS NULL AND {_marker('sessions', '_delegate_from')} IS "
                     f"NULL AND {_marker('sessions', '_branched_from')} IS NULL AND title IS NULL AND "
                     "message_count <= 25 AND EXISTS (SELECT 1 FROM messages m WHERE m.session_id = sessions.id "
                     "AND m.role = 'tool') AND "
                     "NOT EXISTS (SELECT 1 FROM sessions ch WHERE ch.parent_session_id = sessions.id)")


def _v18(index: Path) -> Callable[[sqlite3.Connection], None]:
    """Gateway metadata from `sessions/sessions.json` into the session rows; fills only what is empty."""
    def apply(conn: sqlite3.Connection) -> None:
        try:
            entries = json.loads(index.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(entries, dict):
            return
        with contextlib.suppress(sqlite3.Error):  # one unit, as in `main`: a refused row ends it there
            _gateway_rows(conn, entries)
    return apply


def _gateway_rows(conn: sqlite3.Connection, entries: dict) -> None:
    for key, entry in entries.items():
        if str(key).startswith("_") or not isinstance(entry, dict) or not entry.get("session_id"):
            continue
        origin = entry.get("origin") if isinstance(entry.get("origin"), dict) else None
        flushed = 1 if entry.get("expiry_finalized") or entry.get("memory_flushed") else 0
        conn.execute(
            "UPDATE sessions SET session_key = COALESCE(session_key, ?), chat_id = COALESCE(chat_id, ?), "
            "chat_type = COALESCE(chat_type, ?), thread_id = COALESCE(thread_id, ?), display_name = "
            "COALESCE(display_name, ?), origin_json = COALESCE(origin_json, ?), expiry_finalized = CASE WHEN "
            "COALESCE(expiry_finalized, 0) = 0 AND ? = 1 THEN 1 ELSE expiry_finalized END WHERE id = ?",
            (entry.get("session_key") or key, origin and origin.get("chat_id"), entry.get("chat_type"),
             origin and origin.get("thread_id"), entry.get("display_name"),
             json.dumps(entry["origin"]) if origin is not None else None, flushed, str(entry["session_id"])))


def _v20(conn: sqlite3.Connection) -> None:
    # Per-model usage starts from each session's totals; a row newer code wrote wins.
    tokens = "input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, reasoning_tokens"
    with _best_effort():
        conn.execute(
            "INSERT OR IGNORE INTO session_model_usage (session_id, model, billing_provider, billing_base_url, "
            f"billing_mode, api_call_count, {tokens}, estimated_cost_usd, actual_cost_usd, cost_status, cost_source, "
            "first_seen, last_seen) SELECT id, COALESCE(model, 'unknown'), COALESCE(billing_provider, ''), "
            "COALESCE(billing_base_url, ''), COALESCE(billing_mode, ''), COALESCE(api_call_count, 0), "
            + ", ".join(f"COALESCE({t}, 0)" for t in tokens.split(", "))
            + ", COALESCE(estimated_cost_usd, 0), COALESCE(actual_cost_usd, 0), cost_status, cost_source, "
            "started_at, COALESCE(ended_at, started_at) FROM sessions WHERE "
            + " + ".join(f"COALESCE({t}, 0)" for t in tokens.split(", ")) + " > 0")


def _v23(conn: sqlite3.Connection) -> None:
    # The full-text layout change is the user's choice (`hermes sessions optimize-storage`); it is offered.
    if _fts_layout_drift(conn):
        conn.execute("INSERT INTO state_meta (key, value) VALUES ('fts_optimize_available', '1') "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value")


def _v25(conn: sqlite3.Connection) -> None:
    # Inline prompt snapshots move to the shared table, keyed by their hash.
    for session_id, prompt in conn.execute("SELECT id, system_prompt FROM sessions WHERE system_prompt IS NOT NULL"
                                           ).fetchall():
        digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        conn.execute("INSERT OR IGNORE INTO system_prompts (hash, prompt) VALUES (?, ?)", (digest, prompt))
        conn.execute("UPDATE sessions SET system_prompt_hash = ?, system_prompt = NULL WHERE id = ?",
                     (digest, session_id))


def _v33(conn: sqlite3.Connection) -> None:
    # Subagent rows that lost their delegate marker get it back (unless a subagent's continuation).
    with _best_effort():
        conn.execute("UPDATE sessions SET model_config = json_set(COALESCE(model_config, '{}'), '$._delegate_from', "
                     "parent_session_id) WHERE source = 'subagent' AND parent_session_id IS NOT NULL AND "
                     f"json_valid(COALESCE(model_config, '{{}}')) AND {_marker('sessions', '_delegate_from')} IS NULL "
                     "AND NOT EXISTS (SELECT 1 FROM sessions p WHERE p.id = sessions.parent_session_id AND p.source = "
                     "'subagent' AND p.end_reason = 'compression')")


@contextlib.contextmanager
def _unless_missing() -> Generator[None]:
    """`main` 10403e9e52: only a missing JSON function or column skips the step; a busy or locked file raises, so
    the next open runs it again instead of recording it unapplied."""
    try:
        yield
    except sqlite3.OperationalError as error:
        if "no such" not in str(error):
            raise


def _v34(conn: sqlite3.Connection) -> None:
    # A chat handed off onto a markerless subagent row is adopted by that row; a row compression closed is not
    # (recovery would reopen it and clear the `end_reason` that links it to its continuation).
    with _unless_missing():
        conn.execute("UPDATE sessions SET model_config = json_set(COALESCE(model_config, '{}'), '$._chat_adopted', "
                     "json('true')) WHERE handoff_state IN ('pending', 'running', 'completed', 'failed') AND "
                     "created_source = 'subagent' AND NOT (COALESCE(end_reason, '') = 'compression' AND EXISTS "
                     "(SELECT 1 FROM sessions c WHERE c.parent_session_id = sessions.id"
                     f"{_not_a_continuation('c', 'sessions.id')})) AND json_valid(COALESCE(model_config, '{{}}')) AND "
                     f"COALESCE({_marker('sessions', '_delegate_from')}, '') = '' AND "
                     f"{_marker('sessions', '_chat_adopted')} IS NULL")


def _v35(conn: sqlite3.Connection) -> None:
    """A worker's first segment whose delegate marker names another session than its parent gets
    its parent back, when that is provable: the two rows store different subagent ids, or the
    named session is a later compression segment of the parent."""
    segment_of = ("WITH RECURSIVE segment(id) AS (SELECT ? UNION SELECT p.id FROM segment JOIN sessions c ON c.id = "
                  "segment.id JOIN sessions p ON p.id = c.parent_session_id WHERE p.end_reason = 'compression'"
                  f"{_not_a_continuation('c', 'p.id')}) SELECT 1 FROM segment WHERE id = ?")
    rows = conn.execute(
        f"SELECT s.id, s.parent_session_id, {_marker('s', '_delegate_from')}, {_marker('s', '_subagent_id')}, "
        f"{_marker('p', '_subagent_id')} FROM sessions s LEFT JOIN sessions p ON p.id = s.parent_session_id "
        f"WHERE s.parent_session_id IS NOT NULL AND COALESCE({_marker('s', '_delegate_from')}, '') NOT IN "
        "('', s.parent_session_id)").fetchall()
    with _best_effort():  # one unit, as in `main`
        for session_id, parent_id, named, own, parents in rows:
            other_worker = own != parents and all(isinstance(i, str) and i for i in (own, parents))
            if other_worker or conn.execute(segment_of, (named, parent_id)).fetchone() is not None:
                conn.execute("UPDATE sessions SET model_config = json_set(model_config, '$._delegate_from', ?) "
                             "WHERE id = ?", (parent_id, session_id))


def _stamping(n: int, apply: Callable[[sqlite3.Connection], None]) -> Callable[[sqlite3.Connection], None]:
    def run(conn: sqlite3.Connection) -> None:
        apply(conn)
        conn.execute("UPDATE schema_version SET version = ?", (n,))
    return run


def _gated(n: int, name: str, apply: Callable[[sqlite3.Connection], None]) -> Step:
    return Step(f"main.v{n}.{name}", lambda conn: _behind(conn, n), _stamping(n, apply))


# --- unique titles -------------------------------------------------------------------------------

_RANK = {"derived": 0, "llm": 1, "user": 2}


def _rank(source: str | None) -> int:
    return _RANK["user"] if source is None else _RANK.get(str(source), 0)


def _title_index_due(conn: sqlite3.Connection) -> bool:
    return _TITLE_INDEX not in _present(conn, "index")


def _unique_titles(conn: sqlite3.Connection) -> None:
    """Duplicate titles from before the index: among user titles (and untagged ones) the oldest keeps
    the title and newer ones become "Title #k"; among automatic ones the best-ranked newest keeps it
    and the rest are cleared."""
    rows = conn.execute("SELECT rowid, title, title_source, started_at FROM sessions WHERE title IN (SELECT title FROM "
                        "sessions WHERE title IS NOT NULL GROUP BY title HAVING COUNT(*) > 1)").fetchall()
    groups: dict[str, list[tuple]] = {}
    for row in sorted(rows, key=lambda r: (_rank(r[2]), r[3], r[0]), reverse=True):
        groups.setdefault(row[1], []).append(row)
    for title, group in groups.items():
        users = [r for r in reversed(group) if _rank(r[2]) == _RANK["user"]]
        keep = users[0] if users else group[0]
        for rowid, *_ in users[1:]:
            conn.execute("UPDATE sessions SET title = ? WHERE rowid = ?", (next_title_in_lineage(conn, title), rowid))
        for rowid, _title, source, _started in group:
            if rowid != keep[0] and _rank(source) != _RANK["user"]:
                conn.execute("UPDATE sessions SET title = NULL WHERE rowid = ?", (rowid,))
    conn.execute(_schema()[_TITLE_INDEX])


# --- message uids --------------------------------------------------------------------------------

def _meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM state_meta WHERE key = ?", (key,)).fetchone()
    return None if row is None else row[0]


def _uids_due(conn: sqlite3.Connection) -> bool:
    return _meta(conn, UID_DONE) is None


def _mint_uids(conn: sqlite3.Connection) -> None:
    """One slice of rows gets a uid; progress is `main`'s own cursor, so either program resumes it."""
    done = int(_meta(conn, UID_CURSOR) or 0)
    high = conn.execute("SELECT MAX(rowid) FROM messages").fetchone()[0] or 0
    upper = done + UID_CHUNK
    conn.execute("UPDATE messages SET message_uid = lower(hex(randomblob(16))) WHERE rowid > ? AND rowid <= ? "
                 "AND message_uid IS NULL", (done, upper))
    if upper < high:
        conn.execute("INSERT OR REPLACE INTO state_meta (key, value) VALUES (?, ?)", (UID_CURSOR, str(upper)))
    else:
        conn.execute("INSERT OR REPLACE INTO state_meta (key, value) VALUES (?, '1')", (UID_DONE,))
        conn.execute("DELETE FROM state_meta WHERE key = ?", (UID_CURSOR,))


# --- full-text indexes ---------------------------------------------------------------------------

def _stored_sql(conn: sqlite3.Connection, name: str) -> str | None:
    row = conn.execute("SELECT sql FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return row[0] if row else None


def _fts_layout_drift(conn: sqlite3.Connection) -> bool:
    for table in ("messages_fts", "messages_fts_trigram"):
        stored = _stored_sql(conn, table)
        if stored is not None and not ddl.same(stored, _schema()[table]):
            return True
    return False


# `main`'s inline trigram index, as it creates it beside an older base index (files from v1..v9).
_INDEXED = ("COALESCE(CASE WHEN new.role = 'tool' THEN substr(COALESCE(new.content, ''), 1, 8192) ELSE new.content "
            "END, '') || ' ' || COALESCE(new.tool_name, '') || ' ' || COALESCE(new.tool_calls, '')")
_LEGACY_TRIGRAM = (
    "CREATE VIRTUAL TABLE messages_fts_trigram USING fts5(\n    content,\n    tokenize='trigram'\n)",
    "CREATE TRIGGER messages_fts_trigram_insert AFTER INSERT ON messages BEGIN\n    INSERT INTO messages_fts_trigram"
    f"(rowid, content) VALUES (\n        new.id,\n        {_INDEXED}\n    );\nEND",
    "CREATE TRIGGER messages_fts_trigram_delete AFTER DELETE ON messages BEGIN\n    DELETE FROM messages_fts_trigram "
    "WHERE rowid = old.id;\nEND",
    "CREATE TRIGGER messages_fts_trigram_update\nAFTER UPDATE OF content, tool_name, tool_calls, role ON messages "
    "BEGIN\n    DELETE FROM messages_fts_trigram WHERE rowid = old.id;\n    INSERT INTO messages_fts_trigram"
    f"(rowid, content) VALUES (\n        new.id,\n        {_INDEXED}\n    );\nEND",
)


def _fts_due(conn: sqlite3.Connection) -> bool:
    return not {"messages_fts", "messages_fts_trigram"} <= _present(conn, "table")


def _create_fts(conn: sqlite3.Connection) -> None:
    """A file with no full-text index gets the current layout; one with only the base index (v1..v9)
    gets `main`'s inline trigram index beside it. Either is filled from the rows."""
    if "messages_fts" not in _present(conn, "table"):
        for name, statement in _schema().items():
            if name.startswith(_FTS_PREFIX):
                conn.execute(statement)
        for table in ("messages_fts", "messages_fts_trigram"):
            conn.execute(f"INSERT INTO {table}({table}) VALUES('rebuild')")
        return
    for statement in _LEGACY_TRIGRAM:
        conn.execute(statement)
    conn.execute(f"INSERT INTO messages_fts_trigram(rowid, content) SELECT id, {_INDEXED.replace('new.', '')} "
                 "FROM messages")


def _trigram_scope_due(conn: sqlite3.Connection) -> bool:
    """v29/v30 narrowed what the substring index holds (no cron, no delegate transcripts). Only a
    file whose trigram table is already the current one can take the new view; older layouts wait
    for the user's optimize, as in `main`."""
    if not _behind(conn, 30) or not _trigram_current(conn):
        return False
    return not ddl.same(_stored_sql(conn, "messages_fts_trigram_src"),
                             _schema()["messages_fts_trigram_src"])


def _narrow_trigram(conn: sqlite3.Connection) -> None:
    for name in ("messages_fts_trigram_insert", "messages_fts_trigram_delete", "messages_fts_trigram_update"):
        conn.execute(f"DROP TRIGGER IF EXISTS {name}")
    conn.execute("DROP VIEW IF EXISTS messages_fts_trigram_src")
    for name in ("messages_fts_trigram_src", "messages_fts_trigram_insert", "messages_fts_trigram_delete",
                 "messages_fts_trigram_update"):
        conn.execute(_schema()[name])
    conn.execute("INSERT INTO messages_fts_trigram(messages_fts_trigram) VALUES('rebuild')")


# The base index external over raw `messages` (files from v23..v30): its tokens for long tool rows
# cannot be read back from that source, so `main` rebuilds it once over the `messages_fts_src` view.
_RAW_BASE = ("CREATE VIRTUAL TABLE messages_fts USING fts5(content, tool_name, tool_calls, content='messages', "
             "content_rowid='id')")
_BASE = ("messages_fts_src", "messages_fts", "messages_fts_insert", "messages_fts_delete", "messages_fts_update")
_RETIRED_MARK = "fts_tool_full_content_high_water"
_REBUILD_MARKS = ("fts_rebuild_high_water", "fts_rebuild_progress")


def _align_due(conn: sqlite3.Connection) -> bool:
    stored = _stored_sql(conn, "messages_fts")
    if stored is None or "tool_name" not in stored:
        return False  # no base index, or an inline one (self-contained; optimize's business)
    if ddl.same(stored, _RAW_BASE):
        return True
    if not ddl.same(stored, _schema()["messages_fts"]):
        return False  # a layout no release of `main` created: left alone
    view = ddl.same(_stored_sql(conn, "messages_fts_src"), _schema()["messages_fts_src"])
    return not view or _meta(conn, _RETIRED_MARK) is not None


def _align_base(conn: sqlite3.Connection) -> None:
    for name in _BASE[2:]:
        conn.execute(f"DROP TRIGGER IF EXISTS {name}")
    conn.execute("DROP TABLE messages_fts")
    conn.execute("DROP VIEW IF EXISTS messages_fts_src")
    for name in _BASE:
        conn.execute(_schema()[name])
    conn.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")
    conn.execute(f"DELETE FROM state_meta WHERE key IN {(*_REBUILD_MARKS, _RETIRED_MARK)}")


def _fts_stamp_due(conn: sqlite3.Connection) -> bool:
    """The layout stamp `main` writes once both indexes and the base view are exactly current."""
    if _fts_layout_drift(conn) or _meta(conn, "fts_storage_version") == "3" or _meta(conn, _REBUILD_MARKS[0]):
        return False
    return "messages_fts" not in _present(conn, "table") or ddl.same(
        _stored_sql(conn, "messages_fts_src"), _schema()["messages_fts_src"])


def _fts_stamp(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT OR REPLACE INTO state_meta (key, value) VALUES ('fts_storage_version', '3')")


def steps(db_path: Path) -> tuple[Step, ...]:
    """`main`'s upgrade of the file at *db_path*, in `main`'s order."""
    return (
        Step("main.tables", lambda c: bool(_tables_missing(c)), _create_tables),
        Step("main.version", lambda c: version(c) is None, _number),
        Step("main.columns", lambda c: bool(_columns_missing(c)), _add_columns),
        Step("main.rekey.gateway_routing", _routing_key_due, _rekey_routing),
        Step("main.rekey.session_model_usage", _usage_key_due, _rekey_usage),
        Step("main.heal.reset_marker", _stray_due, _heal_stray),
        Step("main.objects", lambda c: bool(_objects_missing(c)), _create_objects),
        Step("main.heal.active", _inactive_due, _heal_inactive),
        _gated(16, "delegate_markers", _v16),
        _gated(18, "gateway_metadata", _v18(db_path.parent / "sessions" / "sessions.json")),
        _gated(20, "model_usage", _v20),
        _gated(23, "fts_offer", _v23),
        _gated(25, "system_prompts", _v25),
        Step("main.v30.trigram_scope", _trigram_scope_due, _stamping(30, _narrow_trigram)),
        _gated(33, "subagent_markers", _v33),
        _gated(34, "adopted_chats", _v34),
        _gated(35, "worker_markers", _v35),
        Step("main.uids", _uids_due, _mint_uids, chunked=True),
        Step("main.titles", _title_index_due, _unique_titles),
        Step("main.fts", _fts_due, _create_fts),
        Step("main.fts.align", _align_due, _align_base),
        Step("main.fts.stamp", _fts_stamp_due, _fts_stamp),
    )
