"""Gateway event hooks (`main`'s `gateway/hooks.py`): the real `hermes gateway run` with Telegram on its Bot API
stand-in and `tests/e2e/fake_provider.py` as the model, hooks under `<home>/hooks/<name>/` as a user writes them.

What a user observes: the handler hears `gateway:startup`, a conversation's `session:start`, each turn's
`agent:start`, one `agent:step` per model call (the previous call's tool round) and `agent:end`, a `/new`'s
`session:end` and `session:reset`, every command's `command:<name>`, with the keys `main` passes; a
`command:<name>` handler can deny, answer or rewrite the command (main 51ca575994); a hook that is broken or
raises never stops the others or the gateway.
"""

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from platform_world import HERMES, fake_provider
from telegram_standin import StandIn
from waiting import until

TOKEN = "123456:TEST-token"
pytestmark = pytest.mark.platforms("posix")

RECORDER = '''\
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Seen:   # a forward reference: resolves only when the module is in sys.modules (main 718e4e2e7e)
    event: str
    later: Later | None = None


@dataclass
class Later:
    pass


def handle(event_type, context):
    Seen(event_type)
    with (Path(__file__).parents[2] / "hook-events.jsonl").open("a") as out:
        out.write(json.dumps({"event": event_type, "context": context}, default=str) + "\\n")
'''

POLICY = '''\
import asyncio


async def handle(event_type, context):
    await asyncio.sleep(0)
    if event_type == "command:status":
        return {"decision": "deny"}
    if event_type == "command:platforms":
        return {"decision": "rewrite", "command_name": "/help", "raw_args": ""}
    if event_type == "command:sethome":
        return {"decision": "handled", "message": "home set by the hook"}
    return None
'''

FAILING = '''\
def handle(event_type, context):
    raise RuntimeError("this hook is broken")
'''


def _hook(home: Path, name: str, manifest: str, handler: str | None) -> None:
    folder = home / "hooks" / name
    folder.mkdir(parents=True)
    (folder / "HOOK.yaml").write_text(manifest, encoding="utf-8")
    if handler is not None:
        (folder / "handler.py").write_text(handler)


