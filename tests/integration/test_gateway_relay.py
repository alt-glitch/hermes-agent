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
                    job.cancel.set("interrupted")
                await assembly.stop(running)

    asyncio.run(scenario())
