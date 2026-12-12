"""Bulk session maintenance at the CLI, including the rows and transcripts it leaves behind."""

import json
import shutil
import sqlite3
import time
from pathlib import Path

import pytest
from main_tree import requires_main
from test_cli_sessions_vs_main import case_env, run, snapshot, store_state

from hermes.store.sessions import open_state

pytestmark = requires_main


def seed(home: Path) -> None:
    open_state(home).close()
    now = int(time.time() // 3600) * 3600
    older = now - 170 * 86400
    recent = now - 3 * 86400
    (home / "sessions").mkdir(exist_ok=True)
    with sqlite3.connect(home / "state.db") as conn:
        conn.execute("INSERT INTO sessions (id, source, session_key, started_at) "
                     "VALUES ('keyed-placeholder', 'messaging', 'dm/test', ?)", (older,))
        conn.execute("INSERT INTO gateway_routing VALUES ('', 'dm/test', ?, ?)",
                     (json.dumps({"session_id": "keyed-placeholder"}), older))
        for name, started, reason, parent in (
            ("old-ended", older, "close", None), ("old-pin", older + 100, "close", None),
            ("old-archive", older + 200, "close", None), ("fresh", recent, "close", None),
            ("desktop-open", older + 300, None, None), ("Bot Chat", older + 400, "close", None),
            ("ancestor", older + 500, "compression", None), ("tip", recent + 100, "close", "ancestor"),
            ("fork", older + 600, "close", "ancestor"), ("old-parent", older + 700, "compression", None),
            ("old-tip", older + 800, "close", "old-parent"),
        ):
            sid = "synthetic-" + name
            config = json.dumps({"_branched_from": "synthetic-ancestor"}) if name == "fork" else None
            conn.execute("INSERT INTO sessions (id, source, started_at, ended_at, end_reason, parent_session_id, "
                         "title, model, model_config, message_count, pinned, archived) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, 'vendor/model', ?, 1, ?, ?)",
                         (sid, "desktop" if reason is None else "cli", started, started + 2 if reason else None,
                          reason, "synthetic-" + parent if parent else None, name, config, int(name == "old-pin"),
                          int(name == "old-archive")))
            conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, 'user', 'Hi!', ?)",
                         (sid, started + 1))
            (home / "sessions" / f"{sid}.jsonl").write_text("saved transcript")


@pytest.mark.parametrize("command", [
    "prune --never-active --dry-run", "prune --never-active --yes", "prune --never-active --older-than 999",
    "prune --never-active --older-than nonsense", "prune --never-active",
    "archive", "archive --include-open --yes", "archive --source desktop --dry-run",
    "archive --source desktop --include-open --yes", "archive --older-than 90 --dry-run",
    "archive --older-than 90 --yes", "archive --source cli --yes", "archive --source cli",
    "archive --min-messages 1 --title old --yes", "archive --older-than nonsense",
    "prune --dry-run", "prune --yes", "prune --source cli --dry-run",
    "prune --older-than 90 --include-archived --include-pinned --yes", "prune --title old",
    "prune --source desktop --yes", "prune --source cli --yes", "prune --newer-than 2d --older-than 5d",
])
def test_retention_matches_main(command: str, tmp_path: Path) -> None:
    seed(tmp_path / "base")
    argv = ["sessions", *command.split()]
    results = []
    for new in (True, False):
        case = tmp_path / ("new" if new else "old")
        home = case / "h"
        shutil.copytree(tmp_path / "base", home)
        before = snapshot(home)
        output = run(argv, case_env(case), new)
        if new and ("--dry-run" in argv or "--yes" not in argv):
            assert snapshot(home) == before
        with sqlite3.connect(home / "state.db") as conn:
            routing = conn.execute("SELECT scope, session_key, entry_json FROM gateway_routing").fetchall()
        results.append((output, store_state(home), routing))
    assert results[0] == results[1]
