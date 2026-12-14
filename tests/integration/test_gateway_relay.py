"""Team Gateway text transport with only synthetic profiles, frames and loopback credentials."""

import asyncio
import base64
import hmac
import json
import time
from pathlib import Path

import pytest
from websockets.asyncio.server import ServerConnection, serve

from hermes.core.home import Home
from hermes.core.units import seconds
from hermes.gateway.adapter import Fatal
from hermes.gateway.platforms import relay
from hermes.gateway.process import assembly
from hermes.gateway.relay_links import RelayLinks
from hermes.gateway.types import ChatRef, ChatType, Inbound, Outbound, Outcome, ReplyTarget, ids
from hermes.model.cancel import Stop

_BOTS = {"telegram": {"botId": "bot-1"}, "slack": {"botId": "bot-2"}}
_ENV = {
    "GATEWAY_RELAY_URL": "wss://connector.invalid/internal",
    "GATEWAY_RELAY_ID": "fixture",
    "GATEWAY_RELAY_SECRET": "private-token",
    "GATEWAY_RELAY_PLATFORMS": "telegram,slack",
    "GATEWAY_RELAY_BOT_IDS": json.dumps(_BOTS),
}


def _descriptor(name: str, version: int = 1) -> str:
    return json.dumps({"type": "descriptor", "descriptor": {
        "contract_version": version, "platform": name, "max_message_length": 4000 if name == "telegram" else 2900,
        "len_unit": "utf16", "supports_threads": True, "supports_edit": False}}) + "\n"


def _message(*, name: str = "telegram", profile: str = "default", text: str = "/status",
             bot: str = "bot-1", author: str = "u", buffer: str = "first") -> str:
    return json.dumps({"type": "inbound", "bufferId": buffer, "botId": bot, "event": {
        "source": {"platform": name, "profile": profile, "chat_type": "dm", "chat_id": "common",
                   "user_id": author, "thread_id": "thread-1"}, "message_id": "m1", "text": text}}) + "\n"


def _check_authorization(header: str) -> None:
    assert header.startswith("Bearer ")
    identity, expiry, digest = base64.urlsafe_b64decode(header[7:] + "==").decode().split(":")
    assert identity == "fixture" and time.time() < int(expiry) <= time.time() + 300
    assert digest == hmac.digest(b"private-token", f"fixture:{expiry}".encode(), "sha256").hex()


class Socket:
    """The server controls every read, including multiple records in a fragmented frame."""

    def __init__(self) -> None:
        self.incoming: asyncio.Queue[str | None] = asyncio.Queue()
        self.outgoing: asyncio.Queue[dict] = asyncio.Queue()
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        data = await self.incoming.get()
        if data is None:
            raise StopAsyncIteration
        return data

    async def send(self, text: str) -> None:
        assert text.endswith("\n")
        self.outgoing.put_nowait(json.loads(text))

    async def close(self) -> None:
        self.closed = True
        self.incoming.put_nowait(None)


def _adapter(path: Path, monkeypatch: pytest.MonkeyPatch, socket: Socket) -> relay.Relay:
    async def dial(url: str, **kwargs) -> Socket:
        assert url == "wss://connector.invalid/internal/relay" and kwargs["proxy"] is None
        _check_authorization(kwargs["additional_headers"]["Authorization"])
        return socket

    monkeypatch.setattr(relay, "_Upgrade", dial)
    return relay.Relay(RelayLinks(path, _ENV, {}, launch=True), "default")


def _out(name: str, text: str) -> Outbound:
    chat = ChatRef(name, ids.chat_id("common"), ChatType.DM, thread_id=ids.thread_id("thread-1"))
    return Outbound(ReplyTarget(chat, ids.platform_message_id("m1")), text=text)


