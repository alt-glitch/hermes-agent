"""`main`'s fixes to its `state.db` upgrade steps, replayed on files shaped as `main` left them before each fix:
each test is RED with the fix's hunk undone here (evidence `_refs/tmp/core6/replay/`)."""

import json
import sqlite3
from pathlib import Path

from tests.property.test_store_upgrade import main_file

from hermes.store.sessions import open_state


def _stamped(path: Path, version: int, sessions: list[dict[str, object]]) -> None:
    """`main`'s schema with the version row set back to *version* and *sessions* in it."""
    main_file(path)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("UPDATE schema_version SET version = ?", (version,))
    for row in sessions:
        row = {"started_at": 1.0, **row}
        conn.execute(f"INSERT INTO sessions ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                     tuple(row.values()))
    conn.close()


def _config(path: Path, session: str) -> dict[str, object]:
    with sqlite3.connect(path) as conn:
        raw = conn.execute("SELECT model_config FROM sessions WHERE id = ?", (session,)).fetchone()[0]
    return json.loads(raw) if raw else {}


def test_v34_adopts_a_handed_off_chat_but_not_a_row_compression_closed(tmp_path: Path) -> None:
    """`main` 10403e9e52: v34 marks a chat handed off onto a markerless subagent row as adopted by it, but not a
    row compression closed with its continuation after it: recovery would reopen that row and clear the
    `end_reason` that links it to its newer segment, cutting the conversation in two."""
    handed = {"source": "telegram", "created_source": "subagent", "handoff_state": "completed"}
    _stamped(tmp_path / "state.db", 33, [
        {"id": "worker", **handed},
        {"id": "closed", **handed, "end_reason": "compression", "ended_at": 2.0},
        {"id": "tip", **handed, "parent_session_id": "closed", "started_at": 3.0},
        {"id": "worker-fork", **handed, "end_reason": "compression", "ended_at": 2.0},
        {"id": "fork", "source": "tool", "created_source": "subagent", "parent_session_id": "worker-fork"},
    ])
    open_state(tmp_path).close()
    path = tmp_path / "state.db"
    assert _config(path, "worker").get("_chat_adopted") is True
    assert "_chat_adopted" not in _config(path, "closed")
    assert _config(path, "tip").get("_chat_adopted") is True      # the live segment is the chat's row now
    assert _config(path, "worker-fork").get("_chat_adopted") is True  # a tool child is no continuation
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT end_reason FROM sessions WHERE id = 'closed'").fetchone() == ("compression",)
