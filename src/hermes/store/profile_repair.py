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
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from hermes.core.ids import SessionId
from hermes.core.json import JsonObject, as_object
from hermes.store.db import StoreError
from hermes.store.identity import POLICY_PREFIX
from hermes.store.retirement import API_BINDING_PREFIX
from hermes.store.sessions import TITLE_MAX

LEGACY_MAIN = "agent:main:"
# A moved message gets the target's own id; its display order pointed at a source id and is recomputed by the
# target's insert trigger from the message's content identity.
_MESSAGE_SKIP = frozenset({"id", "display_order"})

type Cell = str | int | float | bytes | None
type Columns = dict[str, Cell]
type Imported = Literal["present", "imported"]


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


@dataclass(frozen=True, slots=True)
class Mislabelled:
    """`profile_name` names another profile than the row's own key."""
    id: SessionId
    session_key: str
    profile_name: str
    key_profile: str


@dataclass(frozen=True, slots=True)
class Foreign:
    """The key's profile is not the store's: a row the routed profile never reads."""
    id: SessionId
    session_key: str
    key_profile: str
    message_count: int
    parent_session_id: str | None
    ledgered: bool


@dataclass(frozen=True, slots=True)
class CrossedParent:
    """Child and parent are keyed under different profiles."""
    id: SessionId
    key_profile: str
    parent_session_id: str
    parent_profile: str


@dataclass(slots=True)
class Crossed:
    """Keyed rows of one store whose identity disagrees. A row can be in more than one list."""
    mislabelled: list[Mislabelled] = field(default_factory=list)
    foreign: list[Foreign] = field(default_factory=list)
    crossed_parents: list[CrossedParent] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Route:
    """One `gateway_routing` row."""
    scope: str
    session_key: str
    entry_json: str | None
    updated_at: float


@dataclass(frozen=True, slots=True)
class Topic:
    """A Telegram topic binding labelled `default` whose key names *key_profile*."""
    chat_id: str
    thread_id: str
    session_key: str
    key_profile: str


@dataclass(frozen=True, slots=True)
class Moved:
    """Everything a target store needs to hold a session as its own."""
    session: Columns
    system_prompt: str | None
    tool_pin: str | None
    messages: list[Columns]
    usage: list[Columns]

    @property
    def id(self) -> SessionId:
        return SessionId(str(self.session["id"]))

    @property
    def parent(self) -> str | None:
        parent = self.session.get("parent_session_id")
        return parent if isinstance(parent, str) and parent else None


def _rows(conn: sqlite3.Connection, sql: str, args: tuple[Cell, ...] = ()) -> list[Columns]:
    cursor = conn.execute(sql, args)
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info('{table}')")]


def _object(raw: object) -> JsonObject | None:
    try:
        return as_object(json.loads(raw)) if isinstance(raw, (str, bytes)) else None
    except ValueError:
        return None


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
    rows = conn.execute("SELECT s.id, s.session_key, s.profile_name, s.parent_session_id, s.message_count,"
                        " p.session_key FROM sessions s LEFT JOIN sessions p ON p.id = s.parent_session_id"
                        " WHERE s.session_key LIKE 'agent:%' ORDER BY s.started_at, s.id").fetchall()
    for raw_id, key, stored, parent, count, parent_key in rows:
        sid, mine = SessionId(raw_id), key_profile(key)
        if mine is None:
            continue
        label = str(stored or "").strip()  # unowned is not a crossing
        if label and label != mine:
            found.mislabelled.append(Mislabelled(sid, key, label, mine))
        if mine != owner:
            found.foreign.append(Foreign(sid, key, mine, int(count or 0), parent, sid in held))
        theirs = key_profile(parent_key)
        if theirs is not None and theirs != mine:
            found.crossed_parents.append(CrossedParent(sid, mine, parent, theirs))
    return found