@pytest.fixture
def gateway(tmp_path: Path) -> Iterator[tuple[StandIn, Path]]:
    standin = StandIn(TOKEN)
    server = fake_provider.serve([
        {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hooked"}}]},
        {"text": "all done"},
        {"text": "a new start"},
    ], tmp_path / "requests.jsonl")
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text(
        f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
        f"telegram:\n  base_url: {standin.url}\napprovals:\n  destructive_slash_confirm: false\n")
    (home / ".env").write_text(f"OPENAI_API_KEY=sk-fake\nTELEGRAM_BOT_TOKEN={TOKEN}\nTELEGRAM_ALLOWED_USERS=111\n"
                               "TELEGRAM_HOME_CHANNEL=999\n")
    # HOOK.yaml as Windows editors save it, with a byte-order mark (main 6e294f543d)
    _hook(home, "recorder", "﻿name: recorder\ndescription: writes every event down\nevents:\n"
          "  - gateway:startup\n  - session:*\n  - agent:*\n  - command:*\n", RECORDER)
    _hook(home, "policy", "name: policy\nevents: [command:status, command:platforms, command:sethome]\n", POLICY)
    _hook(home, "bare", "name: bare\nevents: [agent]\n", RECORDER.replace("hook-events", "bare-events"))
    _hook(home, "aaa-failing", "name: failing\nevents: [agent:start, command:*]\n", FAILING)
    _hook(home, "no-events", "name: quiet\n", RECORDER)
    _hook(home, "no-handler", "name: lonely\nevents: [agent:start]\n", None)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "TELEGRAM_"))}
    env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC"}
    proc = subprocess.Popen([HERMES, "gateway", "run", "-v"], env=env, cwd=home, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        yield standin, home
    finally:
        proc.terminate()
        proc.wait(timeout=30)
        for closer in (standin.close, server.shutdown, server.server_close):
            closer()


def _events(home: Path) -> list[dict[str, Any]]:
    path = home / "hook-events.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _until_event(home: Path, name: str, count: int = 1) -> list[dict[str, Any]]:
    return until(lambda: (found := [e["context"] for e in _events(home) if e["event"] == name])[count - 1:] and found,
                 why=lambda: f"{name} x{count} never heard: {[e['event'] for e in _events(home)]}")


def test_a_users_hooks_hear_the_gateways_life_with_mains_context(gateway) -> None:
    standin, home = gateway
    assert _until_event(home, "gateway:startup") == [{"platforms": ["telegram"]}]
    log = (home / "logs" / "gateway.log").read_text()
    assert "skipping quiet: no events declared" in log and "loaded hook 'recorder'" in log

    asked = standin.user_says("run the command")
    ended = _until_event(home, "agent:end")[0]
    started = _until_event(home, "session:start")[0]
    session = started["session_id"]
    assert started == {"platform": "telegram", "user_id": "111", "session_id": session,
                       "session_key": started["session_key"]} and started["session_key"]
    turn = {"platform": "telegram", "user_id": "111", "chat_id": "111", "thread_id": "", "chat_type": "dm",
            "session_id": session, "message": "run the command"}
    assert _until_event(home, "agent:start") == [turn]
    steps = _until_event(home, "agent:step", 2)
    assert [(s["iteration"], s["tool_names"]) for s in steps] == [(1, []), (2, ["terminal"])]
    assert steps[1]["tools"][0]["name"] == "terminal" and "hooked" in steps[1]["tools"][0]["result"]
    assert json.loads(steps[1]["tools"][0]["arguments"]) == {"command": "echo hooked"}
    assert {k: steps[1][k] for k in ("platform", "user_id", "session_id")} == {
        "platform": "telegram", "user_id": "111", "session_id": session}
    assert ended == turn | {"response": "all done", "model": "fake-model", "provider": "custom"}
    standin.wait(lambda: standin.sent())
    assert standin.sent()[-1]["reply_parameters"]["message_id"] == asked
    order = [e["event"] for e in _events(home)]
    assert order == ["gateway:startup", "session:start", "agent:start", "agent:step", "agent:step", "agent:end"]
    assert not (home / "bare-events.jsonl").exists()   # a bare `agent` is not `agent:*`


def test_command_hooks_deny_answer_and_rewrite_and_new_ends_the_session(gateway) -> None:
    standin, home = gateway
    _until_event(home, "gateway:startup")
    standin.user_says("/status")
    standin.wait(lambda: standin.sent())
    assert standin.sent()[-1]["text"] == "Command <code>/status</code> was blocked by a hook."
    standin.user_says("/sethome")
    standin.wait(lambda: len(standin.sent()) >= 2)
    assert standin.sent()[-1]["text"] == "home set by the hook"
    standin.user_says("/platforms")
    standin.wait(lambda: len(standin.sent()) >= 3)
    assert "/new" in standin.sent()[-1]["text"]   # /help ran in its place
    commands = _until_event(home, "command:platforms")
    assert commands == [{"platform": "telegram", "user_id": "111", "command": "platforms", "raw_command": "platforms",
                         "args": "", "raw_args": ""}]
    assert not [e for e in _events(home) if e["event"] == "command:help"]   # a rewrite is not heard again

    standin.user_says("hello")
    first = _until_event(home, "session:start")[0]
    standin.user_says("/new")
    key = first["session_key"]
    assert _until_event(home, "session:end") == [{"platform": "telegram", "user_id": "111", "session_key": key}]
    assert _until_event(home, "session:reset") == [{"platform": "telegram", "user_id": "111", "session_key": key}]
    standin.user_says("again")
    second = _until_event(home, "session:start", 2)[1]
    assert second["session_key"] == key and second["session_id"] != first["session_id"]
