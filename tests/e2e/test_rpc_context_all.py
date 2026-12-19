"""`/context all` from the terminal UI (`commands.run`, the server's host) prices what the model was actually sent and
the files on this machine: each toolset at the schema bytes of the request the scripted provider received, each
skill's always-on index line as the system prompt carries it and its SKILL.md as loaded. main's gateway ignores
`all` (its counts are compared in test_slash_terminal_vs_main while WAITING holds); this was the classic prompt's
check (test_cli_slash_vs_main, deleted with it), now on the program a user gets."""

import json
from pathlib import Path
from typing import Any

from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def test_context_all_prices_the_actual_request_and_local_files(stdio: Any, tmp_path: Path) -> None:
    home = tmp_path / "home"
    peer, log = stdio([{"text": "Hello there."}])
    session = "ctx"
    peer.call("session.follow", {"session": session})
    peer.call("turn.send", {"session": session, "request": "r-1", "text": "hello", "create": {}})
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"
    screen = peer.call("commands.run", {"session": session, "request": "r-2", "line": "/context all"})["output"]
    request, = (body for line in log.read_text().splitlines() if (body := json.loads(line)["body"]).get("tools"))
    schemas = {tool["function"]["name"]: json.dumps(tool, ensure_ascii=False).encode() for tool in request["tools"]}
    file_bytes = sum(len(schemas[name]) for name in ("read_file", "search_files", "write_file", "patch"))
    assert f"{'file':<24}   4 tools ~{(file_bytes + 3) // 4:>8,} tokens" in screen
    index = request["messages"][0]["content"].splitlines()
    skill_line, = (line for line in index if line.lstrip().startswith("- claude-code:"))
    skill, = home.glob("skills/**/claude-code/SKILL.md")
    assert (f"{'claude-code':<28} index ~{(len(skill_line.encode()) + 3) // 4:>6,}  "
            f"SKILL.md ~{(len(skill.read_bytes()) + 3) // 4:>8,} tokens") in screen
    assert screen.count("SKILL.md ~") == 15
    assert "Use /context all" not in screen
