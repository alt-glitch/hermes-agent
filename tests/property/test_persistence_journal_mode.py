"""C15: the journal mode is chosen once, from facts, and never wrongly for the file.

A store ends up in WAL only where WAL's shared-memory locking works; a WAL file is never downgraded while other
openers may hold uncheckpointed commits; a header the opener could not read is never touched; and an operator's
explicit ``database.journal_mode`` is honoured or refused out loud. The decision used to be re-made at several
openers from a ladder of probes; it is now one pure function, ``choose_journal_mode``, and every opener runs the step
it picks. The first test states its rules over every combination of facts; the second drives the real opener on real
files and checks the header SQLite wrote.
"""

from __future__ import annotations

import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

import sqlite_support
from sqlite_support import DatabaseOptions, FsKind, JournalFacts, JournalStep, choose_journal_mode

_DELETES = {JournalStep.SET_DELETE_CONFIGURED, JournalStep.SET_DELETE_CROSS_VM, JournalStep.SET_DELETE_FOR_WAL_RESET_BUG}
_REFUSALS = {JournalStep.REFUSE_UNVERIFIED_DELETE, JournalStep.REFUSE_UNVERIFIED_WAL, JournalStep.REFUSE_CROSS_VM}

_facts = st.builds(
    JournalFacts,
    configured=st.sampled_from(["wal", "delete"]),
    explicit=st.booleans(),
    require_wal=st.booleans(),
    wal_reset_vulnerable=st.booleans(),
    on_disk=st.sampled_from(["wal", "delete", "truncate", "persist", "memory", None]),
    fs=st.sampled_from(list(FsKind)),
)


@settings(max_examples=500, deadline=None)
@given(_facts)
@example(JournalFacts("delete", True, False, False, "wal", FsKind.LOCAL))  # configured delete on a live WAL file
@example(JournalFacts("wal", False, False, False, None, FsKind.LOCAL))  # header unreadable under another opener
@example(JournalFacts("wal", False, False, False, "delete", FsKind.NETWORK))  # a new store on NFS
def test_the_journal_decision_keeps_its_rules_for_every_combination_of_facts(facts):
    step = choose_journal_mode(facts)
    if facts.on_disk == "wal":
        assert step is JournalStep.KEEP_WAL, "a WAL file is downgraded under openers that may hold its commits"
        return
    if facts.on_disk is None:
        assert step in {JournalStep.LEAVE_UNVERIFIED} | _REFUSALS, "a pragma runs on a header nobody could read"
        if facts.configured == "delete":
            assert step is JournalStep.REFUSE_UNVERIFIED_DELETE, "an explicit delete is skipped in silence"
        return
    if step is JournalStep.ENABLE_WAL:
        assert not facts.wal_reset_vulnerable, "WAL enabled on a SQLite with the WAL-reset bug"
        assert facts.fs is not FsKind.CROSS_VM, "WAL enabled where -shm is not coherent"
        assert facts.fs is not FsKind.NETWORK or facts.explicit or facts.require_wal, (
            "WAL enabled on a network filesystem nobody chose it for")
        assert facts.configured == "wal", "the operator's delete overridden by WAL"
    if facts.configured == "delete":
        assert step in _DELETES, "an explicit delete on a readable non-WAL file is not applied"
    if (facts.configured == "wal" and not facts.wal_reset_vulnerable and facts.fs is FsKind.LOCAL):
        assert step is JournalStep.ENABLE_WAL, "a local store is left out of WAL with no reason"


def _make(path: Path, existing: str) -> None:
    if existing == "fresh":
        return
    with closing(sqlite3.connect(path, isolation_level=None)) as conn:
        conn.execute(f"PRAGMA journal_mode={existing}")
        conn.execute("CREATE TABLE t(x)")
        conn.execute("INSERT INTO t VALUES (1)")


def _header(path: Path) -> str:
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
        return conn.execute("PRAGMA journal_mode").fetchone()[0]


@settings(max_examples=40, deadline=None)
@given(configured=st.sampled_from(["wal", "delete"]), explicit=st.booleans(), require_wal=st.booleans(),
       existing=st.sampled_from(["fresh", "delete", "wal"]), sibling=st.booleans())
@example(configured="delete", explicit=True, require_wal=False, existing="wal", sibling=True)
def test_the_opener_leaves_the_header_the_decision_names(configured, explicit, require_wal, existing, sibling):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "x.db"
        _make(path, existing)
        options = DatabaseOptions(journal_mode=configured, journal_mode_explicit=explicit)
        with closing(sqlite3.connect(path, isolation_level=None, timeout=0.2)) as other, \
                closing(sqlite3.connect(path, isolation_level=None, timeout=0.2)) as conn:
            if sibling and existing != "fresh":
                other.execute("SELECT * FROM t").fetchall()  # another opener holds the file open
            before = _header(path) if existing != "fresh" else "delete"
            facts = JournalFacts(configured, explicit, require_wal, sqlite_support.is_sqlite_wal_reset_vulnerable(),
                                 sqlite_support._on_disk_journal_mode(conn), FsKind.LOCAL)
            step = choose_journal_mode(facts)
            try:
                reported = sqlite_support.apply_wal_with_fallback(conn, db_label=f"x-{configured}", require_wal=require_wal,
                                                                  options=options)
            except sqlite3.OperationalError:
                assert step in _REFUSALS or step in _DELETES, f"{step} raised"
                assert _header(path) == before, "a refused open changed the header"
                return
        after = _header(path)
        if before == "wal":
            assert after == "wal", "a WAL file was downgraded"
        elif step is JournalStep.ENABLE_WAL:
            assert after == reported == "wal"
        elif step in _DELETES:
            assert after == reported == "delete"
        else:
            assert after == before, f"{step} changed the header from {before} to {after}"
