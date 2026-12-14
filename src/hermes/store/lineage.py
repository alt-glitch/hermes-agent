"""Which sessions of `state.db` are one conversation, computed from the rows as `main` does it.

Compression ends a session and carries the conversation on in a child row (`parent_session_id`),
so the conversation a user sees is a chain of segments under one root session. Nothing stores the
answer: every reader derives it from `sessions` with the rule below, on `main`'s schema as it is.

The rule, `continues(child, parent)`: the child carries the parent's conversation on when

- the parent ended in compression;
- no fork marker of the child names the parent: `_branched_from` (a /branch), `_delegate_from` (a
  subagent run), `_reset_from` (a /new). Compression copies the parent's `model_config`, so a
  marker naming some other row is inherited and says nothing about this edge;
- the child is not a tool session;
- the child is not a subagent's row under a chat: a row a subagent created (`_delegate_from`, or
  `created_source = 'subagent'`, unless a /new or an adoption made it the chat's) continues only
  a parent that is itself a worker's row.

A root continues no parent. A session whose walk up never reaches a root (a ring of parents in a
damaged file, or a row hanging below one) is its own root and its conversation's only member.

The SQL here is text over table aliases for other queries to embed, plus the three questions a
caller asks of one conversation: `root_of`, `members`, `activity`.
"""

import json
import sqlite3
import time
from collections.abc import Iterable
from typing import Final

from hermes.core.ids import SessionId

WINDOW: Final = (0.0, 4200000000.0)
"""Trusted epoch seconds: a garbage cell ranks nowhere."""
IN_WINDOW: Final = f"BETWEEN {WINDOW[0]!r} AND {WINDOW[1]!r}"


def _marker(alias: str, key: str) -> str:
    """The fork marker *key* of *alias*'s `model_config`; NULL when absent or the cell is not JSON."""
    config = f"{alias}.model_config"
    return f"json_extract(CASE WHEN json_valid({config}) THEN {config} ELSE json_object() END, '$.{key}')"


def _worker_row(alias: str) -> str:
    """A subagent's own segment, however an older row records it, unless a chat adopted it."""
    return (f"((COALESCE({alias}.created_source, '') = 'subagent' OR COALESCE({alias}.source, '') = 'subagent'"
            f" OR COALESCE({_marker(alias, '_delegate_from')}, '') <> '')"
            f" AND {_marker(alias, '_chat_adopted')} IS NULL)")


def _subagent_created(alias: str) -> str:
    """A row a subagent created that no /new or adoption handed to the chat."""
    return (f"((COALESCE({_marker(alias, '_delegate_from')}, '') <> ''"
            f" OR COALESCE({alias}.created_source, '') = 'subagent')"
            f" AND {_marker(alias, '_reset_from')} IS NULL AND {_marker(alias, '_chat_adopted')} IS NULL)")


def continues(child: str, parent: str) -> str:
    """SQL true when session *child* carries on the conversation of its parent row *parent*
    (two table aliases; the caller joins them on `child.parent_session_id = parent.id`)."""
    c, p = child, parent
    return (f"({p}.end_reason = 'compression'"
            f" AND COALESCE({_marker(c, '_branched_from')}, '') != {p}.id"
            f" AND COALESCE({_marker(c, '_delegate_from')}, '') != {p}.id"
            f" AND COALESCE({_marker(c, '_reset_from')}, '') != {p}.id"
            f" AND COALESCE({c}.source, '') != 'tool'"
            f" AND NOT (NOT {_worker_row(p)} AND {_subagent_created(c)}))")


def is_root(alias: str) -> str:
    """SQL true when session *alias* continues no parent (it starts a conversation)."""
    return (f"NOT EXISTS (SELECT 1 FROM sessions lineage_parent WHERE lineage_parent.id = {alias}.parent_session_id"
            f" AND {continues(alias, 'lineage_parent')})")


def freshest(alias: str) -> str:
    """SQL for when session *alias* was last active: the newer of its activity stamp and its newest
    message, else its start; each only inside the trusted window, NULL when none is."""
    return (f"COALESCE((SELECT MAX(lineage_v.v) FROM (SELECT {alias}.last_activity_at AS v UNION ALL"
            f" SELECT MAX(lineage_m.timestamp) FROM messages lineage_m WHERE lineage_m.session_id = {alias}.id"
            f" AND lineage_m.timestamp {IN_WINDOW}) lineage_v WHERE lineage_v.v {IN_WINDOW}),"
            f" CASE WHEN {alias}.started_at {IN_WINDOW} THEN {alias}.started_at END)")


