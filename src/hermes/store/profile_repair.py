"""Crossed-profile state inside one `state.db`, found and settled (`main`'s `SQLiteProfileRepairAdmin`, the store
half of `hermes sessions repair-profiles`).

Every `state.db` belongs to one profile (`<root>/state.db` is `default`, `<root>/profiles/<name>/state.db` is
`name`) and every gateway session key names the profile owning the conversation: `agent:main:` the default,
`agent:<name>:` a named one, `agent:main~:` a profile literally named `main`. The finders name each row whose identity
disagrees with itself or with its store; the fixers settle it, each re-deriving its target inside its transaction.

Moving a session between two stores is two transactions, copy into the target, then delete from the source: a crash
between them leaves a duplicate, which the next run settles (`import_session` answers `present`). The reverse order
would lose the row. A session the gateway ledger references (`session_admissions`, `worker_executions`, both
`ON DELETE RESTRICT`) cannot leave its store and is never copied (`Ledgered`).
"""

import json
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from hermes.store.db import StoreError
from hermes.store.identity import POLICY_PREFIX
from hermes.store.retirement import API_BINDING_PREFIX
from hermes.store.sessions import TITLE_MAX

LEGACY_MAIN = "agent:main:"
# A moved message gets the target's own id; its display order pointed at a source id and is recomputed by the
# target's insert trigger from the message's content identity.
_MESSAGE_SKIP = frozenset({"id", "display_order"})
type Row = dict[str, Any]


class Ledgered(StoreError):
    """The session has gateway admission or worker history, which a move cannot carry."""


def key_profile(key: object) -> str | None:
    """The profile an `agent:<ns>:...` key names (`default` for `main`, `main` for `main~`); None for a keyless row
    or a key another producer minted."""
    if not isinstance(key, str):
        return None
    parts = key.split(":")
    if len(parts) < 3 or parts[0] != "agent" or not parts[1]:
        return None
    return {"main": "default", "main~": "main"}.get(parts[1], parts[1])


def namespace(profile: str) -> str:
    """The key prefix of *profile*'s conversations, colon included."""
    if profile in ("", "default"):
        return LEGACY_MAIN
    return "agent:main~:" if profile == "main" else f"agent:{profile}:"


@dataclass(slots=True)
class Crossed:
    """Keyed rows of one store whose identity disagrees. A row can be in more than one list."""
    mislabelled: list[Row] = field(default_factory=list)   # profile_name is not the key's profile
    foreign: list[Row] = field(default_factory=list)       # the key's profile is not the store's
    crossed_parents: list[Row] = field(default_factory=list)  # parent keyed under another profile


def _rows(conn: sqlite3.Connection, sql: str, args: tuple[Any, ...] = ()) -> list[Row]:
    cursor = conn.execute(sql, args)
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info('{table}')")]


def _object(raw: object) -> dict[str, Any] | None:
    try:
        value = json.loads(raw) if isinstance(raw, (str, bytes)) else None
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def ledgered(conn: sqlite3.Connection) -> set[str]:
    """Sessions the gateway ledger references; a store older than the ledger has none."""
    tables, ids = _tables(conn), set()
    if "session_admissions" in tables:
        ids.update(r[0] for r in conn.execute("SELECT DISTINCT target_session_id FROM session_admissions"))
    if "worker_executions" in tables:
        ids.update(r[0] for r in conn.execute("SELECT DISTINCT session_id FROM worker_executions"))
    return ids