def routes(conn: sqlite3.Connection) -> list[Route]:
    return [Route(*row) for row in conn.execute("SELECT scope, session_key, entry_json, updated_at FROM gateway_routing"
                                                " ORDER BY scope, session_key")]


def route(conn: sqlite3.Connection, scope: str, keys: Iterable[str]) -> Route | None:
    """The first of *keys* holding a routing row under *scope*."""
    for key in keys:
        row = conn.execute("SELECT scope, session_key, entry_json, updated_at FROM gateway_routing"
                           " WHERE scope = ? AND session_key = ?", (scope, key)).fetchone()
        if row is not None:
            return Route(*row)
    return None


def profile_less_topics(conn: sqlite3.Connection) -> list[Topic]:
    """Telegram topic bindings labelled `default` whose key names a named profile (a multiplexer that did not yet
    stamp the routed profile wrote them). A table older than `profile_name` has nothing to relabel."""
    if ("telegram_dm_topic_bindings" not in _tables(conn)
            or "profile_name" not in _columns(conn, "telegram_dm_topic_bindings")):
        return []
    rows = conn.execute("SELECT chat_id, thread_id, session_key FROM telegram_dm_topic_bindings"
                        " WHERE profile_name = 'default' ORDER BY chat_id, thread_id").fetchall()
    owned = [(chat, thread, key, key_profile(key)) for chat, thread, key in rows]
    return [Topic(chat, thread, key, owner) for chat, thread, key, owner in owned
            if owner is not None and owner != "default"]


def stale_receipts(conn: sqlite3.Connection, profile: str) -> list[SessionId]:
    """Sessions already on *profile*'s namespace whose local or API receipt still routes `agent:main:`: what an
    older legacy-main rekey left (it renamed only the row). `rekey_legacy_main` aligns them."""
    prefix = namespace(profile)
    rows = conn.execute("SELECT s.id, m.value FROM state_meta m JOIN sessions s ON m.key IN (? || s.id, ? || s.id)"
                        " WHERE substr(s.session_key, 1, ?) = ?",
                        (POLICY_PREFIX, API_BINDING_PREFIX, len(prefix), prefix)).fetchall()
    return sorted({SessionId(sid) for sid, raw in rows
                   if str((_object(raw) or {}).get("route") or "").startswith(LEGACY_MAIN)})


def chat_profiles(conn: sqlite3.Connection, platform: str, chat_id: str) -> set[str]:
    """Profiles whose keyed sessions hold *(platform, chat_id)*: who owns a profile-less voice-mode entry."""
    rows = conn.execute("SELECT DISTINCT session_key FROM sessions WHERE source = ? AND chat_id = ?"
                        " AND session_key LIKE 'agent:%'", (platform, str(chat_id))).fetchall()
    return {p for (key,) in rows if (p := key_profile(key)) is not None}


def count_messages(conn: sqlite3.Connection, session_id: SessionId) -> int:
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


def _rekeyed(key: object, new: str) -> str | None:
    return new + key[len(LEGACY_MAIN):] if isinstance(key, str) and key.startswith(LEGACY_MAIN) else None


def _rekey_entry(entry: JsonObject, new: str, profile: str, legacy: set[str] | None = None) -> bool:
    """A routing entry's key moved to the profile's namespace and its origin stamped with the profile; the old key
    is added to *legacy*."""
    changed = False
    old = entry.get("session_key")
    if (key := _rekeyed(old, new)) is not None:
        if legacy is not None:
            legacy.add(str(old))
        entry["session_key"], changed = key, True
    origin = as_object(entry.get("origin"))
    if origin is not None and origin.get("profile") != profile:
        origin["profile"], changed = profile, True
    return changed


