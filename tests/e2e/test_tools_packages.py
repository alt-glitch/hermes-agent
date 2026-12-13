"""Optional packages reach the sessions every client opens.

Each client's session asks the install's extras (`pm.Extras`) whether an optional package imports: here
`ddgs`, which this test environment installs, is the only web backend a home allows, so `web_search` is in
the tools[] the model receives exactly when the session's tools can see the installed package. Before the
fix every session got a provisioner that answered "not installed" for everything, so the Modal, Daytona and
Vercel backends, local and Edge speech, local whisper and skill dependencies failed in every client.
The clients are real processes: `hermes -z` and the RPC server the desktop, terminal UI and gateway use."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.e2e import fake_provider

HERMES = Path(sys.executable).with_name("hermes")
WEB_ONLY_DDGS = "web:\n  backend: ddgs\n  keyless_fallback: false\n"

pytestmark = pytest.mark.skipif(importlib.util.find_spec("ddgs") is None, reason="needs the ddgs extra installed")


def _home(tmp_path: Path, port: int) -> tuple[Path, dict[str, str]]:
    home, user = tmp_path / "home", tmp_path / "user"
    home.mkdir()
    user.mkdir()
    (home / "config.yaml").write_text(
        f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n" + WEB_ONLY_DDGS)
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    return home, env | {"HOME": str(user), "HERMES_HOME": str(home), "TZ": "UTC", "NO_COLOR": "1"}


def _tool_names(log: Path) -> list[str]:
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
    turns = [b for b in bodies if b.get("tools")]
    assert turns, "no agent turn reached the provider"
    return sorted(t["function"]["name"] for t in turns[0]["tools"])


def test_a_one_shot_session_offers_a_tool_backed_by_an_installed_extra(tmp_path: Path) -> None:
    log = tmp_path / "requests.jsonl"
    server = fake_provider.serve([{"text": "ok"}], log)
    try:
        home, env = _home(tmp_path, server.server_address[1])
        proc = subprocess.run([str(HERMES), "-z", "hi"], cwd=home, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120, check=False)
    finally:
        server.shutdown()
        server.server_close()
    assert proc.returncode == 0, proc.stderr
    assert "web_search" in _tool_names(log)


def test_an_rpc_session_offers_a_tool_backed_by_an_installed_extra(tmp_path: Path) -> None:
    log = tmp_path / "requests.jsonl"
    server = fake_provider.serve([{"text": "ok"}], log)
    home, env = _home(tmp_path, server.server_address[1])
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=home, text=True)
    assert proc.stdin is not None and proc.stdout is not None
    try:
        def call(ident: int, method: str, params: dict) -> None:
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": ident, "method": method, "params": params}) + "\n")
            proc.stdin.flush()

        call(1, "hello", {"protocol": 1, "client": "e2e"})
        call(2, "session.follow", {"session": "chat-1"})
        call(3, "turn.send", {"session": "chat-1", "request": "req-1", "text": "hi", "create": {"source": "tui"}})
        for line in proc.stdout:
            message = json.loads(line)
            if message.get("method") == "event" and message["params"]["event"]["kind"] == "turn.finished":
                break
            assert "error" not in message, message
    finally:
        proc.stdin.close()
        proc.wait(timeout=30)
        server.shutdown()
        server.server_close()
    assert "web_search" in _tool_names(log)
