"""What this build may add to a `main`-schema `state.db` so that `main` still opens it, reads it and writes it
correctly (the rule in `plans/core.md`, "R4 item 4"; asked by the agent and product leads).

Allowed, each named `hermes_*`, made idempotently, the version row left at `main`'s 35: a new
index on `main`'s columns, a new table, a nullable column without a default on a `main` table. Here `main` itself
(its `SessionDB`) opens a file this build created and that carries one addition, creates a session, appends to it
and to ours, reads both back, lists, searches and exports; the file must pass `integrity_check` and keep the
addition. Not allowed, though `main` survives it: a trigger (it runs inside `main`'s writes, so any fault or cost
in it is `main`'s), and data that exists only in an added column (a `main` repair that rebuilds a table drops it).
Every file this build creates already carries this build's own indexes (`state_indexes.INDEXES`; a file `main`
wrote gets them from a running server's `IndexBuild`); `main` keeps
them through its writes.
"""

import json
import sqlite3
import time
from pathlib import Path

import pytest
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.store.sessions import open_state
from hermes.store.state_indexes import TIMESTAMP_INDEX, UID_INDEX

ADDITIONS = {
    "nothing": None,
    "index": "CREATE INDEX IF NOT EXISTS hermes_messages_timestamp ON messages(timestamp)",
    "table": "CREATE TABLE IF NOT EXISTS hermes_extra (k TEXT PRIMARY KEY, v TEXT)",
    "column": "ALTER TABLE messages ADD COLUMN hermes_parts TEXT",
}
MAIN_SIDE = """
import json, os, sqlite3, sys
from hermes_state import SessionDB
json.load(sys.stdin)
db = SessionDB()
db.create_session("m-new", "cli")
db.append_message("m-new", "user", "hello from main")
db.append_message("m-new", "assistant", "a reply from main", display_metadata={"delivery_notice": True})
db.append_message("ours", "user", "main writes into our session")
out = {"ours": [m["content"] for m in db.get_messages("ours")],
       "new": [m["content"] for m in db.get_messages("m-new")],
       "list": sorted(r["id"] for r in db.list_sessions_rich(limit=50)),
       "search": sorted({h.get("session_id") for h in db.search_messages("reply")}),
       "export": [m.get("content") for m in (db.export_session("ours") or {}).get("messages", [])]}
conn = sqlite3.connect(os.path.join(os.environ["HERMES_HOME"], "state.db"))
out["integrity"] = conn.execute("PRAGMA integrity_check").fetchone()[0]
out["ours_objects"] = sorted(r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'hermes_%'"))
out["columns"] = [r[1] for r in conn.execute("PRAGMA table_info(messages)") if r[1].startswith("hermes_")]
out["version"] = conn.execute("SELECT version FROM schema_version").fetchone()[0]
print(json.dumps(out))
"""


@requires_baseline
@pytest.mark.parametrize("kind", sorted(ADDITIONS))
def test_main_opens_reads_and_writes_a_file_with_an_allowed_addition(tmp_path: Path, kind: str) -> None:
    open_state(tmp_path).close()
    conn = sqlite3.connect(tmp_path / "state.db")
    now = time.time()
    conn.execute("INSERT INTO sessions (id, source, started_at) VALUES ('ours', 'cli', ?)", (now,))
    conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES ('ours', 'user', 'hi', ?)",
                 (now,))
    if ADDITIONS[kind]:
        conn.execute(ADDITIONS[kind])
    conn.commit()
    conn.close()
    seen = run_baseline(MAIN_SIDE, {}, home=str(tmp_path))
    assert seen["ours"] == seen["export"] == ["hi", "main writes into our session"]
    assert seen["new"] == ["hello from main", "a reply from main"]
    assert seen["list"] == ["m-new", "ours"] and seen["search"] == ["m-new"]
    assert (seen["integrity"], seen["version"]) == ("ok", 35)
    expected = sorted({TIMESTAMP_INDEX, UID_INDEX, *{"table": ["hermes_extra"]}.get(kind, [])})
    assert seen["ours_objects"] == expected
    assert seen["columns"] == (["hermes_parts"] if kind == "column" else [])
    open_state(tmp_path).close()  # and this build opens what main left
    json.dumps(seen)
