"""C14: no diagnostic the store offers cancels this process's own SQLite locks.

POSIX ``close()`` drops every lock the process holds on the inode, so one ``open(state.db)`` + ``close()`` in a
health probe, a header read or a fingerprint silently unlocks every live SQLite connection of the process: another
process then takes the write lock under a writer that believes it holds it. Each example holds a write transaction
on a connection of this process (RESERVED on the main file in DELETE mode, the WAL write lock in WAL mode), runs one
read-only diagnostic of the store's public surface, and asks a separate process to take the write lock: it must still
be refused.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from persistence_assembly import open_persistence, open_store_admin, profile_scope, storage_health
from tests.fixtures.storage_seed import seed_messages, seed_session

pytestmark = pytest.mark.platforms("linux")

_TRY_WRITE = r"""
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1], timeout=0, isolation_level=None)
try:
    conn.execute("BEGIN IMMEDIATE")
except sqlite3.OperationalError as exc:
    print("refused" if exc.sqlite_errorcode in (5, 6) else f"error {exc}")
else:
    conn.execute("ROLLBACK")
    print("acquired")
"""

_DIAGNOSTICS = {
    "storage_health": lambda home, db: storage_health(profile_scope(home=home)),
    "admin.stats": lambda home, db: open_store_admin(db).stats(),
    "admin.journal_mode": lambda home, db: open_store_admin(db).journal_mode(),
    "admin.opens_cleanly": lambda home, db: open_store_admin(db).opens_cleanly(),
    "admin.has_structural_damage": lambda home, db: open_store_admin(db).has_structural_damage(),
    "admin.freelist_ratio": lambda home, db: open_store_admin(db).freelist_ratio(),
    "admin.logical_size_bytes": lambda home, db: open_store_admin(db).logical_size_bytes(),
    "admin.change_stamp": lambda home, db: open_store_admin(db).change_stamp(),
    "admin.fts_layout_drift": lambda home, db: open_store_admin(db).fts_layout_drift(),
    "admin.schema_drift_reason": lambda home, db: open_store_admin(db).schema_drift_reason(),
    "admin.foreign_holders": lambda home, db: open_store_admin(db).foreign_holders(),
    "admin.live_writer_holds": lambda home, db: open_store_admin(db).live_writer_holds(),
}


def _other_process_can_write(db: Path) -> str:
    return subprocess.run([sys.executable, "-c", _TRY_WRITE, str(db)], check=True, capture_output=True, text=True,
                          timeout=30).stdout.strip()


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(diagnostic=st.sampled_from(sorted(_DIAGNOSTICS)), mode=st.sampled_from(["wal", "delete"]))
def test_a_diagnostic_never_releases_a_lock_this_process_holds(monkeypatch, diagnostic, mode):
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        (home / "config.yaml").write_text(f"database:\n  journal_mode: {mode}\n", encoding="utf-8")
        monkeypatch.setenv("HERMES_HOME", str(home))
        db_path = home / "state.db"
        store = open_persistence(profile_scope(home=home), eager=True)
        try:
            seed_session(store, "s", "cli")
            seed_messages(store, "s", {"role": "user", "content": "hold the lock"})
            with closing(sqlite3.connect(db_path, isolation_level=None, timeout=5)) as holder:
                holder.execute("BEGIN IMMEDIATE")
                holder.execute("UPDATE sessions SET title = 'held' WHERE id = 's'")
                assert _other_process_can_write(db_path) == "refused"
                try:
                    _DIAGNOSTICS[diagnostic](home, db_path)
                except Exception:  # health: allow BLE001 -- a diagnostic may refuse under the lock; only the lock matters
                    pass
                assert _other_process_can_write(db_path) == "refused", (
                    f"{diagnostic} ({mode}) let another process take the write lock this process holds")
                holder.execute("ROLLBACK")
        finally:
            store.close()
