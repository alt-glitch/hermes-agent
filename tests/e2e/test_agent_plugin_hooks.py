"""The hooks a conversation fires for plugins, end to end through `hermes -z` and the scripted provider:
`turn.start` adds its text to the model's copy of the user's message only (after any recall, as `main`'s
`pre_llm_call` context), `model.request` / `model.response` pair up around every call (the child's too),
`subagent.start` / `subagent.end` bracket a delegated task."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from tests.e2e.test_plugins_oneshot import hermes, oneshot

MANIFEST = """\
[plugin]
id = "tracer"
name = "Tracer"
version = "0.1.0"
api = 1
description = "Records what the agent does."
"""
EVENTS = ("turn.start", "model.request", "model.response", "subagent.start", "subagent.end")

CODE = """\
import json


def record(event, plugin):
    fields = {k: getattr(event, k) for k in event.__slots__ if k not in ("messages", "tools", "usage", "tool_calls")}
    if hasattr(event, "messages"):
        users = [m.get("content") for m in event.messages if m.get("role") == "user"]
        fields["last_user"] = users[-1] if users else None
    with open(plugin.data_dir / "events.jsonl", "a") as log:
        log.write(json.dumps({"kind": type(event).__name__, **fields}, default=str) + "\\n")
    if type(event).__name__ == "TurnStart":
        return "Plugin context: the user likes brevity."
    return None
"""


def _install(tmp_path: Path, home: Path, work: Path) -> None:
    source = tmp_path / "src" / "tracer"
    source.mkdir(parents=True)
    hooks = "".join(f'\n[[hook]]\nevent = "{name}"\nhandler = "tracer:record"\n' for name in EVENTS)
    (source / "plugin.toml").write_text(MANIFEST + hooks)
    (source / "tracer.py").write_text(CODE)
    installed = hermes(home, "plugins", "install", str(source), "--enable", cwd=work)
    assert installed.returncode == 0, installed.stdout + installed.stderr


def _events(home: Path) -> list[dict]:
    path = home / "plugin-data" / "tracer" / "events.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_turn_start_context_rides_on_the_models_copy_only(tmp_path: Path) -> None:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    _install(tmp_path, home, work)
    proc, bodies = oneshot(home, work, tmp_path / "requests.jsonl", [{"text": "Hi."}])
    assert proc.returncode == 0, proc.stderr
    sent = [m for m in bodies[0]["messages"] if m["role"] == "user"][-1]["content"]
    assert sent == "Greet Ada.\n\nPlugin context: the user likes brevity."
    with sqlite3.connect(home / "state.db") as db:
        stored = db.execute("SELECT content FROM messages WHERE role = 'user'").fetchall()
    assert stored == [("Greet Ada.",)]
    events = _events(home)
    start = next(e for e in events if e["kind"] == "TurnStart")
    assert (start["turn"], start["message"], start["platform"]) == (1, "Greet Ada.", "cli")
    request = next(e for e in events if e["kind"] == "ModelRequest")
    response = next(e for e in events if e["kind"] == "ModelResponse")
    assert request["request_id"] == response["request_id"] and request["purpose"] == "main"
    assert request["last_user"] == sent and response["text"] == "Hi." and response["error"] == ""


def test_a_delegated_task_is_bracketed_and_its_calls_observed(tmp_path: Path) -> None:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    _install(tmp_path, home, work)
    steps = [{"tool_calls": [{"name": "delegate_task", "arguments": {"goal": "Say hello."}}]},
             {"text": "hello from the child"}, {"text": "The child said hello."}]
    proc, _bodies = oneshot(home, work, tmp_path / "requests.jsonl", steps)
    assert proc.returncode == 0, proc.stderr
    events = _events(home)
    kinds = [e["kind"] for e in events]
    started = next(e for e in events if e["kind"] == "SubagentStart")
    ended = next(e for e in events if e["kind"] == "SubagentEnd")
    assert started["goal"] == "Say hello." and started["child_id"] == ended["child_id"]
    assert ended["outcome"] == "completed" and ended["summary"] == "hello from the child"
    assert kinds.index("SubagentStart") < kinds.index("SubagentEnd")
    requests = [e for e in events if e["kind"] == "ModelRequest"]
    responses = [e for e in events if e["kind"] == "ModelResponse"]
    assert len(requests) == len(responses) == 3
    assert {r["request_id"] for r in requests} == {r["request_id"] for r in responses}
    assert len({r["session_id"] for r in requests}) == 2   # the parent's two calls and the child's one
