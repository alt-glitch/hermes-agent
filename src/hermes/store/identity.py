"""A named profile's identity inside one `state.db`: moved when the profile is renamed, settled
when it is deleted.

The identity has three shapes in the file: the `agent:<profile>:` namespace at the head of session
keys (sessions, gateway routing, delivery obligations, topic bindings, the route and entry of a
session receipt in `state_meta`), owner tags (`sessions.profile_name`, `gateway_heartbeats.profile`,
`delivery_obligations.adapter_profile`, the topic tables' `profile_name`), and the `profile` of a
stored origin. A rename moves every shape in one transaction; a delete removes the bookkeeping
(routing, heartbeats, topic rows), abandons pending deliveries and keeps session rows.

The gateway creates `delivery_obligations` and the telegram topic tables lazily, and older ones
lack a column: a facet whose table or column is missing is skipped. Matching is exact (a literal
prefix, owner tags by equality).
"""

import json
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hermes.store.db import Database, StoreError
from hermes.store.retirement import API_BINDING_PREFIX
from hermes.store.sessions import open_state, open_state_reader

POLICY_PREFIX = "gateway.local_policy.v1:"
CONFIG_REFERENCE_PREFIX = "profile-config-v1:"
_LAZY_TABLES = ("telegram_dm_topic_mode", "telegram_dm_topic_bindings", "delivery_obligations")


class IdentityCollision(StoreError, ValueError):
    """The new name already holds identity the rename would move onto it; nothing was written."""


def open_existing_state(home_path: Path) -> Database | None:
    """The profile's `state.db` for writing, or None when it has none. A file this code does not
    write (another schema version, not SQLite) raises before anything is written; never creates."""
    reader = open_state_reader(home_path)
    if reader is None:
        return None
    reader.close()
    return open_state(home_path)


def _columns(conn: sqlite3.Connection) -> dict[str, set[str]]:
    """Column sets of the lazily created tables that exist."""
    marks = ", ".join("?" for _ in _LAZY_TABLES)
    present = {r[0] for r in conn.execute(
        f"SELECT name FROM sqlite_master WHERE type='table' AND name IN ({marks})", _LAZY_TABLES)}
    return {t: {r[1] for r in conn.execute(f"PRAGMA table_info('{t}')")} for t in _LAZY_TABLES if t in present}


def _moved(key: object, old: str, new: str) -> str | None:
    prefix = f"agent:{old}:"
    return f"agent:{new}:{key[len(prefix):]}" if isinstance(key, str) and key.startswith(prefix) else None


def _move_entry(entry: dict[str, Any], old: str, new: str) -> bool:
    """A serialized routing entry moved to *new*: its key namespace and its origin's profile."""
    changed = False
    if (key := _moved(entry.get("session_key"), old, new)) is not None:
        entry["session_key"], changed = key, True
    origin = entry.get("origin")
    if isinstance(origin, dict) and origin.get("profile") == old:
        origin["profile"], changed = new, True
    return changed


