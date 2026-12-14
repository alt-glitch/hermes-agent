"""The upgrade plan of `state.db`: the ordered steps that bring a file any released `main` (or an
earlier build of this store) wrote up to what this store reads.

`schema_version` keeps `main`'s meaning: "`main`'s migrations up to N are applied". This store
writes 35, `main`'s last, so a file it touched is, to `main`, a file `main` itself finished
migrating.

Earlier builds of this store kept conversation lineage in the file (the "overlay": two `sessions`
columns, two indexes, ten triggers) and some stamped such a file 36. Lineage is now computed by
query (`hermes.store.lineage`), so the overlay's indexes and triggers are dropped: they cost every
writer, `main` included, a recursive walk per session write. Its two columns stay: nothing reads
them, `main` ignores them, and dropping a column rewrites the whole table.
"""

import sqlite3
from pathlib import Path

from hermes.store import state_upgrade_steps
from hermes.store.migrate import Ledger, Plan, SchemaTooNew, Step, UpgradeRefused

MAIN_VERSION = state_upgrade_steps.MAIN_VERSION  # `main`'s last schema version: what this store stamps
OVERLAY_ALIAS = 36         # what earlier builds of this store stamped for 35 plus the overlay
LEDGER = Ledger("state_meta", "hermes.upgrade.")
# What the overlay added besides its columns, by kind (the names earlier builds created).
OVERLAY_OBJECTS: tuple[tuple[str, str], ...] = (
    ("index", "idx_sessions_lineage_root"), ("index", "idx_sessions_lineage_activity"),
    ("trigger", "sessions_lineage_insert"), ("trigger", "sessions_lineage_update"),
    ("trigger", "sessions_lineage_delete"), ("trigger", "sessions_lineage_activity_update"),
    ("trigger", "messages_lineage_activity_insert"), ("trigger", "messages_lineage_activity_delete"),
    ("trigger", "messages_lineage_activity_update"), ("trigger", "sessions_fts_trigram_scope_leave"),
    ("trigger", "sessions_fts_trigram_scope_enter"), ("trigger", "messages_fts_trigram_move"),
)


def version(conn: sqlite3.Connection) -> int | None:
    """The file's version; a file with neither a version nor a sessions table is not a `state.db`."""
    found = state_upgrade_steps.version(conn)
    if found is None and conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sessions'"
                                      ).fetchone() is None:
        raise UpgradeRefused("this file is not a Hermes state.db (it has no sessions table); nothing was changed")
    if found == OVERLAY_ALIAS:
        # The previous build's indexes and triggers can have been removed by another
        # Hermes or an interrupted upgrade. Its two columns survive both operations.
        columns = {row[1]: row[2] for row in conn.execute("PRAGMA table_info(sessions)")}
        if columns.get("lineage_root_id") != "TEXT" or columns.get("lineage_activity_at") != "REAL":
            path = conn.execute("PRAGMA database_list").fetchone()[2]
            raise SchemaTooNew(f"{path} was written by a newer Hermes (schema {found}). Update Hermes to open it.")
    return found


def _overlay_present(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    present = set(conn.execute("SELECT type, name FROM sqlite_master WHERE type IN ('index', 'trigger')"))
    return [(kind, name) for kind, name in OVERLAY_OBJECTS if (kind, name) in present]


def _drop_overlay(conn: sqlite3.Connection) -> None:
    for kind, name in _overlay_present(conn):
        conn.execute(f"DROP {kind.upper()} {name}")


def _restamp_due(conn: sqlite3.Connection) -> bool:
    return version(conn) == OVERLAY_ALIAS


def _restamp(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE schema_version SET version = ?", (MAIN_VERSION,))


# This build's additions to `main`'s schema (`notes/plans/core.md` "R4 item 4": a `hermes_*` index on `main`'s
# columns, made by an idempotent step, measured both sides; `main` ignores it and keeps it through its writes).
TIMESTAMP_INDEX = "hermes_messages_timestamp"
"""`messages(timestamp, session_id)`: a list reads conversations freshest first from it instead of computing every
conversation's activity (`hermes.store.queries._freshest_first`). `session_id` makes the read index-only: a page below
a cursor meets the older messages of every conversation already listed, and a table lookup per message made a cold
page 0.5 s on 975k messages (0.07 s with it)."""
UID_INDEX = "hermes_messages_session_uid"
"""`messages(session_id, message_uid, active, compacted, _compressed_summary)`: where history shows a message (its
first row) and whether any of its rows is shown, asked of each row of a page instead of grouping the whole
conversation (`hermes.store.catalog._SHOWN_ROW`). Keyed by session first, a page's lookups stay inside its own
conversation's part of the index, and the shown test reads no table row: scrolling the scale fixture's 3,597-row
chat back cold took 0.4-0.6 s with it, 1.0-1.3 s keyed by `message_uid` alone (random pages of a 975k-row index)."""
ADDITIONS = (f"CREATE INDEX IF NOT EXISTS {TIMESTAMP_INDEX} ON messages(timestamp, session_id)",
             f"CREATE INDEX IF NOT EXISTS {UID_INDEX}"
             " ON messages(session_id, message_uid, active, compacted, _compressed_summary)")


def _additions_missing(conn: sqlite3.Connection) -> bool:
    found = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND name IN (?, ?)",
                                            (TIMESTAMP_INDEX, UID_INDEX))}
    return found != {TIMESTAMP_INDEX, UID_INDEX}


def add_indexes(conn: sqlite3.Connection) -> None:
    for statement in ADDITIONS:
        conn.execute(statement)


# First, so none of `main`'s steps that rewrite sessions or messages pays for the overlay's triggers.
DROP_OVERLAY = Step("overlay.drop", lambda c: bool(_overlay_present(c)), _drop_overlay)
RESTAMP = Step("stamp.36-is-35", _restamp_due, _restamp)
# Last: an index is built once, over the rows `main`'s steps leave. It changes no row, so no copy is taken for it.
INDEXES = Step("hermes.indexes", _additions_missing, add_indexes, copy=False)


def plan(db_path: Path) -> Plan:
    """The upgrade of the `state.db` at *db_path*: the overlay's removal, `main`'s steps, the stamp, this
    build's indexes."""
    return Plan((DROP_OVERLAY, *state_upgrade_steps.steps(db_path), RESTAMP, INDEXES), version, OVERLAY_ALIAS, LEDGER)
