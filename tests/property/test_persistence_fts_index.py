"""The search indexes hold exactly the rows their projections name, whatever writes reach sessions and messages.

The trigram index admits a message by its session's ``source`` and ``_delegate_from`` marker, so a session write can
move rows in or out of it; a message moved to another session can too. The machine writes through a raw connection
(any build sharing the file) and checks after every step that FTS5's own integrity check passes on both indexes,
that a trigram search finds exactly the in-scope rows, and that deleting any row never meets a corrupt index.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    Bundle, RuleBasedStateMachine, initialize, invariant, precondition, rule, run_state_machine_as_test,
)

SOURCES = ("cli", "telegram", "cron", "subagent")


@pytest.fixture(scope="module")
def template_db(tmp_path_factory) -> Path:
    from persistence_assembly import open_persistence, profile_scope

    home = tmp_path_factory.mktemp("fts-template")
    open_persistence(profile_scope(home=home), eager=True).close()
    return home / "state.db"


def _in_trigram_scope(source: str, model_config: str | None) -> bool:
    try:
        cfg = json.loads(model_config) if model_config else {}
    except ValueError:
        cfg = {}
    marker = cfg.get("_delegate_from") if isinstance(cfg, dict) else None
    return source not in ("cron", "subagent") and marker is None


class FtsScopeMachine(RuleBasedStateMachine):
    sessions = Bundle("sessions")

    def __init__(self, template: Path) -> None:
        super().__init__()
        self.dir = Path(tempfile.mkdtemp(prefix="fts-scope-"))
        shutil.copy(template, self.dir / "state.db")
        self.conn = sqlite3.connect(self.dir / "state.db", isolation_level=None)
        self.minted = 0
        self.words = 0

    def teardown(self) -> None:
        self.conn.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def _word(self) -> str:
        self.words += 1
        return f"tok{self.words:04d}zq"

    @initialize(target=sessions)
    def first(self) -> str:
        return self.create("cli", None)

    @rule(target=sessions, source=st.sampled_from(SOURCES), marker=st.sampled_from([None, "p", "malformed"]))
    def create(self, source, marker) -> str:
        sid = f"s{self.minted}"
        self.minted += 1
        cfg = "not json {" if marker == "malformed" else (json.dumps({"_delegate_from": marker}) if marker else None)
        self.conn.execute("INSERT INTO sessions (id, source, model_config, started_at) VALUES (?, ?, ?, 1750000000.0)",
                          (sid, source, cfg))
        return sid

    @rule(session=sessions, role=st.sampled_from(["user", "assistant", "tool"]))
    def append(self, session, role) -> None:
        self.conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, ?, ?, 1750000000.0)",
                          (session, role, f"the {self._word()} text"))

    @rule(session=sessions, source=st.sampled_from(SOURCES))
    def relabel(self, session, source) -> None:
        self.conn.execute("UPDATE sessions SET source = ? WHERE id = ?", (source, session))

    @rule(session=sessions, marker=st.sampled_from([None, "p", "malformed"]))
    def mark(self, session, marker) -> None:
        if marker == "malformed":
            self.conn.execute("UPDATE sessions SET model_config = 'not json {' WHERE id = ?", (session,))
        elif marker is None:
            self.conn.execute("UPDATE sessions SET model_config = json_remove(CASE WHEN json_valid(model_config)"
                              " THEN model_config ELSE '{}' END, '$._delegate_from') WHERE id = ?", (session,))
        else:
            self.conn.execute("UPDATE sessions SET model_config = json_set(CASE WHEN json_valid(model_config)"
                              " THEN model_config ELSE '{}' END, '$._delegate_from', ?) WHERE id = ?", (marker, session))

    def _message_ids(self) -> list[int]:
        return [row[0] for row in self.conn.execute("SELECT id FROM messages ORDER BY id")]

    @precondition(lambda self: bool(self._message_ids()))
    @rule(pick=st.integers(min_value=0), session=sessions, reword=st.booleans(),
          role=st.sampled_from([None, "user", "tool"]))
    def move(self, pick, session, reword, role) -> None:
        ids = self._message_ids()
        mid = ids[pick % len(ids)]
        content = f"the {self._word()} text" if reword else None
        self.conn.execute("UPDATE messages SET session_id = ?, content = COALESCE(?, content),"
                          " role = COALESCE(?, role) WHERE id = ?", (session, content, role, mid))

    @precondition(lambda self: bool(self._message_ids()))
    @rule(pick=st.integers(min_value=0))
    def delete_message(self, pick) -> None:
        ids = self._message_ids()
        self.conn.execute("DELETE FROM messages WHERE id = ?", (ids[pick % len(ids)],))

    @rule(session=sessions)
    def delete_session(self, session) -> None:
        self.conn.execute("DELETE FROM messages WHERE session_id = ?", (session,))
        self.conn.execute("DELETE FROM sessions WHERE id = ?", (session,))

    @invariant()
    def indexes_match_their_projections(self) -> None:
        for table in ("messages_fts", "messages_fts_trigram"):
            self.conn.execute(f"INSERT INTO {table}({table}, rank) VALUES ('integrity-check', 1)")
        rows = self.conn.execute(
            "SELECT m.id, m.role, m.content, s.source, s.model_config FROM messages m"
            " LEFT JOIN sessions s ON s.id = m.session_id").fetchall()
        for mid, role, content, source, cfg in rows:
            word = content.split()[1]
            found = {r[0] for r in self.conn.execute(
                "SELECT rowid FROM messages_fts_trigram WHERE messages_fts_trigram MATCH ?", (f'"{word}"',))}
            expected = source is not None and role != "tool" and _in_trigram_scope(source, cfg)
            assert found == ({mid} if expected else set()), (mid, role, source, cfg)


def test_trigram_index_follows_session_scope(template_db) -> None:
    run_state_machine_as_test(lambda: FtsScopeMachine(template_db), settings=settings(
        max_examples=150, stateful_step_count=30, deadline=None, suppress_health_check=[HealthCheck.too_slow]))


# Counterexamples found on the original tree, replayed as fixed cases.

def _replay(template: Path, steps) -> None:
    machine = FtsScopeMachine(template)
    try:
        machine.first()
        for name, kwargs in steps:
            getattr(machine, name)(**kwargs)
            machine.indexes_match_their_projections()
    finally:
        machine.teardown()


def test_relabelled_session_then_deleted_row(template_db) -> None:
    """A cron session relabelled to a chat surface, then a row of it deleted: the delete met a corrupt index."""
    _replay(template_db, [("create", {"source": "cron", "marker": None}), ("append", {"session": "s1", "role": "user"}),
                          ("relabel", {"session": "s1", "source": "telegram"}), ("delete_message", {"pick": 0})])


def test_marked_delegate_then_deleted_row(template_db) -> None:
    """A chat session marked as a delegate after its rows were indexed: its deleted row stayed searchable."""
    _replay(template_db, [("append", {"session": "s0", "role": "user"}), ("mark", {"session": "s0", "marker": "p"}),
                          ("delete_message", {"pick": 0}), ("append", {"session": "s0", "role": "user"})])


def test_message_moved_out_of_a_missing_session(template_db) -> None:
    """A row written under a session that no longer exists, moved to a chat session and deleted."""
    _replay(template_db, [("delete_session", {"session": "s0"}), ("create", {"source": "cli", "marker": None}),
                          ("append", {"session": "s0", "role": "user"}),
                          ("move", {"pick": 0, "session": "s1", "reword": False, "role": None}),
                          ("delete_message", {"pick": 0})])
