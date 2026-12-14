"""Each conversation's sticky route to the user's computer, driven through the real dispatcher with `device.declare`
frames from Desktop sockets (`main`'s tests/gateway/test_user_device_bridge.py, the cases its 12-07..12-09 fixes
added). A turn sent from a socket notes it as the conversation's computer (`DeviceRoutes.note`, what `turn.send`
calls).
"""

import json
from pathlib import Path
from queue import Queue
from typing import Any

import pytest

from hermes.core.home import Home
from hermes.rpc.assembly import App, start
from hermes.rpc.server import Connection
from hermes.rpc.types import SessionId

CHAT, OTHER = SessionId("chat-1"), SessionId("never-had-it")
METHODS = ["device.authorize", "device.exec", "device.cancel", "device.release"]


def _facts(tmp_path: Path, **more: object) -> dict[str, Any]:
    return {"device_id": "testdevice01", "mode": "ask", "os": "linux", "os_version": "Linux 6.1", "arch": "x86_64",
            "hostname": "laptop", "username": "ana", "home": str(tmp_path), "shell": "bash",
            "shell_available": True, "cwd": str(tmp_path), "temp_dir": "/tmp", **more}


class Desktop:
    def __init__(self, app: App, *, client: str = "desktop", authenticated: bool = True) -> None:
        self.app, self.inbox = app, Queue[str]()
        self.socket = Connection(send=self.inbox.put, authenticated_socket=authenticated)
        assert "result" in self.call("hello", {"protocol": 1, "client": client, "desktop": METHODS})

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self.app.dispatcher.receive(self.socket, json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                                                              "params": params}))
        return json.loads(self.inbox.get(timeout=5))

    def declare(self, device: dict[str, Any] | None) -> dict[str, Any]:
        return self.call("device.declare", {"device": device})

    def sends_turn(self, session: SessionId = CHAT) -> None:
        self.app.services.devices.note(session, self.socket)


@pytest.fixture
def app(tmp_path: Path) -> Any:
    started = start(Home.at(tmp_path / "home"))
    yield started
    started.close()


def _route(app: App, session: SessionId = CHAT) -> Any:
    return app.services.devices.route(session)


def test_the_device_follows_the_setting_not_the_connection(app: App, tmp_path: Path) -> None:
    window = Desktop(app)
    assert window.declare(_facts(tmp_path))["result"] == {"ok": True}
    window.sends_turn()
    route = _route(app)
    fingerprint = route.device.fingerprint()
    window.declare(_facts(tmp_path, mode="always"))
    assert _route(app) is route and route.device.mode == "always" and route.device.fingerprint() == fingerprint
    window.socket.closed = True
    assert _route(app) is route and not route.connected()  # a disconnect keeps it; calls say not connected
    window.socket.closed = False
    route.grants.keep_session("chat-grant", 3600)
    window.declare(None)
    assert route.withdrawn and route.device.fingerprint() == fingerprint and route.grants.standing() is None
    window.declare(_facts(tmp_path))
    assert not route.withdrawn and route.connected()


def test_reconnecting_with_the_setting_off_withdraws_and_never_hands_it_out(app: App, tmp_path: Path) -> None:
    window = Desktop(app)
    window.declare(_facts(tmp_path))
    window.sends_turn()
    route = _route(app)
    window.socket.closed = True
    reborn = Desktop(app)
    refused = reborn.declare({**_facts(tmp_path), "mode": "off"})  # Off never carries the computer's facts
    assert refused["error"]["data"]["kind"] == "invalid_params"
    reborn.declare({"device_id": "testdevice01", "mode": "off"})
    reborn.sends_turn()
    assert route.withdrawn and route.connection is reborn.socket
    reborn.sends_turn(OTHER)
    assert _route(app, OTHER) is None


def test_the_setting_is_per_agent(app: App, tmp_path: Path) -> None:
    profile = app.services.home.profile.name
    window = Desktop(app)
    window.declare(_facts(tmp_path))
    window.sends_turn()
    route = _route(app)
    route.grants.keep_session("chat-grant", 3600)
    window.declare(_facts(tmp_path, off_profiles=["code-review"]))
    assert not route.withdrawn and route.grants.session_grant() == "chat-grant"  # another agent went Off
    window.declare(_facts(tmp_path, off_profiles=["code-review", profile]))
    assert route.withdrawn
    window.sends_turn(OTHER)
    assert _route(app, OTHER) is None
    window.declare(_facts(tmp_path, off_profiles=["code-review"]))
    assert not route.withdrawn


