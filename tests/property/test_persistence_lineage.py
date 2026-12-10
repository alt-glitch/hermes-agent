"""Lineage is data: whatever any writer does to sessions and messages, the stored chain head and chain activity equal
what the one continuation relation says, and every lineage reader agrees with it.

The machine writes through a raw connection, as an older build sharing the file would, so the triggers are the only
thing keeping the columns. The reference relation below is written in Python from the rule's text, not from the
SQL that implements it.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Any, Optional

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    Bundle, RuleBasedStateMachine, initialize, invariant, precondition, rule, run_state_machine_as_test,
)

EPOCH_MIN, EPOCH_MAX = 0.0, 4_200_000_000.0
MARKERS = ("_branched_from", "_delegate_from", "_reset_from")


@pytest.fixture(scope="module")
def template_db(tmp_path_factory) -> Path:
    """One store at the current schema, made by the real open path; each example starts from a copy."""
    from persistence_assembly import open_persistence, profile_scope

    home = tmp_path_factory.mktemp("lineage-template")
    open_persistence(profile_scope(home=home), eager=True).close()
    return home / "state.db"


# -- the reference relation --------------------------------------------------------------------------------------

def _config(raw: Optional[str]) -> dict[str, Any]:
    try:
        parsed = json.loads(raw) if raw is not None else {}
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _filled(value: Any) -> bool:
    return value is not None and value != ""


def continues(parent: dict[str, Any], child: dict[str, Any]) -> bool:
    """The child is a compression continuation of its parent: the parent ended by compression, no fork marker of
    the child names this parent, the child is no tool session, and a row a subagent made continues only a
    worker's segment."""
    pcfg, ccfg = _config(parent["model_config"]), _config(child["model_config"])
    if parent["end_reason"] != "compression" or child["source"] == "tool":
        return False
    if any(ccfg.get(key) == parent["id"] for key in MARKERS):
        return False
    worker_parent = ((parent["created_source"] == "subagent" or parent["source"] == "subagent"
                      or _filled(pcfg.get("_delegate_from"))) and pcfg.get("_chat_adopted") is None)
    delegate_child = ((_filled(ccfg.get("_delegate_from")) or child["created_source"] == "subagent")
                      and ccfg.get("_reset_from") is None and ccfg.get("_chat_adopted") is None)
    return worker_parent or not delegate_child


def _in_window(value: Any) -> Optional[float]:
    return value if isinstance(value, float) and EPOCH_MIN <= value <= EPOCH_MAX else None


def reference(rows: dict[str, dict[str, Any]], messages: list[tuple[str, float]]) -> tuple[dict[str, str], dict[str, Optional[float]]]:
    """``(head of every row, freshest activity of every head)`` from first principles."""
    heads: dict[str, str] = {}

    def head(sid: str) -> str:
        if sid not in heads:
            row = rows[sid]
            parent = rows.get(row["parent_session_id"] or "")
            heads[sid] = head(parent["id"]) if parent is not None and continues(parent, row) else sid
        return heads[sid]

    newest: dict[str, float] = {}
    for sid, ts in messages:
        if _in_window(ts) is not None:
            newest[sid] = max(newest.get(sid, ts), ts)
    activity: dict[str, Optional[float]] = {}
    for sid, row in rows.items():
        stamps = [v for v in (_in_window(row["last_activity_at"]), newest.get(sid)) if v is not None]
        fresh = max(stamps) if stamps else _in_window(row["started_at"])
        h = head(sid)
        if fresh is not None and (activity.get(h) is None or fresh > activity[h]):
            activity[h] = fresh
        activity.setdefault(h, None)
    return heads, activity


# -- the machine -------------------------------------------------------------------------------------------------

stamps = st.one_of(st.floats(min_value=1_700_000_000.0, max_value=1_800_000_000.0),
                   st.sampled_from([-5.0, 0.0, EPOCH_MAX, 5e12]))
marker_choice = st.sampled_from(["absent", "null", "empty", "parent", "other", "ghost"])
config_shape = st.sampled_from(["object", "object", "object", "malformed", "array", "none"])


