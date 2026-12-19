"""A Desktop reply's push says whether the person is at a computer, as `main`'s does (`desktop_active`), and stays
quiet when the push platform's `quiet_while_active` says so.

`main`'s gateway keeps, per client connection, when the person last gave input there (their own requests, and the
client's `client.activity` reports: gateway/session_presence.py) and hands the mobile connector the turn's client
(`turn_client()`) and every connected client's presence (`active_clients()`); the connector marks a Desktop reply
`desktop_active` when the turn came from a computer and a computer's person gave input less than `active_seconds`
ago and it can alert them (push/adapter.py `_desktop_active`). The relay reads that field.

This tree runs a real turn through its RPC server (`python -m hermes.rpc --stdio`) announced as a Desktop (or the
terminal UI) with a scripted model; while the turn's one tool waits on a pipe the test holds, the client sends its
`client.activity` report, so the report lands between the person's message and the turn's end. `main`'s side
(main_mobile_presence.py, under b.sh) builds the same connection's presence with `main`'s own session_presence
(the message as input, then the same report) and calls the connector's turn hooks with those facts. The relay's
notifications must be equal, `desktop_active` included, or both absent.
"""

import contextlib
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.differential.test_plugins_mobile_push_vs_main import (
    HERE,
    INSTALL_KEY,
    PLUGIN,
    REPLY,
    Relay,
    _paired,
    opened,
)
from tests.e2e import fake_provider
from tests.e2e.test_rpc_conversation import Peer
from websockets.sync.client import ClientConnection, connect
from websockets.typing import Subprotocol

pytestmark = [pytest.mark.platforms("posix"),
              pytest.mark.skipif(not os.environ.get("HERMES_BASELINE"), reason="HERMES_BASELINE is not set"),
              pytest.mark.skipif(not (PLUGIN / "plugin.yaml").is_file(), reason="no hermes-official-plugins checkout")]

SESSION = "chat-p"
NAMED = {"sessions": [SESSION], "idle_seconds": 0, "basis": "page"}
# name: (client the connection announces, its report during the turn or None, platforms.push settings, pushed)
CASES: dict[str, tuple[str, dict[str, Any] | None, dict[str, Any], bool]] = {
    "typed-there": ("desktop", None, {}, True),
    "quiet-while-active": ("desktop", None, {"quiet_while_active": True}, False),
    "quiet-off": ("desktop", None, {"quiet_while_active": "no"}, True),
    "cannot-alert": ("desktop", {**NAMED, "can_alert": False}, {}, True),
    "can-alert": ("desktop", {**NAMED, "basis": "system", "can_alert": True}, {"quiet_while_active": "yes"}, False),
    "away": ("desktop", {"sessions": [], "idle_seconds": 0, "basis": "system", "away": True}, {}, True),
    "withdrawn": ("desktop", {"sessions": [], "idle_seconds": 5, "basis": "page"}, {}, True),
    "empty-but-alerting": ("desktop", {"sessions": [], "idle_seconds": 5, "basis": "page", "can_alert": True}, {},
                           True),
    "past-the-threshold": ("desktop", None, {"active_seconds": 0.000001}, True),
    "unusable-threshold": ("desktop", None, {"active_seconds": "soon", "quiet_while_active": 1}, False),
    "terminal-ui": ("tui", None, {"quiet_while_active": True}, True),
    # Refused (an id over 256 characters, more than 16 ids: `main` 09136943b6): nothing changes.
    "id-too-long": ("desktop", {**NAMED, "sessions": ["x" * 257], "can_alert": False}, {}, True),
    "too-many": ("desktop", {**NAMED, "sessions": [f"s{i}" for i in range(17)], "can_alert": False}, {}, True),
}
REFUSED = frozenset({"id-too-long", "too-many"})
# A turn Hermes starts itself when a background process the Desktop's turn started finishes (main's
# `process_notification`): its reply reads as a Desktop reply while someone is at a computer.
NOTICE_CASES: dict[str, tuple[str, dict[str, Any] | None, dict[str, Any], bool]] = {
    "notice-at-the-computer": ("desktop", None, {}, True),
    "notice-quiet": ("desktop", None, {"quiet_while_active": True}, False),
    "notice-away": ("desktop", {"sessions": [], "idle_seconds": 0, "basis": "system", "away": True}, {}, True),
    "notice-in-the-terminal-ui": ("tui", None, {}, True),
    "notice-away-then-relayed": ("desktop", {"sessions": [], "idle_seconds": 0, "basis": "system", "away": True}, {},
                                 True),
}
# After its report the Desktop's connection also sends a `turn.send` with `notice: true` to another chat (a
# routine's result a program relays, as the gateway's Bot Chat admits in process): not the person's hand, so they
# still read as away. `main` only ever touched presence for a person's own prompt: its facts are notice-away's.
RELAYED = frozenset({"notice-away-then-relayed"})


