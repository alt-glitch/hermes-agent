"""TS12 end to end (the overall lead's live finding, 2026-12-11): the real `hermes -z` process, with provider
credentials in its environment and in the profile's `.env`, runs `env` through the terminal tool (foreground
and background) and execute_code. No credential value or name reaches a tool result (what the provider
receives in the next request), stdout, the shell snapshot, or any file under the home other than `.env`."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.e2e import fake_provider

HERMES = Path(sys.executable).with_name("hermes")
ENV_CREDENTIALS = {"OPENROUTER_API_KEY": "sk-or-v1-canary-e2e-0001", "ANTHROPIC_API_KEY": "sk-ant-canary-e2e-0002",
                   "GITHUB_TOKEN": "ghp_canarye2e0003"}
MODEL_KEY = "sk-fake-model-key-canary-0004"        # the key the session itself uses, from `.env`
DOTENV = {"OPENAI_API_KEY": MODEL_KEY, "DEEPSEEK_API_KEY": "sk-ds-canary-e2e-0005"}
STEPS = [
    {"tool_calls": [{"name": "terminal", "arguments": {"command": "export KEEP=1; env"}},
                    {"name": "terminal", "arguments": {"command": "env; sleep 0.3", "background": True}},
                    {"name": "execute_code", "arguments": {"code": "import os\nprint(sorted(os.environ.items()))"}}]},
    {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo $KEEP; env; cat $TMPDIR/hermes-snap-* "
                                                                  "2>/dev/null | head -c 20000"}}]},
    {"text": "Done."},
]


def _found(text: str, *, names: bool = True) -> list[str]:
    """Credential values, and (in what the shell printed) `NAME=` entries; bundled skills' docs name variables."""
    values = [v for v in (*ENV_CREDENTIALS.values(), *DOTENV.values()) if v in text]
    if not names:
        return values
    return values + [n for n in (*ENV_CREDENTIALS, *DOTENV) if f"{n}=" in text or f"'{n}'" in text]


@pytest.mark.platforms("posix")
def test_a_session_shell_never_sees_a_credential(tmp_path: Path) -> None:
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home.mkdir()
    work.mkdir()
    server = fake_provider.serve(STEPS, log)
    try:
        port = server.server_address[1]
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n"
            "approvals:\n  mode: off\n")
        (home / ".env").write_text("".join(f"{k}={v}\n" for k, v in DOTENV.items()))
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1", **ENV_CREDENTIALS)
        proc = subprocess.run([str(HERMES), "-z", "Show me the environment."], cwd=work, env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180, check=False)
    finally:
        server.shutdown()
        server.server_close()
    assert proc.returncode == 0, proc.stderr
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
    results = [m for body in bodies for m in body["messages"] if m.get("role") == "tool"]
    assert len(results) >= 4, results
    shown = json.dumps(results)
    last = json.loads(results[-1]["content"])["output"]
    assert last.startswith("1\n") and "PATH=" in last          # the commands ran and the snapshot carried KEEP
    assert _found(shown) == [], "a credential reached a tool result"
    assert _found(proc.stdout) == []
    leaked = {}
    for path in home.rglob("*"):
        if path.is_file() and path.name != ".env" and (
                hits := _found(path.read_bytes().decode("utf-8", "replace"), names=False)):
            leaked[str(path.relative_to(home))] = hits
    assert leaked == {}, leaked
