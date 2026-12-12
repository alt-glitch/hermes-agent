"""Named chat creation and workspace selection from separate processes on a fresh profile."""

import sqlite3
from pathlib import Path

from tests.e2e.test_cli_chat_query import SID, World


def test_named_query_fills_a_single_session_and_honors_in_on_resume(tmp_path: Path) -> None:
    world = World(tmp_path)
    start = world.work / "first workspace"
    start.mkdir()
    create = world.run([{"text": "First."}], "chat", "-c", "Study", "--create-if-missing",
                       "--in", start.name, "-q", "one")
    assert create.returncode == 0, (create.stdout, create.stderr)
    match = SID.search(create.stdout)
    assert match is not None, create.stdout
    sid = match.group()
    with sqlite3.connect(world.home / "state.db") as conn:
        assert conn.execute("SELECT id, title, title_source, cwd FROM sessions").fetchall() == [
            (sid, "Study", "user", str(start))]
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "pwd"}}]}, {"text": "Second."}]
    resumed = world.run(steps, "chat", "-c", "Study", "--create-if-missing", "--in", ".", "-q", "two")
    assert resumed.returncode == 0, (resumed.stdout, resumed.stderr)
    assert f'Resumed session {sid} "Study" (1 user message, 2 total messages)' in " ".join(resumed.stdout.split())
    one, two, after = world.requests()
    assert two["messages"][:len(one["messages"])] == one["messages"]
    output = after["messages"][-1]
    assert output["role"] == "tool" and str(world.work) in output["content"] and str(start) not in output["content"]
    with sqlite3.connect(world.home / "state.db") as conn:
        assert conn.execute("SELECT id, title FROM sessions").fetchall() == [(sid, "Study")]


def test_invalid_workspace_does_not_reserve_a_name_or_contact_provider(tmp_path: Path) -> None:
    world = World(tmp_path)
    done = world.run([], "chat", "-c", "Study", "--create-if-missing", "--in", "missing", "-q", "one")
    assert done.returncode == 1
    assert "--in directory not found: missing" in done.stdout
    assert not (world.home / "state.db").exists() and not world.requests()