class LineageMachine(RuleBasedStateMachine):
    sessions = Bundle("sessions")

    def __init__(self, template: Path) -> None:
        super().__init__()
        self.dir = Path(tempfile.mkdtemp(prefix="lineage-"))
        shutil.copy(template, self.dir / "state.db")
        self.conn = sqlite3.connect(self.dir / "state.db", isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.order: list[str] = []
        self.minted = 0

    def teardown(self) -> None:
        self.conn.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def _config(self, shape: str, parent: Optional[str], picks: tuple[str, ...], adopted: bool) -> Optional[str]:
        if shape == "none":
            return None
        if shape == "malformed":
            return "not json {"
        if shape == "array":
            return "[1]"
        values = {"null": None, "empty": "", "parent": parent or "", "other": self.order[0] if self.order else "",
                  "ghost": "never-a-row"}
        cfg: dict[str, Any] = {key: values[pick] for key, pick in zip(MARKERS, picks) if pick != "absent"}
        if adopted:
            cfg["_chat_adopted"] = True
        return json.dumps(cfg)

    @initialize(target=sessions)
    def first(self) -> str:
        return self._insert(None, None, "cli", None, None, 1_750_000_000.0, None)

    def _insert(self, parent: Optional[str], end_reason: Optional[str], source: Optional[str],
                created: Optional[str], config: Optional[str], started: float, active: Optional[float]) -> str:
        sid = f"s{self.minted:03d}"
        self.minted += 1
        self.conn.execute(
            "INSERT INTO sessions (id, parent_session_id, end_reason, source, created_source, model_config, started_at,"
            " last_activity_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (sid, parent, end_reason, source, created, config, started, active))
        self.order.append(sid)
        return sid

    @rule(target=sessions, parent=st.one_of(st.none(), sessions),
          end_reason=st.sampled_from([None, "compression", "compression", "user_exit"]),
          source=st.sampled_from(["cli", "telegram", "tool", "subagent"]),
          created=st.sampled_from([None, "cli", "subagent"]), shape=config_shape,
          picks=st.tuples(marker_choice, marker_choice, marker_choice), adopted=st.booleans(),
          started=stamps, active=st.one_of(st.none(), stamps))
    def create(self, parent, end_reason, source, created, shape, picks, adopted, started, active) -> str:
        return self._insert(parent, end_reason, source, created, self._config(shape, parent, picks, adopted),
                            started, active)

    @rule(target=sessions, session=sessions)
    def rotate(self, session) -> str:
        """Compression as the product does it: end the segment, start one that copies its config and surfaces."""
        row = self.conn.execute("SELECT * FROM sessions WHERE id = ?", (session,)).fetchone()
        if row is None:
            return session
        self.conn.execute("UPDATE sessions SET end_reason = 'compression', ended_at = ? WHERE id = ?",
                          (row["started_at"], session))
        child = self._insert(session, None, row["source"], row["created_source"], row["model_config"],
                             row["started_at"], None)
        old, new = (self.conn.execute("SELECT lineage_root_id FROM sessions WHERE id = ?", (sid,)).fetchone()[0]
                    for sid in (session, child))
        rows = self._rows()
        if continues(rows[session], rows[child]):
            # The conversation keeps its id across the rotation (T14).
            assert new == old
        return child

    @rule(session=sessions, end_reason=st.sampled_from([None, "compression", "user_exit"]))
    def set_end_reason(self, session, end_reason) -> None:
        self.conn.execute("UPDATE sessions SET end_reason = ? WHERE id = ?", (end_reason, session))

    @rule(session=sessions, source=st.sampled_from(["cli", "telegram", "tool", "subagent"]),
          created=st.sampled_from([None, "cli", "subagent"]))
    def set_surface(self, session, source, created) -> None:
        self.conn.execute("UPDATE sessions SET source = ?, created_source = ? WHERE id = ?", (source, created, session))

    @rule(session=sessions, shape=config_shape, picks=st.tuples(marker_choice, marker_choice, marker_choice),
          adopted=st.booleans())
    def set_config(self, session, shape, picks, adopted) -> None:
        parent = self.conn.execute("SELECT parent_session_id FROM sessions WHERE id = ?", (session,)).fetchone()
        config = self._config(shape, parent[0] if parent else None, picks, adopted)
        self.conn.execute("UPDATE sessions SET model_config = ? WHERE id = ?", (config, session))

    @rule(child=sessions, parent=st.one_of(st.none(), sessions))
    def reparent(self, child, parent) -> None:
        # Only to an older row, so the parent links stay a forest.
        if parent is not None and self.order.index(parent) >= self.order.index(child):
            parent = None
        self.conn.execute("UPDATE sessions SET parent_session_id = ? WHERE id = ?", (parent, child))

    @rule(session=sessions, active=st.one_of(st.none(), stamps), started=st.one_of(st.none(), stamps))
    def touch(self, session, active, started) -> None:
        self.conn.execute("UPDATE sessions SET last_activity_at = ?, started_at = COALESCE(?, started_at) WHERE id = ?",
                          (active, started, session))

    @rule(session=sessions)
    def delete_session(self, session) -> None:
        self.conn.execute("DELETE FROM sessions WHERE id = ?", (session,))

    @rule(session=sessions, ts=stamps)
    def append(self, session, ts) -> None:
        self.conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, 'user', 'x', ?)",
                          (session, ts))

    @precondition(lambda self: self.conn.execute("SELECT 1 FROM messages LIMIT 1").fetchone() is not None)
    @rule(pick=st.integers(min_value=0), session=sessions, ts=st.one_of(st.none(), stamps), drop=st.booleans())
    def change_message(self, pick, session, ts, drop) -> None:
        ids = [row[0] for row in self.conn.execute("SELECT id FROM messages ORDER BY id")]
        mid = ids[pick % len(ids)]
        if drop:
            self.conn.execute("DELETE FROM messages WHERE id = ?", (mid,))
        else:
            self.conn.execute("UPDATE messages SET session_id = ?, timestamp = COALESCE(?, timestamp) WHERE id = ?",
                              (session, ts, mid))

    def _rows(self) -> dict[str, dict[str, Any]]:
        return {row["id"]: dict(row) for row in self.conn.execute(
            "SELECT id, parent_session_id, end_reason, source, created_source, model_config, started_at,"
            " last_activity_at, lineage_root_id, lineage_activity_at FROM sessions")}

    @invariant()
    def columns_follow_the_relation(self) -> None:
        rows = self._rows()
        messages = [(r[0], r[1]) for r in self.conn.execute("SELECT session_id, timestamp FROM messages")]
        heads, activity = reference(rows, messages)
        assert {sid: row["lineage_root_id"] for sid, row in rows.items()} == heads
        assert {sid: rows[sid]["lineage_activity_at"] for sid in activity} == activity

    @invariant()
    def readers_agree(self) -> None:
        """The tip walk, the resume ancestry and the routing ancestry stay inside the chain the columns name."""
        from persistence.sqlite.conversation._store.compression import _CHAIN_STEP_SQL, _walk_compression_chain
        from persistence.sqlite.gateway._routes import _COMPRESSION_LINEAGE_CTE

        rows = self._rows()
        for sid, row in rows.items():
            root = row["lineage_root_id"]
            chain = _walk_compression_chain(sid, lambda cur: self.conn.execute(_CHAIN_STEP_SQL, (cur,)).fetchone())
            assert all(rows[member]["lineage_root_id"] == root for member in chain)
            ancestors = {r[0] for r in self.conn.execute(
                _COMPRESSION_LINEAGE_CTE + " SELECT id FROM compression_lineage", (sid,))}
            assert root in ancestors and all(rows[a]["lineage_root_id"] == root for a in ancestors if a in rows)


