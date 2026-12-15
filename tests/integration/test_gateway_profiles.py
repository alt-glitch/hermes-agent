"""One gateway for every profile, as `main` serves them (`_refs/tmp/gateway/spec/multiplex.md`):
the real `hermes gateway run` from the default profile of a root with named profiles, the loopback
platform in two of them, `tests/e2e/fake_provider.py` as the model.

What a user with several profiles observes: one process (one service unit) answers every
profile's chats, each in that profile's own conversation store and session-key namespace, with
the routes in the root's `state.db` where `main` kept them; `gateway_state.json` names the served
profiles; a named profile's `gateway run` attaches to the host (exit 0) or, with no host, is refused
(exit 78) with `main`'s text; `-p <name> gateway stop/start` parks and unparks that profile inside
the host; a profile created while the host runs is served without a restart; two profiles with
one bot token: the second's adapter is refused.
"""

import importlib.util
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.integration.waiting import until

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_mux", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
HERMES = str(Path(sys.executable).parent / "hermes")
pytestmark = pytest.mark.platforms("posix")


def _env(root: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "NOTIFY_SOCKET", "WATCHDOG",
                                                                      "INVOCATION_ID"))}
    return env | {"HERMES_HOME": str(root), "HERMES_GATEWAY_LOCK_DIR": str(root.parent / "locks"), "TZ": "UTC",
                  "NO_COLOR": "1", "XDG_CONFIG_HOME": str(root.parent / "xdg"), "HOME": str(root.parent)}


