"""The upgrade plan of `state.db`: the ordered steps that bring a file any released `main` (or an
earlier build of this store) wrote up to what this store reads.

`schema_version` keeps `main`'s meaning: "`main`'s migrations up to N are applied". This store
writes 35, `main`'s last, so a file it touched is, to `main`, a file `main` itself finished
migrating; the lineage overlay (`lineage_overlay`) is extra columns, indexes and triggers that `main`
neither reads nor removes. Builds of this store before the upgrade existed stamped 36 for the same
contents; they read as 35 plus the overlay.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from hermes.store import lineage_overlay, state_upgrade_steps
from hermes.store.migrate import Ledger, Plan, Step, UpgradeRefused

MAIN_VERSION = state_upgrade_steps.MAIN_VERSION  # `main`'s last schema version: what this store stamps
OVERLAY_ALIAS = 36         # what earlier builds of this store stamped for 35 plus the overlay
LEDGER = Ledger("state_meta", "hermes.upgrade.")


def version(conn: sqlite3.Connection) -> int | None:
    """The file's version; a file with neither a version nor a sessions table is not a `state.db`."""
    found = state_upgrade_steps.version(conn)
    if found is None and conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sessions'"
                                      ).fetchone() is None:
        raise UpgradeRefused("this file is not a Hermes state.db (it has no sessions table); nothing was changed")
    return found


def _restamp_due(conn: sqlite3.Connection) -> bool:
    return version(conn) == OVERLAY_ALIAS


def _restamp(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE schema_version SET version = ?", (MAIN_VERSION,))


def _install_and_backfill(conn: sqlite3.Connection) -> None:
    # Rows written while a trigger was missing may hold a stale lineage, not only an empty one.
    lineage_overlay.install_objects(conn)
    lineage_overlay.backfill(conn)


OVERLAY: tuple[Step, ...] = (
    Step("lineage.columns", lambda c: bool(lineage_overlay.columns_missing(c)), lineage_overlay.add_columns),
    Step("lineage.objects", lambda c: bool(lineage_overlay.objects_due(c)), _install_and_backfill),
    Step("lineage.backfill", lineage_overlay.backfill_due, lineage_overlay.backfill),
    Step("stamp.36-is-35", _restamp_due, _restamp),
)

def plan(db_path: Path) -> Plan:
    """The upgrade of the `state.db` at *db_path*: `main`'s steps, then this store's overlay."""
    return Plan((*state_upgrade_steps.steps(db_path), *OVERLAY), version, OVERLAY_ALIAS, LEDGER)