@pytest.fixture
def relay() -> Iterator[Relay]:
    server = Relay()
    yield server
    server.server.shutdown()
    server.server.server_close()


# The identity `main`'s client announces for each (`client.capabilities`): the kind is what the connector reads.
IDENTITIES = {"desktop": {"name": "hermes-desktop", "kind": "desktop"}, "tui": {"name": "hermes-tui", "kind": "tui"}}


def _main(tmp_path: Path, relay: Relay, case: str, *, origin: str = "") -> list[dict[str, Any]]:
    """`main`'s connector told the turn ended, its gateway's facts built from the case; *origin*: a turn Hermes
    started itself for a notification (no client sent it; `turn_origin()` names it)."""
    client, report, settings, _pushed = (NOTICE_CASES if origin else CASES)[case]
    key = "refused" if case in REFUSED else "report"
    actions: list[dict[str, Any]] = [{"input": True}, *([{key: report}] if report is not None else [])]
    facts = {"session_id": SESSION, "platform": client, "reply": REPLY,
             "turn_client": None if origin else IDENTITIES[client], "turn_origin": origin or None,
             "connections": [{"identity": IDENTITIES[client], "actions": actions}], "settings": settings}
    return _main_facts(tmp_path, relay, facts)


def _main_facts(tmp_path: Path, relay: Relay, facts: dict[str, Any]) -> list[dict[str, Any]]:
    """`main`'s connector told a turn ended with *facts* (main_mobile_presence.py's CASE_JSON)."""
    home = tmp_path / "main"
    _paired(home, relay)
    prefix = os.environ["HERMES_BASELINE"].split()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHONPATH"))}
    env.update(BENCH_HOME=str(home), HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(tmp_path / "rt"),
               HERMES_MOBILE_PUSH_RELAY_URL=relay.url, HERMES_MOBILE_PUSH_INSTALL_KEY=INSTALL_KEY)
    before = len(relay.received)
    done = subprocess.run([*prefix, str(HERE / "main_mobile_presence.py"), str(PLUGIN), json.dumps(facts)],
                          env=env, capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    return [opened(sent) for sent in relay.received[before:]]


def _release(gate: Path) -> None:
    """End a tool still reading *gate* (a test that failed before writing it): open it for writing without waiting,
    which works only while a reader holds it, and close it at once, so the reader sees its end."""
    with contextlib.suppress(OSError):
        os.close(os.open(gate, os.O_WRONLY | os.O_NONBLOCK))


def _stopped(proc: subprocess.Popen[bytes]) -> None:
    """The server gone: it exits once its stdin closes (the plugin's hooks and its delivery thread finish first);
    one that does not within a minute is killed, so a failing case leaves nothing running."""
    try:
        proc.wait(timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=60)
        raise


def _settings_yaml(settings: dict[str, Any]) -> str:
    if not settings:
        return ""
    return "platforms:\n  push:\n    extra:\n" + "".join(f"      {k}: {json.dumps(v)}\n" for k, v in settings.items())


def _ours(tmp_path: Path, relay: Relay, case: str) -> list[dict[str, Any]]:
    client, report, settings, pushed = CASES[case]
    home = tmp_path / "ours"
    _paired(home, relay)
    gate = tmp_path / "gate"
    os.mkfifo(gate)
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": f"cat {gate}"}}]}, {"text": REPLY}]
    model = fake_provider.serve(steps, tmp_path / "model.jsonl")
    (home / "config.yaml").write_text("plugins:\n  enabled: [hermes-mobile-app-connector]\nmodel:\n  provider: custom\n"
                                      f"  default: fake\n  base_url: http://127.0.0.1:{model.server_address[1]}/v1\n"
                                      + _settings_yaml(settings))
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(home), "TZ": "UTC"}
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=tmp_path)
    assert proc.stdin is not None and proc.stdout is not None
    stdin, stdout = proc.stdin, proc.stdout

    def send(text: str) -> None:
        stdin.write(text.encode() + b"\n")
        stdin.flush()

    before = len(relay.received)
    relay.arrived.clear()
    try:
        peer = Peer(send, lambda timeout: stdout.readline().decode())
        peer.call("hello", {"protocol": 1, "client": client})
        peer.call("session.follow", {"session": SESSION})
        peer.call("turn.send", {"session": SESSION, "request": "r1", "text": "How is the disk?",
                                "create": {"source": client}})
        peer.until("tool.started", timeout=120)
        if report is not None and case in REFUSED:
            ident = peer.request("client.activity", report)
            peer.pump(lambda: ident in peer.replies)
            assert peer.replies.pop(ident)["error"]["data"] == {"kind": "invalid_params", "path": "$.sessions"}
        elif report is not None:   # while the tool waits: after the person's message, before the turn's end
            assert peer.call("client.activity", report) == {"ok": True}
        with gate.open("w") as release:
            release.write("ok\n")
        assert peer.until("turn.finished", timeout=120)["event"]["outcome"] == "answered"
        if pushed:
            assert relay.arrived.wait(60), "no notification reached the relay"
    finally:
        _release(gate)
        stdin.close()
        _stopped(proc)
        model.shutdown()
        model.server_close()
    return [opened(sent) for sent in relay.received[before:]]