def hermes(root: Path, *args: str, timeout: float = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run([HERMES, *args], env=_env(root), capture_output=True, text=True, timeout=timeout)


def _configure(home: Path, model_port: int, *, loopback: bool) -> None:
    home.mkdir(parents=True, exist_ok=True)
    config = (f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{model_port}/v1\n")
    if loopback:
        config += "loopback:\n  port: 0\n  home_channel: home\n"
    (home / "config.yaml").write_text(config)
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake\nLOOPBACK_ALLOW_ALL_USERS=true\n")


class Chat:
    def __init__(self, home: Path, timeout: float = 30) -> None:
        record = home / "gateway" / "loopback.json"
        deadline = time.monotonic() + timeout
        while not record.exists():
            assert time.monotonic() < deadline, f"no loopback platform in {home}"
            time.sleep(0.05)
        self.sock = socket.create_connection(("127.0.0.1", json.loads(record.read_text())["port"]))
        self.buffer = b""
        self.frames: list[dict[str, Any]] = []

    def send(self, text: str, message: str, chat: str = "c1") -> None:
        self.sock.sendall(json.dumps({"chat": chat, "user": "u1", "id": message, "text": text}).encode() + b"\n")

    def answer(self, timeout: float = 30, chat: str | None = None) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            sends = [f for f in self.frames if f["op"] == "send" and chat in (None, f.get("chat"))]
            if sends:
                return sends[-1]["text"]
            self.sock.settimeout(max(0.01, deadline - time.monotonic()))
            try:
                data = self.sock.recv(65536)
            except TimeoutError:
                break
            self.buffer += data
            *lines, self.buffer = self.buffer.split(b"\n")
            self.frames += [json.loads(line) for line in lines if line]
        raise AssertionError(f"no answer: {self.frames}")


def _read(path: Path) -> str:
    return path.read_text() if path.exists() else ""


def _state(root: Path) -> dict[str, Any]:
    return json.loads((root / "gateway_state.json").read_text())


def _until(check: Callable[[], bool], timeout: float = 20) -> None:
    until(check, timeout=timeout, interval=0.1, why="condition never held")


@pytest.fixture
def root(tmp_path: Path) -> Iterator[tuple[Path, Callable[[], subprocess.Popen[str]]]]:
    server = fake_provider.serve([{"text": "from default"}, {"text": "from work"}, {"text": "third"}],
                                 tmp_path / "requests.jsonl")
    model = server.server_address[1]
    root = tmp_path / "hermes"
    _configure(root, model, loopback=True)
    for name, loopback in (("work", True), ("home", False)):
        assert hermes(root, "profile", "create", name).returncode == 0
        _configure(root / "profiles" / name, model, loopback=loopback)
    procs: list[subprocess.Popen[str]] = []

    def start() -> subprocess.Popen[str]:
        proc = subprocess.Popen([HERMES, "gateway", "run"], env=_env(root), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        procs.append(proc)
        log = root / "logs" / "gateway.log"
        _until(lambda: (log.exists() and "Press Ctrl+C to stop" in log.read_text()) or proc.poll() is not None, 40)
        assert proc.poll() is None, proc.communicate()
        return proc

    yield root, start
    for proc in procs:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=30)
    server.shutdown()
    server.server_close()


def test_one_process_serves_every_profile_in_its_own_store(root) -> None:
    path, start = root
    host = start()
    assert _state(path)["served_profiles"] == ["default", "home", "work"]
    assert _state(path)["multiplex_standalone_reason"] is None
    default_chat, work_chat = Chat(path), Chat(path / "profiles" / "work")
    default_chat.send("hi", "m1")
    assert default_chat.answer() == "from default"
    work_chat.send("hi", "m1")
    assert work_chat.answer() == "from work"
    with sqlite3.connect(path / "profiles" / "work" / "state.db") as db:
        assert db.execute("SELECT session_key FROM sessions").fetchall() == [("agent:work:loopback:dm:c1",)]
    with sqlite3.connect(path / "state.db") as db:
        assert db.execute("SELECT session_key FROM sessions").fetchall() == [("agent:main:loopback:dm:c1",)]
        routes = db.execute("SELECT scope, session_key FROM gateway_routing ORDER BY session_key").fetchall()
    scope = str((path / "sessions").resolve())
    assert routes == [(scope, "agent:main:loopback:dm:c1"), (scope, "agent:work:loopback:dm:c1")]
    assert "multiplex_profiles: true" in (path / "config.yaml").read_text()
    status = hermes(path, "-p", "work", "gateway", "status").stdout
    assert status.startswith("✓ Gateway is running via the default-profile multiplexer\n")
    assert f"  ✓ default          — PID {host.pid}" in status
    listed = hermes(path, "gateway", "list").stdout
    assert all(f"— PID {host.pid}" in line for line in listed.splitlines()[1:]), listed
    # Each profile's records go to its own logs (`main` routes by record home): work's adapter
    # connected in profiles/work/logs/gateway.log, not in the root's.
    _until(lambda: "loopback connected as" in _read(path / "profiles" / "work" / "logs" / "gateway.log"))
    root_log = _read(path / "logs" / "gateway.log")
    assert root_log.count("loopback connected as") == 1, root_log


def test_profile_routes_run_a_chat_in_the_routed_profile_through_the_receiving_bot(root) -> None:
    """`gateway.profile_routes` (`main`'s `gateway/profile_routing.py`): the default bot's chat `c2`
    runs in `home` (which has no bot: the default's answers there), keyed in `home`'s namespace and
    store; a route meant for `work`'s bot leaves the default bot's `c1` alone; a route to a profile
    nobody serves drops the message instead of answering it in the default profile."""
    path, start = root
    with (path / "config.yaml").open("a") as config:
        config.write("gateway:\n  profile_routes:\n"
                     "    - {name: to-home, platform: loopback, chat_id: c2, profile: home}\n"
                     "    - {name: work-bot-only, platform: loopback, chat_id: c1, profile: home, bot_profile: work}\n"
                     "    - {name: nobody, platform: loopback, chat_id: c3, profile: ghost}\n")
    start()
    chat = Chat(path)
    chat.send("hi", "m1", chat="c2")
    assert chat.answer(chat="c2") == "from default"   # the model's first answer, written by the default's bot
    with sqlite3.connect(path / "profiles" / "home" / "state.db") as db:
        assert db.execute("SELECT session_key FROM sessions").fetchall() == [("agent:home:loopback:dm:c2",)]
    chat.send("hi", "m2", chat="c1")
    assert chat.answer(chat="c1") == "from work"
    with sqlite3.connect(path / "state.db") as db:
        assert db.execute("SELECT session_key FROM sessions").fetchall() == [("agent:main:loopback:dm:c1",)]
    chat.send("hi", "m3", chat="c3")
    _until(lambda: "Rejecting profile route 'nobody': target profile 'ghost' is not served"
           in _read(path / "logs" / "gateway.log"))
    assert not [f for f in chat.frames if f.get("chat") == "c3"]


def test_a_named_profile_attaches_parks_and_unparks(root) -> None:
    path, start = root
    host = start()
    attached = hermes(path, "-p", "work", "gateway", "run")
    assert attached.returncode == 0
    assert attached.stdout.startswith("✓ The host gateway already serves profile 'work' — nothing to start.\n"
                                      f"  PID {host.pid} (launched by profile 'default'; serves: default, home, work)")
    parked = hermes(path, "-p", "work", "gateway", "stop")
    assert parked.stdout == ("Profile 'work' parked; its bots and cron are stopped. Start again with: "
                             "hermes -p work gateway start\n")
    assert _state(path)["served_profiles"] == ["default", "home"]
    assert _state(path)["cron"] == {"default": "running", "home": "running"}   # work's scheduler left with it
    assert hermes(path, "-p", "work", "gateway", "status").stdout == \
        "Profile 'work': parked (hermes -p work gateway start)\n"
    assert hermes(path, "-p", "work", "gateway", "start").stdout == "Profile 'work' served by the host gateway.\n"
    assert _state(path)["served_profiles"] == ["default", "home", "work"]
    _until(lambda: _state(path)["cron"] == {"default": "running", "home": "running", "work": "running"})
    chat = Chat(path / "profiles" / "work")
    chat.send("hello", "m9")
    assert chat.answer() in ("from default", "from work", "third")


def test_without_the_host_a_named_profile_is_refused(root) -> None:
    path, _start = root
    refused = hermes(path, "-p", "work", "gateway", "run")
    assert refused.returncode == 78
    assert refused.stdout.startswith("✗ Profile 'work' does not get a gateway of its own.\n")
    assert "hermes -p work gateway run --force" in refused.stdout
    assert hermes(path, "-p", "work", "gateway", "install").returncode == 78


def test_a_profile_created_while_running_is_served_without_a_restart(root) -> None:
    path, start = root
    host = start()
    # `hermes profile create` refuses while a gateway runs until the cli serves that form; the
    # profile store's own create is what it calls.
    from hermes.core.home import Home, ProfileId

    def configure(staged: Path) -> None:
        (staged / "config.yaml").write_text("{}\n")

    Home.at(path).store.create(ProfileId.parse("extra"), configure)
    _until(lambda: "extra" in _state(path)["served_profiles"], 15)
    assert host.poll() is None


def test_one_bot_token_in_two_profiles_serves_it_once(root, tmp_path: Path) -> None:
    path, start = root
    for home in (path, path / "profiles" / "work"):
        with (home / ".env").open("a") as env:
            env.write("TELEGRAM_BOT_TOKEN=123:shared\nTELEGRAM_BASE_URL=http://127.0.0.1:9\n")
    start()
    work = path / "profiles" / "work" / "logs"   # the refusal is work's record: it is in work's logs
    log = _read(work / "gateway.log") + _read(work / "errors.log")
    assert ("Profile 'default' and 'work' both configure telegram with the same credential — refusing to start the "
            "duplicate") in log
    assert _state(path)["platforms"]["work:telegram"]["state"] == "fatal"


def test_remote_gateway_serves_profile_scoped_tickets(root) -> None:
    """Desktop sees one gateway URL. Only its root bearer may request a peer ticket, and
    each ticket works once on the dispatcher that actually owns that profile's history."""
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    from websockets.exceptions import InvalidStatus
    from websockets.sync.client import connect
    from websockets.typing import Subprotocol

    path, start = root
    start()
    # Adapters announce startup before the last profile's RPC recovery task publishes its URL.
    _until(lambda: (path / "profiles" / "work" / "rpc" / "endpoint.json").is_file())
    endpoint = json.loads((path / "rpc" / "endpoint.json").read_text())
    work = json.loads((path / "profiles" / "work" / "rpc" / "endpoint.json").read_text())

    def ticket(machine: dict[str, Any], profile: str) -> list[Subprotocol]:
        url = f"{machine['http_origin']}/api/ticket?profile={profile}"
        with urlopen(Request(url, headers={"Authorization": f"Bearer {machine['token']}"}), timeout=5) as response:
            token = json.load(response)["ticket"]
        return [Subprotocol("hermes.wire.v1"), Subprotocol(f"hermes.token.{token}")]

    with pytest.raises(HTTPError) as named:
        ticket(work, "default")
    assert named.value.code == 404
    with pytest.raises(HTTPError) as missing:
        ticket(endpoint, "unknown")
    assert missing.value.code == 404
    url = endpoint["ws_url"] + "api/ws?profile=work"
    protocols = ticket(endpoint, "work")
    with connect(url, subprotocols=protocols, open_timeout=5) as socket:
        socket.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "hello",
                                "params": {"protocol": 1, "client": "desktop"}}))
        hello = json.loads(socket.recv(timeout=5))["result"]
        assert hello["profile"] == "work" and Path(hello["home"]) == path / "profiles" / "work"
    with pytest.raises(InvalidStatus):
        connect(url, subprotocols=protocols, open_timeout=5)
    for other in ("home", "default"):
        protocols = ticket(endpoint, other)
        with pytest.raises(InvalidStatus):
            connect(url, subprotocols=protocols, open_timeout=5)