def test_lineage_columns_follow_the_one_relation(template_db) -> None:
    run_state_machine_as_test(lambda: LineageMachine(template_db), settings=settings(
        max_examples=150, stateful_step_count=30, deadline=None, suppress_health_check=[HealthCheck.too_slow]))


def test_upgrade_places_every_row_of_an_older_store(template_db, tmp_path) -> None:
    """A store an older build wrote has no lineage columns; the first open adds and fills them."""
    from persistence_assembly import open_persistence, profile_scope

    db = tmp_path / "state.db"
    shutil.copy(template_db, db)
    conn = sqlite3.connect(db, isolation_level=None)
    rows = [("a", None, "compression", "cli", None, None), ("b", "a", "compression", "cli", None, None),
            ("c", "b", None, "cli", None, None), ("d", "a", None, "cli", None, json.dumps({"_branched_from": "a"})),
            ("e", "b", None, "cli", "subagent", None), ("f", "e", None, "tool", None, None)]
    for sid, parent, end, source, created, cfg in rows:
        conn.execute("INSERT INTO sessions (id, parent_session_id, end_reason, source, created_source, model_config,"
                     " started_at) VALUES (?, ?, ?, ?, ?, ?, 1750000000.0)", (sid, parent, end, source, created, cfg))
    for statement in ("DROP INDEX idx_sessions_lineage_root", "DROP INDEX idx_sessions_lineage_activity",
                      *(f"DROP TRIGGER {name}" for name in _lineage_triggers()),
                      "ALTER TABLE sessions DROP COLUMN lineage_root_id",
                      "ALTER TABLE sessions DROP COLUMN lineage_activity_at", "UPDATE schema_version SET version = 35"):
        conn.execute(statement)
    conn.close()
    open_persistence(profile_scope(home=tmp_path), eager=True).close()
    conn = sqlite3.connect(db)
    placed = dict(conn.execute("SELECT id, lineage_root_id FROM sessions").fetchall())
    assert placed == {"a": "a", "b": "a", "c": "a", "d": "d", "e": "e", "f": "f"}
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] >= 36


def _lineage_triggers() -> tuple[str, ...]:
    from persistence.sqlite._schema_ddl import LINEAGE_TRIGGERS

    return LINEAGE_TRIGGERS
