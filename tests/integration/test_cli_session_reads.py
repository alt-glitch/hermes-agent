"""History commands can observe another gateway's store without installing or repairing it."""

import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from tests.property.test_cli_slash_handlers import FakeHost

from hermes.cli.commands.tui import sessions
from hermes.cli.slash import TABLE as TERMINAL
from hermes.services.insights.command import generate
from hermes.slash import dispatch
from hermes.store import open_state


def run(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(Path(sys.executable).parent / "hermes"), *args], cwd=home.parent, timeout=20, check=False,
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
        env={"HOME": str(home.parent), "HERMES_HOME": str(home), "PATH": "/usr/bin:/bin",
             "COLUMNS": "100", "NO_COLOR": "1", "TZ": "UTC", "LC_ALL": "C.UTF-8"})


def _seed(home: Path) -> Path:
    path = home / "state.db"
    open_state(home).close()
    with closing(sqlite3.connect(path, isolation_level=None)) as conn:
        conn.execute("INSERT INTO sessions(id, source, title, started_at, message_count, pinned)"
                     " VALUES ('first', 'cli', 'Original name', 1780000000, 1, 1)")
        conn.execute("INSERT INTO messages(session_id, role, content, timestamp) VALUES"
                     " ('first', 'user', 'Existing question', 1780000001)")
        # These are lazy tables in main. An unfinished UID backfill is also writer work.
        conn.execute("DROP TABLE delivery_obligations")
        conn.execute("UPDATE messages SET message_uid = NULL")
        conn.execute("DELETE FROM state_meta WHERE key LIKE 'message_uid_backfill%'")
    return path


def test_cli_inspection_preserves_the_file_markers_and_names(tmp_path: Path) -> None:
    home = tmp_path / "profile #1?b"
    path = _seed(home)
    before = path.read_bytes()
    for command in (("status",), ("sessions", "list"), ("sessions", "stats"),
                    ("sessions", "pinned"), ("sessions", "export", "-")):
        result = run(home, *command)
        assert result.returncode == 0, result.stderr
        if command[-1] == "-":
            assert "Existing question" in result.stdout
        if command[-1] in {"list", "pinned"}:
            assert "Original name" in result.stdout
        assert path.read_bytes() == before
        assert not (home / "backups").exists()
        assert not (home / "state.db.upgrade.lock").exists()


def test_reader_sees_commits_in_wal_while_a_writer_holds_the_next_edit(tmp_path: Path) -> None:
    home = tmp_path / "active"
    path = _seed(home)
    with closing(sqlite3.connect(path, isolation_level=None)) as owner:
        owner.execute("PRAGMA wal_autocheckpoint = 0")
        owner.execute("UPDATE sessions SET title = 'Committed to WAL'")
        owner.execute("BEGIN IMMEDIATE")
        owner.execute("UPDATE sessions SET title = 'Pending change'")
        wal = home / "state.db-wal"
        before = path.read_bytes(), wal.read_bytes()
        seen = run(home, "sessions", "list")
        assert seen.returncode == 0, seen.stderr
        assert "Committed to WAL" in seen.stdout and "Pending change" not in seen.stdout
        assert (path.read_bytes(), wal.read_bytes()) == before
        owner.execute("COMMIT")
        assert "Pending change" in run(home, "sessions", "list").stdout
    assert not (home / "backups").exists()