def test_group_discussion_survives_client_disconnect_and_routes_by_handle(root) -> None:
    from websockets.sync.client import connect

    path, start = root
    start()
    _until(lambda: (path / "profiles/work/rpc/endpoint.json").is_file())

    def call(method: str, **params: object) -> dict[str, Any]:
        result = hermes(path, "gateway", "attach", "--json")
        address = json.loads(result.stdout.strip().splitlines()[-1])
        with connect(address["url"], subprotocols=address["protocols"], open_timeout=5) as websocket:
            websocket.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "hello",
                                       "params": {"client": "desktop", "protocol": 1}}))
            assert json.loads(websocket.recv(timeout=5))["result"]["profile"] == "default"
            websocket.send(json.dumps({"jsonrpc": "2.0", "id": 2, "method": method, "params": params}))
            while True:
                reply = json.loads(websocket.recv(timeout=5))
                if reply.get("id") == 2:
                    assert "result" in reply, reply
                    return reply["result"]

    members = [{"profile": name, "handle": name, "display_name": name.title()} for name in ("default", "work")]
    group = call("groups.create", room_id="studio", name="Studio", members=members)
    first = dict(room_id="studio", epoch=group["epoch"], revision=group["revision"],
                 request="first", text="@work hello")
    assert call("groups.send", **first) == {"seq": 1, "duplicate": False}
    assert call("groups.send", **first) == {"seq": 1, "duplicate": True}
    _until(lambda: not call("groups.log", room_id="studio")["pending"])
    events = call("groups.log", room_id="studio")["events"]
    assert [(event["kind"], event["text"]) for event in events] == [
        ("message.user", "@work hello"), ("message.member", "from default"), ("turn.settled", "")]
    assert events[1]["author"] == "work"
    call("groups.send", **{**first, "request": "second", "text": "Everyone, any thoughts?"})
    _until(lambda: not call("groups.log", room_id="studio")["pending"])
    more = call("groups.log", room_id="studio", epoch=group["epoch"], after=3)["events"]
    assert [event["author"] for event in more if event["kind"] == "message.member"] == ["default", "work"]


