"""Raft through the real gateway process, which starts a stand-in `raft agent bridge`
(`raft_standin.py`) and serves the wake channel it posts to.

What a Raft external agent sees: the bridge is started with the profile, the endpoint and a fresh
token (and none of Hermes' secrets); a wake reaches the agent as the fixed notice, once even when the
bridge delivers it again; a wake carrying message content, or the wrong token, is refused; activity
events wait for the bridge to drain them; the bridge stops when the gateway does.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from platform_world import World, log_says, user_texts

pytestmark = pytest.mark.platforms("posix")
WAKE_TEXT = ("Raft wake hint received. New Raft messages may be pending. If you have not read the Raft manual in "
             "this session, run `raft manual get raft-cli-overview` before using Raft commands.")


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def _post(url: str, body: Any, token: str, path: str = "") -> tuple[int, dict[str, Any]]:
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    request = urllib.request.Request(url + path, data=data, method="POST",
                                     headers={"X-Raft-Bridge-Token": token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as refused:
        return refused.code, json.loads(refused.read())


def test_wakes_reach_the_agent_once_and_the_bridge_lives_with_the_gateway(world: World) -> None:
    bin_dir = world.root / "bin"
    bin_dir.mkdir()
    raft = bin_dir / "raft"
    raft.write_text(f"#!/bin/sh\nRAFT_STANDIN_DIR={world.root} exec {sys.executable} "
                    f"{Path(__file__).parent / 'raft_standin.py'} \"$@\"\n")
    raft.chmod(0o755)
    env = {"RAFT_PROFILE": "my-agent", "RAFT_ALLOWED_USERS": "raft-bridge", "SECRET_API_KEY": "sk-never",
           "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    home, log = world.gateway([{"text": "checked raft"}, {"text": "again"}], env=env, strip=("RAFT_",),
                              config="platforms:\n  raft:\n    home_channel:\n      chat_id: 'default'\n")
    log_says(home, "raft connected as")
    deadline = time.monotonic() + 30
    while not (world.root / "bridge.json").exists():
        assert time.monotonic() < deadline, "the bridge was never started"
        time.sleep(0.05)
    bridge = json.loads((world.root / "bridge.json").read_text())
    argv = bridge["argv"]
    assert argv[:6] == ["--profile", "my-agent", "agent", "bridge", "--wake-adapter", "wake-channel"]
    endpoint, token = argv[argv.index("--wake-channel-endpoint") + 1], bridge["token"]
    assert endpoint.startswith("http://127.0.0.1:") and endpoint.endswith("/wake") and len(token) == 64
    assert bridge["profile"] == "my-agent" and "SECRET_API_KEY" not in bridge["env"]
    assert _post(endpoint, {"eventId": "e1"}, "wrong")[0] == 401
    assert _post(endpoint, {"eventId": "e2", "hint": {"text": "hi"}}, token) == (
        400, {"ok": False, "error": "content_not_allowed"})
    assert _post(endpoint, {"eventId": "e1", "messageId": "m1"}, token) == (
        202, {"ok": True, "runtimeSession": "default"})
    assert _post(endpoint, {"eventId": "e1", "messageId": "m1"}, token)[0] == 202   # delivered again
    base = endpoint.removesuffix("/wake")
    event = {"schema": "raft-activity.v1", "eventId": "a1", "sessionId": "s1", "hookEventName": "PreToolUse",
             "status": "ok", "occurredAt": "2026-12-01T10:00:00Z", "toolName": "terminal", "toolInput": "x" * 5000}
    assert _post(base, event, token, "/activity")[0] == 202
    request = urllib.request.Request(base + "/activity/drain", headers={"X-Raft-Bridge-Token": token})
    with urllib.request.urlopen(request, timeout=10) as answer:
        drained = json.loads(answer.read())
    assert drained["schema"] == "raft-activity-drain.v1" and drained["dropped"] == 0
    assert len(drained["events"][0]["toolInput"]) == 4096 and drained["events"][0]["truncated"] is True
    deadline = time.monotonic() + 30
    while len(user_texts(log)) < 1:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    time.sleep(1.5)
    assert user_texts(log) == [WAKE_TEXT]
    keys = json.loads((home / "sessions" / "sessions.json").read_text())
    assert "agent:main:raft:dm:default" in keys
    world.close()
    world.procs.clear()
    world.closers.clear()
    deadline = time.monotonic() + 15
    while _alive(bridge["pid"]):
        assert time.monotonic() < deadline, "the bridge outlived the gateway"
        time.sleep(0.1)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    return not (stat.exists() and stat.read_text().split(") ", 1)[-1].startswith("Z"))
