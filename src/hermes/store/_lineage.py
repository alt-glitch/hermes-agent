"""The lineage overlay on `state.db`: what this store adds to `main`'s schema, and how a file
without it gets it.

`main` finds a conversation's segments (a compression continues a session in a child row) with a
recursive query on every listing. This store keeps the answer on write instead: two columns on
`sessions` (`lineage_root_id`, `lineage_activity_at`), two indexes, and triggers that keep them
current on every insert, update and delete; three more triggers keep the trigram index in step
when a session enters or leaves its scope. `main` reads none of it and its reconciler only adds
columns, so a file carrying the overlay still opens in `main`, and `main`'s writes keep it current
through the same triggers.

The overlay's definitions are the ones in `schema/state.sql` (one source: a fresh file and an
upgraded file get the same triggers). The backfill reuses the triggers' own expressions, cut out
of that text, so the rows an upgrade derives are the rows the triggers would have derived.
"""
from __future__ import annotations

import re
import sqlite3
from functools import cache
from pathlib import Path

from hermes.store.db import statements

COLUMNS = (("lineage_root_id", "TEXT"), ("lineage_activity_at", "REAL"))
INDEXES = ("idx_sessions_lineage_root", "idx_sessions_lineage_activity")
TRIGGERS = ("sessions_lineage_insert", "sessions_lineage_update", "sessions_lineage_delete",
            "sessions_lineage_activity_update", "messages_lineage_activity_insert",
            "messages_lineage_activity_delete", "messages_lineage_activity_update")
# Valid only on the external-content trigram index (FTS storage layout 3): a legacy inline index
# holds every row whatever its session's scope, so there is nothing to move in or out of it.
TRIGRAM_TRIGGERS = ("sessions_fts_trigram_scope_leave", "sessions_fts_trigram_scope_enter",
                    "messages_fts_trigram_move")

_CREATE = re.compile(r"CREATE (?:UNIQUE )?(?:VIRTUAL )?(?:TABLE|INDEX|TRIGGER|VIEW) (\w+)")


@cache
def definitions() -> dict[str, str]:
    """Every object of `schema/state.sql` by name, as its statement text."""
    script = (Path(__file__).parent / "schema" / "state.sql").read_text(encoding="utf-8")
    found = {}
    for statement in statements(script):
        match = _CREATE.match(statement)
        if match:
            found[match[1]] = statement.rstrip(";")
    return found


def _stored(conn: sqlite3.Connection, kind: str, name: str) -> str | None:
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = ? AND name = ?", (kind, name)).fetchone()
    return row[0] if row else None


def _form(sql: str) -> str:
    """A definition with its layout whitespace taken out (the same object written with other spacing)."""
    return re.sub(r"\s*([(),])\s*", r"\1", " ".join(sql.split()))


def _same(stored: str | None, wanted: str) -> bool:
    return stored is not None and _form(stored) == _form(wanted)


def columns_missing(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    have = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
    return [(name, kind) for name, kind in COLUMNS if name not in have]


def add_columns(conn: sqlite3.Connection) -> None:
    for name, kind in columns_missing(conn):
        conn.execute(f"ALTER TABLE sessions ADD COLUMN {name} {kind}")


def trigram_current(conn: sqlite3.Connection) -> bool:
    return _same(_stored(conn, "table", "messages_fts_trigram"), definitions()["messages_fts_trigram"])


def objects_due(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """(kind, name) of each overlay index or trigger that is missing or differs from its definition."""
    wanted = [("index", name) for name in INDEXES] + [("trigger", name) for name in TRIGGERS]
    if trigram_current(conn):
        wanted += [("trigger", name) for name in TRIGRAM_TRIGGERS]
    return [(kind, name) for kind, name in wanted if not _same(_stored(conn, kind, name), definitions()[name])]


def install_objects(conn: sqlite3.Connection) -> None:
    for kind, name in objects_due(conn):
        conn.execute(f"DROP {kind.upper()} IF EXISTS {name}")
        conn.execute(definitions()[name])


# --- backfill ------------------------------------------------------------------------------------

@cache
def _continues() -> str:
    """The triggers' rule for "child `_lin_c` continues parent `_lin_q`" (a compression segment)."""
    body = definitions()["sessions_lineage_insert"]
    match = re.search(r"SELECT _lin_c\.id, CASE WHEN (.*?) THEN walk\.root ELSE _lin_c\.id END", body, re.S)
    if match is None:
        raise RuntimeError("state.sql: sessions_lineage_insert has no continuation rule")
    return match[1]


@cache
def _activity() -> str:
    """The triggers' expression for a root's lineage activity (correlated on `sessions.id`)."""
    body = definitions()["sessions_lineage_activity_update"]
    match = re.search(r"SET lineage_activity_at = (\(SELECT MAX\(.*?_lin_m\.lineage_root_id = sessions\.id\)) WHERE",
                      body, re.S)
    if match is None:
        raise RuntimeError("state.sql: sessions_lineage_activity_update has no activity expression")
    return match[1]


def backfill_due(conn: sqlite3.Connection) -> bool:
    if columns_missing(conn):
        return True
    return conn.execute("SELECT 1 FROM sessions WHERE lineage_root_id IS NULL LIMIT 1").fetchone() is not None


def backfill(conn: sqlite3.Connection) -> None:
    """Every row's lineage root and every root's activity, from the rows as they are. A session no
    walk reaches (a cycle of continuations in a damaged file) is its own root."""
    rule = _continues()
    conn.execute(f"""
        WITH RECURSIVE walk(id, root) AS (
            SELECT _lin_c.id, _lin_c.id FROM sessions _lin_c
            WHERE NOT EXISTS (SELECT 1 FROM sessions _lin_q WHERE _lin_q.id = _lin_c.parent_session_id AND {rule})
            UNION
            SELECT _lin_c.id, CASE WHEN {rule} THEN walk.root ELSE _lin_c.id END
            FROM walk JOIN sessions _lin_q ON _lin_q.id = walk.id
            JOIN sessions _lin_c ON _lin_c.parent_session_id = walk.id)
        UPDATE sessions SET lineage_root_id = walk.root FROM walk
        WHERE sessions.id = walk.id AND sessions.lineage_root_id IS NOT walk.root""")
    conn.execute("UPDATE sessions SET lineage_root_id = id WHERE lineage_root_id IS NULL")
    conn.execute(f"UPDATE sessions SET lineage_activity_at = {_activity()} WHERE lineage_root_id = id")
