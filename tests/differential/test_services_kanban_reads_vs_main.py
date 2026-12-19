"""The kanban verbs that only look write nothing into the home, and print what `main` prints.

Boards an older `main` wrote (`scripts/store/main_kanban_fixtures.py`, each created and filled by that
commit's own code) need an upgrade before this tree reads them. A command that only looks reads them through a
private upgraded copy (`hermes.store.kanban.snapshot_board`): no upgrade, backup, journal or lock file reaches
the home. `kanban list` keeps `main`'s settle pass: when it moves a task, the move is kept as `main` keeps it
(the board's tasks equal `main`'s afterwards); otherwise it too writes nothing.

Needs `HERMES_MAIN`. `HERMES_BOARD_FIXTURES` names a directory holding an already built `kfx/`.
"""

import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from main_tree import CHECKOUT, requires_main, venv
from test_services_kanban_verbs_vs_main import ID, _clean, _run

pytestmark = requires_main

REPO = Path(__file__).resolve().parents[2]
BOARDS = ("k02", "k12", "head")  # the first re-landed shape, one from the middle, `main` HEAD's


@pytest.fixture(scope="module")
def boards(tmp_path_factory: pytest.TempPathFactory) -> Path:
    given = os.environ.get("HERMES_BOARD_FIXTURES")
    if given:
        return Path(given) / "kfx"
    out = tmp_path_factory.mktemp("board-fixtures") / "kfx"
    env = dict(os.environ, HERMES_MAIN=str(CHECKOUT), MAIN_PYTHON=str(venv() / "bin" / "python"))
    done = subprocess.run([sys.executable, str(REPO / "scripts/store/main_kanban_fixtures.py"), str(out), *BOARDS],
                          env=env, capture_output=True, text=True, timeout=1800, check=False)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    return out


def _files(home: Path) -> dict[str, str]:
    return {str(p.relative_to(home)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(home.rglob("*")) if p.is_file()}


def _tasks(home: Path) -> list[tuple[str, str]]:
    with closing(sqlite3.connect(f"file:{home / 'kanban.db'}?mode=ro", uri=True)) as conn:
        return sorted(conn.execute("SELECT id, status FROM tasks").fetchall())


def _homes(tmp_path: Path, board: Path) -> dict[str, Path]:
    homes = {side: tmp_path / side / "home" for side in ("main", "new")}
    for home in homes.values():
        home.mkdir(parents=True)
        shutil.copy2(board / "kanban.db", home / "kanban.db")
    return homes


# What the clock decides: the two sides run seconds apart.
_CLOCK = re.compile(r'("now": |"oldest_ready_age_seconds": |Oldest ready task age: )\d+|\d+[mhd] ago|just now')
# `kanban runs` times a run still running up to now (main `_cmd_runs`), right-aligned, so the padding moves too.
_RUNNING = re.compile(r"(\(running\) +\S+) +\d+(?:\.\d)?[smh]\b")


def _unclock(text: str) -> str:
    return _RUNNING.sub(r"\1 <clock>", _CLOCK.sub(r"\1<clock>", text))


def _compare(homes: dict[str, Path], argv: list[str], known: set[str]) -> list[object]:
    got = {side: _run(side, home, argv) for side, home in homes.items()}
    cleaned = {side: (rc, _unclock(_clean(out, homes[side], known)), _clean(err, homes[side], known))
               for side, (rc, out, err) in got.items()}
    return [] if cleaned["main"] == cleaned["new"] else [(argv, cleaned["main"], cleaned["new"])]


@pytest.mark.parametrize("label", BOARDS)
def test_looking_at_an_older_board_writes_nothing(boards: Path, tmp_path: Path, label: str) -> None:
    homes = _homes(tmp_path, boards / label)
    tasks = [task for task, _ in _tasks(homes["new"])]
    with closing(sqlite3.connect(f"file:{homes['new'] / 'kanban.db'}?mode=ro", uri=True)) as conn:
        ran = [row[0] for row in conn.execute("SELECT DISTINCT task_id FROM task_runs ORDER BY task_id")]
        commented = [row[0] for row in conn.execute("SELECT DISTINCT task_id FROM task_comments ORDER BY task_id")]
    one = (ran or tasks)[0]
    before = _files(homes["new"])
    differences: list[object] = []
    looks = [["kanban", "stats"], ["kanban", "stats", "--json"], ["kanban", "boards", "list"], ["kanban", "show", one],
             ["kanban", "show", one, "--json"], ["kanban", "runs", one], ["kanban", "context", one],
             ["kanban", "assignees"], *(["kanban", "context", task] for task in commented)]
    for argv in looks:
        differences += _compare(homes, argv, set(tasks))
        assert _files(homes["new"]) == before, f"`hermes {' '.join(argv)}` wrote into the home"
    assert not differences, differences


@pytest.mark.parametrize("label", ["head"])  # the park deadline column is HEAD's
def test_a_wake_closes_the_run_a_parked_task_left_open(boards: Path, tmp_path: Path, label: str) -> None:
    """A parked task whose deadline passed, with a run an older writer left open: `kanban list` wakes it and closes
    that run first (`main` fc3582b1fd), so an open run always means a running task."""
    homes = _homes(tmp_path, boards / label)
    for home in homes.values():
        with closing(sqlite3.connect(home / "kanban.db", isolation_level=None)) as conn:
            task, run = conn.execute("SELECT task_id, id FROM task_runs WHERE ended_at IS NULL ORDER BY id").fetchone()
            conn.execute("UPDATE tasks SET status = 'scheduled', scheduled_until = 1000, current_run_id = ?,"
                         " claim_lock = NULL, claim_expires = NULL WHERE id = ?", (run, task))
    known = {task for task, _ in _tasks(homes["new"])}
    assert not _compare(homes, ["kanban", "list"], known)
    runs = {}
    for side, home in homes.items():
        with closing(sqlite3.connect(f"file:{home / 'kanban.db'}?mode=ro", uri=True)) as conn:
            runs[side] = conn.execute("SELECT id, status, outcome, ended_at IS NOT NULL FROM task_runs ORDER BY id"
                                      ).fetchall()
    assert runs["new"] == runs["main"]
    assert _tasks(homes["new"]) == _tasks(homes["main"])


@pytest.mark.parametrize("label", BOARDS)
def test_list_keeps_mains_settle_and_nothing_else(boards: Path, tmp_path: Path, label: str) -> None:
    homes = _homes(tmp_path, boards / label)
    with closing(sqlite3.connect(homes["new"] / "kanban.db")) as conn:  # a parent finished outside the CLI
        done = conn.execute("SELECT parent_id FROM task_links LIMIT 1").fetchone()
    if done is not None:
        for home in homes.values():
            with closing(sqlite3.connect(home / "kanban.db", isolation_level=None)) as conn:
                conn.execute("UPDATE tasks SET status = 'done' WHERE id = ?", done)
    known = {task for task, _ in _tasks(homes["new"])}
    differences = _compare(homes, ["kanban", "list"], known)
    assert not differences, differences
    assert _tasks(homes["new"]) == _tasks(homes["main"])
    settled = _files(homes["new"])
    differences = _compare(homes, ["kanban", "list"], known)  # nothing left to settle: a pure read
    assert not differences, differences
    assert _files(homes["new"]) == settled
    assert ID.search(_run("new", homes["new"], ["kanban", "list"])[1]) or not known