# Every session with its conversation's root, for a whole-table listing: CTE definitions for a
# `WITH RECURSIVE` clause naming `lineage_walk(id, root)` (the sessions of conversations longer than
# one segment) and `lineage(id, root)` (every session). Only a root that ended in compression can
# have a continuation, so the walk starts from those few (as `main`'s listing seeds its chain walk);
# every session the walk never reaches is its own root: a one-segment conversation, or a row in a
# ring of parents or below one.
WALK: Final = f"""lineage_walk(id, root) AS (
    SELECT s.id, s.id FROM sessions s WHERE s.end_reason = 'compression' AND {is_root('s')}
    UNION
    SELECT c.id, w.root FROM lineage_walk w JOIN sessions p ON p.id = w.id
    JOIN sessions c ON c.parent_session_id = p.id WHERE {continues('c', 'p')}),
lineage(id, root) AS (
    SELECT id, root FROM lineage_walk
    UNION ALL
    SELECT s.id, s.id FROM sessions s WHERE s.id NOT IN (SELECT id FROM lineage_walk))"""

# SQL true when session *alias* starts a conversation of its own (needs `WALK` in the clause): it
# is not a later segment of a walked conversation.
def listed_root(alias: str) -> str:
    return f"{alias}.id NOT IN (SELECT id FROM lineage_walk WHERE root <> id)"


# The activity of each conversation longer than one segment, the freshest of its members (needs
# `WALK` before it): a listing joins it and falls back to the row's own `freshest`.
CHAIN_ACTIVITY: Final = f"""lineage_chain_activity(root, at) AS (
    SELECT w.root, MAX({freshest('m')}) FROM lineage_walk w JOIN sessions m ON m.id = w.id GROUP BY w.root)"""

# Each root's activity, the freshest of its members (needs `WALK` before it in the same clause).
ACTIVITY: Final = f"""{CHAIN_ACTIVITY},
lineage_activity(root, at) AS (
    SELECT root, at FROM lineage_chain_activity
    UNION ALL
    SELECT s.id, {freshest('s')} FROM sessions s WHERE s.id NOT IN (SELECT id FROM lineage_walk))"""


def members_walk(roots: str) -> str:
    """CTE definition `lineage_members(root, id)` for a `WITH RECURSIVE` clause: each root id the
    query *roots* yields, paired with every member of its conversation (itself included). A root
    that continues a parent (one the whole-table walk never reaches) is its only member."""
    return f"""lineage_members(root, id, walks) AS (
    SELECT r.id, r.id, {is_root('r')} FROM sessions r WHERE r.id IN ({roots})
    UNION
    SELECT m.root, c.id, 1 FROM lineage_members m JOIN sessions p ON p.id = m.id
    JOIN sessions c ON c.parent_session_id = p.id WHERE m.walks AND {continues('c', 'p')})"""


def _root_walk(ident: str) -> str:
    """CTEs walking one session expression up to the root, or itself for a broken cycle."""
    return f"""lineage_up(id) AS (
    SELECT id FROM sessions WHERE id = {ident}
    UNION
    SELECT p.id FROM lineage_up u JOIN sessions c ON c.id = u.id JOIN sessions p ON p.id = c.parent_session_id
    WHERE {continues('c', 'p')}),
lineage_top(id, walks) AS (
    SELECT u.id, 1 FROM lineage_up u JOIN sessions s ON s.id = u.id WHERE {is_root('s')}
    UNION ALL
    SELECT id, 0 FROM sessions WHERE id = {ident} AND NOT EXISTS (
        SELECT 1 FROM lineage_up u JOIN sessions s ON s.id = u.id WHERE {is_root('s')}))"""


def branch_parent(alias: str) -> str:
    """Conversation id to open for a fork. A /new or delegation can also have a physical parent.
    Older forks lack a _branched_from marker, and compression points forks at an interior segment."""
    parent = f"{alias}.parent_session_id"
    return (f"CASE WHEN {parent} IS NOT NULL AND {parent} <> {alias}.id"
            f" AND COALESCE({_marker(alias, '_reset_from')}, '') <> {parent}"
            f" AND NOT {_worker_row(alias)} THEN"
            f" (WITH RECURSIVE {_root_walk(parent)} SELECT id FROM lineage_top) END")


# The conversation of the session `?1`: CTE definitions for a `WITH RECURSIVE` clause naming
# `conversation(id)` (empty when no such session). Up to the root, then down from it.
CONVERSATION: Final = f"""{_root_walk('?1')},
conversation(id) AS (
    SELECT id FROM lineage_top
    UNION
    SELECT c.id FROM conversation d JOIN sessions p ON p.id = d.id JOIN sessions c ON c.parent_session_id = p.id
    WHERE (SELECT walks FROM lineage_top) AND {continues('c', 'p')})"""

