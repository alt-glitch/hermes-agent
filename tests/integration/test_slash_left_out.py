"""Slash commands for what v1.0 leaves out (SPEC-v1.md section 6) answer one plain message, change nothing and
leave the stored setting as it was, on the server the terminal UI and the desktop use (`commands.run`)."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from hermes.slash.model import RUNTIME_UNAVAILABLE


def _call(proc: subprocess.Popen[bytes], ident: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": ident, "method": method, "params": params}) + "\n").encode())
    proc.stdin.flush()
    while True:
        line = proc.stdout.readline()
        assert line, "the server closed its output"
        message = json.loads(line)
        if message.get("id") == ident:
            return message


def test_the_codex_app_server_runtime_is_refused_in_words_and_its_setting_kept(tmp_path: Path) -> None:
    """main's `/model --runtime [auto|codex_app_server]` switches `model.openai_runtime`; v1.0 has no Codex
    app-server runtime, so each form says so, and a profile that chose it keeps the key untouched."""
    home = tmp_path / "home"
    home.mkdir()
    config = ("model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:9/v1\n"
              "  openai_runtime: codex_app_server\n")
    (home / "config.yaml").write_text(config)
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(home)}
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=home)
    try:
        assert "result" in _call(proc, 1, "hello", {"protocol": 1, "client": "tui"})
        for n, line in enumerate(("/model --runtime codex_app_server", "/model --runtime auto", "/model --runtime",
                                  "/model fake-model --runtime codex_app_server --global"), start=2):
            reply = _call(proc, n, "commands.run", {"request": f"r{n}", "line": line})
            assert reply.get("error", {}).get("message") == RUNTIME_UNAVAILABLE, (line, reply)
        assert (home / "config.yaml").read_text() == config
    finally:
        assert proc.stdin is not None
        proc.stdin.close()
        proc.wait(timeout=30)
