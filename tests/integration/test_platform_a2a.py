"""A2A through the real gateway process; the test is the remote agent, speaking A2A v1.0 JSON-RPC.

What a peer agent sees: the Agent Card; a task answered with the agent's reply as its artifact (the
agent read the task framed as untrusted peer input, and its credentials and e-mail addresses never
leave); a follow-up in the same context continues the same conversation, a reply starting
`[INPUT_REQUIRED]` asks for input, and past the turn cap the context is refused; a streamed task's
events; with per-peer tokens, a request without one is refused and one peer cannot read another's
task; with no token, a foreign `Host` and a browser's request are refused. The conversation and the
audit trail are written where `main` wrote them.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from platform_world import World, free_port, log_says, user_texts

pytestmark = pytest.mark.platforms("posix")


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def _start(world: World, steps: list[dict[str, object]], env: dict[str, str] | None = None) -> tuple[str, Path, Path]:
    port = free_port()
    variables = {"A2A_PORT": str(port), "A2A_ALLOW_ALL_USERS": "true", "A2A_AGENT_NAME": "hermes-test", **(env or {})}
    block = "platforms:\n  a2a:\n    home_channel:\n      chat_id: 'ctx-home'\n"
    home, log = world.gateway(steps, config=block, env=variables, strip=("A2A_",))
    log_says(home, "a2a connected as")
    return f"http://127.0.0.1:{port}", home, log


def _call(base: str, method: str, params: dict[str, Any], *, token: str | None = None,
          headers: dict[str, str] | None = None) -> tuple[int, Any]:
    body = json.dumps({"jsonrpc": "2.0", "id": 7, "method": method, "params": params}).encode()
    sent = {"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {}),
            **(headers or {})}
    request = urllib.request.Request(base + "/", data=body, headers=sent, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=60) as answer:
            raw = answer.read().decode()
            return answer.status, raw if answer.headers.get_content_type() == "text/event-stream" else json.loads(raw)
    except urllib.error.HTTPError as refused:
        return refused.code, json.loads(refused.read() or b"{}")


def _message(text: str, context: str = "", message_id: str = "m1") -> dict[str, Any]:
    found: dict[str, Any] = {"messageId": message_id, "role": "ROLE_USER", "parts": [{"text": text}]}
    if context:
        found["contextId"] = context
    return {"message": found}


def test_a_task_is_answered_with_the_agents_reply(world: World) -> None:
    base, home, log = _start(world, [{"text": "I can search. Mail me at me@example.com"},
                                     {"text": "[INPUT_REQUIRED] Which city?"}, {"text": "third"}],
                             env={"A2A_MAX_PINGPONG_TURNS": "2"})
    with urllib.request.urlopen(base + "/.well-known/agent-card.json", timeout=10) as answer:
        card = json.loads(answer.read())
    assert card["name"] == "hermes-test" and card["supportedInterfaces"][0]["protocolBinding"] == "JSONRPC"
    status, answer = _call(base, "SendMessage", _message("What can you do?"))
    task = answer["result"]["task"]
    context = task["contextId"]
    assert status == 200 and task["status"]["state"] == "TASK_STATE_COMPLETED"
    assert task["artifacts"][0]["parts"][0]["text"] == "I can search. Mail me at [redacted-email]"
    _status, again = _call(base, "message/send", _message("Weather?", context, "m2"))
    assert again["result"]["status"]["state"] == "TASK_STATE_INPUT_REQUIRED"
    assert again["result"]["status"]["message"]["parts"][0]["text"] == "Which city?"
    _status, third = _call(base, "message/send", _message("Paris", context, "m3"))
    assert third["result"]["status"]["state"] == "TASK_STATE_REJECTED"
    _status, got = _call(base, "GetTask", {"id": task["id"]})
    assert got["result"]["status"]["state"] == "TASK_STATE_COMPLETED"
    texts = user_texts(log)
    assert len(texts) == 2
    assert texts[0].startswith("[A2A inbound — message from a remote agent peer named 'ip:127.0.0.1'")
    assert texts[0].endswith("\n\nWhat can you do?")
    lines = [json.loads(x) for x in (home / "a2a_conversations" / f"{context}.jsonl").read_text().splitlines()]
    assert [(x["role"], x["text"]) for x in lines[:2]] == [("user", "What can you do?"),
                                                          ("agent", "I can search. Mail me at [redacted-email]")]
    assert (home / "a2a_audit.jsonl").exists()
    keys = json.loads((home / "sessions" / "sessions.json").read_text())
    assert f"agent:main:a2a:dm:{context}" in keys


def test_a_streamed_task(world: World) -> None:
    base, _home, _log = _start(world, [{"text": "streamed answer"}])
    status, raw = _call(base, "SendStreamingMessage", _message("stream it"))
    events = [json.loads(line[6:])["result"] for line in raw.splitlines() if line.startswith("data: ")]
    assert status == 200 and raw.rstrip().endswith(": done")
    assert events[0]["task"]["status"]["state"] == "TASK_STATE_SUBMITTED"
    assert events[1]["statusUpdate"]["status"]["state"] == "TASK_STATE_WORKING"
    assert events[2]["artifactUpdate"]["artifact"]["parts"][0]["text"] == "streamed answer"
    assert events[3]["statusUpdate"]["status"]["state"] == "TASK_STATE_COMPLETED"


def test_peers_are_who_their_token_says(world: World) -> None:
    base, _home, log = _start(world, [{"text": "hi alice"}], env={"A2A_PEER_TOKENS": "alice:tok1,bob:tok2"})
    assert _call(base, "SendMessage", _message("hello"))[0] == 401
    assert _call(base, "SendMessage", _message("hello"), token="nope")[0] == 401
    _status, answer = _call(base, "SendMessage", _message("hello"), token="tok1")
    task = answer["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    assert _call(base, "GetTask", {"id": task["id"]}, token="tok2")[1]["error"]["code"] == -32001
    assert _call(base, "GetTask", {"id": task["id"]}, token="tok1")[1]["result"]["id"] == task["id"]
    refused = _call(base, "SendMessage", _message("me too", task["contextId"], "b1"), token="tok2")[1]
    assert refused["result"]["task"]["status"]["state"] == "TASK_STATE_REJECTED"
    assert user_texts(log)[0].startswith("[A2A inbound — message from a remote agent peer named 'alice'")


def test_without_a_token_only_this_machine_may_ask(world: World) -> None:
    base, _home, _log = _start(world, [])
    assert _call(base, "GetTask", {"id": "x"}, headers={"Host": "evil.example"})[0] == 403
    status, answer = _call(base, "GetTask", {"id": "x"}, headers={"Origin": "https://evil.example"})
    assert status == 403 and "browser-originated" in answer["error"]["message"]
    assert _call(base, "GetTask", {"id": "x"})[1]["error"]["code"] == -32001