_ROOT_OF: Final = f"WITH RECURSIVE {CONVERSATION} SELECT id FROM lineage_top"
_MEMBERS: Final = (f"WITH RECURSIVE {CONVERSATION} SELECT s.id FROM conversation c JOIN sessions s ON s.id = c.id"
                   " WHERE (SELECT id FROM lineage_top) = ?1 ORDER BY s.started_at, s.rowid")
_ACTIVITY_OF: Final = f"SELECT MAX({freshest('m')}) FROM sessions m WHERE m.id IN (SELECT value FROM json_each(?))"


def root_of(conn: sqlite3.Connection, session_id: SessionId) -> SessionId | None:
    """The root of the conversation *session_id* belongs to; None when there is no such session."""
    row = conn.execute(_ROOT_OF, (session_id,)).fetchone()
    return None if row is None else SessionId(str(row[0]))  # the file is the authority for its ids


# `root_of` for many sessions in one statement: each walk up keeps the session it started from.
_ROOTS_OF: Final = f"""WITH RECURSIVE lineage_up(origin, id) AS (
    SELECT s.id, s.id FROM sessions s WHERE s.id IN (SELECT value FROM json_each(?1))
    UNION
    SELECT u.origin, p.id FROM lineage_up u JOIN sessions c ON c.id = u.id JOIN sessions p ON p.id = c.parent_session_id
    WHERE {continues('c', 'p')})
SELECT u.origin, u.id, {is_root('s')} FROM lineage_up u JOIN sessions s ON s.id = u.id"""


def roots_of(conn: sqlite3.Connection, session_ids: Iterable[str]) -> dict[str, SessionId]:
    """`root_of` of each of *session_ids* that exists, read in one statement (a list reads the roots of a
    page's sessions at once, never one statement per row)."""
    wanted = list(dict.fromkeys(session_ids))
    if not wanted:
        return {}
    present: set[str] = set()
    tops: dict[str, SessionId] = {}
    for origin, ident, root in conn.execute(_ROOTS_OF, (json.dumps(wanted),)):
        present.add(str(origin))
        if root:
            tops[str(origin)] = SessionId(str(ident))
    # A walk that never reaches a root (a ring of parents) leaves the session its own root, as `root_of` does.
    return {ident: tops.get(ident, SessionId(ident)) for ident in wanted if ident in present}


def members(conn: sqlite3.Connection, root: SessionId) -> list[SessionId]:
    """Every session of the conversation rooted at *root*, oldest first (by start, then rowid);
    empty when *root* is not a conversation's root."""
    return [SessionId(str(ident)) for (ident,) in conn.execute(_MEMBERS, (root,))]


def conversation(conn: sqlite3.Connection, session_id: SessionId) -> list[str]:
    """Every session of the conversation *session_id* belongs to, oldest first."""
    root = root_of(conn, session_id)
    return [] if root is None else [str(member) for member in members(conn, root)]


def deletion_scope(conn: sqlite3.Connection, session_id: SessionId) -> tuple[SessionId, ...]:
    """One physical session and the delegate tasks it owns, including older tasks linked only
    by marker. A parent pointer alone is not ownership. UNION terminates even on damaged cycles."""
    marker = _marker("s", "_delegate_from")
    rows = conn.execute(f"""
        WITH RECURSIVE tasks AS MATERIALIZED (
            SELECT s.id, s.parent_session_id, {marker} AS owner FROM sessions s
            WHERE {marker} IS NOT NULL
        ), removed(id) AS (
            SELECT id FROM sessions WHERE id = ?
            UNION SELECT t.id FROM removed r JOIN tasks t ON t.owner = r.id
            UNION SELECT t.id FROM removed r JOIN tasks t ON t.parent_session_id = r.id
        )
        SELECT id FROM removed ORDER BY id
        """, (session_id,))
    return tuple(SessionId(ident) for (ident,) in rows)


def mark_read(conn: sqlite3.Connection, keys: list[SessionId], *, read: bool) -> None:
    """Stamp each segment, so a client naming the root or the tip sees the same read state."""
    stamp = time.time() if read else 0.0
    conn.executemany("UPDATE sessions SET last_read_at = ? WHERE id = ?", [(stamp, key) for key in keys])


def activity(conn: sqlite3.Connection, root: SessionId) -> float | None:
    """When the conversation rooted at *root* was last active: the freshest of its members."""
    found = conn.execute(_ACTIVITY_OF, (json.dumps(members(conn, root)),)).fetchone()[0]
    return None if found is None else float(found)
