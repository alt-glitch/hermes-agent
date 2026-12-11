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
from __future__ import annotations

import sqlite3
from pathlib import Path

from hermes.store import _state_main
from hermes.store.migrate import Ledger, Plan, Step, UpgradeRefused

MAIN_VERSION = _state_main.MAIN_VERSION  # `main`'s last schema version: what this store stamps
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
    found = _state_main.version(conn)
    if found is None and conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sessions'"
                                      ).fetchone() is None:
        raise UpgradeRefused("this file is not a Hermes state.db (it has no sessions table); nothing was changed")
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


# First, so none of `main`'s steps that rewrite sessions or messages pays for the overlay's triggers.
DROP_OVERLAY = Step("overlay.drop", lambda c: bool(_overlay_present(c)), _drop_overlay)
RESTAMP = Step("stamp.36-is-35", _restamp_due, _restamp)


def plan(db_path: Path) -> Plan:
    """The upgrade of the `state.db` at *db_path*: the overlay's removal, `main`'s steps, the stamp."""
    return Plan((DROP_OVERLAY, *_state_main.steps(db_path), RESTAMP), version, OVERLAY_ALIAS, LEDGER)
