"""What opening an up-to-date `state.db` costs before the first read: every process that opens it (the terminal UI's
backend, a `chat -q`, each gateway session's agent, a kanban worker) asks every upgrade step whether it is due, and
on a current file none is. That pass is a budget of statements that does not move with the host's load.

Measured on this build: 42 statements for the pass on a fresh file. Before (a0c9326e92): 94, of which 40 listed the
file's tables (once per declared table) and 29 read one table's columns each. `main` runs its reconciler on every
open too (`hermes_state.SessionDB._init_schema`); the budget only says this tree's pass stays flat.
"""

import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from hermes.store.migrate import upgrade
from hermes.store.sessions import open_state
from hermes.store.state_upgrade import plan

BUDGET = 50          # statements for the whole nothing-due pass (measured 42; before: 94)
REPEATS = 15         # the most any one statement shape may run in it (the version probe: one per gated step)


def _pass(home: Path) -> Counter[str]:
    open_state(home).close()
    ran: Counter[str] = Counter()
    path = home / "state.db"
    with closing(sqlite3.connect(path, isolation_level=None)) as conn:
        # Lines SQLite reports from inside a table-valued function start with "--": part of one statement.
        conn.set_trace_callback(lambda sql: None if sql.startswith("--") else ran.update([sql]))
        report = upgrade(path, plan(path), backup_dir=None, conn=conn)
    assert not report.changed
    return ran


def test_an_up_to_date_state_db_is_checked_in_a_flat_number_of_statements(tmp_path: Path) -> None:
    ran = _pass(tmp_path)
    assert sum(ran.values()) <= BUDGET, ran.most_common(5)
    assert max(ran.values()) <= REPEATS, ran.most_common(3)


def test_the_check_never_opens_a_full_text_index(tmp_path: Path) -> None:
    """The columns are read for the declared tables only: reading a full-text table's columns connects it, and one
    whose own tables are damaged would fail the open (then send the file to repair) where the per-table reads
    never touched it. Searching is what reports such an index, not opening the store."""
    open_state(tmp_path).close()
    path = tmp_path / "state.db"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DROP TABLE messages_fts_config")   # the base index can no longer be connected
    with closing(sqlite3.connect(path, isolation_level=None)) as conn:
        report = upgrade(path, plan(path), backup_dir=None, conn=conn)
    assert not report.changed
