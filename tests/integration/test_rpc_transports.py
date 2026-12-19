"""The real server process over stdio and over WebSocket: framing, hello gating, error kinds, token
refusal, session verbs on a real `state.db`, `ensure` reusing one background server."""

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import psutil
import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect
from websockets.typing import Subprotocol

from hermes.core.fs import FileLock
from hermes.core.home import Home, ProfileId, ProfileRetired
from hermes.rpc.transport import daemon
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state

SUBPROTOCOL = Subprotocol("hermes.wire.v1")


def environ(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(home), TZ="UTC")
    return env


def seed(home: Path, count: int) -> None:
    store = SessionStore(open_state(home))
    for index in range(count):
        record = SessionRecord(id=f"s{index:03d}", source="cli", model="m", started_at=1000.0 + index, cwd="/",
                               profile_name="default", user_id=None, system_prompt="p", tool_surface="[]",
                               billing_provider="custom", billing_base_url="http://x")
        store.create(record, MessageRecord(role="user", content=f"hello number {index}", timestamp=1000.0 + index))
    store.db.close()


class Stdio:
    def __init__(self, home: Path) -> None:
        self.proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environ(home), cwd=home)
        self.next_id = 0
        self.events: list[dict[str, Any]] = []

    def send(self, payload: dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write((json.dumps(payload) + "\n").encode())
        self.proc.stdin.flush()

    def read(self) -> dict[str, Any]:
        assert self.proc.stdout is not None
        line = self.proc.stdout.readline()
        assert line, self.proc.stderr.read().decode() if self.proc.stderr else "eof"
        return json.loads(line)

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}})
        while True:
            message = self.read()
            if message.get("method") == "event":
                self.events.append(message["params"])
                continue
            assert message["id"] == self.next_id
            return message

    def close(self) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.close()
        assert self.proc.wait(timeout=10) == 0


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    return path


def test_stdio_framing_hello_gating_and_errors(home: Path) -> None:
    seed(home, 3)
    client = Stdio(home)
    try:
        assert client.call("sessions.list")["error"]["data"]["kind"] == "protocol"
        hello = client.call("hello", {"protocol": 1, "client": "test"})["result"]
        assert hello["profile"] == "default" and hello["pid"] == client.proc.pid
        assert client.call("hello", {"protocol": 99, "client": "test"})["error"]["data"]["kind"] == "protocol"
        listed = client.call("sessions.list", {"limit": 2})["result"]
        assert [s["id"] for s in listed["sessions"]] == ["s002", "s001"] and listed["next"]
        rest = client.call("sessions.list", {"limit": 2, "before": listed["next"]})["result"]
        assert [s["id"] for s in rest["sessions"]] == ["s000"] and rest["next"] is None
        bad = client.call("sessions.list", {"limit": "ten"})["error"]
        assert bad["data"] == {"kind": "invalid_params", "path": "$.limit"}
        assert client.call("sessions.lst")["error"]["data"]["kind"] == "method_not_found"
        assert client.call("sessions.get", {"session": "nope"})["error"]["data"]["kind"] == "not_found"
        client.send({"jsonrpc": "2.0", "id": 99})
        assert client.read()["error"]["data"]["kind"] == "invalid_request"
        assert client.proc.stdin is not None
        client.proc.stdin.write(b"{not json\n")
        client.proc.stdin.flush()
        assert client.read()["error"]["data"]["kind"] == "parse_error"
    finally:
        client.close()


def test_stdio_rename_is_pushed_to_followers_before_the_reply(home: Path) -> None:
    seed(home, 1)
    client = Stdio(home)
    try:
        client.call("hello", {"protocol": 1, "client": "test"})
        following = client.call("session.follow", {"session": None})["result"]
        assert following["head"] == 0 and client.events[-1]["event"]["kind"] == "reset"
        renamed = client.call("sessions.update", {"session": "s000", "title": "Trip plans"})["result"]
        assert renamed["title"] == "Trip plans"
        change = client.events[-1]
        assert change["seq"] == 1 and change["event"] == {"kind": "sessions.changed", "session": "s000",
                                                          "change": "updated"}
    finally:
        client.close()


