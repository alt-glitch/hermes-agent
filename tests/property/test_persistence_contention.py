"""C05: while another connection holds state.db's lock, the store waits, answers, or raises ``StoreContention``.

It never reads "no rows" for rows that are there (a search under a sibling's exclusive lock answered ``[]``, so the
user was told their history was gone), and a usage delta the store accepted is committed or still queued: it never
drops one because a sibling held the write lock past the writer's patience (a VACUUM over a minute lost the usage
and cost of every API call made meanwhile). The formal model is ``formal/persistence_authority`` (WriterOld,
WriterOld_BusyRead); both counterexamples were replayed on the original code.

The sibling is a raw sqlite3 connection on the same file, holding the lock SQLite takes for it. The writer's patience
is 60 s and the read wait 5 s in the product; each test shrinks them to 0.3 s and nothing else, so a hold past the
writer connection's own 1 s busy wait plus the patience takes under 2 s.
"""

from __future__ import annotations

import sqlite3
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from persistence import SessionId, StoreContention
from persistence.conversation.usage import UsageDelta
from persistence_assembly import open_persistence, profile_scope
from tests.fixtures.storage_seed import seed_messages, seed_session

_PATIENCE_S = 0.3
_HOLD_S = st.floats(0.1, 2.5)  # seconds: from "waited out" to "past the busy wait and the patience"
_SID = SessionId("c05")


@pytest.fixture
def short_patience(monkeypatch):
    from persistence.sqlite import _holder

    monkeypatch.setattr(_holder.StoreHolder, "_TRANSCRIPT_WRITE_PATIENCE_S", _PATIENCE_S)
    monkeypatch.setattr(_holder.StoreHolder, "_WRITE_PATIENCE_S", _PATIENCE_S)
    monkeypatch.setattr(_holder, "_READ_BUSY_TIMEOUT_S", _PATIENCE_S)


def _hold(db_path: Path, begin: str, seconds: float, held: threading.Event) -> threading.Thread:
    """A sibling connection that takes ``begin``'s lock, signals, holds it for ``seconds``, then releases."""

    def run() -> None:
        with closing(sqlite3.connect(db_path, timeout=10, isolation_level=None, check_same_thread=False)) as conn:
            conn.execute(begin)
            held.set()
            time.sleep(seconds)  # health: allow HX013 -- the sibling holding the lock this long is the contention under test
            conn.execute("ROLLBACK")

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert held.wait(10), "the sibling never took the lock"
    return thread


@settings(max_examples=8, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(before=st.integers(0, 3), during=st.integers(1, 4), hold=_HOLD_S)
@example(before=0, during=2, hold=2.0)  # WriterOld: the lock outlives the patience while the delta waits
def test_an_accepted_usage_delta_is_counted_whatever_a_sibling_holds(short_patience, before, during, hold):
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        db = open_persistence(profile_scope(home=home), eager=True)
        try:
            seed_session(db, _SID, "cli")
            for _ in range(before):
                db.usage.queue_usage(_SID, UsageDelta(api_call_count=1))
            assert db.usage.flush_usage()
            sibling = _hold(home / "state.db", "BEGIN IMMEDIATE", hold, threading.Event())
            for _ in range(during):
                db.usage.queue_usage(_SID, UsageDelta(api_call_count=1))
            sibling.join(10)
            deadline = time.monotonic() + 15
            while not db.usage.flush_usage(timeout=1.0):
                assert time.monotonic() < deadline, "the queued usage never drained after the sibling released"
            assert db.sessions.get(_SID).api_call_count == before + during
        finally:
            db.close()


def _delete_mode_home(root: Path) -> Path:
    (root / "config.yaml").write_text("database:\n  journal_mode: delete\n", encoding="utf-8")
    return root


_READS = {
    "search": lambda db: [hit.session_id for hit in db.search.search_messages("staging")],
    "transcript": lambda db: [row.content for row in db.messages.read_transcript(_SID)],
    "session": lambda db: [db.sessions.get(_SID).session_id],
}
_ORACLE = {"search": [_SID], "transcript": ["deploy the staging cluster"], "session": [_SID]}


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(read=st.sampled_from(sorted(_READS)), hold=_HOLD_S)
@example(read="search", hold=2.0)  # WriterOld_BusyRead: the search outwaits its read timeout under the lock
def test_a_read_under_a_siblings_lock_answers_or_says_busy(short_patience, monkeypatch, read, hold):
    with tempfile.TemporaryDirectory() as tmp:
        home = _delete_mode_home(Path(tmp))
        monkeypatch.setenv("HERMES_HOME", str(home))
        db = open_persistence(profile_scope(home=home), eager=True)
        try:
            seed_session(db, _SID, "cli")
            seed_messages(db, _SID, {"role": "user", "content": "deploy the staging cluster"})
            with closing(sqlite3.connect(home / "state.db")) as probe:
                assert probe.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
            sibling = _hold(home / "state.db", "BEGIN EXCLUSIVE", hold, threading.Event())
            try:
                answer = _READS[read](db)
            except StoreContention:
                answer = None
            sibling.join(10)
            assert answer in (None, _ORACLE[read]), f"{read} under the lock answered {answer!r}"
            assert _READS[read](db) == _ORACLE[read]
        finally:
            db.close()
