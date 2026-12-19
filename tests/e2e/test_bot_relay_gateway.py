"""Bot Mode's relay between two installs on the real `hermes gateway run` (fake model), the test playing the desktop
that holds a socket to both: the root's Bot Chat on install A asks `scribe`, an agent on install B; A queues the
message, the desktop drains it, carries it into B, and writes B's answer back on A, which wakes A's Bot Chat.

main: tui_gateway/methods_bot_relay.py (the four doors), bots/relay.py (roster, outbox, replies, sender stamp),
bots/dm_delivery.py `_try_relay_delivery` (ack) and `_wait_reply_main` (the sender's wake), apps/desktop
plugins/hermes-bots/relay.ts (drain, deliver until settled or failed, reply).
"""

import json
import sqlite3
import subprocess
import time
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import fake_provider
from tests.integration.test_gateway_profiles import HERMES, _env, _until, hermes

pytestmark = pytest.mark.platforms("posix")

ASK = "please ask scribe for a title"
STEPS = [{"when": ASK, "tool_calls": [{"name": "message_agent",
                                       "arguments": {"target": "scribe", "message": "Title for the spring plan?"}}]},
         {"when": ASK, "text": "Asked scribe."}, {"when": "Message from", "text": "Title: Green Shoots"},
         {"when": ASK, "text": "Scribe suggests Green Shoots."}]
SCRIBE = {"profile": "scribe", "handle": "scribe", "connection_id": "mini", "connection_label": "Mac mini",
          "title": "Scribe", "online": True}
CHIEF = {"profile": "default", "handle": "hermes", "connection_id": "local", "connection_label": "This Mac",
         "title": "Chief"}


@contextmanager
def _install(root: Path, port: int, title: str, profiles: tuple[str, ...] = ()) -> Generator[Path]:
    root.mkdir(parents=True)
    for name in profiles:
        assert hermes(root, "profile", "create", name).returncode == 0
    config = f"model:\n  provider: custom\n  default: fake\n  base_url: http://127.0.0.1:{port}/v1\n"
    for home in (root, *(root / "profiles" / name for name in profiles)):
        (home / "config.yaml").write_text(config)
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake\n")
    (root / "profile.yaml").write_text(f"ui_meta:\n  hermes-bots:\n    title: {title}\n")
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


@pytest.fixture
def installs(tmp_path: Path) -> Generator[tuple[Path, Path]]:
    model = fake_provider.serve(STEPS, tmp_path / "model.jsonl")
    port = model.server_address[1]
    try:
        with _install(tmp_path / "a" / "hermes", port, "Chief") as a, \
                _install(tmp_path / "b" / "hermes", port, "Desk", ("scribe",)) as b:
            yield a, b
    finally:
        model.shutdown()
        model.server_close()


def _rpc(root: Path, method: str, **params: object) -> dict[str, Any]:
    """One call as the desktop makes it: the whole JSON-RPC reply, result or error."""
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
                return reply


@contextmanager
def _server_stream(root: Path) -> Generator[Any]:
    """A desktop's socket following the server stream (`session.follow` with no session)."""
    from websockets.sync.client import connect

    address = json.loads(hermes(root, "gateway", "attach", "--json").stdout.strip().splitlines()[-1])
    with connect(address["url"], subprotocols=address["protocols"], open_timeout=5) as websocket:
        websocket.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "hello",
                                   "params": {"client": "desktop", "protocol": 1}}))
        websocket.recv(timeout=5)
        websocket.send(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "session.follow",
                                   "params": {"session": None, "epoch": None, "after": None}}))
        while json.loads(websocket.recv(timeout=10)).get("id") != 2:
            pass
        yield websocket


def _server_events(websocket: Any, kind: str, seconds: float) -> list[dict[str, Any]]:
    """The server-stream events of *kind* seen within *seconds* (stops at the first)."""
    found: list[dict[str, Any]] = []
    deadline = time.monotonic() + seconds
    while not found and time.monotonic() < deadline:
        try:
            frame = json.loads(websocket.recv(timeout=max(0.1, deadline - time.monotonic())))
        except TimeoutError:
            break
        event = (frame.get("params") or {}).get("event") or {} if frame.get("method") == "event" else {}
        if event.get("kind") == kind:
            found.append(event)
    return found


def _call(root: Path, method: str, **params: object) -> Any:
    reply = _rpc(root, method, **params)
    assert "result" in reply, reply
    return reply["result"]


def _bot_chat(home: Path) -> list[tuple[str, str]]:
    with closing(sqlite3.connect(home / "state.db")) as conn:
        return conn.execute("SELECT m.role, COALESCE(m.content, '') FROM messages m JOIN sessions s ON s.id = "
                            "m.session_id WHERE s.title = 'Bot Chat' ORDER BY m.id").fetchall()


