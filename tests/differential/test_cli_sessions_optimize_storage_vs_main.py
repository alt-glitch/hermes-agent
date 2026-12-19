"""`hermes sessions optimize-storage` moves an older search index to `main`'s compact layout as `main` does.

Files `main`'s own code wrote at schema 22 (the index before the v23 external-content layout) and 34
(`scripts/store/main_state_fixtures.py`), one its HEAD writes, and no file. Both trees, each on its own copy,
with `--yes` and with `--no-vacuum`: the same lines, progress and sizes aside (main redraws per-phase progress;
this tree's file holds its own additions, so it is a little larger), the same exit code, and afterwards the same
messages, found by the same full-text searches, and nothing left to do. Skipped without `HERMES_MAIN`.
"""

import os
import re
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from main_tree import CHECKOUT, launcher, requires_main, venv
from main_tree import hermes as main_hermes
from test_cli_repl_vs_main import stop_daemons
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.store.repair import fts_work

pytestmark = [requires_main, requires_baseline]

NEW = Path(sys.executable).with_name("hermes")
REPO = Path(__file__).resolve().parents[2]
_PROGRESS = re.compile(r"^  (Rebuilding|Reclaiming|Compacting)\b.*$", re.M)
_NUMBERS = re.compile(r"(?:reclaimed |grew by )?\d+(\.\d+)? MB")


HEAD = """
import json, sys
from pathlib import Path
from hermes_state import SessionDB
db = SessionDB(Path(json.load(sys.stdin)) / "state.db")
db.create_session("s0", "cli", model="m")
db.append_message("s0", "user", "zanzibar archive notes")
db.close()
print("{}")
"""


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """`main`'s files at schema 22 and 34 (`HERMES_STATE_FIXTURES` names a built directory) and one its HEAD
    writes (35)."""
    given = os.environ.get("HERMES_STATE_FIXTURES")
    out = Path(given) if given else tmp_path_factory.mktemp("main-state")
    if not given:
        env = dict(os.environ, HERMES_MAIN=str(CHECKOUT), MAIN_PYTHON=str(venv() / "bin" / "python"))
        done = subprocess.run([sys.executable, str(REPO / "scripts/store/main_state_fixtures.py"), str(out), "v22",
                               "v34"], env=env, capture_output=True, text=True, timeout=1800, check=False)
        assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    head = tmp_path_factory.mktemp("main-head")
    run_baseline(HEAD, str(head), home=str(head))
    (out / "head").mkdir(exist_ok=True)
    shutil.copy2(head / "state.db", out / "head" / "state.db")
    return out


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
                          timeout=600)
    if side == "main":
        stop_daemons(home)
    out = _PROGRESS.sub("", done.stdout.replace("\r", "\n").replace(str(home), "<home>"))
    return done.returncode, _NUMBERS.sub("<n> MB", "\n".join(line for line in out.splitlines() if line.strip()))


def _searched(db: Path) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        rows = conn.execute("SELECT id, session_id, role, content FROM messages ORDER BY id").fetchall()
        words = sorted({w for (c,) in conn.execute("SELECT content FROM messages WHERE content IS NOT NULL")
                        for w in re.findall(r"[A-Za-z]{5,}", c)})[:12]
        found = [conn.execute("SELECT rowid FROM messages_fts WHERE messages_fts MATCH ? ORDER BY rowid",
                              (f'"{w}"',)).fetchall() for w in words]
    return [*rows, *found]


@pytest.mark.parametrize("version", ["v22", "v34", "head", "none"])
@pytest.mark.parametrize("flags", [["--yes"], ["--yes", "--no-vacuum"]])
def test_optimize_storage_as_main(files: Path, tmp_path: Path, version: str, flags: list[str]) -> None:
    homes = {side: tmp_path / side / "home" for side in ("main", "new")}
    for home in homes.values():
        home.mkdir(parents=True)
        if version != "none":
            shutil.copy2(files / version / "state.db", home / "state.db")
    said = {side: _run(side, home, ["sessions", "optimize-storage", *flags]) for side, home in homes.items()}
    assert said["new"] == said["main"], said
    if version == "none":
        return
    assert _searched(homes["new"] / "state.db") == _searched(homes["main"] / "state.db")
    assert not fts_work(homes["new"] / "state.db")
