"""`/retry` from the terminal UI and the desktop through the real server, on a skill turn: the user message
goes back to the model exactly as it was first sent (the reviewed skill text, its inline shell not run a
second time), and a skill changed since is refused before the exchange is taken back, as `main`'s classic
REPL does (tests/e2e/test_cli_repl_prompts.py::test_retry_keeps_the_reviewed_skill_and_rejects_a_changed_one...)."""

import json
from pathlib import Path
from typing import Any

from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def _requests(log: Path) -> list[dict[str, Any]]:
    return [json.loads(line)["body"] for line in log.read_text().splitlines() if json.loads(line)["body"].get("tools")]


def _users(peer: Any, session: str) -> list[str]:
    rows = peer.call("sessions.messages", {"session": session})["messages"]
    return [row["parts"][0]["text"] for row in rows if row["role"] == "user"]


def test_retry_resends_the_reviewed_skill_and_refuses_a_changed_one_before_rewind(stdio: Any, tmp_path: Path) -> None:
    home, ran = tmp_path / "home", tmp_path / "ran.txt"
    peer, log = stdio([{"text": "Initial route."}, {"text": "Route checked."}, {"text": "Still here."}])
    with (home / "config.yaml").open("a") as config:
        config.write("skills:\n  inline_shell: true\n")
    path = home / "skills/route-log/SKILL.md"
    path.parent.mkdir(parents=True)
    source = ("---\nname: route-log\ndescription: Travel\n---\n"
              f"Record each halt. Run !`echo x >> {ran}; grep -c x {ran}`.")
    path.write_text(source)
    session, line = "trip", "/route-log Walk the coast."
    peer.call("session.follow", {"session": session})
    peer.call("turn.send", {"session": session, "request": "r-1", "text": line, "skill": True, "create": {}})
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"
    mark = len(peer.events)
    peer.call("commands.run", {"session": session, "request": "r-2", "line": "/retry"})
    assert peer.until("turn.finished", since=mark)["event"]["outcome"] == "answered"
    first, second = _requests(log)
    original = first["messages"][-1]["content"]
    assert "Record each halt. Run 1." in str(original)
    assert second["messages"][-1]["content"] == original
    assert ran.read_text() == "x\n"   # the skill's inline shell ran for the first send only
    assert _users(peer, session) == [line]

    path.write_text(source.replace("halt", "mile"))
    refused = peer.call("commands.run", {"session": session, "request": "r-3", "line": "/retry"})
    assert "changed" in refused["output"]
    assert len(_requests(log)) == 2
    assert _users(peer, session) == [line]   # refused before the exchange was taken back
    mark = len(peer.events)
    peer.call("turn.send", {"session": session, "request": "r-4", "text": "Continue."})
    assert peer.until("turn.finished", since=mark)["event"]["outcome"] == "answered"
    follow_up = str(_requests(log)[-1]["messages"])
    assert "Route checked." in follow_up and "Record each halt." in follow_up
    assert "Record each mile." not in follow_up