def _drained(root: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def some() -> bool:
        out[:] = _call(root, "bot_relay.outbox.drain")["envelopes"]
        return bool(out)

    _until(some, 60)
    return out


def test_a_message_to_an_agent_on_another_connection_is_carried_once_and_its_answer_wakes_the_sender(
        installs: tuple[Path, Path]) -> None:
    a, b = installs
    assert _call(a, "bot_relay.roster.sync", agents=[SCRIBE, {"profile": "bad name", "connection_id": "x"}]) == {
        "count": 1}
    assert _call(b, "bot_relay.roster.sync", agents=[CHIEF]) == {"count": 1}
    chat = _call(a, "bots.open")["session"]
    with _server_stream(a) as stream:
        _call(a, "turn.send", session=chat["id"], request="ask-1", text=ASK)
        # The desktop is told at once that A queued an envelope (main's push path, #93091), not at its next poll.
        assert _server_events(stream, "bot_relay.outbox.pending", 60) == [{"kind": "bot_relay.outbox.pending"}]

    (envelope,) = _drained(a)
    assert {k: envelope[k] for k in ("from_profile", "from_handle", "target_connection", "target_profile",
                                     "target_handle", "message")} == {
        "from_profile": "default", "from_handle": "hermes", "target_connection": "mini", "target_profile": "scribe",
        "target_handle": "scribe", "message": "Message from 🤖 Chief (@hermes): Title for the spring plan?"}
    # A claimed envelope with no reply yet is handed out again at every drain: a lost deliver never drops it.
    assert [e["id"] for e in _call(a, "bot_relay.outbox.drain")["envelopes"]] == [envelope["id"]]

    carry = {"id": envelope["id"], "profile": envelope["target_profile"], "message": envelope["message"],
             "from_profile": envelope["from_profile"], "from_handle": envelope["from_handle"],
             "from_connection": "local"}
    receipts: list[dict[str, Any]] = []

    def answered() -> bool:
        receipts.append(_call(b, "bot_relay.deliver", **carry))
        return receipts[-1]["status"] in ("settled", "failed")

    _until(answered, 90)
    assert {r["status"] for r in receipts} <= {"queued", "claimed", "settled"}
    assert receipts[-1] == {
        "status": "settled", "delivery_id": envelope["id"], "admission_id": "relay:" + envelope["id"],
        "refused": False, "reply": "Title: Green Shoots", "error": "", "reason": ""}
    # Delivered as often as the desktop asked, admitted once; the sender is named as B can answer it (#103731).
    assert [text for role, text in _bot_chat(b / "profiles" / "scribe") if role == "user"] == [
        "Message from 🤖 Chief (@chief): Title for the spring plan?"]
    assert _call(b, "bot_relay.deliver", **carry)["status"] == "settled"

    assert _call(a, "bot_relay.reply", id=envelope["id"], reply=receipts[-1]["reply"]) == {"ok": True}
    _until(lambda: ("assistant", "Scribe suggests Green Shoots.") in _bot_chat(a), 90)
    mine = _bot_chat(a)
    ack = json.loads(next(text for role, text in mine if role == "tool"))
    assert {k: ack.get(k) for k in ("status", "delivery_id", "to")} == {
        "status": "queued", "delivery_id": envelope["id"], "to": "@scribe on Mac mini"}
    (wake,) = [text for role, text in mine if role == "user" and text.startswith("[IMPORTANT: Your message to")]
    assert wake == ("[IMPORTANT: Your message to @scribe on Mac mini is done.\nOutput:\n"
                    "Reply from @scribe on mini:\nTitle: Green Shoots]")
    assert _call(a, "bot_relay.outbox.drain")["envelopes"] == []


def test_the_relay_doors_refuse_what_they_cannot_carry(installs: tuple[Path, Path]) -> None:
    """main's refusals, with the reason code its desktop branches on in `data.reason`."""
    _a, b = installs
    bad = _rpc(b, "bot_relay.deliver", id="not-hex", profile="scribe", message="hi")
    assert bad["error"]["data"]["reason"] == "invalid_params"
    nobody = _rpc(b, "bot_relay.deliver", id="0" * 32, profile="ghost", message="hi")
    assert nobody["error"]["data"]["reason"] == "unknown_profile"
    assert "error" in _rpc(b, "bot_relay.reply", id="../escape", reply="x")


def test_the_drain_expires_by_the_profile_s_bot_mode_ttl(installs: tuple[Path, Path]) -> None:
    """main reads `bot_mode.envelope_ttl_seconds` at each drain; 0 turns the expiry off."""
    a, _b = installs
    outbox = a / "bot_relay" / "outbox"
    outbox.mkdir(parents=True)
    # Past the default 900 s TTL, inside the sender's reply wait (a claimed envelope is handed out until then).
    old = {"id": "c" * 32, "created_at": int(time.time()) - 1000, "canonical_delivery_v1": True,
           "from_profile": "default", "from_handle": "hermes", "target_connection": "mini",
           "target_profile": "scribe", "target_handle": "scribe", "message": "queued a while ago"}
    (outbox / f"{old['id']}.json").write_text(json.dumps(old))
    with (a / "config.yaml").open("a") as config:
        config.write("bot_mode:\n  envelope_ttl_seconds: 0\n")
    assert [e["id"] for e in _call(a, "bot_relay.outbox.drain")["envelopes"]] == [old["id"]]
    (outbox / f"{'d' * 32}.json").write_text(json.dumps(old | {"id": "d" * 32}))
    (a / "config.yaml").write_text((a / "config.yaml").read_text().replace("envelope_ttl_seconds: 0",
                                                                         "envelope_ttl_seconds: 900"))
    assert [e["id"] for e in _call(a, "bot_relay.outbox.drain")["envelopes"]] == [old["id"]]   # d expired
    reply = json.loads((a / "bot_relay" / "replies" / f"{'d' * 32}.json").read_text())
    assert reply["reason"] == "queued_expired" and "NOT delivered" in reply["error"]