def test_kanban_notify_and_wake_stay_in_subscribing_profile(root) -> None:
    """A terminal card event reaches the named profile and wakes the original chat exactly once."""
    path, start = root
    created = hermes(path, "kanban", "create", "review report", "--json")
    assert created.returncode == 0, created.stderr
    tid = json.loads(created.stdout)["id"]
    sub = hermes(path, "kanban", "notify-subscribe", tid, "--platform", "loopback", "--chat-id", "c1",
                 "--user-id", "u1", "--notifier-profile", "work", "--delivery-mode", "notify+wake")
    assert sub.returncode == 0, sub.stderr
    start()
    chat = Chat(path / "profiles" / "work")
    try:
        chat.send("hello", "m1")
        assert chat.answer() == "from default"
        chat.frames.clear()
        done = hermes(path, "kanban", "complete", tid, "--summary", "verification passed")
        assert done.returncode == 0, done.stderr
        chat.answer()
        pings = [f["text"] for f in chat.frames if f["op"] == "send"]
        assert tid in pings[0] and "verification passed" in pings[0]
        if len(pings) == 1:
            chat.frames.clear()
            assert chat.answer() == "from work"
        else:
            assert pings[1:] == ["from work"]
        with sqlite3.connect(path / "kanban.db") as db:
            cursor, ping = db.execute("SELECT last_event_id,last_ping_event_id FROM kanban_notify_subs").fetchone()
            assert cursor == ping == db.execute("SELECT MAX(id) FROM task_events").fetchone()[0]
        with sqlite3.connect(path / "profiles" / "work" / "state.db") as db:
            assert db.execute("SELECT session_key FROM sessions").fetchall() == [("agent:work:loopback:dm:c1",)]
            assert db.execute("SELECT COUNT(*) FROM messages WHERE role='user'").fetchone() == (2,)
        with sqlite3.connect(path / "state.db") as db:
            assert db.execute("SELECT COUNT(*) FROM sessions WHERE source='loopback'").fetchone() == (0,)
    finally:
        chat.sock.close()


