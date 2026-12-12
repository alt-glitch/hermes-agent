"""The Desktop's session results expose the same rows as main's dashboard search."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from tests.differential.baseline import requires_baseline, run_baseline

from hermes.store import open_state
from hermes.store.queries import MessageMatch, SessionQuery, Sort, query

BASELINE = """
import asyncio, json, sys
from hermes_cli.web_routers.sessions import search_sessions
async def search():
    found = {}
    for term in json.load(sys.stdin):
        rows = (await search_sessions(q=term))["results"]
        found[term] = {row["lineage_root"]: row["preview"] for row in rows}
    return found
print(json.dumps(asyncio.run(search())))
"""


def _seed(conn: sqlite3.Connection) -> None:
    conn.executemany("INSERT INTO sessions (id, source, started_at) VALUES (?, 'cli', 1780000000)",
                     [("history",), ("today",)])
    # The old tool text has a live replacement under the same UID. Model recovery can
    # request it explicitly, while Desktop discovery only sees the replacement.
    rows = [
        ("history", "user", "seedword", "m1", 1, 0, "hidden"),
        ("history", "user", "sharedword morning", "m2", 0, 1, None),
        ("history", "assistant", "goneword", "m3", 0, 0, None),
        ("history", "assistant", "legacyword", None, 0, 1, None),
        ("history", "assistant", "buriedword", "m4", 0, 1, "hidden"),
        ("history", "tool", "originalword", "m5", 0, 0, None),
        ("history", "tool", "replacedword", "m5", 1, 0, None),
        ("today", "user", "sharedword afternoon", "m6", 1, 0, None),
        ("today", "user", "[withheld]", "m7", 1, 0, None),
    ]
    conn.executemany(
        "INSERT INTO messages (session_id, role, content, message_uid, active, compacted, display_kind, timestamp)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, 1780000001)", rows)
    conn.execute("UPDATE messages SET display_metadata = ?, api_content = ? WHERE message_uid = 'm7'",
                 (json.dumps({"withheld_prompt": "privateword"}), "contextword"))
    conn.execute("UPDATE sessions SET message_count = (SELECT COUNT(*) FROM messages WHERE session_id = sessions.id)")


def _search(conn: sqlite3.Connection, term: str, sort: Sort) -> dict[str, str]:
    page = query(conn, SessionQuery(text=term, roles=("user", "assistant", "tool"), sort=sort))
    for row in page.rows:
        assert isinstance(row.match, MessageMatch)
        assert term in row.match.snippet
    return {row.session.id: row.session.preview for row in page.rows}


@requires_baseline
def test_discovery_includes_compacted_history_without_hidden_or_rewound_rows(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(_seed)
    expected = {
        "sharedword": {"history": "sharedword morning", "today": "sharedword afternoon"},
        "legacyword": {"history": "sharedword morning"},
        "replacedword": {"history": "sharedword morning"},
        "withheld": {"today": "sharedword afternoon"},
        "seedword": {}, "buriedword": {}, "goneword": {}, "originalword": {}, "privateword": {}, "contextword": {},
    }
    original = run_baseline(BASELINE, list(expected), home=str(tmp_path))
    assert original == expected
    def compare(conn: sqlite3.Connection) -> None:
        for sort in ("activity", "relevance", "started"):
            assert {term: _search(conn, term, sort) for term in expected} == original
            # A partial word with no prefix match uses the separate trigram index.
            assert _search(conn, "aredwor", sort) == expected["sharedword"]
            assert _search(conn, "eedwor", sort) == {}

    with closing(open_state(tmp_path)) as db:
        db.read(compare)
