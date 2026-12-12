"""Session maintenance must leave the original rows recoverable on failure."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_gateway_profiles import hermes

from hermes.store import maintenance
from hermes.store.sessions import open_state


def _seed(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO sessions (id,source,started_at) VALUES ('one','cli',1)")
    conn.execute("INSERT INTO messages (session_id,role,content,tool_calls,timestamp)"
                 " VALUES ('one','assistant','[memory]','[]',1)")


def test_snapshot_publication_failure_preserves_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object) -> None:
        raise FileExistsError("collision")

    with closing(open_state(tmp_path)) as db:
        db.write(_seed)
        target = maintenance.StoreFile.bind(tmp_path)
        monkeypatch.setattr(os, "link", fail)
        with pytest.raises(FileExistsError, match="collision"):
            maintenance.clear_markers(db, target, backup=True)
        assert db.read(lambda c: c.execute("SELECT content FROM messages").fetchall()) == [("[memory]",)]
        assert not list(tmp_path.glob(".markers-*"))
        assert not list(tmp_path.glob("state.db.pre-clean-*"))


@pytest.mark.parametrize("replaced", ["profile", "database", "other"])
def test_maintenance_bound_to_one_database(tmp_path: Path, replaced: str) -> None:
    home = tmp_path / "home"
    with closing(open_state(home)):
        target = maintenance.StoreFile.bind(home)
    if replaced == "profile":
        home.rename(tmp_path / "archived")
    elif replaced == "database":
        target.path.rename(home / "archived.db")
    else:
        home = tmp_path / "other"
    with closing(open_state(home)) as db:
        db.write(_seed)
        with pytest.raises(ValueError, match="changed"):
            maintenance.clear_markers(db, target, backup=True)
        with pytest.raises(ValueError, match="changed"):
            maintenance.optimize(db, target)
        assert db.read(lambda c: c.execute("SELECT content FROM messages").fetchall()) == [("[memory]",)]
        assert not list(tmp_path.rglob("state.db.pre-clean-*"))


@pytest.mark.parametrize("name", ["state.db", "state.db-wal", "state.db-shm", "state.db-journal"])
def test_maintenance_rejects_redirected_files(tmp_path: Path, name: str) -> None:
    original = tmp_path / "keep"
    original.write_text("untouched")
    (tmp_path / name).symlink_to(original)
    for operation in (["optimize", "--force"], ["clean-markers"], ["clean-markers", "--dry-run"]):
        result = hermes(tmp_path, "sessions", *operation)
        assert result.returncode == 1 and "regular database file" in result.stdout
        assert original.read_text() == "untouched"


def test_optimize_requires_explicit_override_for_external_reader(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(_seed)
        result = hermes(tmp_path, "sessions", "optimize")
        assert result.returncode == 1 and "another process is using" in result.stdout
        forced = hermes(tmp_path, "sessions", "optimize", "--force")
        assert forced.returncode == 0 and "Optimized 2 FTS" in forced.stdout
        assert db.read(lambda c: c.execute("SELECT content FROM messages").fetchall()) == [("[memory]",)]


def test_maintenance_rejects_alias_and_late_redirect(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)):
        target = maintenance.StoreFile.bind(tmp_path)
    alternate = tmp_path / "other.db"
    os.link(target.path, alternate)
    with pytest.raises(ValueError, match="regular database file"):
        maintenance.StoreFile.bind(tmp_path)
    alternate.unlink()
    (tmp_path / "state.db-journal").symlink_to(alternate)
    with pytest.raises(ValueError, match="regular database file"):
        target.check(target.path)


def test_ordinary_table_named_like_an_index_does_not_receive_commands(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(lambda c: c.execute("DROP TABLE messages_fts"))
        db.write(lambda c: c.execute("CREATE TABLE messages_fts(messages_fts TEXT)"))
        with pytest.raises(ValueError, match="FTS5"):
            maintenance.optimize(db, maintenance.StoreFile.bind(tmp_path))
        assert db.read(lambda c: c.execute("SELECT * FROM messages_fts").fetchall()) == []