def test_terminal_history_lookups_and_insights_leave_a_pending_upgrade_to_the_writer(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    before = path.read_bytes()
    assert sessions.named(tmp_path, "Original name") == "first"
    assert sessions.latest(tmp_path, tmp_path) == "first"
    host = FakeHost(tmp_path)
    assert dispatch("/resume first", host, TERMINAL).payload == "first"
    host.session_id = "first"
    assert "Title: Original name" in dispatch("/status", host, TERMINAL).plain()
    assert generate(tmp_path, days=1, source=None, now=1780000010) is not None
    assert path.read_bytes() == before
    assert not (tmp_path / "backups").exists()


def test_an_older_listing_needs_no_upgrade_of_the_original_file(tmp_path: Path) -> None:
    home = tmp_path / "legacy"
    path = _seed(home)
    with closing(sqlite3.connect(path, isolation_level=None)) as conn:
        conn.execute("DROP INDEX IF EXISTS idx_sessions_local_created_started")
        conn.execute("ALTER TABLE sessions DROP COLUMN created_source")
        conn.execute("UPDATE schema_version SET version = 34")
    before = path.read_bytes()
    result = run(home, "sessions", "list", "--source", "cli")
    assert result.returncode == 0, result.stderr
    assert "Original name" in result.stdout
    assert path.read_bytes() == before
    assert not (home / "backups").exists()


@pytest.mark.parametrize("kind", ["missing", "unrelated", "broken", "newer"])
def test_reader_never_creates_or_repairs_an_unusable_database(tmp_path: Path, kind: str) -> None:
    path = tmp_path / "state.db"
    if kind == "broken":
        path.write_bytes(b"unreadable history")
    elif kind == "unrelated":
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("CREATE TABLE notes (body TEXT)")
    elif kind == "newer":
        with closing(sqlite3.connect(_seed(tmp_path), isolation_level=None)) as conn:
            conn.execute("UPDATE schema_version SET version = 12345")
    before = path.read_bytes() if path.exists() else None
    result = run(tmp_path, "sessions", "list")
    if kind == "missing":
        assert not path.exists()
        assert result.returncode == 0 and "No sessions" in result.stdout
    else:
        assert result.returncode == 1
        if kind == "broken":
            assert "Could not open" in result.stdout
        else:
            assert not result.stdout
            assert len(result.stderr.splitlines()) == 1
            assert ("newer Hermes" if kind == "newer" else "not a Hermes state.db") in result.stderr
        assert "Traceback" not in result.stderr
        assert path.read_bytes() == before
    assert not (tmp_path / "backups").exists()


def test_a_newer_schema_committed_in_the_wal_blocks_history_export(tmp_path: Path) -> None:
    path = _seed(tmp_path)
    with closing(sqlite3.connect(path, isolation_level=None)) as owner:
        owner.execute("PRAGMA wal_autocheckpoint = 0")
        owner.execute("UPDATE schema_version SET version = 12345")
        owner.execute("BEGIN IMMEDIATE")
        owner.execute("UPDATE schema_version SET version = 35")
        wal = tmp_path / "state.db-wal"
        before = path.read_bytes(), wal.read_bytes()
        result = run(tmp_path, "sessions", "export", "-")
        assert result.returncode == 1 and not result.stdout
        assert len(result.stderr.splitlines()) == 1
        assert str(path) in result.stderr and "newer Hermes" in result.stderr and "Update Hermes" in result.stderr
        assert (path.read_bytes(), wal.read_bytes()) == before
        assert not (tmp_path / "state.db.upgrade.lock").exists()
        assert not (tmp_path / "backups").exists()


@pytest.mark.parametrize("stamp", [
    "UPDATE schema_version SET version = 'future'",
    "UPDATE schema_version SET version = 35.5",
    "INSERT INTO schema_version VALUES (99)",
])
def test_unreadable_or_conflicting_schema_stamps_block_history_access(tmp_path: Path, stamp: str) -> None:
    from hermes.store import SchemaMismatch

    path = _seed(tmp_path)
    with closing(sqlite3.connect(path, isolation_level=None)) as owner:
        owner.execute(stamp)
    before = path.read_bytes()
    result = run(tmp_path, "sessions", "list")
    assert result.returncode == 1 and not result.stdout
    assert len(result.stderr.splitlines()) == 1
    assert str(path) in result.stderr and "schema version" in result.stderr
    with pytest.raises(SchemaMismatch, match="schema version"):
        open_state(tmp_path).close()
    assert path.read_bytes() == before
    assert not (tmp_path / "backups").exists()
    assert not (tmp_path / "state.db.upgrade.lock").exists()