def test_desktop_releases_only_the_hosted_profile_before_rename_and_delete(root) -> None:
    from contextlib import closing

    from tests.integration.test_rpc_settings import Client

    path, start = root
    host = start()
    profiles = path / "profiles"
    assert _state(path)["served_profiles"] == ["default", "home", "work"]
    chat = Chat(profiles / "work")
    chat.send("before the move", "m1")
    assert chat.answer() == "from default"
    with sqlite3.connect(profiles / "work" / "state.db") as db:
        original = db.execute("SELECT id FROM sessions").fetchone()[0]
    with closing(Client(path)) as client:
        assert client.fails("profiles.rename", {"name": "work", "to": "home"}) == "conflict"
        assert client.ok("profiles.rename", {"name": "work", "to": "editor"})["name"] == "editor"
        _until(lambda: _state(path)["served_profiles"] == ["default", "editor", "home"])
        assert not (profiles / "work").exists()
        assert (profiles / "editor" / "config.yaml").exists()
        with sqlite3.connect(path / "state.db") as db:
            assert db.execute("SELECT session_key FROM gateway_routing").fetchall() == [
                ("agent:editor:loopback:dm:c1",)]
        resumed = Chat(profiles / "editor")
        resumed.send("after the move", "m2")
        assert resumed.answer() == "from work"
        with sqlite3.connect(profiles / "editor" / "state.db") as db:
            assert db.execute("SELECT id, session_key FROM sessions").fetchall() == [
                (original, "agent:editor:loopback:dm:c1")]
        assert client.ok("profiles.delete", {"name": "editor"}) == {"deleted": True}
        _until(lambda: _state(path)["served_profiles"] == ["default", "home"])
        assert not (profiles / "editor").exists() and not (profiles / "work").exists()
        with sqlite3.connect(path / "state.db") as db:
            assert db.execute("SELECT session_key FROM gateway_routing").fetchall() == []
        assert host.poll() is None


