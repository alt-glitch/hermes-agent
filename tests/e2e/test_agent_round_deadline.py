"""A call that never returns and never hears a stop does not hold the turn or the process (harness 36; `main`
c1784e9093: its pool was joined on exit, so one wedged call kept the turn, and the process, waiting for ever).

A plugin's tool that blocks for good (plugin code gets no stop signal) runs beside a `read_file` in one parallel
segment of a real `hermes -z` against the scripted provider, with `timeouts.tools.concurrent_batch: 1`. The model
reads the timeout in `main`'s words and the file's real contents, answers, and the process exits on its own while
the plugin's thread is still blocked: it was never joined.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.e2e import fake_provider

pytestmark = pytest.mark.platforms("posix")

HERMES = Path(sys.executable).with_name("hermes")

MANIFEST = """\
[plugin]
id = "stall"
name = "Stall"
version = "0.1.0"
api = 1
description = "A tool that never returns."

[[tool]]
name = "stall"
description = "Wait for ever."
handler = "stall:stall"
parallel_safe = true

[tool.parameters]
type = "object"
properties = {}
"""

CODE = """\
import threading

from hermes_plugin import ToolCall

NEVER = threading.Event()


def stall(args: dict, call: ToolCall) -> str:
    NEVER.wait()
    return "unreachable"
"""


def _env(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1")
    return env


def test_a_wedged_call_is_answered_timed_out_and_the_process_still_exits(tmp_path: Path) -> None:
    home, work, source, log = tmp_path / "home", tmp_path / "work", tmp_path / "src" / "stall", tmp_path / "req.jsonl"
    for folder in (home, work, source):
        folder.mkdir(parents=True)
    (source / "plugin.toml").write_text(MANIFEST)
    (source / "stall.py").write_text(CODE)
    (work / "a.txt").write_text("A\n")
    installed = subprocess.run([str(HERMES), "plugins", "install", str(source), "--enable"], cwd=work,
                               env=_env(home), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120,
                               check=False)
    assert installed.returncode == 0, installed.stderr + installed.stdout
    calls = [{"name": "stall", "arguments": {}}, {"name": "read_file", "arguments": {"path": "a.txt"}}]
    steps = [{"tool_calls": calls}, {"text": "Went on."}]
    server = fake_provider.serve(steps, log)
    try:
        port = server.server_address[1]
        config = home / "config.yaml"
        config.write_text(config.read_text() + "model:\n  provider: custom\n  default: fake-model\n"
                          f"  base_url: http://127.0.0.1:{port}/v1\n"
                          "timeouts:\n  tools:\n    concurrent_batch: 1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        proc = subprocess.run([str(HERMES), "-z", "go"], cwd=work, env=_env(home), stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120, check=False)
    finally:
        server.shutdown()
        server.server_close()
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert proc.stdout == "Went on.\n"
    last = [json.loads(line)["body"] for line in log.read_text().splitlines() if line][-1]
    results = [str(m["content"]) for m in last["messages"] if m.get("role") == "tool"]
    assert results[0] == "Error executing tool 'stall': timed out after 1.0s", results
    assert '"content": "1|A"' in results[1], results
