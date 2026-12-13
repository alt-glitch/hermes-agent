"""A group's controls over the wire, on the real `hermes gateway run` (fake model): a member turn lost
with its gateway (SIGKILL mid-answer) is held after the restart, never failed, and only the user's Retry
or Discard of that exact attempt moves the room on.

main: gateway/session_hosted_controls.py (retry_room_task, discard_room_task, stale generations refused),
tui_gateway/hosted_room_driver.py `_reconcile_indeterminate` (an abandoned local attempt is deferred
`member_unavailable`, never failed).
"""

import json
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_gateway_profiles import HERMES, _configure, _env, _until, fake_provider, hermes

pytestmark = pytest.mark.platforms("posix")

type Call = Callable[..., dict[str, Any]]


@pytest.fixture
def gateway(tmp_path: Path) -> Iterator[tuple[Path, Callable[[], subprocess.Popen[str]], Call]]:
    # The first answer arrives only after the kill below: its gateway is gone by then.
    server = fake_provider.serve([{"text": "lost words", "delay": 8}, {"text": "retried words"},
                                  {"text": "peer words"}], tmp_path / "requests.jsonl")
    server.daemon_threads = False   # the delayed answer's thread is joined at the end, not left running
    model = server.server_address[1]
    root = tmp_path / "hermes"
    _configure(root, model, loopback=False)
    assert hermes(root, "profile", "create", "work").returncode == 0
    _configure(root / "profiles" / "work", model, loopback=False)
    procs: list[subprocess.Popen[str]] = []

    def start() -> subprocess.Popen[str]:
        proc = subprocess.Popen([HERMES, "gateway", "run"], env=_env(root), stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, text=True)
        procs.append(proc)
        log = root / "logs" / "gateway.log"
        _until(lambda: (log.exists() and log.read_text().count("Press Ctrl+C to stop") == len(procs))
               or proc.poll() is not None, 40)
        assert proc.poll() is None
        return proc

    def call(method: str, **params: object) -> dict[str, Any]:
        from websockets.sync.client import connect

        address = json.loads(hermes(root, "gateway", "attach", "--json").stdout.strip().splitlines()[-1])
        with connect(address["url"], subprotocols=address["protocols"], open_timeout=5) as websocket:
            websocket.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "hello",
                                       "params": {"client": "desktop", "protocol": 1}}))
            websocket.recv(timeout=5)
            websocket.send(json.dumps({"jsonrpc": "2.0", "id": 2, "method": method, "params": params}))
            while True:
                reply = json.loads(websocket.recv(timeout=5))
                if reply.get("id") == 2:
                    return reply

    yield root, start, call
    for proc in procs:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=30)
    server.shutdown()
    server.server_close()


def _lose_a_turn(root: Path, start: Callable[[], subprocess.Popen[str]], call: Call, text: str) -> dict[str, Any]:
    """Post *text*, kill the gateway while the first member's model call is in flight, restart it, and
    return the held activity it reports."""
    first = start()
    members = [{"profile": name, "handle": name, "display_name": name.title()} for name in ("default", "work")]
    group = call("groups.create", room_id="desk", name="Desk", members=members)["result"]
    post = dict(room_id="desk", epoch=group["epoch"], revision=group["revision"], request="first", text=text)
    assert call("groups.send", **post)["result"] == {"seq": 1, "duplicate": False}
    requests = root.parent / "requests.jsonl"
    _until(lambda: requests.exists() and '"tools"' in requests.read_text(), 30)
    first.kill()
    first.wait(timeout=10)
    start()
    _until(lambda: bool((call("groups.log", room_id="desk")["result"]["activity"] or {}).get("held")), 30)
    log = call("groups.log", room_id="desk")["result"]
    assert [(e["kind"], e["text"]) for e in log["events"]] == [
        ("message.user", text), ("turn.deferred", "Turn deferred")]
    return log["activity"]


def _settled(call: Call) -> list[tuple[str, str, str]]:
    _until(lambda: not call("groups.log", room_id="desk")["result"]["pending"], 30)
    return [(e["kind"], e["author"], e["text"]) for e in call("groups.log", room_id="desk")["result"]["events"]]


def test_a_turn_lost_with_the_gateway_is_held_and_retried_once(gateway) -> None:
    root, start, call = gateway
    held = _lose_a_turn(root, start, call, "@work check the desk")
    assert (held["member"], held["attempt"], held["answering"]) == ("work", 1, None)
    turn = dict(room_id="desk", task=held["task"])
    assert call("groups.retry", **turn, attempt=2)["error"]["data"]["kind"] == "conflict"
    stale = call("groups.approve", **turn, attempt=1, prompt="p", decision="once")
    assert stale["error"]["data"]["kind"] == "conflict"
    assert call("groups.retry", **turn, attempt=1)["result"] == {"ok": True}
    assert call("groups.retry", **turn, attempt=1)["error"]["data"]["kind"] == "conflict"
    events = _settled(call)
    assert [(kind, text) for kind, _, text in events[2:]] == [
        ("message.member", "retried words"), ("turn.settled", "")]
    assert events[2][1] == "work"


def test_a_discarded_turn_lets_the_next_member_answer(gateway) -> None:
    root, start, call = gateway
    held = _lose_a_turn(root, start, call, "@default @work check the desk")
    assert held["member"] == "default"
    assert call("groups.discard", room_id="desk", task=held["task"], attempt=1)["result"] == {"ok": True}
    again = call("groups.discard", room_id="desk", task=held["task"], attempt=1)
    assert again["error"]["data"]["kind"] == "conflict"
    events = _settled(call)
    assert [(kind, author, text) for kind, author, text in events[2:] if kind != "turn.settled"] == [
        ("turn.cancelled", events[2][1], "Discarded"), ("message.member", "work", "retried words")]
