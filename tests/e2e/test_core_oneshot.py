"""`hermes -z` end to end: the real `hermes` process against the scripted provider and a temp
HERMES_HOME. Checks what a user and a provider can observe: stdout, exit code, the request bodies
(each extends the one before it: the prompt-cache rule), and the session stored in `state.db`.
"""
from __future__ import annotations

import itertools
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from tests.e2e import fake_provider

HERMES = Path(sys.executable).with_name("hermes")

CASES = {
    "text": ("Say hi.", [{"text": "Hi there."}], "Hi there.", 1),
    "tools": ("Run echo.", [
        {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hello-from-tool"}},
                        {"name": "no_such_tool", "arguments": {}}]},
        {"text": "The tool printed hello-from-tool."}], "The tool printed hello-from-tool.", 2),
}


def run_oneshot(tmp_path: Path, prompt: str, steps: list[dict], *flags: str):
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home.mkdir()
    work.mkdir()
    server = fake_provider.serve(steps, log)
    try:
        port = server.server_address[1]
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1")
        proc = subprocess.run([str(HERMES), *flags, "-z", prompt], cwd=work, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120, check=False)
    finally:
        server.shutdown()
        server.server_close()
    bodies = [json.loads(line)["body"] for line in log.read_text().split("\n") if line] if log.exists() else []
    return proc, bodies, home


@pytest.mark.parametrize("case", sorted(CASES))
def test_oneshot_answers_and_keeps_the_prefix(tmp_path: Path, case: str) -> None:
    prompt, steps, answer, requests = CASES[case]
    proc, bodies, home = run_oneshot(tmp_path, prompt, steps)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == answer + "\n"
    assert len(bodies) == requests, "a metadata probe or an extra request was sent"
    for before, after in itertools.pairwise(bodies):
        assert after["tools"] == before["tools"]
        assert after["messages"][:len(before["messages"])] == before["messages"]
    con = sqlite3.connect(home / "state.db")
    try:
        (source, count), = con.execute("SELECT source, message_count FROM sessions").fetchall()
        roles = [r for (r,) in con.execute("SELECT role FROM messages ORDER BY id")]
        prompt_row = con.execute("SELECT p.prompt FROM sessions s JOIN system_prompts p"
                                 " ON p.hash = s.system_prompt_hash").fetchone()[0]
    finally:
        con.close()
    assert source == "oneshot" and count == len(roles)
    assert roles[0] == "user" and roles[-1] == "assistant"
    assert prompt_row == bodies[0]["messages"][0]["content"]


def test_unanswerable_provider_fails_with_exit_2_and_mains_words(tmp_path: Path) -> None:
    """As `main`'s `-z`: a failed turn prints what happened and the boundary notice, exit 2."""
    proc, _bodies, _ = run_oneshot(tmp_path, "Hi", [{"status": 400, "error": "bad request"}])
    assert proc.returncode == 2
    assert "rejected this request as malformed" in proc.stdout
    assert proc.stdout.rstrip().endswith("Send it again if you still want me to carry it out.")


def test_a_flag_this_build_cannot_honor_is_refused_before_any_request(tmp_path: Path) -> None:
    proc, bodies, home = run_oneshot(tmp_path, "Hi", [{"text": "never"}], "--usage-file", str(tmp_path / "u.json"))
    assert proc.returncode == 2 and proc.stdout == "" and "--usage-file" in proc.stderr
    assert bodies == [] and not (home / "state.db").exists()
