"""`hermes sessions set-journal-mode delete|wal` converts a store offline as `main` does (#100896).

`database.journal_mode: delete` never applies itself to a WAL file (other processes may hold uncheckpointed
commits), so `main` offers this command, run with every holder stopped. Cases, each tree on its own copy of a
history `main` wrote: WAL to rollback journal and back, a store already in the mode asked for, another store
(`--db kanban.db`), a config that would switch the file back (the note), a file that is not a database and none.
Output (paths masked), exit code and the header mode after must equal `main`'s, and the rows must survive.
Skipped without `HERMES_MAIN`.
"""

import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest
from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main
from test_cli_repl_vs_main import stop_daemons
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.store.maintenance import header_mode

pytestmark = [requires_main, requires_baseline]

NEW = Path(sys.executable).with_name("hermes")
WRITE = """
import json, sys
from pathlib import Path
from hermes_state import SessionDB
home = Path(json.load(sys.stdin))
db = SessionDB(home / "state.db")
db.create_session("s0", "cli", model="m")
db.append_message("s0", "user", "zanzibar")
db.close()
from hermes_cli import kanban_db_connect
kanban_db_connect.connect(home / "kanban.db").close()
print("{}")
"""


def _wal(home: Path) -> None:
    with closing(sqlite3.connect(home / "state.db", isolation_level=None)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")


def _delete(home: Path) -> None:
    with closing(sqlite3.connect(home / "state.db", isolation_level=None)) as conn:
        conn.execute("PRAGMA journal_mode=DELETE")


def _config(text: str) -> Callable[[Path], None]:
    def write(home: Path) -> None:
        _wal(home)
        (home / "config.yaml").write_text(text, encoding="utf-8")
    return write


CASES: dict[str, tuple[Callable[[Path], None] | None, list[str]]] = {
    "wal to delete": (_wal, ["delete"]),
    "delete to wal": (_delete, ["wal"]),
    "already wal": (_wal, ["wal"]),
    "already delete": (_delete, ["delete"]),
    "kanban.db": (None, ["delete", "--db", "kanban.db"]),
    "config would switch it back": (_config("database:\n  journal_mode: wal\n"), ["delete"]),
    "config agrees": (_config("database:\n  journal_mode: delete\n"), ["delete"]),
    "not a database": (lambda home: (home / "notes.txt").write_text("hello\n"), ["delete", "--db", "notes.txt"]),
    "missing": (lambda home: (home / "state.db").unlink(), ["delete"]),
}


@pytest.fixture(scope="module")
def written(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("main-history")
    run_baseline(WRITE, str(base), home=str(base))
    _wal(base)
    return base


def _run(side: str, home: Path, argv: list[str]) -> tuple[int, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "NO_COLOR": "1", "TERM": "dumb",
           "HERMES_NO_UPDATE_CHECK": "1"}
    if side == "main":
        command = [str(launcher()), str(main_hermes()), *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(home))
    else:
        command = [str(NEW), *argv]
        env.update(HERMES_HOME=str(home))
    done = subprocess.run(command, capture_output=True, text=True, env=env, cwd=home, stdin=subprocess.DEVNULL,
                          timeout=300)
    if side == "main":  # the gateway `main` starts for a home would hold the file at the next step
        stop_daemons(home)
    return done.returncode, done.stdout.replace(str(home), "<home>")


@pytest.mark.parametrize("case", CASES)
def test_set_journal_mode_as_main(written: Path, tmp_path: Path, case: str) -> None:
    prepare, args = CASES[case]
    homes = {side: tmp_path / side / "home" for side in ("main", "new")}
    for home in homes.values():
        home.parent.mkdir(parents=True)
        shutil.copytree(written, home, ignore=shutil.ignore_patterns("*.sock"))
        if prepare is not None:
            prepare(home)
    said = {side: _run(side, home, ["sessions", "set-journal-mode", *args]) for side, home in homes.items()}
    assert said["new"] == said["main"], said
    target = homes["new"] / (args[args.index("--db") + 1] if "--db" in args else "state.db")
    if target.exists() and target.suffix == ".db":
        assert header_mode(target) == header_mode(homes["main"] / target.name)
    if (homes["new"] / "state.db").exists():
        with closing(sqlite3.connect(f"file:{homes['new'] / 'state.db'}?mode=ro", uri=True)) as conn:
            assert conn.execute("SELECT content FROM messages").fetchall() == [("zanzibar",)]