def test_an_agents_setting_follows_its_saved_connection_across_sockets(app: App, tmp_path: Path) -> None:
    """main 1d5f00df35, 00527c5e3f, 8b5fcdf690."""
    profile = app.services.home.profile.name
    tower, spark = _facts(tmp_path, connection_id="tower"), _facts(tmp_path, connection_id="spark")
    window = Desktop(app)
    window.declare(tower)
    window.sends_turn()
    route = _route(app)
    other = Desktop(app)
    other.declare({**spark, "off_profiles": [profile]})
    assert not route.withdrawn and route.connection is window.socket
    window.declare({**tower, "off_profiles": [profile]})
    assert route.withdrawn
    other.declare(spark)
    assert route.withdrawn
    reconnected = Desktop(app)
    reconnected.declare(tower)
    assert not route.withdrawn and route.connection is reconnected.socket
    other.declare({**spark, "off_profiles": [profile]})
    assert not route.withdrawn and route.connection is reconnected.socket
    other.declare({"device_id": "testdevice01", "mode": "off"})
    assert route.withdrawn  # the whole computer Off reaches it from either


def test_a_chat_attached_with_its_agent_off_is_judged_by_that_connection(app: App, tmp_path: Path) -> None:
    """main 7cc6e76ec7."""
    profile = app.services.home.profile.name
    tower = _facts(tmp_path, connection_id="tower")
    spark_off = _facts(tmp_path, connection_id="spark", off_profiles=[profile])
    window = Desktop(app)
    window.declare(tower)
    window.sends_turn()
    route = _route(app)
    spark = Desktop(app)
    spark.declare(spark_off)
    spark.sends_turn()
    assert route.withdrawn and route.connection is spark.socket
    window.declare(tower)
    assert route.withdrawn
    spark.declare(spark_off)
    assert route.withdrawn and route.device.connection_id == "spark"


def test_a_second_window_on_the_same_connection_leaves_a_live_chat_on_its_socket(app: App, tmp_path: Path) -> None:
    tower = _facts(tmp_path, connection_id="tower")
    window = Desktop(app)
    window.declare(tower)
    window.sends_turn()
    Desktop(app).declare(tower)
    assert not _route(app).withdrawn and _route(app).connection is window.socket


def test_a_chat_started_while_off_never_gets_the_device(app: App, tmp_path: Path) -> None:
    window = Desktop(app)
    window.declare(_facts(tmp_path))
    window.sends_turn()
    window.declare(None)
    window.sends_turn(OTHER)
    assert _route(app, OTHER) is None and _route(app).withdrawn


def test_only_an_authenticated_desktop_declares_a_device_and_its_id_is_checked(app: App, tmp_path: Path) -> None:
    for client, authenticated in (("web", True), ("desktop", False)):
        refused = Desktop(app, client=client, authenticated=authenticated).declare(_facts(tmp_path))
        assert refused["error"]["data"]["kind"] == "unsupported"
    bad = Desktop(app).declare(_facts(tmp_path, device_id="no spaces!"))
    assert bad["error"]["data"] == {"kind": "invalid_params", "path": "$.device.device_id"}


def _stored(app: App, **titles: str) -> None:
    for ident, title in titles.items():
        app.services.state.write(lambda conn, row=(ident, title): conn.execute(
            "INSERT INTO sessions (id, source, title, started_at, ended_at) VALUES (?, 'desktop', ?, 1, 2)", row))


@pytest.mark.parametrize("how", ["delete", "prune"])
def test_a_deleted_conversation_lets_go_of_its_device(app: App, tmp_path: Path, how: str) -> None:
    """`main` 295d4d1aaa: a deleted (or pruned) session's route is popped and withdrawn, so a tool environment that
    still holds it refuses at once and the Desktop's socket is held no longer. Another conversation keeps its own."""
    from hermes.store import retention
    from hermes.store.session_dump import SessionMatch

    _stored(app, **{CHAT: "doomed", "kept": "kept"})
    window = Desktop(app)
    window.declare(_facts(tmp_path))
    window.sends_turn()
    window.sends_turn(SessionId("kept"))
    route = _route(app)
    route.grants.keep_session("chat-grant", 3600)
    if how == "delete":
        assert window.call("sessions.delete", {"session": CHAT})["result"] == {"deleted": True}
    else:
        plan = app.services.state.read(lambda conn: retention.preview(
            conn, SessionMatch(title_like="doomed"), retention.Prune()))
        assert window.call("session.prune", {"filters": {"title_like": "doomed"},
                                             "reviewed": plan.reviewed})["result"]["deleted"] == 1
    assert _route(app) is None
    assert route.withdrawn and route.grants.standing() is None and not route.connected()
    # A late send from the same window (a retry after the delete) is refused and takes no route back.
    late = window.call("turn.send", {"session": CHAT, "text": "again", "request": "late-1"})
    assert late["error"]["data"]["kind"] == "not_found" and _route(app) is None
    assert _route(app, SessionId("kept")) is not None and not _route(app, SessionId("kept")).withdrawn