@pytest.mark.parametrize("case", list(CASES))
def test_a_replys_push_knows_whether_the_person_is_at_a_computer_as_with_main(tmp_path: Path, relay: Relay,
                                                                               case: str) -> None:
    client, _report, _settings, pushed = CASES[case]
    theirs = _main(tmp_path, relay, case)
    ours = _ours(tmp_path, relay, case)
    assert ours == theirs, json.dumps({"ours": ours, "main": theirs}, indent=1, sort_keys=True)
    assert len(theirs) == int(pushed)
    if theirs:
        public = theirs[0]["public"]["hermes"]
        expected = case in {"typed-there", "quiet-off", "empty-but-alerting", "id-too-long", "too-many"}
        assert public.get("desktop_active") == (None if client == "tui" else expected), public


def _ours_notice(tmp_path: Path, relay: Relay, case: str) -> list[dict[str, Any]]:
    """The person's turn starts a background process that waits on a pipe and is to notify on exit; after that turn
    ended (and the client's report, if any, landed) the test lets the process end, and its notice runs as a turn
    of its own. What reached the relay for that second turn's reply."""
    client, report, settings, pushed = NOTICE_CASES[case]
    home = tmp_path / "ours"
    _paired(home, relay)
    gate = tmp_path / "gate"
    os.mkfifo(gate)
    started = {"tool_calls": [{"name": "terminal", "arguments": {"command": f"cat {gate}", "background": True,
                                                                  "notify_on_complete": True}}]}
    relayed = [{"text": "Noted."}] if case in RELAYED else []
    model = fake_provider.serve([started, {"text": "It is running."}, *relayed, {"text": REPLY}],
                                tmp_path / "model.jsonl")
    (home / "config.yaml").write_text("plugins:\n  enabled: [hermes-mobile-app-connector]\nmodel:\n  provider: custom\n"
                                      f"  default: fake\n  base_url: http://127.0.0.1:{model.server_address[1]}/v1\n"
                                      + _settings_yaml(settings))
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(home), "TZ": "UTC"}
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=tmp_path)
    assert proc.stdin is not None and proc.stdout is not None
    stdin, stdout = proc.stdin, proc.stdout

    def send(text: str) -> None:
        stdin.write(text.encode() + b"\n")
        stdin.flush()

    def finished() -> list[dict[str, Any]]:
        return [e["event"] for e in peer.events if e["event"]["kind"] == "turn.finished"]

    before = len(relay.received)
    try:
        peer = Peer(send, lambda timeout: stdout.readline().decode())
        peer.call("hello", {"protocol": 1, "client": client})
        peer.call("session.follow", {"session": SESSION})
        peer.call("turn.send", {"session": SESSION, "request": "r1", "text": "Watch the disk.",
                                "create": {"source": client}})
        peer.pump(lambda: len(finished()) >= 1, timeout=120)
        if report is not None:
            assert peer.call("client.activity", report) == {"ok": True}
        if case in RELAYED:
            peer.call("session.follow", {"session": "chat-n"})
            peer.call("turn.send", {"session": "chat-n", "request": "n1", "text": "The nightly backup finished.",
                                    "notice": True, "create": {"source": client}})
            peer.pump(lambda: len(finished()) >= 2, timeout=120)
        with gate.open("w") as release:
            release.write("done\n")
        turns = 3 if case in RELAYED else 2
        peer.pump(lambda: len(finished()) >= turns, timeout=120)
        assert [turn["outcome"] for turn in finished()[:turns]] == ["answered"] * turns
        if pushed:
            _await(relay, lambda: any(opened(sent)["private"]["body"] == PLAIN for sent in relay.received[before:]))
    finally:
        _release(gate)
        stdin.close()
        _stopped(proc)
        model.shutdown()
        model.server_close()
    return [n for n in map(opened, relay.received[before:]) if n["private"]["body"] == PLAIN]


PLAIN = "Done. The disk is at 61% — see the report."   # REPLY as the preview carries it


def _await(relay: Relay, done: Callable[[], bool], timeout: float = 60) -> None:
    """Until *done*, woken by each notification the relay records."""
    deadline = time.monotonic() + timeout
    while not done():
        relay.arrived.clear()
        if done():
            return
        assert relay.arrived.wait(max(0.0, deadline - time.monotonic())), "the notification never reached the relay"


