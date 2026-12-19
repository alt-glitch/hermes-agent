"""`hermes sessions repair` heals the `state.db` damage `main` heals, says what `main` says, and loses no row.

`main` writes a history (three sessions of four messages, its own `SessionDB`); each case damages a copy the way
real files break (`main` #50502, #63386, #100227): a duplicated `sqlite_master` entry ("table messages_fts already
exists"), a search index whose segments reject writes, a B-tree index that lost its entries, a damaged page of the
`messages` table (no strategy heals it: the way on is `sessions recover`), a history table missing a column an
older `main` did not have (a file `main`'s v34 code wrote), a healthy file and none at all. Each tree gets its own
copy and runs `repair --check-only`, then `repair`, then a third `repair`. Output (paths and backup stamps masked)
and exit codes must equal `main`'s; afterwards the healed files hold the same sessions and messages, and the
damaged-page file is left byte for byte as it was, beside a backup. Then a writer (`sessions rename`) meets each
damaged copy: here it repairs the file first and writes, as `main`'s writer does. Skipped without `HERMES_MAIN`.
"""

import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest
from main_tree import CHECKOUT, launcher, requires_main, venv
from main_tree import hermes as main_hermes
from test_cli_repl_vs_main import stop_daemons
from tests.differential.baseline import requires_baseline, run_baseline

pytestmark = [requires_main, requires_baseline]

NEW = Path(sys.executable).with_name("hermes")
REPO = Path(__file__).resolve().parents[2]
WRITE = """
import json, sys
from pathlib import Path
from hermes_state import SessionDB
db = SessionDB(Path(json.load(sys.stdin)) / "state.db")
for n in range(3):
    db.create_session(f"s{n}", "cli", model="m")
    for k in range(4):
        db.append_message(f"s{n}", "user" if k % 2 == 0 else "assistant", f"zanzibar {n} {k} " + "pad " * 50)
db.close()
print("{}")
"""
_STAMP = re.compile(r"\d{8}_\d{6}(_\d+)?")


def _page(db: Path, name: str, change: Callable[[bytearray, int], None]) -> None:
    with closing(sqlite3.connect(db)) as conn:
        root = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = ?", (name,)).fetchone()[0]
        size = conn.execute("PRAGMA page_size").fetchone()[0]
    data = bytearray(db.read_bytes())
    change(data, (root - 1) * size)
    db.write_bytes(bytes(data))


def _sql(*statements: str) -> Callable[[Path], None]:
    def damage(db: Path) -> None:
        with closing(sqlite3.connect(db, isolation_level=None)) as conn:  # closed: an open one holds the file
            for statement in statements:
                conn.execute(statement)
    return damage


def _zero_cells(data: bytearray, offset: int) -> None:
    data[offset + 3:offset + 5] = b"\x00\x00"


def _scribble(data: bytearray, offset: int) -> None:
    data[offset:offset + 64] = b"\xff" * 64


DAMAGE: dict[str, Callable[[Path], None] | None] = {
    "healthy": None,
    "duplicated-schema": _sql("PRAGMA writable_schema=ON",
                              "INSERT INTO sqlite_master SELECT * FROM sqlite_master WHERE name = 'messages_fts'"),
    "search-index-rejects-writes": _sql("UPDATE messages_fts_data SET block = zeroblob(length(block)) WHERE id > 1"),
    "index-lost-entries": lambda db: _page(db, "idx_messages_session", _zero_cells),
    "damaged-table-page": lambda db: _page(db, "messages", _scribble),
}
OLDER = "older-schema"  # a file `main`'s v34 code wrote (`scripts/store/main_state_fixtures.py`)


def _settled(home: Path) -> None:
    """One file, no journal beside it."""
    with closing(sqlite3.connect(home / "state.db", isolation_level=None)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.execute("PRAGMA journal_mode=DELETE")


@pytest.fixture(scope="module")
def written(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("main-history")
    run_baseline(WRITE, str(base), home=str(base))
    _settled(base)
    return base


@pytest.fixture(scope="module")
def older(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("main-v34")
    env = dict(os.environ, HERMES_MAIN=str(CHECKOUT), MAIN_PYTHON=str(venv() / "bin" / "python"))
    done = subprocess.run([sys.executable, str(REPO / "scripts/store/main_state_fixtures.py"), str(out), "v34"],
                          env=env, capture_output=True, text=True, timeout=1800, check=False)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    _settled(out / "v34")
    return out / "v34"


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
    if side == "main":  # the gateway `main` starts for a home it runs in would hold the file at the next step
        stop_daemons(home)
    return done.returncode, _STAMP.sub("<stamp>", done.stdout.replace(str(home), "<home>"))


def _history(db: Path) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        sessions = conn.execute("SELECT id, source, title FROM sessions ORDER BY id").fetchall()
        messages = conn.execute("SELECT id, session_id, role, content FROM messages ORDER BY id").fetchall()
    return [*sessions, *messages]


def _homes(tmp_path: Path, source: Path, kind: str) -> dict[str, Path]:
    homes = {}
    for side in ("main", "new"):
        home = tmp_path / side / "home"
        home.parent.mkdir(parents=True)
        if kind == "missing":
            home.mkdir()
        else:
            home.mkdir()
            shutil.copy2(source / "state.db", home / "state.db")
            if (damage := DAMAGE.get(kind)) is not None:
                damage(home / "state.db")
        homes[side] = home
    return homes


@pytest.mark.parametrize("kind", [*DAMAGE, OLDER, "missing"])
def test_repair_says_and_does_what_main_does(written: Path, older: Path, tmp_path: Path, kind: str) -> None:
    source = older if kind == OLDER else written
    homes = _homes(tmp_path, source, kind)
    before = hashlib.sha256((homes["new"] / "state.db").read_bytes()).hexdigest() if kind != "missing" else None
    for argv in (["sessions", "repair", "--check-only"], ["sessions", "repair"], ["sessions", "repair"]):
        said = {side: _run(side, home, argv) for side, home in homes.items()}
        assert said["new"] == said["main"], (argv, said["main"], said["new"])
    if kind == "missing":
        assert not (homes["new"] / "state.db").exists()
        return
    if kind == "damaged-table-page":
        assert hashlib.sha256((homes["new"] / "state.db").read_bytes()).hexdigest() == before
        assert list(homes["new"].glob("state.db.malformed-backup-*")), sorted(
            p.name for p in homes["new"].iterdir() if "state" in p.name)
        return
    assert _history(homes["new"] / "state.db") == _history(homes["main"] / "state.db") == _history(
        source / "state.db")


@pytest.mark.parametrize("kind", ["duplicated-schema", "search-index-rejects-writes", "index-lost-entries"])
def test_a_writer_repairs_the_file_it_meets_first(written: Path, tmp_path: Path, kind: str) -> None:
    homes = _homes(tmp_path, written, kind)
    for side, home in homes.items():
        code, out = _run(side, home, ["sessions", "rename", "s1", "renamed"])
        assert code == 0, (side, out)
        with closing(sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True)) as conn:
            assert conn.execute("SELECT title FROM sessions WHERE id = 's1'").fetchone() == ("renamed",), side
            assert conn.execute("SELECT COUNT(*) FROM messages").fetchone() == (12,), side