def test_relay_orders_acks_and_keeps_simultaneous_bot_replies_separate(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        socket = Socket()
        adapter = _adapter(tmp_path, monkeypatch, socket)
        hello = _descriptor("telegram") + _message(profile="other") + _message(bot="wrong")
        socket.incoming.put_nowait(hello[:20])
        socket.incoming.put_nowait(hello[20:] + _message() + _descriptor("slack"))
        await adapter.connect()
        assert adapter.caps.max_len == 2900
        for name, bot in _BOTS.items():
            assert await socket.outgoing.get() == {"type": "hello", "platform": name, "botId": bot["botId"]}
        entered, admitted = asyncio.Event(), asyncio.Event()
        accepted: list[Inbound] = []

        async def sink(item: Inbound) -> None:
            accepted.append(item)
            entered.set()
            await admitted.wait()

        async with asyncio.timeout(3), asyncio.TaskGroup() as tasks:
            tasks.create_task(adapter.listen(sink))
            await entered.wait()
            assert socket.outgoing.empty() and len(accepted) == 1
            assert accepted[0].chat.platform == "telegram" and accepted[0].chat.thread_id == "thread-1"
            admitted.set()
            assert await socket.outgoing.get() == {"type": "inbound_ack", "bufferId": "first"}
            assert (await adapter.send(_out("discord", "unconfigured"))).outcome is Outcome.REFUSED
            calls = {name: tasks.create_task(adapter.send(_out(name, "to " + name))) for name in _BOTS}
            frames = [await socket.outgoing.get() for _ in calls]
            for frame in reversed(frames):
                name = frame["platform"]
                assert frame["type"] == "outbound" and frame["botId"] == _BOTS[name]["botId"]
                assert frame["action"] == {"op": "send", "chat_id": "common", "content": "to " + name,
                                           "reply_to": "m1", "metadata": {"thread_id": "thread-1"}}
                socket.incoming.put_nowait(json.dumps({"type": "outbound_result", "requestId": frame["requestId"],
                                                      "result": {"success": True, "message_id": name}}) + "\n")
            for name, task in calls.items():
                assert (await task).message_id == name
            interrupted = tasks.create_task(adapter.send(_out("slack", "interrupted")))
            assert (await socket.outgoing.get())["type"] == "outbound"
            await adapter.close()
            assert (await interrupted).outcome is Outcome.UNKNOWN
        assert socket.closed and len(accepted) == 1

    asyncio.run(scenario())


def test_handshake_refusal_and_interrupted_admission_leave_no_old_frames_or_acks(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        socket = Socket()
        adapter = _adapter(tmp_path, monkeypatch, socket)
        socket.incoming.put_nowait(_message(buffer="stale") + _descriptor("telegram", version=99))
        with pytest.raises(Fatal, match="protocol"):
            await adapter.connect()
        assert socket.closed
        second = Socket()

        async def dial(*_args, **_kwargs) -> Socket:
            return second

        monkeypatch.setattr(relay, "_Upgrade", dial)
        second.incoming.put_nowait(_descriptor("telegram") + _descriptor("slack") + _message(text="second"))
        await adapter.connect()
        assert (await second.outgoing.get())["type"] == (await second.outgoing.get())["type"] == "hello"

        async def fail(event: Inbound) -> None:
            assert event.text == "second"
            raise OSError("admission unavailable")

        with pytest.raises(ConnectionError):
            await adapter.listen(fail)
        assert second.outgoing.empty() and second.closed

    asyncio.run(scenario())


def test_gateway_relay_socket_admits_once_replies_and_reports_the_real_link(tmp_path: Path) -> None:
    async def scenario() -> None:
        done: asyncio.Future[list[dict]] = asyncio.get_running_loop().create_future()

        async def connector(socket: ServerConnection) -> None:
            assert socket.request is not None and socket.request.path == "/internal/relay"
            _check_authorization(socket.request.headers["Authorization"])
            assert json.loads(await socket.recv()) == {"type": "hello", "platform": "telegram", "botId": "bot-1"}
            await socket.send(_descriptor("telegram") + _message(author="other", buffer="refused") +
                              _message() + _message(buffer="redelivery"))
            received = []
            while len(received) < 4:
                frame = json.loads(await socket.recv())
                received.append(frame)
                if frame["type"] == "outbound":
                    await socket.send(json.dumps({"type": "outbound_result", "requestId": frame["requestId"],
                                                 "result": {"success": True, "message_id": "reply"}}) + "\n")
            done.set_result(received)
            await socket.wait_closed()

        async with serve(connector, "127.0.0.1", 0) as server:
            port = next(iter(server.sockets)).getsockname()[1]
            env = {**_ENV, "GATEWAY_RELAY_URL": f"ws://127.0.0.1:{port}/internal",
                   "GATEWAY_RELAY_PLATFORMS": "telegram", "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}
            tree = {"telegram": {"allowed_users": ["u"]}}
            running = await assembly.start(Home.at(tmp_path), env, tree, tree)
            try:
                received = await asyncio.wait_for(done, 10)
                assert [f["bufferId"] for f in received if f["type"] == "inbound_ack"] == [
                    "refused", "first", "redelivery"]
                outgoing, = [f for f in received if f["type"] == "outbound"]
                assert outgoing["platform"] == "telegram" and "Session ID" in outgoing["action"]["content"]
                host = running.runtime.app.services.messaging
                assert host is not None
                row = next(c for c in host.channels().channels if c.platform == "telegram")
                assert row.relay == "exclusive" and row.blocked and "connected for text" in row.blocked
            finally:
                await assembly.stop(running)

    asyncio.run(scenario())


def test_relay_interrupt_targets_only_the_running_request_of_its_own_chat(tmp_path: Path) -> None:
    from hermes.rpc.live.sessions import Ended, Host, Job

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        ready: asyncio.Queue[Job] = asyncio.Queue()
        connected: asyncio.Future[ServerConnection] = loop.create_future()
        ack: asyncio.Queue[str] = asyncio.Queue()

        class Paused:
            def run(self, job: Job, host: Host) -> Ended:
                loop.call_soon_threadsafe(ready.put_nowait, job)
                assert job.cancel.wait(seconds(20))
                return Ended("interrupted")

        async def connector(socket: ServerConnection) -> None:
            assert json.loads(await socket.recv())["type"] == "hello"
            await socket.send(_descriptor("telegram"))
            connected.set_result(socket)
            async for raw in socket:
                frame = json.loads(raw)
                if frame["type"] == "outbound":
                    await socket.send(json.dumps({"type": "outbound_result", "requestId": frame["requestId"],
                                                 "result": {"success": True, "message_id": "reply"}}) + "\n")
                elif frame == {"type": "going_idle"}:
                    await socket.send('{"type":"going_idle_ack"}\n')
                else:
                    ack.put_nowait(frame["bufferId"])

        async with serve(connector, "127.0.0.1", 0) as server:
            port = next(iter(server.sockets)).getsockname()[1]
            env = {**_ENV, "GATEWAY_RELAY_URL": f"ws://127.0.0.1:{port}/internal",
                   "GATEWAY_RELAY_PLATFORMS": "telegram", "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}
            running = await assembly.start(Home.at(tmp_path), env, {}, {})
            running.runtime.app.services.live.engine = Paused()
            jobs: list[Job] = []
            try:
                async with asyncio.timeout(12):
                    socket = await connected
                    for i in ("1", "2"):
                        event = json.loads(_message(text="pause " + i, buffer=i))
                        event["event"]["source"]["thread_id"] = "thread-" + i
                        event["event"]["message_id"] = "m" + i
                        await socket.send(json.dumps(event) + "\n")
                        assert await ack.get() == i
                        jobs.append(await ready.get())
                    assert jobs[0].session != jobs[1].session
                    stop = {"type": "interrupt_inbound", "chat_id": "common",
                            "session_key": "agent:main:telegram:dm:common:thread-1"}
                    for bad in ({"chat_id": "other"}, {"session_key": "agent:x:telegram:dm:common:thread-1"},
                                {"session_key": []}, {"botId": "bot-2"}, {"platform": "slack"}):
                        await socket.send(json.dumps(stop | bad) + "\n")
                    # A duplicate admission acts as a barrier on this ordered socket.
                    await socket.send(_message(buffer="before"))
                    assert await ack.get() == "before"
                    assert not any(job.cancel.is_set for job in jobs)
                    await socket.send(json.dumps(stop) + "\n" + _message(buffer="after"))
                    assert await ack.get() == "after"
                    assert jobs[0].cancel.is_set
                    assert not jobs[1].cancel.is_set
            finally:
                for job in jobs:
                    job.cancel.set(Stop("interrupted"))
                await assembly.stop(running)

    asyncio.run(scenario())


def test_connector_profile_stamp_reaches_only_its_served_home(tmp_path: Path) -> None:
    from tests.integration.test_profile_ownership import _mark

    from hermes.gateway.inbound.profile_routes import ProfileRoute
    from hermes.gateway.process.host import Host

    async def scenario() -> None:
        (tmp_path / "profiles/work").mkdir(parents=True)
        (tmp_path / "profiles/work/config.yaml").write_text("{}\n")
        connected: asyncio.Future[ServerConnection] = asyncio.get_running_loop().create_future()
        ack: asyncio.Queue[str] = asyncio.Queue()
        replies: asyncio.Queue[dict] = asyncio.Queue()

        async def connector(socket: ServerConnection) -> None:
            assert json.loads(await socket.recv())["type"] == "hello"
            await socket.send(_descriptor("telegram"))
            connected.set_result(socket)
            async for raw in socket:
                frame = json.loads(raw)
                if frame["type"] == "outbound":
                    replies.put_nowait(frame["action"])
                    await socket.send(json.dumps({"type": "outbound_result", "requestId": frame["requestId"],
                                                 "result": {"success": True, "message_id": "reply"}}) + "\n")
                elif frame == {"type": "going_idle"}:
                    await socket.send('{"type":"going_idle_ack"}\n')
                else:
                    ack.put_nowait(frame["bufferId"])

        async with serve(connector, "127.0.0.1", 0) as server:
            port = next(iter(server.sockets)).getsockname()[1]
            env = {**_ENV, "GATEWAY_RELAY_URL": f"ws://127.0.0.1:{port}/internal",
                   "GATEWAY_RELAY_PLATFORMS": "telegram", "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}
            host = Host(Home.at(tmp_path), env, multiplex=True, port=0, publish=lambda _: None)
            await host.start()
            try:
                async with asyncio.timeout(12):
                    assert host.served() == ["default", "work"]
                    socket = await connected
                    other = _message(profile="missing", buffer="unserved")
                    work = _message(profile="work", buffer="work")
                    await socket.send(other + work + _message())
                    assert await ack.get() == "work"
                    assert await ack.get() == "first"
                    pair = [await replies.get(), await replies.get()]
                    assert {action["metadata"]["profile"] for action in pair} == {"work", "default"}
                    assert all(action["metadata"]["user_id"] == "u" and "Session ID" in action["content"]
                               for action in pair)
                    for name, scope in host.scopes.items():
                        namespace = "main" if name == "default" else name
                        router = scope.running.runtime.router
                        assert router.current(f"agent:{namespace}:telegram:dm:common:thread-1")
                    # A local rule has priority, even over the connector's default stamp.
                    host.routes = (ProfileRoute("override", "telegram", "work"),)
                    directed = _message(buffer="local").replace('"m1"', '"m2"').replace("thread-1", "thread-2")
                    await socket.send(directed)
                    assert await ack.get() == "local"
                    assert (await replies.get())["metadata"]["profile"] == "default"
                    key = "telegram:dm:common:thread-2"
                    assert host.scopes["work"].running.runtime.router.current("agent:work:" + key)
                    assert not host.scopes["default"].running.runtime.router.current("agent:main:" + key)
                    host.routes = ()
                    _mark(tmp_path, "work")
                    await socket.send(work + _message(buffer="duplicate"))
                    assert await ack.get() == "duplicate"
                    assert replies.empty()
            finally:
                await host.stop()

    asyncio.run(scenario())


def test_pending_relay_receipts_keep_scope_owner_and_deadline_across_restart(tmp_path: Path) -> None:
    from hermes.gateway.inbound.ledger import Ledger

    path = tmp_path / "ledger.db"
    adapter = relay.Relay(RelayLinks(tmp_path, _ENV, {}, launch=True), "default", multiplex=True)
    ledger = Ledger(path, mono=lambda: 100, boot="same")
    events = []
    try:
        for scope in ("workspace1", "workspace2"):
            frame = json.loads(_message(name="slack", bot="bot-2", profile="work", text="hello"))
            frame["event"]["source"]["scope_id"] = scope
            inbound = relay._inbound(frame, adapter, frozenset())
            assert inbound is not None
            target = ReplyTarget(inbound.chat, inbound.message_id)
            request = ledger.admit("slack", "bot-2", inbound, target, keep=True)
            assert request is not None
            ledger.bind([request], scope, inbound)
            events.append((request, scope, inbound, target))
    finally:
        ledger.close()

    now = 3699
    ledger = Ledger(path, mono=lambda: now, boot="same")
    try:
        assert ledger.unsent() == [("slack", req, scope, msg, False) for req, scope, msg, _ in events]
        for req, scope, msg, target in events:
            assert ledger.target(req) == target
            assert ledger.admit("slack", "bot-2", msg, target, keep=True) is None
            assert ledger.received(req, scope, "slack", "bot-2", "common")
            assert not ledger.received(req, scope, "slack", "bot-1", "common")
        # Redelivery without its workspace discriminator cannot become a third message.
        bare = relay._inbound(json.loads(_message(name="slack", bot="bot-2")), adapter, frozenset())
        assert bare is not None
        assert ledger.admit("slack", "bot-2", bare, ReplyTarget(bare.chat), keep=True) is None
        now = 3701
        assert ledger.unsent() == []
        assert all(ledger.target(req) == target for req, _, _, target in events)
    finally:
        ledger.close()


def test_restored_chat_cannot_cross_connectors_or_assume_unbound_legacy_grants(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.gateway.inbound.ledger import Ledger
    from hermes.gateway.process.runtime import Runtime
    from hermes.gateway.types import Sender

    async def scenario() -> None:
        adapter = _adapter(tmp_path, monkeypatch, Socket())
        event = relay._inbound(json.loads(_message(text="held")), adapter, frozenset())
        assert event is not None
        plain = _out("telegram", "").target.chat
        old = Inbound(plain, Sender(ids.user_id("u")), ids.platform_message_id("m0"), "held", time.time())
        ledger = Ledger.at_home(tmp_path)
        try:
            bound = ledger.admit("telegram", "bot-1", event, ReplyTarget(event.chat), keep=True)
            legacy = ledger.admit("telegram", "bot-1", old, ReplyTarget(old.chat), keep=True)
            assert bound and legacy
        finally:
            ledger.close()
        launched = []

        async def capture(self, served, inbound, target, request, text, command) -> None:
            launched.append(request)

        monkeypatch.setattr(Runtime, "_process", capture)
        for bot, expected in [("replacement", []), ("bot-1", [bound])]:
            bots = {**_BOTS, "telegram": {"botId": bot}}
            env = {**_ENV, "GATEWAY_RELAY_BOT_IDS": json.dumps(bots),
                   "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}
            socket = Socket()
            socket.incoming.put_nowait(_descriptor("telegram") + _descriptor("slack"))
            _adapter(tmp_path, monkeypatch, socket)
            running = await assembly.start(Home.at(tmp_path), env, {}, {})
            try:
                await asyncio.wait_for(running.runtime.recovered.wait(), 4)
                assert launched == expected
                assert running.runtime.target_of(legacy) is None
                assert bool(running.runtime.target_of(bound)) == bool(expected)
            finally:
                await assembly.stop(running)

    asyncio.run(scenario())


def test_shutdown_buffers_before_any_profile_is_withdrawn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.gateway.process.host import Host

    async def scenario() -> None:
        (tmp_path / "profiles/work").mkdir(parents=True)
        (tmp_path / "profiles/work/config.yaml").write_text("{}\n")
        env = {**_ENV, "GATEWAY_RELAY_PLATFORMS": "telegram", "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}
        socket = Socket()
        _adapter(tmp_path, monkeypatch, socket)
        host = Host(Home.at(tmp_path), env, multiplex=True, port=0, publish=lambda _: None)
        socket.incoming.put_nowait(_descriptor("telegram"))
        await host.start()
        assert host.served() == ["default", "work"]
        # A stale unsolicited receipt cannot authorize this shutdown.
        socket.incoming.put_nowait('{"type":"going_idle_ack"}\n' + _message())
        observed = []
        stopping = None
        try:
            async with asyncio.timeout(10):
                while not socket.closed:
                    if socket.outgoing.empty():
                        await asyncio.sleep(0.01)
                        continue
                    frame = await socket.outgoing.get()
                    if frame["type"] == "outbound":
                        socket.incoming.put_nowait(json.dumps({"type": "outbound_result",
                            "requestId": frame["requestId"], "result": {"success": True}}) + "\n")
                    elif frame["type"] == "going_idle":
                        assert frame == {"type": "going_idle"}
                        observed.append("buffer")
                        assert host.served() == ["default", "work"]
                        socket.incoming.put_nowait(_message(profile="work", buffer="last"))
                    elif frame["type"] == "inbound_ack":
                        observed.append(frame["bufferId"])
                        if frame["bufferId"] == "first":
                            stopping = asyncio.create_task(host.stop())
                        if frame["bufferId"] == "last":
                            socket.incoming.put_nowait('{"type":"going_idle_ack"}\n' +
                                                      _message(profile="work", buffer="too-late"))
            assert observed == ["first", "buffer", "last"]
        finally:
            if stopping is not None:
                await stopping
            else:
                await host.stop()

    asyncio.run(scenario())


@pytest.mark.parametrize("ending", ["cancel", "disconnect", "timeout"])
def test_unconfirmed_buffer_switch_still_closes_socket_and_settles_writes(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str) -> None:
    async def scenario() -> None:
        socket = Socket()
        _adapter(tmp_path, monkeypatch, socket)
        socket.incoming.put_nowait(_descriptor("telegram"))
        env = {**_ENV, "GATEWAY_RELAY_PLATFORMS": "telegram", "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}
        running = await assembly.start(Home.at(tmp_path), env, {}, {})
        async with asyncio.timeout(10):
            assert await running.runtime.platforms["telegram"].link.wait_up(4)
            assert (await socket.outgoing.get())["type"] == "hello"
            assert running.relay is not None
            pending = asyncio.create_task(running.relay.send(_out("telegram", "last reply")))
            assert (await socket.outgoing.get())["type"] == "outbound"
            task = asyncio.create_task(assembly.stop(running))
            assert await socket.outgoing.get() == {"type": "going_idle"}
            if ending == "disconnect":
                socket.incoming.put_nowait(None)
            if ending == "cancel":
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                await task
            assert (await pending).outcome is Outcome.UNKNOWN
            assert socket.closed and socket.outgoing.empty()

    asyncio.run(scenario())


@pytest.mark.parametrize("stored", ["-legacy imported chat", "corrupt\x00name", ""])
def test_interrupt_uses_only_valid_stored_session_identifiers(stored: str) -> None:
    from tests.property.routes_world import router, store_as_main

    from hermes.gateway.keys import KeyPolicy
    from hermes.gateway.types import Sender

    chat = _out("telegram", "").target.chat
    sender = Sender(ids.user_id("u"))
    with router(KeyPolicy()) as routes:
        key, _ = store_as_main(routes, chat, sender)
        original = routes.routes.get(routes.scope, key)
        assert original is not None
        routes.routes.put(routes.scope, key, {**original, "session_id": stored}, time.time())
        assert routes.current(key) is None
        routes.route(chat, sender, None)
        assert routes.current(key) == (stored if stored.startswith("-") else None)
        current = routes.routes.get(routes.scope, key)
        assert current is not None and current["session_id"] == stored