@pytest.mark.parametrize("case", list(NOTICE_CASES))
def test_a_reply_hermes_started_itself_reads_as_a_desktop_reply_while_someone_is_there_as_with_main(
        tmp_path: Path, relay: Relay, case: str) -> None:
    pushed = NOTICE_CASES[case][3]
    theirs = _main(tmp_path, relay, case, origin="process_notification")
    ours = _ours_notice(tmp_path, relay, case)
    assert ours == theirs, json.dumps({"ours": ours, "main": theirs}, indent=1, sort_keys=True)
    assert len(theirs) == int(pushed)
    if theirs:
        public = theirs[0]["public"]["hermes"]
        expected = {"notice-at-the-computer": True, "notice-away": False, "notice-away-then-relayed": False}.get(case)
        assert public.get("desktop_active") == expected, public


def _socket(url: str, token: str, client: str) -> tuple[Peer, ClientConnection]:
    socket = connect(url, subprotocols=[Subprotocol("hermes.wire.v1"), Subprotocol(f"hermes.token.{token}")],
                     open_timeout=10)
    peer = Peer(socket.send, lambda timeout: str(socket.recv(timeout=timeout)))
    peer.call("hello", {"protocol": 1, "client": client})
    return peer, socket


# name: (a second Desktop's report while the first one's turn runs, or None: no second Desktop)
SOCKET_CASES: dict[str, dict[str, Any] | None] = {
    "sender-left-nobody-there": None,
    "sender-left-another-desktop-active": {**NAMED, "basis": "system", "can_alert": True},
    "sender-left-another-desktop-idle": {**NAMED, "idle_seconds": 400, "can_alert": True},
}


@pytest.mark.parametrize("case", list(SOCKET_CASES))
def test_a_desktop_that_left_before_the_reply_counts_as_main_counts_it(tmp_path: Path, relay: Relay,
                                                                      case: str) -> None:
    """Over the Desktop's own transport (`--ws`): the Desktop that sent the turn closes its connection before the
    turn ends; it is no longer there (main drops a closed transport from `active_clients()`), while another
    Desktop's report still counts: the reply is a desktop reply either way, at the computer only when someone is."""
    other = SOCKET_CASES[case]
    home = tmp_path / "ours"
    _paired(home, relay)
    gate = tmp_path / "gate"
    os.mkfifo(gate)
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": f"cat {gate}"}}]}, {"text": REPLY}]
    model = fake_provider.serve(steps, tmp_path / "model.jsonl")
    (home / "config.yaml").write_text("plugins:\n  enabled: [hermes-mobile-app-connector]\nmodel:\n  provider: custom\n"
                                      f"  default: fake\n  base_url: http://127.0.0.1:{model.server_address[1]}/v1\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(home), "TZ": "UTC"}
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--ws", "127.0.0.1:0"], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env=env, cwd=tmp_path)
    before = len(relay.received)
    relay.arrived.clear()
    try:
        assert proc.stdout is not None
        ready = json.loads(proc.stdout.readline())
        sender, sender_socket = _socket(ready["url"], ready["token"], "desktop")
        watcher, _ = _socket(ready["url"], ready["token"], "desktop" if other is not None else "e2e-watcher")
        watcher.call("session.follow", {"session": SESSION})
        sender.call("turn.send", {"session": SESSION, "request": "r1", "text": "How is the disk?",
                                  "create": {"source": "desktop"}})
        watcher.until("tool.started", timeout=120)
        if other is not None:
            assert watcher.call("client.activity", other) == {"ok": True}
        sender_socket.close()
        with gate.open("w") as release:
            release.write("ok\n")
        assert watcher.until("turn.finished", timeout=120)["event"]["outcome"] == "answered"
        _await(relay, lambda: len(relay.received) > before)
    finally:
        _release(gate)
        proc.terminate()
        _stopped(proc)
        model.shutdown()
        model.server_close()
    ours = [opened(sent) for sent in relay.received[before:]]
    # main: the sender's transport is gone; the watcher is a Desktop only when the case has a second Desktop.
    connections = [] if other is None else [{"identity": IDENTITIES["desktop"], "actions": [{"report": other}]}]
    facts = {"session_id": SESSION, "platform": "desktop", "reply": REPLY, "turn_client": IDENTITIES["desktop"],
             "turn_origin": None, "connections": connections, "settings": {}}
    theirs = _main_facts(tmp_path, relay, facts)
    assert ours == theirs, json.dumps({"ours": ours, "main": theirs}, indent=1, sort_keys=True)
    assert theirs[0]["public"]["hermes"]["desktop_active"] is (case == "sender-left-another-desktop-active")