def crossed(conn: sqlite3.Connection, owner: str) -> Crossed:
    found = Crossed()
    held = ledgered(conn)
    for row in _rows(conn, "SELECT s.id, s.session_key, s.profile_name, s.parent_session_id, s.message_count,"
                           " p.session_key AS parent_key FROM sessions s LEFT JOIN sessions p ON p.id ="
                           " s.parent_session_id WHERE s.session_key LIKE 'agent:%' ORDER BY s.started_at, s.id"):
        mine = key_profile(row["session_key"])
        if mine is None:
            continue
        label = str(row["profile_name"] or "").strip() or None  # unowned is not a crossing
        if label is not None and label != mine:
            found.mislabelled.append({"id": row["id"], "session_key": row["session_key"], "profile_name": label,
                                      "key_profile": mine})
        if mine != owner:
            found.foreign.append({"id": row["id"], "session_key": row["session_key"], "key_profile": mine,
                                  "message_count": int(row["message_count"] or 0),
                                  "parent_session_id": row["parent_session_id"], "ledgered": row["id"] in held})
        parent = key_profile(row["parent_key"])
        if parent is not None and parent != mine:
            found.crossed_parents.append({"id": row["id"], "key_profile": mine,
                                          "parent_session_id": row["parent_session_id"], "parent_profile": parent})
    return found


def routing_rows(conn: sqlite3.Connection) -> list[Row]:
    return _rows(conn, "SELECT scope, session_key, entry_json, updated_at FROM gateway_routing"
                       " ORDER BY scope, session_key")


def routing_row(conn: sqlite3.Connection, scope: str, keys: Iterable[str]) -> Row | None:
    """The first of *keys* holding a routing row under *scope*."""
    for key in keys:
        if found := _rows(conn, "SELECT scope, session_key, entry_json, updated_at FROM gateway_routing"
                                " WHERE scope = ? AND session_key = ?", (scope, key)):
            return found[0]
    return None


def profile_less_topics(conn: sqlite3.Connection) -> list[Row]:
    """Telegram topic bindings labelled `default` whose key names a named profile (a multiplexer that did not yet
    stamp the routed profile wrote them). A table older than `profile_name` has nothing to relabel."""
    if ("telegram_dm_topic_bindings" not in _tables(conn)
            or "profile_name" not in _columns(conn, "telegram_dm_topic_bindings")):
        return []
    rows = _rows(conn, "SELECT chat_id, thread_id, session_key FROM telegram_dm_topic_bindings"
                       " WHERE profile_name = 'default' ORDER BY chat_id, thread_id")
    owned = [(row, key_profile(row["session_key"])) for row in rows]
    return [{**row, "key_profile": p} for row, p in owned if p not in (None, "default")]


def stale_receipts(conn: sqlite3.Connection, profile: str) -> list[str]:
    """Sessions already on *profile*'s namespace whose local or API receipt still routes `agent:main:`: what an
    older legacy-main rekey left (it renamed only the row). `rekey_legacy_main` aligns them."""
    prefix = namespace(profile)
    rows = conn.execute("SELECT s.id, m.value FROM state_meta m JOIN sessions s ON m.key IN (? || s.id, ? || s.id)"
                        " WHERE substr(s.session_key, 1, ?) = ?",
                        (POLICY_PREFIX, API_BINDING_PREFIX, len(prefix), prefix)).fetchall()
    return sorted({sid for sid, raw in rows
                   if str((_object(raw) or {}).get("route") or "").startswith(LEGACY_MAIN)})


def chat_profiles(conn: sqlite3.Connection, platform: str, chat_id: str) -> set[str]:
    """Profiles whose keyed sessions hold *(platform, chat_id)*: who owns a profile-less voice-mode entry."""
    rows = conn.execute("SELECT DISTINCT session_key FROM sessions WHERE source = ? AND chat_id = ?"
                        " AND session_key LIKE 'agent:%'", (platform, str(chat_id))).fetchall()
    return {p for (key,) in rows if (p := key_profile(key)) is not None}


def count_messages(conn: sqlite3.Connection, session_id: str) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = ?", (session_id,)).fetchone()[0])


# -- in-store fixers --------------------------------------------------------------------------------------------

def relabel(conn: sqlite3.Connection, ids: Iterable[str]) -> int:
    """`profile_name` set to the profile each row's own key names."""
    changed = 0
    for sid in ids:
        row = conn.execute("SELECT session_key FROM sessions WHERE id = ?", (sid,)).fetchone()
        if row is not None and (target := key_profile(row[0])) is not None:
            changed += conn.execute("UPDATE sessions SET profile_name = ? WHERE id = ? AND profile_name IS NOT ?",
                                    (target, sid, target)).rowcount
    return changed


