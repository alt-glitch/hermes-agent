"""A call that never returns and never hears a stop does not hold the turn or the process (harness 36; `main`
c1784e9093: its pool was joined on exit, so one wedged call kept the turn, and the process, waiting for ever).

A plugin's tool that blocks for good (plugin code gets no stop signal) runs beside a `read_file` in one parallel
segment of a real `hermes -z` against the scripted provider, with `timeouts.tools.concurrent_batch: 1`. The model
reads the timeout in `main`'s words and the file's real contents, answers, and the process exits on its own while
the plugin's thread is still blocked: it was never joined.

The plugin's `tool.after` hook hears of each call once, with what the model read: the blocked call at the deadline,
as timed out (`main` `_unfinished_tool_result` emits the terminal `post_tool_call` there; 042a2cf3d7: never a second
one for a call already answered).
"""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from tests.e2e import fake_provider
from tests.integration.waiting import until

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

[[hook]]
event = "tool.after"
handler = "stall:heard"
"""

CODE = """\
import json
import os
import threading

from hermes_plugin import ToolCall

NEVER = threading.Event()


def stall(args: dict, call: ToolCall) -> str:
    NEVER.wait()
    return "unreachable"


def heard(event, plugin) -> None:
    with open(os.environ["STALL_HEARD"], "a", encoding="utf-8") as out:
        out.write(json.dumps([event.name, event.status, event.result if event.name == "stall" else ""]) + "\\n")
"""


def _env(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1", STALL_HEARD=str(home.parent / "heard.jsonl"))
    return env


def _installed(tmp_path: Path, code: str) -> tuple[Path, Path]:
    home, work, source = tmp_path / "home", tmp_path / "work", tmp_path / "src" / "stall"
    for folder in (home, work, source):
        folder.mkdir(parents=True)
    (source / "plugin.toml").write_text(MANIFEST)
    (source / "stall.py").write_text(code)
    (work / "a.txt").write_text("A\n")
    installed = subprocess.run([str(HERMES), "plugins", "install", str(source), "--enable"], cwd=work,
                               env=_env(home), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120,
                               check=False)
    assert installed.returncode == 0, installed.stderr + installed.stdout
    return home, work


def _configured(home: Path, port: int) -> None:
    config = home / "config.yaml"
    config.write_text(config.read_text() + "model:\n  provider: custom\n  default: fake-model\n"
                      f"  base_url: http://127.0.0.1:{port}/v1\n"
                      "timeouts:\n  tools:\n    concurrent_batch: 1\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")


CALLS = [{"name": "stall", "arguments": {}}, {"name": "read_file", "arguments": {"path": "a.txt"}}]


def test_a_wedged_call_is_answered_timed_out_and_the_process_still_exits(tmp_path: Path) -> None:
    home, work = _installed(tmp_path, CODE)
    log = tmp_path / "req.jsonl"
    server = fake_provider.serve([{"tool_calls": CALLS}, {"text": "Went on."}], log)
    try:
        _configured(home, server.server_address[1])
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
    heard = sorted(json.loads(line) for line in (tmp_path / "heard.jsonl").read_text().splitlines())
    assert heard == [["read_file", "ok", ""], ["stall", "timed_out", results[0]]], heard


# Released once the deadline has answered it: it returns late, while the turn is still running.
LATE = CODE.replace("""def heard(event, plugin) -> None:
""", """def heard(event, plugin) -> None:
    if event.name == "stall":
        NEVER.set()
""").replace("""    NEVER.wait()
    return "unreachable"
""", """    NEVER.wait()
    with open(os.environ["STALL_HEARD"] + ".returned", "w", encoding="utf-8"):
        pass
    return "late"
""")


def test_a_call_that_returns_after_its_deadline_is_not_heard_twice(tmp_path: Path) -> None:
    """A late call that does return is not reported again: the hooks heard it ended timed out, and that is what the
    model read (`main` 042a2cf3d7). The next reply is held until the late call has returned."""
    home, work = _installed(tmp_path, LATE)
    released = threading.Event()
    server = fake_provider.serve([{"tool_calls": CALLS}, {"text": "Went on.", "until": released}],
                                 tmp_path / "req.jsonl")
    try:
        _configured(home, server.server_address[1])
        proc = subprocess.Popen([str(HERMES), "-z", "go"], cwd=work, env=_env(home), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            until(lambda: (tmp_path / "heard.jsonl.returned").exists(), timeout=60, why="the late call never returned")
            released.set()
            out, err = proc.communicate(timeout=120)
        finally:
            proc.kill()
            proc.wait()
    finally:
        released.set()
        server.shutdown()
        server.server_close()
    assert proc.returncode == 0, err[-2000:]
    assert out == "Went on.\n"
    heard = sorted(json.loads(line) for line in (tmp_path / "heard.jsonl").read_text().splitlines())
    assert heard == [["read_file", "ok", ""], ["stall", "timed_out", "Error executing tool 'stall': timed out after "
                                                                     "1.0s"]], heard
