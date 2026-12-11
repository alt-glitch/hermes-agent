"""`state.db` files as builds of the store before the lineage overlay's removal left them.

Two kinds existed: a file such a build created (the overlay's columns inside `sessions`' own
definition, stamped 35, or 36 by the earliest builds) and a file `main` wrote that such a build
upgraded (the columns added at the end, then backfilled). Both are made here from `main`'s schema
(the golden file) and the overlay frozen as `data/lineage_overlay.sql` (rw/core 59798bfea8).
"""
from __future__ import annotations

import sqlite3
from functools import cache
from pathlib import Path

from hermes.store.db import statements

REPO = Path(__file__).resolve().parents[2]
OVERLAY = Path(__file__).with_name("data") / "lineage_overlay.sql"
_ORDER = ("CREATE TABLE", "CREATE VIRTUAL TABLE", "CREATE VIEW", "CREATE INDEX", "CREATE UNIQUE INDEX",
          "CREATE TRIGGER")
_LAST_MAIN_COLUMN = "    project_id TEXT,\n"


@cache
def sections() -> dict[str, tuple[str, ...]]:
    """The overlay's statements by section: `columns`, `objects`, `trigram`, `backfill`."""
    found: dict[str, tuple[str, ...]] = {}
    for chunk in OVERLAY.read_text(encoding="utf-8").split("-- section: ")[1:]:
        name, _, body = chunk.partition("\n")
        found[name.strip()] = tuple(statements(body))
    return found


@cache
def main_schema() -> tuple[str, ...]:
    """`main`'s schema 35 (the golden file) as statements in an order that creates it."""
    golden = (REPO / "contracts" / "db" / "state.db.sql").read_text(encoding="utf-8")
    found = [s for s in statements(golden) if "(auto)" not in s and not s.startswith("CREATE TABLE '")]
    return tuple(sorted(found, key=lambda s: next(i for i, o in enumerate(_ORDER) if s.startswith(o + " "))))


def _with_columns(statement: str) -> str:
    if not statement.startswith("CREATE TABLE sessions ("):
        return statement
    assert _LAST_MAIN_COLUMN in statement
    return statement.replace(_LAST_MAIN_COLUMN, _LAST_MAIN_COLUMN + "    lineage_root_id TEXT,\n"
                             "    lineage_activity_at REAL,\n")


def created_by_previous_build(path: Path, *, stamp: int = 35) -> None:
    """A fresh `state.db` as a build carrying the overlay created it (empty; *stamp* 35 or 36; the
    rows such a build drew at random are fixed here, so two files made alike are alike)."""
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode=wal")
        conn.execute("BEGIN")
        for statement in main_schema():
            conn.execute(_with_columns(statement))
        for statement in sections()["objects"] + sections()["trigram"]:
            conn.execute(statement)
        conn.execute("INSERT INTO schema_version (version) VALUES (?)", (stamp,))
        conn.executemany("INSERT INTO state_meta (key, value) VALUES (?, ?)", [
            ("store_instance_id", "x"), ("message_uid_backfill", "1"), ("legacy_refusal_repair", "1"),
            ("fts_storage_version", "3"), ("db_file_generation", "y")])
        conn.execute("COMMIT")
    finally:
        conn.close()


def add_overlay(path: Path, *, stamp: int | None = None) -> None:
    """Upgrade a file `main` wrote as a build carrying the overlay did: the columns, the objects,
    the trigram triggers on the current layout, the backfill (and the stamp, when given)."""
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("BEGIN")
        trigram = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'messages_fts_trigram'").fetchone()
        current = trigram is not None and "messages_fts_trigram_src" in trigram[0]
        for statement in sections()["columns"] + sections()["objects"] + (sections()["trigram"] if current else ()):
            conn.execute(statement)
        for statement in sections()["backfill"]:
            conn.execute(statement)
        if stamp is not None:
            conn.execute("UPDATE schema_version SET version = ?", (stamp,))
        conn.execute("COMMIT")
    finally:
        conn.close()
