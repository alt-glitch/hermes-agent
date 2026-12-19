"""`hermes sessions export` properties.

C12 (one unencodable or garbage value poisons a whole operation): for any store and any one garbage
cell (a text or out-of-range timestamp, broken JSON where JSON is kept, a BLOB in a text column, a
number where text is kept), exporting every session still succeeds, the garbage session's line is
still one JSON object, and every other session's line is byte for byte what it was before the cell
went bad. The counterexample `main` fixed in 496eb13bd7: one corrupt message timestamp killed the
whole export.

The JSONL record and its renderer are called in-process (`record`, `render`): the property is about
the record, and a process per example would make the search too slow to be useful.
"""

import json
import sqlite3
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.cli.commands.sessions.jsonl_export import render
from hermes.store.session_export import record
from hermes.store.sessions import SessionReader, open_state, open_state_reader

TEXTS = st.text(st.characters(exclude_categories=("Cs",)), max_size=12)
MESSAGE = st.fixed_dictionaries({
    "role": st.sampled_from(["user", "assistant", "tool"]), "content": st.one_of(st.none(), TEXTS),
    "timestamp": st.floats(1.6e9, 1.8e9), "tool_calls": st.sampled_from([None, '[{"id": "c"}]']),
})
SESSIONS = st.lists(st.lists(MESSAGE, max_size=4), min_size=1, max_size=4)
# (table, column, value): one bad cell.
GARBAGE = st.one_of(
    st.tuples(st.just("messages"), st.just("timestamp"),
              st.sampled_from(["yesterday", "", "nan", 1e300, -5.0, float("inf"), b"\x00"])),
    st.tuples(st.just("messages"), st.sampled_from(["tool_calls", "display_metadata", "reasoning_details"]),
              st.sampled_from(["{broken", '"s"', "[1", "null", 7, b"\xff", "\x00json:x"])),
    st.tuples(st.just("messages"), st.sampled_from(["content", "role", "reasoning", "tool_name", "message_uid"]),
              st.sampled_from([b"\xff\xfe", b"", 3.5, "\x00json:{broken", "\x00json:", "\x00"])),
    st.tuples(st.just("sessions"), st.sampled_from(["started_at", "last_activity_at", "ended_at"]),
              st.sampled_from(["yesterday", 1e300, -1.0, b"\x01"])),
    st.tuples(st.just("sessions"), st.sampled_from(["model_config", "title", "tool_names", "origin_json"]),
              st.sampled_from(["{not json", "[1]", b"\xff", 12, '{"_reset_from": 5}'])),
)


def export_lines(home: Path) -> dict[str, str]:
    db = open_state_reader(home)
    assert db is not None
    try:
        reader = SessionReader(db)
        lines = {}
        for sid in reader.recent_ids(100_000):
            dump = reader.dump(sid)
            assert dump is not None
            lines[sid] = render([record(dump, stored_tools=True)])
        return lines
    finally:
        db.close()


def seed(home: Path, sessions: list[list[dict]]) -> None:
    open_state(home).close()
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    for i, messages in enumerate(sessions):
        conn.execute("INSERT INTO sessions (id, source, started_at) VALUES (?, 'cli', ?)", (f"s{i}", 1.7e9 + i))
        for m in messages:
            conn.execute("INSERT INTO messages (session_id, role, content, timestamp, tool_calls)"
                         " VALUES (?, ?, ?, ?, ?)", (f"s{i}", m["role"], m["content"], m["timestamp"], m["tool_calls"]))
    conn.close()


def spoil(home: Path, table: str, column: str, value: object, which: int) -> str | None:
    """Write *value* into one row of *table*; the id of the session it belongs to (None: no rows)."""
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    try:
        key = "session_id" if table == "messages" else "id"
        rows = conn.execute(f"SELECT rowid, {key} FROM {table} ORDER BY rowid").fetchall()
        if not rows:
            return None
        rowid, sid = rows[which % len(rows)]
        conn.execute("PRAGMA ignore_check_constraints = 1")
        conn.execute(f"UPDATE {table} SET {column} = ? WHERE rowid = ?", (value, rowid))
        return sid
    finally:
        conn.close()


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(SESSIONS, GARBAGE, st.integers(0, 50))
@example([[{"role": "user", "content": "hi", "timestamp": 1.7e9, "tool_calls": None},
           {"role": "assistant", "content": "ok", "timestamp": 1.7e9 + 1, "tool_calls": None}]],
         ("messages", "timestamp", "yesterday"), 0)
def test_one_bad_cell_stays_in_its_session(sessions: list[list[dict]], garbage: tuple[str, str, object],
                                           which: int) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "h"
        seed(home, sessions)
        clean = export_lines(home)
        spoiled = spoil(home, *garbage, which)
        after = export_lines(home)
    assert set(after) == set(clean)
    for sid, line in after.items():
        assert line.endswith("\n") and line.count("\n") == 1
        assert json.loads(line)["id"] == sid
        if sid != spoiled:
            assert line == clean[sid]
