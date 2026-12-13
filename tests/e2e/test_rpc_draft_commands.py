"""Commands typed in a terminal-UI conversation that is not stored yet (a draft: `session` null) through the real
server: `RunCommand.create` carries the draft's `NewSession`, so `/diff` reads the draft's folder, not the
server's (the profile's), and a turn a command starts (`/init`, a skill) creates the conversation as the draft
would have (its folder and source), as `main`'s terminal UI does from the folder it was launched in."""

import json
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

from tests.e2e import test_rpc_conversation as conversation
from tests.integration.waiting import until

world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def _row(home: Path, session: str) -> tuple[str, str]:
    """The stored conversation's folder and source, once its first turn is answered."""
    with sqlite3.connect(home / "state.db") as db:
        until(lambda: db.execute("SELECT 1 FROM messages WHERE session_id = ? AND role = 'assistant'",
                                 (session,)).fetchone(), timeout=30, why="the turn was never answered")
        return db.execute("SELECT cwd, source FROM sessions WHERE id = ?", (session,)).fetchone()


def _requests(log: Path) -> list[dict[str, Any]]:
    return [json.loads(line)["body"] for line in log.read_text().splitlines() if json.loads(line)["body"].get("tools")]


def test_a_drafts_commands_read_and_create_in_the_drafts_folder(stdio: Any, tmp_path: Path) -> None:
    home, project = tmp_path / "home", tmp_path / "project"
    project.mkdir()
    peer, log = stdio([{"text": "Wrote AGENTS.md."}, {"text": "Logged."}])
    draft = {"source": "tui", "cwd": str(project), "title": "Coast walk"}
    diff = peer.call("commands.run", {"request": "d-1", "line": "/diff", "create": draft})
    assert diff["output"].strip().endswith("Not a git repository.")
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    (project / "notes.txt").write_text("one\n")
    listed = peer.call("commands.run", {"request": "d-2", "line": "/diff --stat", "create": draft})
    assert "Not a git repository." not in listed["output"]

    started = peer.call("commands.run", {"request": "d-3", "line": "/init", "create": draft})
    assert _row(home, started["session"]) == (str(project), "tui")
    assert f"for the project at: {project}" in str(_requests(log)[0]["messages"])

    path = home / "skills/route-log/SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text("---\nname: route-log\ndescription: Travel\n---\nRecord each halt.")
    invoked = peer.call("commands.run", {"request": "d-4", "line": "/route-log Walk the coast.", "create": draft})
    assert _row(home, invoked["session"]) == (str(project), "tui")


def test_a_drafts_folder_must_exist(stdio: Any, tmp_path: Path) -> None:
    peer, _log = stdio([])
    ident = peer.request("commands.run", {"request": "d-1", "line": "/diff",
                                          "create": {"source": "tui", "cwd": str(tmp_path / "gone")}})
    peer.pump(lambda: ident in peer.replies)
    assert peer.replies[ident]["error"]["data"]["path"] == "$.create.cwd"


def test_a_draft_that_keeps_its_own_id_is_created_with_its_options(stdio: Any, tmp_path: Path) -> None:
    """The terminal UI keeps a draft's own id when it has launch options (a picked model, `--base-url`...): a turn
    a command starts creates that conversation with the draft's NewSession, not a bare one and not elsewhere."""
    home, project = tmp_path / "home", tmp_path / "project"
    project.mkdir()
    peer, _log = stdio([{"text": "Wrote AGENTS.md."}, {"text": "Logged."}])
    draft = {"source": "tui", "cwd": str(project)}
    peer.call("commands.run", {"session": "draft-1", "request": "k-1", "line": "/init", "create": draft})
    assert _row(home, "draft-1") == (str(project), "tui")
    path = home / "skills/route-log/SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text("---\nname: route-log\ndescription: Travel\n---\nRecord each halt.")
    peer.call("commands.run", {"session": "draft-2", "request": "k-2", "line": "/route-log Go.", "create": draft})
    assert _row(home, "draft-2") == (str(project), "tui")
