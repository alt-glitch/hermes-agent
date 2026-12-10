"""`hermes sessions` read forms against real homes, through the real `hermes` process."""

from __future__ import annotations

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