def _rekey_receipts(conn: sqlite3.Connection, ids: list[str], new: str, profile: str, legacy: set[str]) -> None:
    for sid in ids:
        for prefix in (POLICY_PREFIX, API_BINDING_PREFIX):
            row = conn.execute("SELECT value FROM state_meta WHERE key = ?", (prefix + sid,)).fetchone()
            receipt = _object(row[0]) if row else None
            if receipt is None:
                continue
            changed = False
            old = receipt.get("route")
            if (moved := _rekeyed(old, new)) is not None:
                legacy.add(str(old))
                receipt["route"], changed = moved, True
            entry = as_object(receipt.get("entry"))
            changed = (entry is not None and _rekey_entry(entry, new, profile, legacy)) or changed
            if changed:
                conn.execute("UPDATE state_meta SET value = ? WHERE key = ?", (json.dumps(receipt), prefix + sid))


def _rekey_routes(conn: sqlite3.Connection, legacy: Iterable[str], new: str, profile: str) -> None:
    """Every routing row of the *legacy* keys, in every scope, to the profile's namespace; a row already under the
    new key wins and the legacy duplicate is dropped."""
    for old in sorted(legacy):
        if (moved := _rekeyed(old, new)) is None:
            continue
        for rowid, scope, raw in conn.execute("SELECT rowid, scope, entry_json FROM gateway_routing"
                                              " WHERE session_key = ?", (old,)).fetchall():
            if conn.execute("SELECT 1 FROM gateway_routing WHERE scope = ? AND session_key = ? AND rowid <> ?",
                            (scope, moved, rowid)).fetchone():
                conn.execute("DELETE FROM gateway_routing WHERE rowid = ?", (rowid,))
                continue
            entry = _object(raw)
            if entry is not None and _rekey_entry(entry, new, profile):
                raw = json.dumps(entry)
            conn.execute("UPDATE gateway_routing SET session_key = ?, entry_json = ? WHERE rowid = ?",
                         (moved, raw, rowid))


def rekey_legacy_main(conn: sqlite3.Connection, ids: Iterable[str], profile: str) -> int:
    """`agent:main:...` rows a standalone gateway wrote before its profile was multiplexed, moved to *profile*'s
    namespace with their local and API receipts and every routing row, in the caller's one transaction. A row an
    older rekey renamed gets its origin's profile aligned. Counts renamed session rows."""
    wanted, new = list(ids), namespace(profile)
    legacy = {f"{LEGACY_MAIN}local:dm:{sid}" for sid in wanted}
    changed = 0
    for sid in wanted:
        row = conn.execute("SELECT session_key, origin_json FROM sessions WHERE id = ?", (sid,)).fetchone()
        if row is None:
            continue
        key, origin = row
        if (moved := _rekeyed(key, new)) is not None:
            legacy.add(key)
            changed += conn.execute("UPDATE sessions SET session_key = ?, profile_name = ?, origin_json = ?"
                                    " WHERE id = ? AND session_key = ?",
                                    (moved, profile, _rekey_origin(origin, profile), sid, key)).rowcount
        elif isinstance(key, str) and key.startswith(new) and (fixed := _rekey_origin(origin, profile)) != origin:
            conn.execute("UPDATE sessions SET origin_json = ? WHERE id = ?", (fixed, sid))
    _rekey_receipts(conn, wanted, new, profile, legacy)
    _rekey_routes(conn, legacy, new, profile)
    return changed


def delete_routes(conn: sqlite3.Connection, rows: Iterable[Route]) -> int:
    return sum(conn.execute("DELETE FROM gateway_routing WHERE scope = ? AND session_key = ?",
                            (row.scope, row.session_key)).rowcount for row in rows)


def adopt_routes(conn: sqlite3.Connection, rows: Iterable[Route]) -> int:
    """Routing rows another store held for this one's index; an existing key wins (the gateway loads that one)."""
    return sum(conn.execute("INSERT OR IGNORE INTO gateway_routing (scope, session_key, entry_json, updated_at)"
                            " VALUES (?, ?, ?, ?)", (row.scope, row.session_key, row.entry_json, row.updated_at))
               .rowcount for row in rows)


