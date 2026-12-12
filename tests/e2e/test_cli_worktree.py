"""Explicit worktree launches in a disposable Git repository, through both terminal hosts."""

import json
import os
import sqlite3
import subprocess
from pathlib import Path

import pytest
from tests.e2e.test_cli_chat_query import SID, World
from tests.e2e.test_cli_tui import NEW, needs_ui
from tests.e2e.test_cli_tui import World as Tui

_PWD = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "pwd"}}]}, {"text": "Done."}]


def _init(home: Path, repo: Path) -> None:
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1"}
    for args in (("init",), ("commit", "--allow-empty", "-m", "seed")):
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                       cwd=repo, env=env, check=True, capture_output=True)


def _tree(home: Path, repo: Path) -> Path:
    with sqlite3.connect(home / "state.db") as db:
        [(cwd,)] = db.execute("SELECT cwd FROM sessions").fetchall()
    tree = Path(cwd)
    assert tree.parent == repo / ".worktrees" and (tree / ".git").is_file()
    return tree


def test_one_query_keeps_an_isolated_workspace_for_the_next_turn(tmp_path: Path) -> None:
    world = World(tmp_path)
    _init(world.home, world.work)
    sub = world.work / "sub"
    sub.mkdir()
    first = world.run(_PWD, "chat", "-w", "--in", "sub", "-Q", "-q", "pwd?")
    assert (first.returncode, first.stdout) == (0, "Done.\n"), first.stderr
    match = SID.search(first.stderr)
    assert match
    tree = _tree(world.home, world.work)
    assert str(tree) in first.stderr and str(tree) in world.requests()[-1]["messages"][-1]["content"]
    (tree / "edits.txt").write_text("local change")
    assert not (world.work / "edits.txt").exists()
    again = world.run(_PWD, "chat", "-q", "Again?", "--resume", match.group())
    assert again.returncode == 0, again.stderr
    assert str(tree) in world.requests()[-1]["messages"][-1]["content"]
    assert (tree / "edits.txt").read_text() == "local change"


@pytest.mark.parametrize("flags", [["--tui"], ["-q", "pwd?"]])
def test_worktree_failure_never_runs_in_the_original_folder(tmp_path: Path, flags: list[str]) -> None:
    world = World(tmp_path)
    done = world.run([], "chat", "--worktree", *flags)
    assert done.returncode == 1 and "git repository" in done.stderr
    assert not world.requests() and not (world.home / "state.db").exists()


@needs_ui
def test_tui_named_worktree_and_explicit_resume_directory(tmp_path: Path) -> None:
    world = Tui(tmp_path, [*_PWD, *_PWD])
    try:
        _init(world.home, world.work)
        for flags in (["--create-if-missing", "-w"], ["--in", "."]):
            done = subprocess.run([str(NEW), "chat", "--tui", "-c", "Study", *flags], env=world.env,
                                  cwd=world.work, input="pwd?\n", capture_output=True, text=True, timeout=60)
            assert done.returncode == 0 and "Done." in done.stdout, (done.stdout, done.stderr)
        tree = _tree(world.home, world.work)
        requests = [json.loads(line)["body"] for line in (tmp_path / "requests.jsonl").read_text().splitlines()]
        first, second = [body["messages"][-1]["content"] for body in requests
                         if body.get("messages") and body["messages"][-1]["role"] == "tool"]
        assert str(tree) in first and str(tree) not in second and str(world.work) in second
    finally:
        world.close()
