"""`hermes kanban list` and `hermes kanban boards list` on a generated home: the real `hermes` process, real
SQLite boards on `main`'s schema (created by the store, rows written with SQL as `main`'s writer would).
The same commands on copies of real homes are judged against `main` by `_refs/tmp/services/homes/judge_kanban.sh`.
"""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from hermes.store.kanban import open_board

HERMES = Path(sys.executable).with_name("hermes")


def _board(path: Path, rows: list[tuple[str, str, str, str | None, int]]) -> None:
    open_board(path).close()
    with sqlite3.connect(path) as conn:
        conn.executemany(
            "INSERT INTO tasks (id, title, status, assignee, priority, created_at) VALUES (?,?,?,?,?,?)",
            [(*row, 1_700_000_000 + i) for i, row in enumerate(rows)],
        )


def _run(home: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    environ = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home / "user"),
        "HERMES_HOME": str(home),
        **env,
    }
    return subprocess.run([str(HERMES), "kanban", *args], capture_output=True, text=True, env=environ, timeout=60)


def test_list_and_boards(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    _board(
        home / "kanban.db",
        [
            ("t_a", "write the report", "ready", "alice", 1),
            ("t_b", "old idea", "archived", None, 0),
            ("t_c", "urgent fix", "todo", None, 5),
        ],
    )
    side = home / "kanban" / "boards" / "side-work"
    side.mkdir(parents=True)
    (side / "board.json").write_text(json.dumps({"name": "Side Work"}))
    _board(side / "kanban.db", [("t_s", "side task", "done", "bob", 0)])
    (home / "kanban" / "boards" / "stub").mkdir()  # no board.json: a stub, never a board

    listed = _run(home, "list")
    assert listed.returncode == 0, listed.stderr
    assert listed.stdout.splitlines() == [
        "Board: default (1 other board — `hermes kanban boards list`)",
        "",
        "▶ t_c  ready     (unassigned)          urgent fix",  # a parentless todo is promoted first, as `main` does
        "▶ t_a  ready     alice                 write the report",
    ]
    assert [t["id"] for t in json.loads(_run(home, "list", "--archived", "--json").stdout)] == ["t_c", "t_a", "t_b"]
    other = _run(home, "--board", "side-work", "list")
    assert other.stdout.splitlines()[-1] == "✓ t_s  done      bob                   side task"
    assert _run(home, "list", HERMES_KANBAN_BOARD="side-work").stdout.splitlines()[0].startswith("Board: side-work")

    boards = _run(home, "boards", "list").stdout.splitlines()
    assert boards[1].split() == ["●", "default", "Default", "archived=1,", "ready=2"]
    assert boards[2].split() == ["side-work", "Side", "Work", "done=1"]
    assert boards[-2:] == ["Current board: default", "Switch boards with `hermes kanban boards switch <slug>`."]
    (home / "kanban" / "current").write_text("side-work\n")
    assert "Current board: side-work" in _run(home, "boards", "list").stdout


def test_stats(tmp_path: Path) -> None:
    """`hermes kanban stats`: every default column in board order (archived tasks left out), counts per
    assignee, and the oldest ready task's age; `--json` carries the same numbers. Judged against `main` on
    copies of the real homes (4 of 4 identical)."""
    home = tmp_path / "home"
    home.mkdir()
    _board(home / "kanban.db", [("t_a", "a", "ready", "alice", 1), ("t_b", "b", "archived", "alice", 0),
                                ("t_c", "c", "todo", None, 5), ("t_d", "d", "ready", "bob", 0)])
    shown = _run(home, "stats")
    assert shown.returncode == 0, shown.stderr
    lines = shown.stdout.splitlines()
    assert lines[:9] == ["By status:", "  triage    0", "  todo      1", "  scheduled  0", "  ready     2",
                         "  running   0", "  blocked   0", "  review    0", "  done      0"]
    assert lines[9:13] == ["", "By assignee:", f"  {'alice':20s}  ready=1", f"  {'bob':20s}  ready=1"]
    assert lines[13] == "" and lines[14].startswith("Oldest ready task age: ") and lines[14].endswith("s")
    data = json.loads(_run(home, "stats", "--json").stdout)
    assert data["by_status"] == {"ready": 2, "todo": 1}
    assert data["by_assignee"] == {"alice": {"ready": 1}, "bob": {"ready": 1}}
    assert data["oldest_ready_age_seconds"] == data["now"] - 1_700_000_000


def test_project_worktree_and_explicit_scratch(tmp_path: Path) -> None:
    from contextlib import closing

    from hermes.kanban.boards import Boards
    from hermes.store.projects import FolderPath, NewProject, ProjectSlug, open_projects

    project = tmp_path / "source"
    project.mkdir()
    primary = FolderPath(str(project))
    with closing(open_projects(tmp_path)) as projects:
        pid = projects.create(NewProject("Support", ProjectSlug("help"), (primary,), primary))
    Boards.at(tmp_path, {}).write_meta("ops", {"project_id": pid, "default_workdir": primary})
    create = ("--board", "ops", "create", "Triage / AT 7!", "--json")
    first = _run(tmp_path, *create)
    assert first.returncode == 0, first.stderr
    linked = json.loads(first.stdout)
    assert linked["project_id"] == pid
    assert linked["workspace_kind"] == "worktree"
    assert linked["workspace_path"] == str(project / ".worktrees" / linked["id"])
    assert linked["branch_name"] == f"help/{linked['id']}-triage-at-7"
    explicit = json.loads(_run(tmp_path, *create, "--workspace", "scratch").stdout)
    assert explicit["workspace_kind"] == "scratch"
    assert explicit["workspace_path"] is explicit["branch_name"] is explicit["project_id"] is None
    override = json.loads(
        _run(
            tmp_path, "create", "Task", "--project", "help", "--workspace", "worktree", "--branch", "override", "--json"
        ).stdout
    )
    assert override["project_id"] == pid
    assert override["branch_name"] == "override"
    assert override["workspace_path"] == str(project / ".worktrees" / override["id"])
    assert not list(project.iterdir())