def test_closing_loopback_withdraws_its_own_port_but_not_a_replacement(tmp_path: Path) -> None:
    import asyncio

    from hermes.core.home import Home
    from hermes.gateway.platforms.loopback import LoopbackAdapter

    async def check() -> None:
        home = Home.at(tmp_path)
        path = tmp_path / "gateway" / "loopback.json"
        first, second = LoopbackAdapter(port=0, home=home), LoopbackAdapter(port=0, home=home)
        await first.connect()
        original = path.read_bytes()
        await second.connect()
        replacement = path.read_bytes()
        assert replacement != original
        await first.close()
        assert path.read_bytes() == replacement
        await second.close()
        assert not path.exists()

        await first.connect()
        listener = first._server
        assert listener is not None and listener.is_serving()
        path.write_bytes(b"{invalid")
        await first.close()
        assert path.read_bytes() == b"{invalid"
        assert not listener.is_serving()

    asyncio.run(check())


def test_cli_repairs_an_adopted_profile_then_continues_the_same_chat(root) -> None:
    path, start = root
    host = start()
    work = path / "profiles" / "work"
    chat = Chat(work)
    chat.send("initial", "m1")
    assert chat.answer() == "from default"
    with sqlite3.connect(work / "state.db") as db:
        session = db.execute("SELECT id FROM sessions").fetchone()[0]
    with sqlite3.connect(path / "state.db") as db:
        db.execute("INSERT INTO gateway_routing VALUES ('', 'agent:previous:room', '{}', 1)")
    repair = hermes(path, "profile", "migrate-identity", "previous", "work")
    assert repair.returncode == 0, repair.stdout + repair.stderr
    _until(lambda: _state(path)["served_profiles"] == ["default", "home", "work"])
    resumed = Chat(work)
    resumed.send("continue", "m2")
    assert resumed.answer() == "from work"
    with sqlite3.connect(work / "state.db") as db:
        assert db.execute("SELECT id FROM sessions").fetchall() == [(session,)]
    with sqlite3.connect(path / "state.db") as db:
        assert db.execute("SELECT session_key FROM gateway_routing WHERE scope = ''").fetchall() == [
            ("agent:work:room",)]
    assert host.poll() is None


def test_profile_create_announces_adoption_only_after_publication(root) -> None:
    path, start = root
    host = start()
    added = hermes(path, "profile", "create", "studio", "--no-alias")
    assert added.returncode == 0, added.stderr
    assert "(served now by the running multiplexed gateway" in added.stdout
    assert "studio gateway start" not in added.stdout
    assert "studio" in _state(path)["served_profiles"]
    assert _state(path)["pid"] == host.pid
    assert "Gateway: running" in hermes(path, "profile", "show", "studio").stdout


def test_cli_rename_and_delete_leave_no_old_gateway_or_routes(root) -> None:
    path, start = root
    host = start()
    source = path / "profiles" / "work"
    target = path / "profiles" / "studio"
    chat = Chat(source)
    try:
        chat.send("hi", "before")
        assert chat.answer() == "from default"
    finally:
        chat.sock.close()

    def routes() -> list[str]:
        with sqlite3.connect(path / "state.db") as conn:
            return [key for key, in conn.execute("SELECT session_key FROM gateway_routing")]

    assert routes() == ["agent:work:loopback:dm:c1"]
    renamed = hermes(path, "profile", "rename", "work", "studio")
    assert renamed.returncode == 0, (renamed.stdout, renamed.stderr)
    _until(lambda: _state(path)["served_profiles"] == ["default", "home", "studio"])
    assert not source.exists() and target.is_dir()
    assert routes() == ["agent:studio:loopback:dm:c1"]
    with sqlite3.connect(target / "state.db") as conn:
        assert conn.execute("SELECT session_key FROM sessions").fetchall() == [(routes()[0],)]
    removed = hermes(path, "profile", "delete", "studio", "-y")
    assert removed.returncode == 0, (removed.stdout, removed.stderr)
    _until(lambda: _state(path)["served_profiles"] == ["default", "home"])
    assert not target.exists() and not routes()
    assert _state(path)["pid"] == host.pid and host.poll() is None
    assert hermes(path, "profile", "create", "work", "--no-alias").returncode == 0
    _until(lambda: _state(path)["served_profiles"] == ["default", "home", "work"])
    assert not routes()


