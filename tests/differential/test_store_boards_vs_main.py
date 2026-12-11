"""Kanban boards and projects files any released `main` wrote open in the rewrite as `main` leaves them.

The files: one board per distinct stored shape `main` ever created (`k01`..`k23`, `head`) and the
projects file (`p01`, `head`), each created and filled by that commit's own code
(`scripts/store/main_kanban_fixtures.py`, `main_projects_fixtures.py`): tasks in every status, one
running from before runs existed, legacy event kinds, notification subscriptions, attachments.
For each, against `main` HEAD's own open of a copy: every table, column (and its order), row and
index is equal after the rewrite's open, and a second open writes nothing.

Needs `HERMES_MAIN`. `HERMES_BOARD_FIXTURES` names a directory holding already built `kfx/` and
`pfx/` to skip the build.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import CHECKOUT, requires_main, venv
from test_store_upgrade_vs_main import main_env

from hermes.store.kanban import open_board
from hermes.store.projects import open_projects

pytestmark = requires_main

REPO = Path(__file__).resolve().parents[2]
KINDS = {"kanban": ("main_kanban_fixtures.py", "kanban.db"), "projects": ("main_projects_fixtures.py", "projects.db")}
KANBAN = ["head", *(f"k{n:02}" for n in range(1, 24))]
PROJECTS = ["head", "p01"]

MAIN_OPEN = r"""
import json, sys
from pathlib import Path
from hermes_cli import kanban_db_connect, projects_db
for kind, path in json.load(sys.stdin):
    conn = kanban_db_connect.connect(Path(path)) if kind == "kanban" else projects_db.connect(Path(path))
    conn.close()
print("{}")
"""


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    given = os.environ.get("HERMES_BOARD_FIXTURES")
    if given:
        return Path(given)
    out = tmp_path_factory.mktemp("board-fixtures")
    env = dict(os.environ, HERMES_MAIN=str(CHECKOUT), MAIN_PYTHON=str(venv() / "bin" / "python"))
    for kind, (script, _) in KINDS.items():
        done = subprocess.run([sys.executable, str(REPO / "scripts" / "store" / script), str(out / f"{kind[0]}fx")],
                              env=env, capture_output=True, text=True, timeout=1800, check=False)
        assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    return out


@pytest.fixture(scope="module")
def main_opened(built: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("boards-main")
    paths = []
    for kind, labels in (("kanban", KANBAN), ("projects", PROJECTS)):
        for label in labels:
            target = out / kind / label
            target.mkdir(parents=True)
            shutil.copy2(built / f"{kind[0]}fx" / label / KINDS[kind][1], target)
            paths.append([kind, str(target / KINDS[kind][1])])
    home = out / "_home"
    home.mkdir()
    done = subprocess.run([str(venv() / "bin" / "python"), "-c", MAIN_OPEN], input=json.dumps(paths),
                          env=main_env(home), cwd=CHECKOUT, capture_output=True, text=True, timeout=900, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return out


def dump(path: Path) -> tuple[list[str], dict[str, tuple[list[str], list[str]]]]:
    conn = sqlite3.connect(path)
    try:
        indexes = sorted(n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND name "
                                                    "NOT LIKE 'sqlite_%'"))
        tables = [n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE "
                                             "'sqlite_%'")]
        return indexes, {t: ([r[1] for r in conn.execute(f"PRAGMA table_info({t})")],
                             sorted(map(repr, conn.execute(f"SELECT * FROM {t}")))) for t in tables}
    finally:
        conn.close()


@pytest.mark.parametrize(("kind", "label"), [("kanban", k) for k in KANBAN] + [("projects", p) for p in PROJECTS])
def test_an_old_file_opens_as_main_leaves_it(kind: str, label: str, built: Path, main_opened: Path,
                                             tmp_path: Path) -> None:
    name = KINDS[kind][1]
    shutil.copy2(built / f"{kind[0]}fx" / label / name, tmp_path / name)
    opener = (lambda: open_board(tmp_path / name)) if kind == "kanban" else (lambda: open_projects(tmp_path))
    opener().close()
    assert dump(tmp_path / name) == dump(main_opened / kind / label / name)
    before = (tmp_path / name).read_bytes()
    opener().close()
    assert (tmp_path / name).read_bytes() == before