@pytest.fixture
def ws_server(home: Path) -> Iterator[tuple[str, str]]:
    env = environ(home) | {"HERMES_RPC_TOKEN": "secret-token"}
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--ws", "127.0.0.1:0"], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env, cwd=home)
    assert proc.stdout is not None
    ready = json.loads(proc.stdout.readline())
    try:
        yield ready["url"], ready["token"]
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_websocket_refuses_a_wrong_token_and_serves_the_right_one(home: Path, ws_server: tuple[str, str]) -> None:
    seed(home, 2)
    url, token = ws_server
    with pytest.raises(InvalidStatus):
        connect(url, subprotocols=[SUBPROTOCOL, Subprotocol("hermes.token.wrong")], open_timeout=5)
    auth = Subprotocol(f"hermes.token.{token}")
    with connect(url, subprotocols=[SUBPROTOCOL, auth], open_timeout=5) as socket:
        assert socket.subprotocol == SUBPROTOCOL
        socket.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "hello",
                                "params": {"protocol": 1, "client": "test"}}))
        socket.send(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "sessions.list", "params": {}}))
        replies = {r["id"]: r for r in (json.loads(socket.recv(timeout=5)) for _ in range(2))}
        assert replies[1]["result"]["profile"] == "default"
        assert [s["id"] for s in replies[2]["result"]["sessions"]] == ["s001", "s000"]


def test_a_remote_backend_is_dialed_at_api_ws_and_streams_media_by_range(home: Path, ws_server: tuple[str, str],
                                                                          tmp_path: Path) -> None:
    """What desktop-main's remote connection uses: the wire at `<base>/api/ws`, and
    `GET /api/files/stream?path=` (bearer token, media types only, byte ranges) for `hermes-media://remote`."""
    import urllib.error
    import urllib.request

    url, token = ws_server
    protocols: Any = [SUBPROTOCOL, f"hermes.token.{token}"]
    with connect(url + "api/ws", subprotocols=protocols, open_timeout=5) as socket:
        socket.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "hello",
                                "params": {"protocol": 1, "client": "t"}}))
        assert json.loads(socket.recv(timeout=5))["result"]["profile"] == "default"
    clip, notes = tmp_path / "clip.mp4", tmp_path / "notes.txt"
    clip.write_bytes(bytes(range(256)) * 40)
    notes.write_text("secret")
    origin = url.replace("ws://", "http://").rstrip("/")

    def get(path: Path, bearer: str = token, byte_range: str | None = None) -> tuple[int, dict[str, str], bytes]:
        from urllib.parse import quote

        request = urllib.request.Request(f"{origin}/api/files/stream?path={quote(str(path))}",
                                         headers={"Authorization": f"Bearer {bearer}",
                                                  **({"Range": byte_range} if byte_range else {})})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers), error.read()

    status, headers, body = get(clip)
    assert (status, headers["Content-Type"], body) == (200, "video/mp4", clip.read_bytes())
    status, headers, body = get(clip, byte_range="bytes=100-199")
    assert (status, headers["Content-Range"], body) == (206, "bytes 100-199/10240", clip.read_bytes()[100:200])
    assert get(clip, byte_range="bytes=-16")[2] == clip.read_bytes()[-16:]
    assert get(clip, byte_range="bytes=99999-")[0] == 416
    assert get(notes)[0] == 403 and get(clip, bearer="wrong")[0] == 401 and get(tmp_path / "gone.mp4")[0] == 404


def test_ensure_starts_one_server_and_attach_hands_out_single_use_tickets(home: Path) -> None:
    """The desktop's start contract through the real `hermes` command: `gateway ensure --json`
    prints a credential-free verdict and reuses one detached server; `gateway attach --start --json`
    adds a ticket that opens exactly one WebSocket (offered as the second subprotocol)."""
    env = environ(home)
    hermes = str(Path(sys.executable).with_name("hermes"))

    def run(*argv: str) -> tuple[dict[str, Any], int]:
        done = subprocess.run([hermes, "--profile", "default", "gateway", *argv], env=env, capture_output=True,
                              text=True, timeout=60, check=False)
        return json.loads(done.stdout.strip().splitlines()[-1]), done.returncode

    first, code = run("ensure", "--json")
    record = json.loads((home / "rpc" / "endpoint.json").read_text())
    try:
        assert code == 0 and first == {"state": "ready", "reason_code": None, "endpoint": first["endpoint"]}, first
        assert record["token"] not in json.dumps(first)
        assert (home / "rpc" / "endpoint.json").stat().st_mode & 0o777 == 0o600
        assert run("ensure", "--json") == (first, 0)
        attached, code = run("attach", "--start", "--json")
        assert code == 0 and attached["endpoint"] == first["endpoint"]
        assert attached["url"] == first["endpoint"]["ws_url"]
        assert attached["protocols"] == [SUBPROTOCOL, f"hermes.token.{attached['ticket']}"]
        with connect(attached["url"], subprotocols=attached["protocols"], open_timeout=5) as socket:
            socket.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "hello",
                                    "params": {"protocol": 1, "client": "test"}}))
            assert json.loads(socket.recv(timeout=5))["result"]["pid"] == record["process"]["pid"]
        with pytest.raises(InvalidStatus):  # a ticket opens one socket only
            connect(attached["url"], subprotocols=attached["protocols"], open_timeout=5)
        assert run("ensure", "--timeout", "never") == (
            {"state": "inaccessible", "reason_code": "invalid_invocation", "endpoint": None}, 2)
    finally:
        os.kill(record["process"]["pid"], signal.SIGTERM)
        time.sleep(0.2)