def test_handoff_withdraws_only_the_claimed_gateway_until_the_plugin_releases_it(root) -> None:
    from tests.integration.test_profile_ownership import _mark

    from hermes.core import liveness

    path, start = root
    work = path / "profiles/work"
    endpoint = work / "gateway/loopback.json"
    marker = _mark(path, "work")
    before = {p: p.read_bytes() for p in work.rglob("*") if p.is_file()}
    host = start()
    assert _state(path)["served_profiles"] == ["default", "home"]
    assert not endpoint.exists() and liveness.gateway(work) is None
    assert {p: p.read_bytes() for p in work.rglob("*") if p.is_file()} == before

    marker.unlink()
    _until(lambda: "work" in _state(path)["served_profiles"] and endpoint.exists())
    lease = liveness.gateway(work)
    assert lease is not None and lease.pid == host.pid
    _mark(path, "work")
    _until(lambda: "work" not in _state(path)["served_profiles"] and not endpoint.exists())
    assert liveness.gateway(work) is None
    default = Chat(path)
    default.send("still here", "first")
    assert default.answer() == "from default"
    default.sock.close()
    marker.unlink()
    _until(lambda: "work" in _state(path)["served_profiles"] and endpoint.exists())
    restored = Chat(work)
    restored.send("ready", "second")
    assert restored.answer() == "from work"
    restored.sock.close()
    assert host.poll() is None

    _mark(path, "default")
    assert host.wait(timeout=20) == 78
    assert liveness.gateway(path) is None and liveness.gateway(work) is None
    assert not endpoint.exists()


def test_handoff_blocks_forwarding_between_gateway_scans(tmp_path: Path) -> None:
    from unittest.mock import Mock

    from tests.integration.test_profile_ownership import _mark

    from hermes.core.home import Home
    from hermes.gateway.inbound.profile_routes import ProfileRoute
    from hermes.gateway.process.host import Host, Scope

    root = Home.at(tmp_path)
    host = Host(root, {}, multiplex=True, port=0, publish=lambda h: None)
    for name in ("work", "studio"):
        path = tmp_path / "profiles" / name
        path.mkdir(parents=True)
        host.scopes[name] = Scope(name, Home.at(path), Mock(), None, (), 0)
    host.routes = (ProfileRoute("forward", "loopback", "studio", bot_profile="work"),)
    dispatch = host._dispatcher("work")
    message = Mock()
    message.chat.platform = "loopback"
    studio = host.scopes["studio"].running.runtime
    assert dispatch("loopback", message) is studio
    mark = _mark(tmp_path, "work")
    assert dispatch("loopback", message) is None
    assert host._peer("studio") is studio.app
    mark.unlink()
    _mark(tmp_path, "default")
    assert dispatch("loopback", message) is None
    assert host._peer("studio") is None
    host._persist_flag()
    assert not (tmp_path / "config.yaml").exists()


