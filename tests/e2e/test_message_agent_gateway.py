"""Bot Mode's `message_agent` end to end on the real `hermes gateway run` (fake model): the root's Bot Chat asks
its teammate `scribe`; the message lands in scribe's Bot Chat signed as main signs it, scribe answers, and the answer
wakes the root's Bot Chat, whose agent then relays it.

main: tools/message_agent_tool.py, bots/dm_delivery.py (live owner admission, ack `queued`, the runner whose output
is the sender's wake), bots/dm_outcome.py ("@scribe answered.").
"""

import json
import sqlite3
import subprocess
from collections.abc import Generator, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import fake_provider
from tests.integration.test_gateway_profiles import HERMES, _env, _until, hermes

pytestmark = pytest.mark.platforms("posix")

ASK = "please ask scribe for a title"
CALL = {"when": ASK, "tool_calls": [{"name": "message_agent",
                                     "arguments": {"target": "scribe", "message": "Title for the spring plan?"}}]}
STEPS = [CALL, {"when": ASK, "text": "Asked scribe."}, {"when": "Message from", "text": "Title: Green Shoots"},
         {"when": ASK, "text": "Scribe suggests Green Shoots."}]


@contextmanager
def _gateway(tmp_path: Path, steps: list[dict[str, Any]]) -> Generator[Path]:
    model = fake_provider.serve(steps, tmp_path / "model.jsonl")
    root = tmp_path / "hermes"
    root.mkdir()
    assert hermes(root, "profile", "create", "scribe").returncode == 0
    config = f"model:\n  provider: custom\n  default: fake\n  base_url: http://127.0.0.1:{model.server_address[1]}/v1\n"
    for home in (root, root / "profiles" / "scribe"):
        (home / "config.yaml").write_text(config)
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake\n")
    (root / "profile.yaml").write_text("ui_meta:\n  hermes-bots:\n    title: Chief\n")
    proc = subprocess.Popen([HERMES, "gateway", "run"], env=_env(root), stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, text=True)
    log = root / "logs" / "gateway.log"
    _until(lambda: (log.exists() and "Press Ctrl+C to stop" in log.read_text()) or proc.poll() is not None, 40)
    try:
        assert proc.poll() is None
        yield root
    finally:
        proc.terminate()
        proc.wait(timeout=30)
        model.shutdown()
        model.server_close()


@pytest.fixture
def root(tmp_path: Path) -> Iterator[Path]:
    with _gateway(tmp_path, STEPS) as root:
        yield root


def _call(root: Path, method: str, **params: object) -> Any:
    from websockets.sync.client import connect

    address = json.loads(hermes(root, "gateway", "attach", "--json").stdout.strip().splitlines()[-1])
    with connect(address["url"], subprotocols=address["protocols"], open_timeout=5) as websocket:
        websocket.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "hello",
                                   "params": {"client": "desktop", "protocol": 1}}))
        websocket.recv(timeout=5)
        websocket.send(json.dumps({"jsonrpc": "2.0", "id": 2, "method": method, "params": params}))
        while True:
            reply = json.loads(websocket.recv(timeout=10))
            if reply.get("id") == 2:
                assert "result" in reply, reply
                return reply["result"]


def _bot_chat(home: Path) -> list[tuple[str, str]]:
    with closing(sqlite3.connect(home / "state.db")) as conn:
        return conn.execute("SELECT m.role, COALESCE(m.content, '') FROM messages m JOIN sessions s ON s.id = "
                            "m.session_id WHERE s.title = 'Bot Chat' ORDER BY m.id").fetchall()


def test_a_teammate_answer_wakes_the_asking_bot_chat(root: Path) -> None:
    chat = _call(root, "bots.open")["session"]
    _call(root, "turn.send", session=chat["id"], request="ask-1", text=ASK)
    _until(lambda: ("assistant", "Scribe suggests Green Shoots.") in _bot_chat(root), 90)
    scribe = _bot_chat(root / "profiles" / "scribe")
    assert scribe[0] == ("user", "Message from 🤖 Chief (@hermes): Title for the spring plan?")
    assert ("assistant", "Title: Green Shoots") in scribe
    mine = _bot_chat(root)
    ack = json.loads(next(text for role, text in mine if role == "tool"))
    assert (ack["status"], ack["to"]) == ("queued", "@scribe")
    (wake,) = [text for role, text in mine if role == "user" and text.startswith("[IMPORTANT: Your message to")]
    body = json.loads(wake.split("Output:\n", 1)[1].removesuffix("]"))
    assert body == {"outcome": "@scribe answered.", "to": "@scribe", "delivery_id": ack["delivery_id"],
                    "status": "settled", "reply": "Title: Green Shoots"}
    assert [text for role, text in mine if role == "user"].count(ASK) == 1


def test_the_asking_bot_sees_its_request_on_the_wire_until_the_answer_wakes_it(tmp_path: Path) -> None:
    """main's `bot_delivery.list` over the gateway the desktop is attached to: the request reads `working` while
    scribe's turn runs, with the message as sent (no signature), and is gone once the answer woke the sender."""
    slow = [CALL, STEPS[1], STEPS[2] | {"delay": 6}, STEPS[3]]
    with _gateway(tmp_path, slow) as root:
        assert _call(root, "bots.deliveries") == {"sender": "default", "deliveries": []}
        chat = _call(root, "bots.open")["session"]
        _call(root, "turn.send", session=chat["id"], request="ask-1", text=ASK)
        _until(lambda: [r["state"] for r in _call(root, "bots.deliveries")["deliveries"]] == ["working"], 60)
        (row,) = _call(root, "bots.deliveries")["deliveries"]
        assert {k: row[k] for k in ("target", "target_handle", "state", "preview", "waiting_on", "reason")} == {
            "target": "scribe", "target_handle": "scribe", "state": "working",
            "preview": "Title for the spring plan?", "waiting_on": None, "reason": None}
        _until(lambda: ("assistant", "Scribe suggests Green Shoots.") in _bot_chat(root), 90)
        assert _call(root, "bots.deliveries")["deliveries"] == []
