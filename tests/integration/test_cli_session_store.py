"""`hermes sessions` read forms against real homes, through the real `hermes` process."""

import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from hermes.store.sessions import open_state

HERMES = Path(sys.executable).parent / "hermes"


def _run(home: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    env = {"HERMES_HOME": str(home), "HOME": str(home.parent), "PATH": "/usr/bin:/bin", "NO_COLOR": "1",
           "COLUMNS": "100", "LC_ALL": "C.UTF-8", "TZ": "UTC"}
    return subprocess.run([str(HERMES), *argv], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=60, check=False)


def test_a_profile_that_never_chatted_reports_empty_and_keeps_no_store(tmp_path: Path) -> None:
    home = tmp_path / "h"
    home.mkdir()
    assert _run(home, "sessions", "list").stdout == "No sessions found.\n"
    assert _run(home, "sessions", "stats").stdout == "Total sessions: 0\nTotal messages: 0\n"
    assert not (home / "state.db").exists()


def test_a_fork_marker_naming_another_row_lists_the_chat_once_at_its_tip(tmp_path: Path) -> None:
    """Intended difference from main. A compression continuation whose `_branched_from` names a row
    other than its parent (a rotated fork copies its marker verbatim) is a continuation under the
    store's one lineage relation. main's listing uses a second rule (any marker means a fork), so it
    shows that segment as a separate chat and leaves the root un-projected: one chat, two rows."""
    home = tmp_path / "h"
    open_state(home).close()
    now = time.time()
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    conn.execute("INSERT INTO sessions (id, source, started_at, end_reason, message_count) "
                 "VALUES ('root', 'cli', ?, 'compression', 1)", (now - 100,))
    conn.execute("INSERT INTO sessions (id, source, parent_session_id, model_config, started_at, message_count, title) "
                 "VALUES ('tip', 'cli', 'root', ?, ?, 1, 'Chat')", (json.dumps({"_branched_from": "elsewhere"}), now))
    conn.close()
    lines = _run(home, "sessions", "list").stdout.splitlines()
    assert [line.split()[-1] for line in lines[2:]] == ["tip"]


def test_the_listing_preview_reads_past_every_leading_compaction_carrier(tmp_path: Path) -> None:
    """A listing reads its rows' previews in one statement, a few first rows per session; a session that opens
    with more carriers than that (each a summary with nothing the user typed kept) still shows what they typed."""
    home = tmp_path / "h"
    open_state(home).close()
    carrier = "[CONTEXT SUMMARY]: earlier turns, summarised"
    firsts = {"three-carriers": [carrier, carrier, carrier, "typed after three summaries"],
              "one-carrier": [carrier, "typed after one summary"], "plain": ["typed first", "typed second"],
              "only-carriers": [carrier, carrier]}
    with sqlite3.connect(home / "state.db") as conn:
        for n, (ident, texts) in enumerate(firsts.items()):
            conn.execute("INSERT INTO sessions (id, source, started_at, message_count) VALUES (?, 'cli', ?, ?)",
                         (ident, 100 + n, len(texts)))
            conn.executemany("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, 'user', ?, ?)",
                             [(ident, text, 100 + n + i / 10) for i, text in enumerate(texts)])
    shown = {line.split()[-1]: line for line in _run(home, "sessions", "list").stdout.splitlines()[2:]}
    assert "typed after three summaries" in shown["three-carriers"]
    assert "typed after one summary" in shown["one-carrier"]
    assert "typed first" in shown["plain"]
    assert "typed" not in shown["only-carriers"] and "SUMMARY" not in shown["only-carriers"]


def test_a_compressed_chat_lists_at_the_tip_through_the_continuation_that_itself_rotated(tmp_path: Path) -> None:
    """main's chain step (persistence/sqlite/conversation/_store/compression.py `_CHAIN_STEP_SQL`): of a compressed
    segment's continuations, the one that itself rotated, else the open one, else the freshest. Here the root has an
    open continuation (fresher) and a rotated one whose own continuation is the live tip."""
    home = tmp_path / "h"
    open_state(home).close()
    with sqlite3.connect(home / "state.db") as conn:
        for ident, parent, started, end in (("root", None, 100, "compression"), ("open-side", "root", 300, None),
                                             ("rotated", "root", 200, "compression"), ("tip", "rotated", 250, None)):
            conn.execute("INSERT INTO sessions (id, source, parent_session_id, started_at, ended_at, end_reason,"
                         " message_count) VALUES (?, 'cli', ?, ?, ?, ?, 1)",
                         (ident, parent, started, started + 10 if end else None, end))
            conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, 'user', ?, ?)",
                         (ident, f"typed in {ident}", started + 1))
    listed = [line.split()[-1] for line in _run(home, "sessions", "list").stdout.splitlines()[2:]]
    assert "tip" in listed and "open-side" not in listed and "rotated" not in listed