def _encodable(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _dump(value: dict[str, Any]) -> str:
    """JSON text as the gateway writes it (non-ASCII as is). A value holding a lone surrogate (read
    from an escaped `\\udXXX`) stays escaped: one such cell must not abort the move of every other."""
    text = json.dumps(value, ensure_ascii=False)
    return text if _encodable(text) else json.dumps(value)


def _object(raw: object) -> dict[str, Any] | None:
    """The JSON object a cell holds, or None for anything else (a number, garbage, NULL, text that is
    not UTF-8: read leniently, it must never be written back)."""
    if not isinstance(raw, (str, bytes)) or (isinstance(raw, str) and not _encodable(raw)):
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _rebind(payload: dict[str, Any], homes: tuple[str, str]) -> bool:
    """A frozen credential reference stamped by the departed home points at the moved one."""
    policy = payload.get("policy")
    ref = policy.get("config_secret_ref") if isinstance(policy, dict) else None
    if not isinstance(ref, str) or not ref.startswith(CONFIG_REFERENCE_PREFIX):
        return False
    source = _object(ref[len(CONFIG_REFERENCE_PREFIX):])
    if source is None or source.get("home") != homes[0] or source.get("profile") != homes[0]:
        return False
    assert isinstance(policy, dict)
    policy["config_secret_ref"] = CONFIG_REFERENCE_PREFIX + json.dumps(
        dict(source, home=homes[1], profile=homes[1]), sort_keys=True)
    return True


def _move_receipts(conn: sqlite3.Connection, prefix: str, old: str, new: str,
                   homes: tuple[str, str] | None) -> None:
    for rowid, raw in conn.execute("SELECT rowid, value FROM state_meta WHERE key GLOB ?", (prefix + "*",)).fetchall():
        if (payload := _object(raw)) is None:
            continue
        changed = False
        if (route := _moved(payload.get("route"), old, new)) is not None:
            payload["route"], changed = route, True
        entry = payload.get("entry")
        changed = (isinstance(entry, dict) and _move_entry(entry, old, new)) or changed
        changed = (homes is not None and _rebind(payload, homes)) or changed
        if changed:
            conn.execute("UPDATE state_meta SET value=? WHERE rowid=?", (_dump(payload), rowid))


def _refuse_collisions(conn: sqlite3.Connection, old: str, new: str, lazy: dict[str, set[str]]) -> None:
    old_ns, new_ns = f"agent:{old}:", f"agent:{new}:"
    n = len(old_ns)
    hit = conn.execute(
        "SELECT o.scope, ? || substr(o.session_key, ?) FROM gateway_routing o JOIN gateway_routing t "
        "ON t.scope = o.scope AND t.session_key = ? || substr(o.session_key, ?) WHERE substr(o.session_key, 1, ?) = ? "
        "LIMIT 1", (new_ns, n + 1, new_ns, n + 1, n, old_ns)).fetchone()
    if hit is not None:
        raise IdentityCollision(f"profile routing collision in scope {hit[0]!r}: {hit[1]!r}")
    for table, keys in (("telegram_dm_topic_mode", ("chat_id",)),
                        ("telegram_dm_topic_bindings", ("chat_id", "thread_id"))):
        if "profile_name" not in lazy.get(table, set()):
            continue
        same = " AND ".join(f"t.{k} = o.{k}" for k in keys)
        if conn.execute(f"SELECT 1 FROM {table} o JOIN {table} t ON t.profile_name = ? AND {same} "
                        "WHERE o.profile_name = ? LIMIT 1", (new, old)).fetchone():
            raise IdentityCollision(f"profile identity collision in {table}")


def _lenient(conn: sqlite3.Connection, change: Callable[[], None]) -> None:
    """Run *change* reading text that is not UTF-8 as lone surrogates, so one such cell reads (and is
    left alone, or written back escaped) instead of failing the whole read."""
    factory = conn.text_factory
    conn.text_factory = lambda raw: raw.decode("utf-8", "surrogateescape")
    try:
        change()
    finally:
        conn.text_factory = factory


def rekey_profile(db: Database, old: str, new: str, *, home: Path | None = None,
                  before_commit: Callable[[], None] | None = None) -> None:
    """Move profile *old*'s identity to *new* in one write. *home* is the directory whose file this
    is: when it is the renamed profile's own, credential references its old path stamped move too.
    Raises `IdentityCollision` before any write; a repeat finds nothing to move.
    A host can keep new routes invisible until the profile's own history is ready.
    A failed publication rolls back this file's transaction."""
    if not old or not new or old == new:
        return
    homes = (str(home.with_name(old)), str(home)) if home is not None and home.name == new else None

    def change(conn: sqlite3.Connection) -> None:
        _lenient(conn, lambda: _rekey(conn, old, new, homes))
        if before_commit is not None:
            before_commit()

    db.write(change)


def _rekey(conn: sqlite3.Connection, old: str, new: str, homes: tuple[str, str] | None) -> None:
    old_ns, new_ns = f"agent:{old}:", f"agent:{new}:"
    n = len(old_ns)
    move, lazy = (new_ns, n + 1, n, old_ns), _columns(conn)
    _refuse_collisions(conn, old, new, lazy)
    conn.execute("UPDATE sessions SET profile_name = ? WHERE profile_name = ?", (new, old))
    conn.execute("UPDATE gateway_heartbeats SET profile = ? WHERE profile = ?", (new, old))
    conn.execute("UPDATE sessions SET session_key = ? || substr(session_key, ?) WHERE substr(session_key, 1, ?) = ?",
                 move)
    for rowid, raw in conn.execute("SELECT rowid, origin_json FROM sessions WHERE origin_json IS NOT NULL").fetchall():
        origin = _object(raw)
        if origin is not None and origin.get("profile") == old:
            origin["profile"] = new
            conn.execute("UPDATE sessions SET origin_json = ? WHERE rowid = ?", (_dump(origin), rowid))
    delivery = lazy.get("delivery_obligations", set())
    if "adapter_profile" in delivery:
        conn.execute("UPDATE delivery_obligations SET adapter_profile = ? WHERE adapter_profile = ?", (new, old))
    if delivery:
        conn.execute("UPDATE delivery_obligations SET session_key = ? || substr(session_key, ?) "
                     "WHERE substr(session_key, 1, ?) = ?", move)
    for table in ("telegram_dm_topic_mode", "telegram_dm_topic_bindings"):
        if "profile_name" in lazy.get(table, set()):
            conn.execute(f"UPDATE {table} SET profile_name = ? WHERE profile_name = ?", (new, old))
    if "session_key" in lazy.get("telegram_dm_topic_bindings", set()):
        conn.execute("UPDATE telegram_dm_topic_bindings SET session_key = ? || substr(session_key, ?) "
                     "WHERE substr(session_key, 1, ?) = ?", move)
    for rowid, raw in conn.execute("SELECT rowid, entry_json FROM gateway_routing "
                                        "WHERE substr(session_key, 1, ?) = ?", (n, old_ns)).fetchall():
        entry, moved = _object(raw) if raw else None, None
        if entry is not None:  # re-written whole, as the gateway writes it; garbage stays as it was
            _move_entry(entry, old, new)
            moved = _dump(entry)
        conn.execute("UPDATE gateway_routing SET session_key = ? || substr(session_key, ?), "
                     "entry_json = COALESCE(?, entry_json) WHERE rowid = ?", (new_ns, n + 1, moved, rowid))
    _move_receipts(conn, API_BINDING_PREFIX, old, new, None)
    _move_receipts(conn, POLICY_PREFIX, old, new, homes)


def purge_profile(db: Database, name: str, *, before_commit: Callable[[], None] | None = None) -> None:
    """Settle deleted profile *name*'s identity in one write; session rows stay.
    Keep the routes if the host cannot remove the profile."""
    def change(conn: sqlite3.Connection) -> None:
        _lenient(conn, lambda: _purge(conn, name))
        if before_commit is not None:
            before_commit()

    if name:
        db.write(change)


def _purge(conn: sqlite3.Connection, name: str) -> None:
    ns = f"agent:{name}:"
    n, lazy = len(ns), _columns(conn)
    conn.execute("DELETE FROM gateway_routing WHERE substr(session_key, 1, ?) = ?", (n, ns))
    conn.execute("DELETE FROM gateway_heartbeats WHERE profile = ?", (name,))
    if (delivery := lazy.get("delivery_obligations")) is not None:
        # Abandoned, never deleted: pending delivery state; delivered history stays as it was.
        owner = "adapter_profile = ? OR " if "adapter_profile" in delivery else ""
        conn.execute(f"UPDATE delivery_obligations SET state='abandoned', updated_at=? WHERE ({owner}"
                     "substr(session_key, 1, ?) = ?) AND state NOT IN ('delivered', 'abandoned')",
                     (time.time(), *((name,) if owner else ()), n, ns))
    if "profile_name" in lazy.get("telegram_dm_topic_mode", set()):
        conn.execute("DELETE FROM telegram_dm_topic_mode WHERE profile_name = ?", (name,))
    bindings = lazy.get("telegram_dm_topic_bindings", set())
    if "session_key" in bindings:
        owner = "profile_name = ? OR " if "profile_name" in bindings else ""
        conn.execute(f"DELETE FROM telegram_dm_topic_bindings WHERE {owner}substr(session_key, 1, ?) = ?",
                     (*((name,) if owner else ()), n, ns))
