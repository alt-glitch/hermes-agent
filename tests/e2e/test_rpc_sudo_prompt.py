"""A command's sudo asks the person at the terminal UI or the desktop for the password, through the real server
(`python -m hermes.rpc --stdio`), the real agent and terminal tool, with `tests/e2e/fake_provider.py` as the model.
main asks through its `sudo` server request in both (terminal_backends/sudo.py `_prompt_for_sudo_password`); here it
is the turn's secret prompt. The answer reaches sudo on its input and never the model; a messaging conversation is
never asked."""

import json
import os
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux", "darwin")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared

_SUDO = """#!/bin/sh
[ "$1" = -n ] && { echo "sudo: a password is required" >&2; exit 1; }
[ "$1" = -S ] || { echo "sudo: a terminal is required to read the password" >&2; exit 1; }
shift 3; IFS= read -r pw; [ "$pw" = "Tq-typed-0042" ] || { echo "sudo: 1 incorrect password attempt" >&2; exit 1; }
exec "$@"
"""


@pytest.mark.parametrize("source", ["tui", "desktop"])
def test_the_person_at_the_app_is_asked_for_the_sudo_password_and_the_model_never_sees_it(
        stdio: Any, tmp_path: Path, source: str, monkeypatch: pytest.MonkeyPatch) -> None:
    sudo = tmp_path / "bin" / "sudo"   # first on PATH: the probe (`sudo -n true`) and the command both run it
    sudo.parent.mkdir()
    sudo.write_text(_SUDO)
    sudo.chmod(0o755)
    monkeypatch.setenv("PATH", f"{sudo.parent}:{os.environ['PATH']}")
    monkeypatch.delenv("SUDO_PASSWORD", raising=False)
    peer, log = stdio([
        {"tool_calls": [{"name": "terminal", "arguments": {"command": "sudo echo ran-as-root"}}]},
        {"text": "It ran."}])
    peer.call("session.follow", {"session": "su"})
    peer.call("turn.send", {"session": "su", "request": "su-1", "text": "Run it as root.",
                            "create": {"source": source}})
    prompt = peer.until("prompt.opened", timeout=60)["event"]["prompt"]
    assert prompt["kind"] == "secret" and prompt["name"] == "sudo password", prompt
    assert prompt["description"].splitlines()[0] == "sudo needs your password to run: sudo echo ran-as-root"
    assert ".env" not in prompt["description"]
    answer = {"kind": "secret", "value": "Tq-typed-0042"}
    assert peer.call("turn.respond", {"session": "su", "prompt": prompt["id"], "answer": answer})["accepted"]
    peer.pump(lambda: any(e["event"]["kind"] == "turn.finished" for e in peer.events), timeout=60)
    requests = [body for line in log.read_text().splitlines() if (body := json.loads(line)["body"]).get("tools")]
    result = [m for m in requests[-1]["messages"] if m["role"] == "tool"][-1]["content"]
    assert "ran-as-root" in result, result
    assert "Tq-typed-0042" not in log.read_text()