def test_simultaneous_chat_commands_use_the_serving_profiles_language_and_catalog(
        root: tuple[Path, Callable[[], subprocess.Popen[str]]]) -> None:
    path, start = root
    work = path / "profiles" / "work"
    for home in (path, work):
        with (home / "config.yaml").open("a") as out:
            out.write("display:\n  language: de-DE\n")
    with (path / ".env").open("a") as out:
        out.write("HERMES_LANGUAGE=en\n")
    (work / "locales").mkdir()
    (work / "locales/de.yaml").write_text("gateway:\n  queue:\n    usage: Arbeit /queue <Text>\n")

    start()
    default, peer = Chat(path), Chat(work)
    try:
        for command, english, german in (
            ("/stop", "No active task to stop.", "Keine aktive Aufgabe zum Stoppen."),
            ("/queue", "Usage: /queue <prompt>", "Arbeit /queue <Text>"),
        ):
            default.frames.clear()
            peer.frames.clear()
            default.send(command, command[1:])
            peer.send(command, command[1:])
            assert peer.answer() == german
            assert default.answer() == english
    finally:
        default.sock.close()
        peer.sock.close()


def test_a_served_profiles_older_config_is_upgraded_before_it_is_read(root) -> None:
    """`hermes gateway run` brings every served profile's config.yaml to this build's schema before reading it
    (the launch profile's is upgraded by the command line's start), with a dated copy of the old file beside it,
    so a satellite profile left at an older version by `main` is read as this build reads its own."""
    from hermes.core.config.schema import CONFIG_VERSION

    path, start = root
    work = path / "profiles" / "work"
    (work / "config.yaml").write_text((work / "config.yaml").read_text() + f"_config_version: {CONFIG_VERSION - 1}\n")
    start()
    assert f"_config_version: {CONFIG_VERSION}" in (work / "config.yaml").read_text()
    assert [p.name for p in work.glob("config.yaml.bak-*")], sorted(p.name for p in work.iterdir())
    work_chat = Chat(work)
    work_chat.send("hi", "m1")
    assert work_chat.answer() == "from default"   # the profile is served after the upgrade


def test_the_launch_profile_keeps_serving_after_a_config_change_rescan(root) -> None:
    """A changed config.yaml re-scans the named profiles only; the launch profile, which holds the process's lock
    and the one listener, keeps serving (`main` leaves the active profile out of its re-scan,
    run_profile_reconcile.py `n != active`). The host writes `multiplex_profiles: true` into the launch config
    itself at start, so before this the first forced re-scan (30 s) parked the launch profile on every root with a
    second profile and its listener went away."""
    path, start = root
    host = start()
    work = path / "profiles" / "work"
    with (path / "config.yaml").open("a") as config:
        config.write("edited_marker: 1\n")
    with (work / "config.yaml").open("a") as config:
        config.write("edited_marker: 1\n")
    log = work / "logs" / "gateway.log"
    _until(lambda: "Re-scanned profile 'work'" in _read(path / "logs" / "gateway.log") + _read(log), 45)
    assert host.poll() is None
    _until(lambda: _state(path)["served_profiles"] == ["default", "home", "work"])   # published after the log line
    assert _state(path)["parked_profiles"] == {}
    default_chat = Chat(path)
    default_chat.send("still there?", "m2")
    assert default_chat.answer() == "from default"


def test_a_hint_latched_in_a_served_profiles_config_does_not_rebuild_it(root) -> None:
    """A served profile writes `onboarding.seen.<hint>` into its own config.yaml when it shows `main`'s one-time
    tips (the first busy acknowledgement): the re-scan reads settings, not file times, so that write does not
    rebuild the profile and stop its running turns; a real settings change to a profile the same pass reaches later
    (profiles are re-scanned in name order) still does."""
    path, start = root
    host = start()
    home, work = path / "profiles" / "home", path / "profiles" / "work"
    with (home / "config.yaml").open("a") as config:
        config.write("onboarding:\n  seen:\n    busy_input_prompt: true\n")
    with (work / "config.yaml").open("a") as config:
        config.write("edited_marker: 1\n")
    logs = (path / "logs" / "gateway.log", work / "logs" / "gateway.log", home / "logs" / "gateway.log")
    _until(lambda: "Re-scanned profile 'work'" in "".join(_read(log) for log in logs), 45)
    assert "Re-scanned profile 'home'" not in "".join(_read(log) for log in logs)
    assert host.poll() is None
