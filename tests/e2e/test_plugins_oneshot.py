"""A plugin's contributions reach the model, end to end: the real `hermes -z` against the scripted provider.

The smallest plugin of the author guide (one tool) is installed into a fresh home with the real
`hermes plugins install` and `enable`. As in `main`, a plugin's tool is not core, so it is listed in
`tool_search`'s catalog rather than in `tools[]` (the prompt stays small and cache-stable); the model calls
it by name and gets the plugin's answer back. A disabled plugin offers nothing.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from tests.e2e import fake_provider

HERMES = Path(sys.executable).with_name("hermes")

MANIFEST = """\
[plugin]
id = "hello"
name = "Hello"
version = "0.1.0"
api = 1
description = "Greets people by name."

[[tool]]
name = "greet"
description = "Greet someone by name."
handler = "hello:greet"

[tool.parameters]
type = "object"
required = ["name"]
properties.name = { type = "string", description = "Who to greet" }
"""

CODE = """\
from hermes_plugin import ToolCall


def greet(args: dict, call: ToolCall) -> str:
    return f"Hello, {args['name']}! (session {bool(call.session_id)}, plugin {call.plugin.id})"
"""


def hello_plugin(where: Path) -> Path:
    source = where / "hello"
    source.mkdir(parents=True)
    (source / "plugin.toml").write_text(MANIFEST)
    (source / "hello.py").write_text(CODE)
    return source


def env_for(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1")
    return env


def hermes(home: Path, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(HERMES), *args], cwd=cwd, env=env_for(home), stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120, check=False)


def oneshot(home: Path, work: Path, log: Path, steps: list[dict]) -> tuple[subprocess.CompletedProcess[str], list]:
    server = fake_provider.serve(steps, log)
    try:
        port = server.server_address[1]
        config = home / "config.yaml"
        before = config.read_text() if config.exists() else ""
        config.write_text(before + f"model:\n  provider: custom\n  default: fake-model\n"
                                   f"  base_url: http://127.0.0.1:{port}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        proc = hermes(home, "-z", "Greet Ada.", cwd=work)
    finally:
        server.shutdown()
        server.server_close()
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line] if log.exists() else []
    return proc, bodies


def tool_names(body: dict) -> list[str]:
    return [t["function"]["name"] for t in body["tools"]]


def catalog(body: dict) -> str:
    """tool_search's description, which lists the deferred tools."""
    return next((t["function"]["description"] for t in body["tools"] if t["function"]["name"] == "tool_search"), "")


def test_a_plugin_tool_is_offered_called_and_answered(tmp_path: Path) -> None:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    source = hello_plugin(tmp_path / "src")
    installed = hermes(home, "plugins", "install", str(source), "--enable", cwd=work)
    assert installed.returncode == 0, installed.stderr + installed.stdout
    steps = [{"tool_calls": [{"name": "greet", "arguments": {"name": "Ada"}}]}, {"text": "Done greeting."}]
    proc, bodies = oneshot(home, work, tmp_path / "requests.jsonl", steps)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "Done greeting.\n"
    assert "greet" in catalog(bodies[0]) and "greet" not in tool_names(bodies[0])
    tool_rows = [m for m in bodies[1]["messages"] if m["role"] == "tool"]
    assert tool_rows and tool_rows[-1]["content"] == "Hello, Ada! (session True, plugin hello)"


def test_a_disabled_plugin_offers_nothing(tmp_path: Path) -> None:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    source = hello_plugin(tmp_path / "src")
    installed = hermes(home, "plugins", "install", str(source), "--no-enable", cwd=work)
    assert installed.returncode == 0, installed.stderr + installed.stdout
    proc, bodies = oneshot(home, work, tmp_path / "requests.jsonl", [{"text": "Hi."}])
    assert proc.returncode == 0, proc.stderr
    assert "greet" not in tool_names(bodies[0]) and "greet" not in catalog(bodies[0])


HOOKS_MANIFEST = MANIFEST.replace('id = "hello"', 'id = "watcher"').replace('name = "Hello"', 'name = "Watcher"') \
    .replace('name = "greet"', 'name = "greet_watched"') + """
[[hook]]
event = "tool.before"
handler = "hello:guard"

[[hook]]
event = "tool.after"
handler = "hello:stamp"

[[hook]]
event = "session.start"
handler = "hello:record"

[[hook]]
event = "turn.end"
handler = "hello:record"

[[hook]]
event = "session.end"
handler = "hello:record"

[[hook]]
event = "tool.start"
handler = "hello:started"
"""

HOOKS_CODE = CODE + """
from hermes_plugin.hooks import Block


def guard(event, plugin):
    if event.name == "terminal" and event.args.get("command") == "echo hi":
        return Block("terminal is not allowed by the watcher plugin")
    return None


def stamp(event, plugin):
    return event.result + " [seen by watcher]" if event.name == "greet_watched" else None


def record(event, plugin):
    with open(plugin.data_dir / "events.log", "a") as log:
        log.write(type(event).__name__ + "\\n")


def started(event, plugin):
    with open(plugin.data_dir / "events.log", "a") as log:
        log.write(type(event).__name__ + ":" + event.name + "\\n")
"""


def test_hooks_gate_transform_and_observe_a_turn(tmp_path: Path) -> None:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    source = tmp_path / "src" / "watcher"
    source.mkdir(parents=True)
    (source / "plugin.toml").write_text(HOOKS_MANIFEST.replace("api = 1\n", 'api = "1.6"\n', 1))
    (source / "hello.py").write_text(HOOKS_CODE)
    installed = hermes(home, "plugins", "install", str(source), "--enable", cwd=work)
    assert installed.returncode == 0, installed.stdout + installed.stderr
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}},
                             {"name": "greet_watched", "arguments": {"name": "Ada"}},
                             {"name": "terminal", "arguments": {"command": f"rm -rf {work}/scratch"}}]},
             {"text": "Done."}]
    proc, bodies = oneshot(home, work, tmp_path / "requests.jsonl", steps)
    assert proc.returncode == 0, proc.stderr
    results = [m["content"] for m in bodies[1]["messages"] if m["role"] == "tool"]
    assert "terminal was blocked: terminal is not allowed by the watcher plugin" in results[0]
    assert results[1].endswith("[seen by watcher]")
    assert "denied" in results[2].lower() or "blocked" in results[2].lower(), results[2]  # no one to approve in -z
    log = (home / "plugin-data" / "watcher" / "events.log").read_text().split()
    # tool.start (1.6) observes the call that runs: not the one tool.before blocked, nor the one approval denied.
    assert log == ["ToolStart:greet_watched", "SessionStart", "TurnEnd", "SessionEnd"]  # session.start: at turn end