def relabel_topics(conn: sqlite3.Connection, rows: Iterable[Topic]) -> dict[str, int]:
    """The key's profile stamped onto `default`-labelled bindings (and the chat's mode row when only the default
    one exists); a binding the named profile already holds makes the default one a stale duplicate, removed."""
    counts = {"bindings_relabelled": 0, "bindings_duplicates_removed": 0, "mode_rows_relabelled": 0}
    mode = ("telegram_dm_topic_mode" in _tables(conn)
            and "profile_name" in _columns(conn, "telegram_dm_topic_mode"))
    for row in rows:
        target = key_profile(row.session_key)
        if target in (None, "default"):
            continue
        chat, thread = row.chat_id, row.thread_id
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

def export_session(conn: sqlite3.Connection, session_id: SessionId) -> Moved | None:
    """The row, its pinned prompt and tools[] text, every message (inactive and compacted generations included) and
    its usage rows. Raises `Ledgered` when the ledger references it now (it may have gained a turn since the scan)."""
    found = _rows(conn, "SELECT * FROM sessions WHERE id = ?", (session_id,))
    if not found:
        return None
    if session_id in ledgered(conn):
        raise Ledgered(session_id)
    session = found[0]

    def pinned(digest: Cell) -> str | None:
        row = conn.execute("SELECT prompt FROM system_prompts WHERE hash = ?", (digest,)).fetchone() if digest else None
        return row[0] if row else None

    return Moved(session, pinned(session.get("system_prompt_hash")), pinned(session.get("tool_names")),
                 _rows(conn, "SELECT * FROM messages WHERE session_id = ? ORDER BY id", (session_id,)),
                 _rows(conn, "SELECT * FROM session_model_usage WHERE session_id = ?", (session_id,)))


def _pin(conn: sqlite3.Connection, digest: Cell, text: str | None) -> str | None:
    if text is None:
        return None
    conn.execute("INSERT OR IGNORE INTO system_prompts (hash, prompt) VALUES (?, ?)", (digest, text))
    return str(digest)


def _insert(conn: sqlite3.Connection, table: str, values: Columns, skip: frozenset[str] = frozenset()) -> None:
    """Columns this store lacks are dropped, never invented."""
    columns = [c for c in _columns(conn, table) if c in values and c not in skip]
    conn.execute(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                 [values[c] for c in columns])


def import_session(conn: sqlite3.Connection, moved: Moved, profile: str) -> Imported:
    """*moved* inserted as *profile*'s own; `present` when the id is here already (an earlier run copied but did
    not delete). The parent link survives only when the parent is here. A title an unrelated row here holds gets
    the moved row's id tail: the resident keeps its name, the one this profile's clients resolve."""
    session, sid = dict(moved.session), moved.id
    if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (sid,)).fetchone():
        return "present"
    session["profile_name"] = profile
    if moved.parent and conn.execute("SELECT 1 FROM sessions WHERE id = ?", (moved.parent,)).fetchone() is None:
        session["parent_session_id"] = None
    title = session.get("title")
    if isinstance(title, str) and conn.execute("SELECT 1 FROM sessions WHERE title = ?", (title,)).fetchone():
        suffix = f" ({sid[-12:]})"
        session["title"] = title[:TITLE_MAX - len(suffix)] + suffix
    session["system_prompt_hash"] = _pin(conn, session.get("system_prompt_hash"), moved.system_prompt)
    tools = session.get("tool_names")
    if moved.tool_pin is not None or (isinstance(tools, str) and len(tools) == 64):
        # A pin hash means nothing in this store: the pin goes along, an unresolvable one is dropped.
        session["tool_names"] = _pin(conn, tools, moved.tool_pin)
    _insert(conn, "sessions", session)
    for message in moved.messages:
        _insert(conn, "messages", {**message, "session_id": sid}, _MESSAGE_SKIP)
    for usage in moved.usage:
        _insert(conn, "session_model_usage", {**usage, "session_id": sid})
    return "imported"


def delete_moved(conn: sqlite3.Connection, session_id: SessionId) -> bool:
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