def _family(home: Path) -> None:
    open_state(home).close()
    with sqlite3.connect(home / "state.db") as conn:
        for ident, parent, marker in (
            ("parent-chat", None, None), ("task-first", "parent-chat", "parent-chat"),
            ("task-second", "task-first", "task-first"), ("task-legacy", None, "task-second"),
            ("continued-chat", "parent-chat", None), ("separate-fork", "task-first", None),
            ("unrelated-chat", None, None),
        ):
            config = json.dumps({"_delegate_from": marker}) if marker else "{not json"
            conn.execute("INSERT INTO sessions (id, source, parent_session_id, model_config, started_at) "
                         "VALUES (?, 'cli', ?, ?, 10)", (ident, parent, config))
            conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, 'user', 'm', 11)",
                         (ident,))
            (home / "sessions").mkdir(exist_ok=True)
            (home / "sessions" / f"{ident}.jsonl").write_text("private transcript")


def test_delete_cascades_delegates_but_keeps_untagged_children(tmp_path: Path) -> None:
    home = tmp_path / "h"
    _family(home)
    with sqlite3.connect(home / "state.db") as conn:
        # A historical cycle must neither loop nor delete the initiating row twice.
        conn.execute("UPDATE sessions SET model_config = ? WHERE id = 'parent-chat'",
                     (json.dumps({"_delegate_from": "task-legacy"}),))
    done = _run(home, "sessions", "delete", "parent-chat", "--yes")
    assert (done.returncode, done.stdout, done.stderr) == (0, "Deleted session 'parent-chat'.\n", "")
    kept = {"continued-chat", "separate-fork", "unrelated-chat"}
    with sqlite3.connect(home / "state.db") as conn:
        assert set(conn.execute("SELECT id, parent_session_id FROM sessions")) == {(i, None) for i in kept}
        assert set(conn.execute("SELECT session_id FROM messages")) == {(i,) for i in kept}
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        retired = conn.execute("SELECT key FROM state_meta WHERE key GLOB 'gateway.retired_session.v1.*'")
        assert len(retired.fetchall()) == 4
    assert {p.stem for p in (home / "sessions").iterdir()} == kept


def test_delete_refuses_an_active_delegate_without_partial_cleanup(tmp_path: Path) -> None:
    home = tmp_path / "h"
    _family(home)
    with sqlite3.connect(home / "state.db") as conn:
        conn.execute("INSERT INTO session_turn_leases VALUES ('task-second', 'active', ?, ?)",
                     (time.time(), time.time() + 300))
    done = _run(home, "sessions", "delete", "parent-chat", "--yes")
    assert done.returncode == 1 and done.stdout.startswith("Cannot delete active session:")
    with sqlite3.connect(home / "state.db") as conn:
        assert conn.execute("SELECT count(*) FROM messages").fetchone() == (7,)
        assert conn.execute("SELECT count(*) FROM sessions").fetchone() == (7,)
        assert not conn.execute("SELECT key FROM state_meta WHERE key GLOB 'gateway.retired_session.v1.*'").fetchall()
    assert len(list((home / "sessions").iterdir())) == 7


def test_delete_rechecks_delegate_ownership_after_the_prompt(tmp_path: Path) -> None:
    import pytest

    from hermes.store.sessions import DeleteRefused, SessionStore

    home = tmp_path / "h"
    _family(home)
    db = open_state(home)
    try:
        store = SessionStore(db)
        approved = store.deletion_scope("parent-chat")
        with sqlite3.connect(home / "state.db") as conn:
            conn.execute("UPDATE sessions SET model_config = ? WHERE id = 'unrelated-chat'",
                         (json.dumps({"_delegate_from": "task-first"}),))
        with pytest.raises(DeleteRefused):
            store.delete("parent-chat", time.time(), expected=approved)
        assert store.row("parent-chat") is not None and store.row("unrelated-chat") is not None
    finally:
        db.close()


def test_delete_preserves_other_sessions_files_and_rejects_imported_paths(tmp_path: Path) -> None:
    home = tmp_path / "h"
    _family(home)
    with sqlite3.connect(home / "state.db") as conn:
        for sid in ("session_parent-chat", "parent-chat_other"):
            conn.execute("INSERT INTO sessions (id, source, started_at) VALUES (?, 'cli', 12)", (sid,))
        conn.execute("INSERT INTO sessions (id, source, started_at, model_config) VALUES ('../outside', 'cli', 12, ?)",
                     (json.dumps({"_delegate_from": "parent-chat"}),))
    keep = (home / "outside.json", home / "sessions/session_parent-chat.json",
            home / "sessions/request_dump_parent-chat_other_1.json")
    removed = home / "sessions/request_dump_parent-chat_1.json"
    for item in (*keep, removed):
        item.write_text("private")
    assert _run(home, "sessions", "delete", "parent-chat", "--yes").returncode == 0
    assert [item.read_text() for item in keep] == ["private"] * 3
    assert not removed.exists()