def sever(conn: sqlite3.Connection, ids: Iterable[str]) -> int:
    """Children detached from a parent keyed under another profile, while the crossing still holds."""
    severed = 0
    for sid in ids:
        row = conn.execute("SELECT s.session_key, p.session_key FROM sessions s JOIN sessions p"
                           " ON p.id = s.parent_session_id WHERE s.id = ?", (sid,)).fetchone()
        if row is None:
            continue
        mine, theirs = key_profile(row[0]), key_profile(row[1])
        if mine is not None and theirs is not None and mine != theirs:
            severed += conn.execute("UPDATE sessions SET parent_session_id = NULL WHERE id = ?", (sid,)).rowcount
    return severed


def _rekey_origin(raw: str | None, profile: str) -> str | None:
    origin = _object(raw)
    if origin is None or origin.get("profile") == profile:
        return raw
    origin["profile"] = profile
    return json.dumps(origin)


def _rekey_entry(raw: str | None, new: str, profile: str) -> str | None:
    entry = _object(raw)
    if entry is None:
        return raw
    changed = False
    key = entry.get("session_key")
    if isinstance(key, str) and key.startswith(LEGACY_MAIN):
        entry["session_key"], changed = new + key[len(LEGACY_MAIN):], True
    origin = entry.get("origin")
    if isinstance(origin, dict) and origin.get("profile") != profile:
        origin["profile"], changed = profile, True
    return json.dumps(entry) if changed else raw


def _rekey_receipts(conn: sqlite3.Connection, ids: list[str], new: str, profile: str, routes: set[str]) -> None:
    for sid in ids:
        for prefix in (POLICY_PREFIX, API_BINDING_PREFIX):
            row = conn.execute("SELECT value FROM state_meta WHERE key = ?", (prefix + sid,)).fetchone()
            receipt = _object(row[0]) if row else None
            if receipt is None:
                continue
            changed = False
            route = receipt.get("route")
            if isinstance(route, str) and route.startswith(LEGACY_MAIN):
                routes.add(route)
                receipt["route"], changed = new + route[len(LEGACY_MAIN):], True
            entry = receipt.get("entry")
            if isinstance(entry, dict):
                key = entry.get("session_key")
                if isinstance(key, str) and key.startswith(LEGACY_MAIN):
                    routes.add(key)
                    entry["session_key"], changed = new + key[len(LEGACY_MAIN):], True
                origin = entry.get("origin")
                if isinstance(origin, dict) and origin.get("profile") != profile:
                    origin["profile"], changed = profile, True
            if changed:
                conn.execute("UPDATE state_meta SET value = ? WHERE key = ?", (json.dumps(receipt), prefix + sid))


def _rekey_routes(conn: sqlite3.Connection, routes: Iterable[str], new: str, profile: str) -> None:
    """Every routing row of *routes*, in every scope, to the profile's namespace; a row already under the new key
    wins and the legacy duplicate is dropped."""
    for route in sorted(routes):
        if not route.startswith(LEGACY_MAIN):
            continue
        moved = new + route[len(LEGACY_MAIN):]
        for rowid, scope, raw in conn.execute("SELECT rowid, scope, entry_json FROM gateway_routing"
                                              " WHERE session_key = ?", (route,)).fetchall():
            if conn.execute("SELECT 1 FROM gateway_routing WHERE scope = ? AND session_key = ? AND rowid <> ?",
                            (scope, moved, rowid)).fetchone():
                conn.execute("DELETE FROM gateway_routing WHERE rowid = ?", (rowid,))
            else:
                conn.execute("UPDATE gateway_routing SET session_key = ?, entry_json = ? WHERE rowid = ?",
                             (moved, _rekey_entry(raw, new, profile), rowid))


