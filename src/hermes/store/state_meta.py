"""`state_meta`: the key/value rows `main` keeps in state.db beside the conversations (a session's
standing goal is `goal:<session id>`, as `main`'s `hermes_cli/goals.py` stores it), read and written
in the store's own transactions."""

import sqlite3

from hermes.store.db import Database


def get(db: Database, key: str) -> str | None:
    def query(conn: sqlite3.Connection) -> str | None:
        row = conn.execute("SELECT value FROM state_meta WHERE key = ?", (key,)).fetchone()
        return None if row is None or row[0] is None else str(row[0])

    return db.read(query)


def put(db: Database, key: str, value: str) -> None:
    db.write(lambda conn: conn.execute("INSERT OR REPLACE INTO state_meta (key, value) VALUES (?, ?)", (key, value)))


def replace(db: Database, key: str, old: str, new: str) -> bool:
    """Write *new* only while the row still holds *old*: False when another writer changed it first."""
    def change(conn: sqlite3.Connection) -> bool:
        return conn.execute("UPDATE state_meta SET value = ? WHERE key = ? AND value = ?",
                            (new, key, old)).rowcount == 1

    return db.write(change)
