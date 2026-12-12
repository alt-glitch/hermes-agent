"""Physical history maintenance and the legacy tool-call marker repair."""

import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from main_tree import requires_main
from test_cli_sessions_vs_main import case_env, run

from hermes.store.sessions import open_state

pytestmark = requires_main


def _seed(home: Path) -> None:
    with closing(open_state(home)) as database:
        database.write(lambda conn: conn.executescript("""
            INSERT INTO sessions (id,source,started_at) VALUES ('sample','cli',1);
            INSERT INTO messages (session_id, role, content, tool_calls, timestamp) VALUES
                ('sample','assistant',' [memory] ','[{"name":"memory"}]',1),
                ('sample','assistant','[a_1.b-c]','[]',2),
                ('sample','assistant','[text] at end','[]',3),
                ('sample','assistant','[memory]',NULL,4),
                ('sample','assistant','[memory]','',5),
                ('sample','user','[memory]','[]',6),
                ('sample','assistant','[1bad]','[]',7),
                ('sample','assistant','[a b]','[]',8);
            CREATE TABLE padding (bytes BLOB);
            INSERT INTO padding VALUES (zeroblob(2097152));
            DROP TABLE padding;
        """))


def _history(path: Path) -> list[tuple]:
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        return conn.execute("SELECT id,role,content,tool_calls FROM messages ORDER BY id").fetchall()


@pytest.mark.parametrize("command", ["optimize", "clean-markers --dry-run", "clean-markers --no-backup",
                                      "clean-markers"])
def test_storage_maintenance_matches_main(tmp_path: Path, command: str) -> None:
    results = []
    for new in (False, True):
        case = tmp_path / ("new" if new else "main")
        home = case / "h"
        _seed(home)
        db = home / "state.db"
        before, size = _history(db), db.stat().st_size
        out, err, code = run(["sessions", *command.split()], case_env(case), new)
        assert code == 0, (out, err)
        after = _history(db)
        backups = list(home.glob("state.db.pre-clean-markers-backup-*"))
        if command == "clean-markers":
            backup, = backups
            assert re.fullmatch(r"state\.db\.pre-clean-markers-backup-[0-9]{8}_[0-9]{6}", backup.name)
            assert _history(backup) == before
            assert f"  backup: {backup}\n" in out
            out = out.replace(str(backup), "$BACKUP")
        else:
            assert not backups
        if command == "optimize":
            assert db.stat().st_size < size
            assert "Optimized 2 FTS index(es)." in out
        if command in ("optimize", "clean-markers --dry-run"):
            assert after == before
        else:
            assert after == [(i, role, "" if i in (1, 2) else text, calls) for i, role, text, calls in before]
            again = run(["sessions", "clean-markers"], case_env(case), new)
            assert again[2] == 0 and "nothing to clean" in again[0]
            assert list(home.glob("state.db.pre-clean-markers-backup-*")) == backups
        results.append((out, err, after))
    assert results[0] == results[1]