def rekey_legacy_main(conn: sqlite3.Connection, ids: Iterable[str], profile: str) -> int:
    """`agent:main:...` rows a standalone gateway wrote before its profile was multiplexed, moved to *profile*'s
    namespace with their local and API receipts and every routing row, in the caller's one transaction. A row an
    older rekey renamed gets its origin's profile aligned. Counts renamed session rows."""
    wanted, new = list(ids), namespace(profile)
    routes = {f"{LEGACY_MAIN}local:dm:{sid}" for sid in wanted}
    changed = 0
    for sid in wanted:
        row = conn.execute("SELECT session_key, origin_json FROM sessions WHERE id = ?", (sid,)).fetchone()
        if row is None:
            continue
        key, origin = row
        if isinstance(key, str) and key.startswith(LEGACY_MAIN):
            routes.add(key)
            changed += conn.execute("UPDATE sessions SET session_key = ?, profile_name = ?, origin_json = ?"
                                    " WHERE id = ? AND session_key = ?",
                                    (new + key[len(LEGACY_MAIN):], profile, _rekey_origin(origin, profile), sid,
                                     key)).rowcount
        elif isinstance(key, str) and key.startswith(new) and (fixed := _rekey_origin(origin, profile)) != origin:
            conn.execute("UPDATE sessions SET origin_json = ? WHERE id = ?", (fixed, sid))
    _rekey_receipts(conn, wanted, new, profile, routes)
    _rekey_routes(conn, routes, new, profile)
    return changed


def delete_routes(conn: sqlite3.Connection, rows: Iterable[tuple[str, str]]) -> int:
    return sum(conn.execute("DELETE FROM gateway_routing WHERE scope = ? AND session_key = ?", row).rowcount
               for row in rows)


def adopt_routes(conn: sqlite3.Connection, rows: Iterable[tuple[str, str, str, float]]) -> int:
    """Routing rows another store held for this one's index; an existing key wins (the gateway loads that one)."""
    return sum(conn.execute("INSERT OR IGNORE INTO gateway_routing (scope, session_key, entry_json, updated_at)"
                            " VALUES (?, ?, ?, ?)", row).rowcount for row in rows)


