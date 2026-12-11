"""`hermes project`: each of the 12 verbs through the real `hermes` on a real `projects.db`, with `main`'s
screens and exit codes; the file stays readable by `main`'s schema (both primary-folder places agree).
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

HERMES = Path(sys.executable).parent / "hermes"


def hermes(tmp_path: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(tmp_path / "h"), "PATH": "/usr/bin:/bin", "NO_COLOR": "1"}
    (tmp_path / "w").mkdir(exist_ok=True)
    return subprocess.run(
        [str(HERMES), "project", *argv],
        env=env,
        cwd=tmp_path / "w",
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def rows(tmp_path: Path, sql: str) -> list[tuple]:
    with sqlite3.connect(tmp_path / "h" / "projects.db") as conn:
        return conn.execute(sql).fetchall()


def primaries_agree(tmp_path: Path) -> bool:
    marked = dict(rows(tmp_path, "SELECT project_id, path FROM project_folders WHERE is_primary = 1"))
    stored = {pid: path for pid, path in rows(tmp_path, "SELECT id, primary_path FROM projects") if path}
    return marked == stored


def test_create_list_show_and_the_active_pointer(tmp_path: Path) -> None:
    (tmp_path / "h").mkdir()
    assert hermes(tmp_path, "list").stdout == "No projects yet. Create one with `hermes project create <name>`.\n"
    done = hermes(
        tmp_path, "create", "Hermes Agent", "a", "b/", "a", "--description", "the agent", "--board", "MyB", "--use"
    )
    assert done.returncode == 0, done.stderr
    w = tmp_path / "w"
    pid = rows(tmp_path, "SELECT id FROM projects")[0][0]
    assert done.stdout == (
        f"Created project hermes-agent ({pid})\nhermes-agent  [{pid}]\n  name:    Hermes Agent\n"
        f"  about:   the agent\n  board:   myb\n  primary: {w}/a\n  folders:\n    * {w}/a\n"
        f"      {w}/b\n"
    )
    again = hermes(tmp_path, "create", "Hermes Agent", "c")
    assert again.stdout.startswith("Created project hermes-agent-2 (")
    assert hermes(tmp_path, "list").stdout == (
        "* hermes-agent             Hermes Agent  [2 folder(s)]\n"
        "  hermes-agent-2           Hermes Agent  [1 folder(s)]\n"
    )
    assert hermes(tmp_path, "show", "HERMES-AGENT").stdout == hermes(tmp_path, "show", pid).stdout
    assert hermes(tmp_path, "use").stdout == "Cleared active project\n"
    assert rows(tmp_path, "SELECT * FROM project_meta") == []
    assert hermes(tmp_path, "use", "hermes-agent-2").stdout == "Active project: hermes-agent-2\n"
    assert primaries_agree(tmp_path)


@pytest.mark.parametrize(
    ("argv", "code", "err"),
    [
        (("create", "  "), 2, "project: project name must not be empty\n"),
        (
            ("create", "x", "--slug", "Bad/Slug"),
            2,
            "project: invalid project slug 'Bad/Slug': must be 1-64 chars, "
            "lowercase alphanumerics / hyphens / underscores, not starting with '-' or '_'\n",
        ),
        (("show", "nope"), 1, "project: no such project: nope\n"),
        (("rename", "nope", "x"), 1, "project: no such project: nope\n"),
        (("use", "nope"), 1, "project: no such project: nope\n"),
    ],
)
def test_refusals_name_the_problem_on_stderr(tmp_path: Path, argv: tuple[str, ...], code: int, err: str) -> None:
    (tmp_path / "h").mkdir()
    done = hermes(tmp_path, *argv)
    assert (done.returncode, done.stdout, done.stderr) == (code, "", err)
    assert (tmp_path / "h" / "projects.db").exists()  # as `main`: opened before the input is judged


def test_a_second_project_on_the_same_primary_folder_is_refused(tmp_path: Path) -> None:
    (tmp_path / "h").mkdir()
    hermes(tmp_path, "create", "One", "repo")
    pid = rows(tmp_path, "SELECT id FROM projects")[0][0]
    done = hermes(tmp_path, "create", "Two", "--primary", "repo/")
    assert done.returncode == 2
    assert done.stderr == (
        f"project: folder already belongs to project 'one' ({pid}); switch to it instead of creating a duplicate\n"
    )
    hermes(tmp_path, "archive", "one")
    assert hermes(tmp_path, "create", "Two", "repo").returncode == 0  # an archived project does not hold it


def test_folders_keep_one_primary_in_both_places(tmp_path: Path) -> None:
    (tmp_path / "h").mkdir()
    w = tmp_path / "w"
    hermes(tmp_path, "create", "P")
    assert hermes(tmp_path, "add-folder", "p", "~/x", "--label", "home").stdout == f"Added {tmp_path}/u/x to p\n"
    assert rows(tmp_path, "SELECT primary_path FROM projects") == [(f"{tmp_path}/u/x",)]  # first folder: primary
    hermes(tmp_path, "add-folder", "p", "y", "--primary")
    assert rows(tmp_path, "SELECT primary_path FROM projects") == [(f"{w}/y",)]
    refused = hermes(tmp_path, "set-primary", "p", "zz")
    assert (refused.returncode, refused.stderr) == (
        1,
        "project: 'zz' is not a folder of p; add it first with `hermes project add-folder`.\n",
    )
    assert hermes(tmp_path, "set-primary", "p", "~/x").stdout == "Set primary of p -> ~/x\n"
    assert hermes(tmp_path, "remove-folder", "p", "~/x").stdout == "Removed ~/x from p\n"
    assert rows(tmp_path, "SELECT primary_path FROM projects") == [(f"{w}/y",)]
    assert primaries_agree(tmp_path)
    assert hermes(tmp_path, "remove-folder", "p", "y").returncode == 0
    assert rows(tmp_path, "SELECT primary_path FROM projects") == [(None,)]
    gone = hermes(tmp_path, "remove-folder", "p", "y")
    assert (gone.returncode, gone.stderr) == (1, "project: folder not in project: y\n")


def test_rename_archive_restore_and_board_binding(tmp_path: Path) -> None:
    (tmp_path / "h").mkdir()
    hermes(tmp_path, "create", "P")
    assert hermes(tmp_path, "rename", "p", "New Name ").stdout == "Renamed p -> New Name \n"
    assert rows(tmp_path, "SELECT name, slug FROM projects") == [("New Name", "p")]
    assert hermes(tmp_path, "archive", "p").stdout == "Archived p\n"
    assert hermes(tmp_path, "list").stdout.startswith("No projects yet")
    assert hermes(tmp_path, "ls", "--all").stdout == "  p                        New Name (archived)  [0 folder(s)]\n"
    assert hermes(tmp_path, "restore", "p").stdout == "Restored p\n"
    assert hermes(tmp_path, "bind-board", "p", "Ops").stdout == "Bound p -> board Ops\n"
    assert rows(tmp_path, "SELECT board_slug FROM projects") == [("ops",)]
    assert hermes(tmp_path, "bind-board", "p", "a b").returncode == 2
    assert hermes(tmp_path, "bind-board", "p").stdout == "Unbound board from p\n"
    assert rows(tmp_path, "SELECT board_slug FROM projects") == [(None,)]


def test_bare_group_prints_its_help(tmp_path: Path) -> None:
    (tmp_path / "h").mkdir()
    done = hermes(tmp_path)
    assert done.returncode == 0
    assert done.stdout.startswith("usage: hermes project [-h]\n")
    assert "bind-board          Bind a kanban board to a project" in done.stdout
