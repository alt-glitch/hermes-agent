"""`hermes sessions export` as a process over a real `state.db`: what differs from `main` on purpose,
and the forms this build refuses. (Every form that matches `main` is judged by
`tests/differential/test_cli_sessions_export_vs_main.py`.)"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from hermes.store.sessions import open_state

NEW = Path(sys.executable).parent / "hermes"


def run(home: Path, *argv: str, cwd: Path | None = None) -> tuple[int, str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(home), HOME=str(home.parent), NO_COLOR="1")
    done = subprocess.run([str(NEW), *argv], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          timeout=60, cwd=cwd or home.parent)
    return done.returncode, done.stdout, done.stderr


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "h"
    open_state(home).close()
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    conn.execute("INSERT INTO sessions (id, source, started_at, ended_at) VALUES ('s1', 'cli', 1.7e9, 1.7e9 + 5)")
    conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES ('s1', 'user', 'hi', 1.7e9)")
    conn.close()
    return home


def test_an_unwritable_target_is_one_line(home: Path, tmp_path: Path) -> None:
    """main raised a traceback here (FileNotFoundError from open())."""
    target = tmp_path / "missing" / "x.jsonl"
    code, out, err = run(home, "sessions", "export", str(target))
    assert (code, err) == (1, "")
    assert out == f"Error: could not write {target}: No such file or directory\n"
    assert not target.parent.exists()


def test_a_blob_cell_is_exported_as_text(home: Path, tmp_path: Path) -> None:
    """C12: one BLOB in a text column stays in its cell (main: a traceback, nothing written)."""
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES ('s1', 'tool', ?, 1.7e9 + 1)",
                 (b"\xffbytes",))
    conn.close()
    code, out, _ = run(home, "sessions", "export", "-")
    assert code == 0
    assert [m["content"] for m in json.loads(out)["messages"]] == ["hi", "�bytes"]


@pytest.mark.parametrize("argv", [
    ["--format", "md"], ["--format", "qmd"], ["--format", "html", "x.html"], ["--format", "trace"],
    ["--format", "trace", "--upload"], ["x.jsonl", "--only", "user-prompts"], ["x.jsonl", "--redact"],
    ["--format", "md", "--session-id", "s1", "--delete-after-verified", "--yes"],
])
@pytest.mark.parametrize("with_db", [True, False])
def test_unbuilt_forms_say_so_and_touch_nothing(argv: list[str], with_db: bool, home: Path, tmp_path: Path) -> None:
    if not with_db:
        (home / "state.db").unlink()
    before = sorted(p.name for p in tmp_path.rglob("*"))
    db = (home / "state.db").read_bytes() if with_db else None
    code, out, err = run(home, "sessions", "export", *argv, cwd=tmp_path)
    assert (code, out) == (69, "")
    assert err.startswith("`hermes sessions export ") and err.endswith("` is not in this build of Hermes yet.\n")
    assert sorted(p.name for p in tmp_path.rglob("*") if not p.name.endswith(("-wal", "-shm"))) == before
    assert db is None or (home / "state.db").read_bytes() == db


def test_reading_never_creates_or_changes_the_store(home: Path, tmp_path: Path) -> None:
    db = (home / "state.db").read_bytes()
    assert run(home, "sessions", "export", "-")[0] == 0
    assert (home / "state.db").read_bytes() == db
    (home / "state.db").unlink()
    assert run(home, "sessions", "export", "-") == (0, "No sessions found.\n", "")
    assert not (home / "state.db").exists()