def relabel_topics(conn: sqlite3.Connection, rows: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """The key's profile stamped onto `default`-labelled bindings (and the chat's mode row when only the default
    one exists); a binding the named profile already holds makes the default one a stale duplicate, removed."""
    counts = {"bindings_relabelled": 0, "bindings_duplicates_removed": 0, "mode_rows_relabelled": 0}
    tables = _tables(conn)
    mode = "telegram_dm_topic_mode" in tables and "profile_name" in _columns(conn, "telegram_dm_topic_mode")
    for row in rows:
        target = key_profile(row["session_key"])
        if target in (None, "default"):
            continue
        chat, thread = row["chat_id"], row["thread_id"]
        if conn.execute("SELECT 1 FROM telegram_dm_topic_bindings WHERE profile_name = ? AND chat_id = ?"
                        " AND thread_id = ?", (target, chat, thread)).fetchone():
            counts["bindings_duplicates_removed"] += conn.execute(
                "DELETE FROM telegram_dm_topic_bindings WHERE profile_name = 'default' AND chat_id = ?"
                " AND thread_id = ?", (chat, thread)).rowcount
        else:
            counts["bindings_relabelled"] += conn.execute(
                "UPDATE telegram_dm_topic_bindings SET profile_name = ? WHERE profile_name = 'default'"
                " AND chat_id = ? AND thread_id = ?", (target, chat, thread)).rowcount
        if mode and conn.execute("SELECT 1 FROM telegram_dm_topic_mode WHERE profile_name = ? AND chat_id = ?",
                                 (target, chat)).fetchone() is None:
            counts["mode_rows_relabelled"] += conn.execute(
                "UPDATE telegram_dm_topic_mode SET profile_name = ? WHERE profile_name = 'default' AND chat_id = ?",
                (target, chat)).rowcount
    return counts


# -- moving a session between stores ----------------------------------------------------------------------------

def export_session(conn: sqlite3.Connection, session_id: str) -> Row | None:
    """Everything a target store needs to hold *session_id* as its own: the row, its pinned prompt and tools[]
    text, every message (inactive and compacted generations included) and its usage rows. Raises `Ledgered`
    when the ledger references it now (it may have gained a turn since the scan)."""
    found = _rows(conn, "SELECT * FROM sessions WHERE id = ?", (session_id,))
    if not found:
        return None
    if session_id in ledgered(conn):
        raise Ledgered(session_id)
    session = found[0]

    def pinned(digest: object) -> str | None:
        row = conn.execute("SELECT prompt FROM system_prompts WHERE hash = ?", (digest,)).fetchone() if digest else None
        return row[0] if row else None

    return {"session": session, "system_prompt": pinned(session.get("system_prompt_hash")),
            "tool_pin": pinned(session.get("tool_names")),
            "messages": _rows(conn, "SELECT * FROM messages WHERE session_id = ? ORDER BY id", (session_id,)),
            "usage": _rows(conn, "SELECT * FROM session_model_usage WHERE session_id = ?", (session_id,))}


def _pin(conn: sqlite3.Connection, digest: object, text: str | None) -> str | None:
    if text is None:
        return None
    conn.execute("INSERT OR IGNORE INTO system_prompts (hash, prompt) VALUES (?, ?)", (digest, text))
    return str(digest)


def _insert(conn: sqlite3.Connection, table: str, values: Mapping[str, Any],
            skip: frozenset[str] = frozenset()) -> None:
    """Columns this store lacks are dropped, never invented."""
    columns = [c for c in _columns(conn, table) if c in values and c not in skip]
    conn.execute(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                 [values[c] for c in columns])


type Imported = Literal["present", "imported"]


def import_session(conn: sqlite3.Connection, payload: Mapping[str, Any], profile: str) -> Imported:
    """*payload* inserted as *profile*'s own; `present` when the id is here already (an earlier run copied but did
    not delete). The parent link survives only when the parent is here. A title an unrelated row here holds gets
    the moved row's id tail: the resident keeps its name, the one this profile's clients resolve."""
    session = dict(payload["session"])
    sid = session["id"]
    if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (sid,)).fetchone():
        return "present"
    session["profile_name"] = profile
    parent = session.get("parent_session_id")
    if parent and conn.execute("SELECT 1 FROM sessions WHERE id = ?", (parent,)).fetchone() is None:
        session["parent_session_id"] = None
    title = session.get("title")
    if title is not None and conn.execute("SELECT 1 FROM sessions WHERE title = ?", (title,)).fetchone():
        suffix = f" ({sid[-12:]})"
        session["title"] = title[:TITLE_MAX - len(suffix)] + suffix
    session["system_prompt_hash"] = _pin(conn, session.get("system_prompt_hash"), payload.get("system_prompt"))
    tools = session.get("tool_names")
    if payload.get("tool_pin") is not None or len(tools or "") == 64:
        # A pin hash means nothing in this store: the pin goes along, an unresolvable one is dropped.
        session["tool_names"] = _pin(conn, tools, payload.get("tool_pin"))
    _insert(conn, "sessions", session)
    for message in payload.get("messages") or ():
        _insert(conn, "messages", {**message, "session_id": sid}, _MESSAGE_SKIP)
    for usage in payload.get("usage") or ():
        _insert(conn, "session_model_usage", {**usage, "session_id": sid})
    return "imported"


def delete_moved(conn: sqlite3.Connection, session_id: str) -> bool:
    """A session this store no longer owns, removed once the target holds it. Children left here are detached
    (as a session delete does); its id is not retired: the conversation lives on in the other store."""
    if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
        return False
    conn.execute("UPDATE sessions SET parent_session_id = NULL WHERE parent_session_id = ?", (session_id,))
    conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
    conn.execute("DELETE FROM session_model_usage WHERE session_id = ?", (session_id,))
    conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    conn.execute("DELETE FROM system_prompts WHERE NOT EXISTS (SELECT 1 FROM sessions s WHERE"
                 " s.system_prompt_hash = system_prompts.hash OR s.tool_names = system_prompts.hash)")
    return True
