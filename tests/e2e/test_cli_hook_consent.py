"""Only a local operator at the terminal can accept an unseen hook interactively: before the terminal UI
starts (bare `hermes`) and before the classic prompt (`--cli`, while it ships)."""

import json
import sqlite3
import sys
from pathlib import Path

import pytest
from tests.e2e.repl_pty import Terminal
from tests.e2e.test_cli_repl_prompts import ANSWERED, NEW
from tests.integration.test_cli_entry import clean_env

pytestmark = pytest.mark.platforms("posix")


@pytest.mark.parametrize("argv", [(), ("--cli",)], ids=["terminal-ui", "classic"])
def test_decline_then_approve_and_reuse_a_hook_without_a_provider_request(tmp_path: Path,
                                                                          argv: tuple[str, ...]) -> None:
    home = tmp_path / "home"
    home.mkdir()
    script = tmp_path / "policy.py"
    script.write_text('print(\'{"action":"block","message":"Hook veto."}\')\n')
    command = f"{sys.executable} {script}"
    hooks = {"pre_llm_call": [{"command": command}]}
    (home / "config.yaml").write_text(
        "model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:1/v1\n"
        f"{ANSWERED}hooks: {json.dumps(hooks)}\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    env = clean_env(HERMES_HOME=str(home), HOME=str(tmp_path), TERM="xterm-256color", LANG="C.UTF-8",
                    HERMES_NO_UPDATE_CHECK="1")
    grants = home / "shell-hooks-allowlist.json"
    for answer in ("n", "y", None):
        with Terminal.spawn([str(NEW), *argv], env=env, cwd=tmp_path, columns=110, lines=32) as term:
            if answer:
                term.wait_text("Allow this hook to run?", timeout=20)
                assert "pre_llm_call" in term.transcript()
                term.type(answer)
                term.press("enter")
            term.wait_text("\u276f", timeout=30, screen_only=True)
            term.wait_idle(300)
            if answer == "n":
                assert not grants.exists()
            else:
                [entry] = json.loads(grants.read_text())["approvals"]
                assert entry["event"] == "pre_llm_call" and entry["command"] == command
                term.type("send me")
                term.press("enter")
                term.wait_text("Hook veto.", timeout=15)
                term.wait_idle(300)
            term.press("ctrl-d")
            term.wait_exit(20)
    with sqlite3.connect(home / "state.db") as db:
        assert db.execute("SELECT count(*) FROM sessions WHERE title LIKE '%send me%'").fetchone() == (0,)