MAIN_INDEX = "idx_sessions_started"  # one of main's own objects: its absence makes main's `objects` step due


def test_a_start_held_by_a_store_upgrade_says_upgrading_then_serves(home: Path) -> None:
    """The first start after an update runs main's schema steps on a file main wrote before the gateway publishes
    its endpoint (this build's own history indexes are built beside the server, not here: state_indexes). On a
    large home that can outlast a dial's deadline. A dial that times out meanwhile hears `upgrading` (the desktop
    waits and dials again), not `deadline` (the desktop's failure screen); the next dial gets the same gateway once
    the upgrade is done."""
    seed(home, 2)
    with closing(sqlite3.connect(home / "state.db")) as conn:
        conn.execute(f"DROP INDEX {MAIN_INDEX}")  # a schema step is due: the open upgrades under the lock
    upgrade = FileLock(f"{home / 'state.db'}.upgrade.lock", timeout=5)
    upgrade.acquire()  # another process is upgrading the file: the gateway's open waits for it
    try:
        held = daemon.attach(Home.at(home), start=True, timeout=3)
    finally:
        upgrade.release()
    try:
        assert held["state"] == "starting" and held["reason_code"] == "upgrading", held
        assert held["endpoint"] is None and "ticket" not in held
        ready = daemon.attach(Home.at(home), start=True, timeout=60)
        assert ready["state"] == "ready", ready
        with closing(sqlite3.connect(home / "state.db")) as conn:
            assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (MAIN_INDEX,)).fetchone()
        assert daemon.attach(Home.at(home), start=True, timeout=3)["state"] == "ready"
    finally:
        record = home / "rpc" / "endpoint.json"
        if record.exists():
            server = psutil.Process(json.loads(record.read_text())["process"]["pid"])
            server.terminate()
            server.wait(timeout=30)


def test_renamed_profile_stays_gone_for_stale_clients_and_servers(home: Path) -> None:
    """A window reconnects or a starting gateway publishes its endpoint after a rename."""
    hermes = str(Path(sys.executable).with_name("hermes"))
    for argv in (["profile", "create", "scout"], ["profile", "rename", "scout", "ranger"]):
        subprocess.run([hermes, *argv], env=environ(home), capture_output=True, text=True, timeout=60, check=True)
    stale = Home.of(home, ProfileId.parse("scout"))
    for start in (False, True):
        result = daemon.attach(stale, start=start, timeout=5)
        assert result["state"] == "inaccessible" and result["reason_code"] == "absent", result
        assert not stale.path.exists()
    with pytest.raises(ProfileRetired):
        daemon.record(stale, "ws://127.0.0.1:1234", "unused")
    assert not stale.path.exists()
    assert (home / "profiles" / "ranger").is_dir()


def test_malformed_frames_do_not_disconnect_the_next_request(home: Path) -> None:
    client = Stdio(home)
    try:
        assert client.proc.stdin is not None
        for malformed in (b'{"id":NaN}', b'{"id":1e999}', b'[' * 2000 + b']' * 1999):
            client.proc.stdin.write(malformed + b"\n")
            client.proc.stdin.flush()
            assert client.read()["error"]["data"]["kind"] == "parse_error"
        for bad_id in (True, {"unexpected": "key"}, [1, 2]):
            client.send({"jsonrpc": "2.0", "id": bad_id, "method": "hello"})
            reply = client.read()
            assert reply["id"] is None and reply["error"]["data"]["kind"] == "invalid_request"
        assert "result" in client.call("hello", {"protocol": 1, "client": "test"})
    finally:
        client.close()


def test_attach_to_new_profile_while_its_host_is_running(home: Path) -> None:
    """A newly published profile can be opened immediately, before the host's next scan."""
    command = str(Path(sys.executable).with_name("hermes"))

    def invoke(*args: str) -> str:
        return subprocess.run([command, *args], env=environ(home), capture_output=True, text=True,
                              timeout=30, check=True).stdout

    invoke("--profile", "default", "gateway", "ensure", "--json")
    root = json.loads((home / "rpc" / "endpoint.json").read_text())
    try:
        invoke("profile", "create", "fieldwork")
        attach = invoke("--profile", "fieldwork", "gateway", "attach", "--start", "--json", "--timeout", "10")
        result = json.loads(attach.strip().splitlines()[-1])
        assert result["state"] == "ready"
        assert result["url"] != root["ws_url"]
        with connect(result["url"], subprotocols=result["protocols"], open_timeout=5) as socket:
            socket.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "hello",
                                    "params": {"protocol": 1, "client": "test"}}))
            assert json.loads(socket.recv(timeout=5))["result"]["pid"] == root["process"]["pid"]
            socket.send(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "profiles.list", "params": {}}))
            assert json.loads(socket.recv(timeout=5))["result"]["serving"] == "fieldwork"
    finally:
        os.kill(root["process"]["pid"], signal.SIGTERM)


def test_group_host_owns_the_roster_across_clients_and_discovery(home: Path) -> None:
    """Two agents share a room, but only the hosting profile lists its messages."""
    command = str(Path(sys.executable).with_name("hermes"))

    def invoke(*args: str) -> str:
        return subprocess.run([command, *args], env=environ(home), capture_output=True, text=True,
                              timeout=30, check=True).stdout

    def request(profile: str, method: str, **params: object) -> dict[str, Any]:
        attach = invoke("--profile", profile, "gateway", "attach", "--start", "--json", "--timeout", "10")
        result = json.loads(attach.strip().splitlines()[-1])
        with connect(result["url"], subprotocols=result["protocols"], open_timeout=5) as socket:
            socket.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "hello",
                                    "params": {"protocol": 1, "client": "test"}}))
            assert json.loads(socket.recv(timeout=5))["result"]["profile"] == profile
            socket.send(json.dumps({"jsonrpc": "2.0", "id": 2, "method": method, "params": params}))
            return json.loads(socket.recv(timeout=5))

    invoke("profile", "create", "fern")
    invoke("profile", "create", "ivy")
    invoke("--profile", "default", "gateway", "ensure", "--json")
    host = json.loads((home / "rpc" / "endpoint.json").read_text())
    try:
        assert request("fern", "groups.list")["result"]["groups"] == []
        members = [{"profile": name, "display_name": name.title(), "handle": name} for name in ("default", "fern")]
        params = {"room_id": "garden", "name": "Garden", "members": members}
        first = request("default", "groups.create", **params)
        assert first["result"]["members"] == [{**member, "peer": None} for member in members]   # both seated here
        assert request("default", "groups.create", **params) == first
        assert request("fern", "groups.list")["result"]["groups"] == []
        assert "error" in request("fern", "groups.log", room_id="garden")
        renamed = request("default", "groups.rename", room_id="garden", revision=1, name="Plants")
        assert renamed["result"]["revision"] == 2
        assert "error" in request("default", "groups.rename", room_id="garden", revision=1, name="Lost")
        history = request("default", "groups.log", room_id="garden")
        assert history["result"] == {"group": renamed["result"], "events": [], "pending": [], "pauses": [],
                                     "activity": None, "peers": []}
        observed = dict(room_id="garden", epoch=1, revision=2, latest=0)
        add = dict(observed=observed, request="join", members=[*members, dict(
            profile="ivy", display_name="Ivy", handle="ivy")])
        assert "error" in request("fern", "groups.members.update", **add)
        joined = request("default", "groups.members.update", **add)
        assert joined["result"]["members"] == [{**member, "peer": None} for member in add["members"]]
        assert request("default", "groups.members.update", **add) == joined
        assert "error" in request("default", "groups.disband", **observed)
        assert request("default", "groups.log", room_id="garden")["result"]["events"][0]["text"] == "Added @ivy"
        observed.update(revision=3, latest=1)
        assert "result" in request("default", "groups.disband", **observed)
        assert request("default", "groups.list")["result"]["groups"] == []
        assert "error" in request("default", "groups.create", **params)
    finally:
        os.kill(host["process"]["pid"], signal.SIGTERM)
