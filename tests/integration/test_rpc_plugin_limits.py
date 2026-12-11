"""The limits the wire puts on plugins (`plans/plugins.md`, "From rpc (round 4)"):

- `plugin.call` runs on its own small pool, so slow plugin methods never hold a write of any client;
- a plugin event names a session the server already streams, or it is dropped (a plugin cannot grow
  the server's memory with made-up session ids);
- a plugin event's payload is at most 64 KiB of JSON (the replay log is bounded by frames, not bytes).
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any

from hermes.rpc import methods as m
from hermes.rpc.live.streams import Streams
from hermes.rpc.handlers.plugins import PAYLOAD_LIMIT, emitter
from hermes.rpc.methods import Lane
from hermes.rpc.server import POOL_SIZES, Connection, Dispatcher, Handlers
from hermes.rpc.types import Epoch, SessionId


def _frames(sent: list[str]) -> list[dict[str, Any]]:
    return [json.loads(text) for text in list(sent)]


def test_plugin_calls_answer_while_every_write_thread_is_held() -> None:
    assert m.PLUGIN_CALL.lane is Lane.PLUGIN and POOL_SIZES[Lane.PLUGIN] < POOL_SIZES[Lane.WRITE]
    release = threading.Event()
    handlers: Handlers[None] = Handlers()

    @handlers.add(m.CRON_DELETE)
    def slow_write(call: Any, params: m.CronJobRef) -> m.Deleted:
        release.wait(10)
        return m.Deleted(deleted=True)

    @handlers.add(m.PLUGIN_CALL)
    def plugin_call(call: Any, params: m.PluginCall) -> m.PluginResult:
        return m.PluginResult(result=params.method)

    sent: list[str] = []
    dispatcher = Dispatcher(handlers, None, lambda connection, params: None, Streams(Epoch("e")))  # type: ignore[arg-type]
    connection = Connection(send=sent.append, ready=True)
    try:
        for n in range(POOL_SIZES[Lane.WRITE] + 2):
            dispatcher.receive(connection, json.dumps({"jsonrpc": "2.0", "id": f"w{n}", "method": "cron.delete",
                                                       "params": {"id": "job"}}))
        dispatcher.receive(connection, json.dumps({"jsonrpc": "2.0", "id": "p", "method": "plugin.call",
                                                   "params": {"plugin": "x", "method": "ping"}}))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not any(f.get("id") == "p" for f in _frames(sent)):
            time.sleep(0.01)
        answered = {f["id"]: f for f in _frames(sent)}
        assert answered["p"]["result"] == {"result": "ping"}
        assert not any(key.startswith("w") for key in answered)  # the writes were all still held
    finally:
        release.set()
        dispatcher.shutdown()


def test_an_event_for_a_session_nobody_streams_is_dropped() -> None:
    streams = Streams(Epoch("e"))
    emit = emitter(streams)
    assert emit("made-up-1", "p", "ping", {}) is False
    assert not streams.has(SessionId("made-up-1"))

    sent: list[str] = []
    follower = Connection(send=sent.append, ready=True)
    streams.follow(SessionId("chat-1"), follower, None, None)
    assert emit("chat-1", "p", "ping", {"n": 1}) is True
    events = [f["params"]["event"] for f in _frames(sent) if f.get("method") == "event"]
    assert events[-1] == {"kind": "plugin.event", "plugin": "p", "event": "ping", "payload": {"n": 1}}


def test_a_payload_over_64_kib_is_dropped() -> None:
    streams = Streams(Epoch("e"))
    sent: list[str] = []
    streams.follow(SessionId("chat-1"), Connection(send=sent.append, ready=True), None, None)
    emit = emitter(streams)
    overhead = len(json.dumps({"t": ""}, separators=(",", ":")))  # measured as the wire sends it
    fits = {"t": "a" * (PAYLOAD_LIMIT - overhead)}
    assert PAYLOAD_LIMIT == 64 * 1024 and len(json.dumps(fits, separators=(",", ":")).encode()) == PAYLOAD_LIMIT
    assert emit("chat-1", "p", "big", fits) is True
    assert emit("chat-1", "p", "too-big", {"t": "a" * (PAYLOAD_LIMIT - overhead + 1)}) is False
    assert emit("chat-1", "p", "too-big", {"t": "é" * (PAYLOAD_LIMIT // 2)}) is False  # bytes, not characters
    names = [f["params"]["event"].get("event") for f in _frames(sent) if f.get("method") == "event"]
    assert "big" in names and "too-big" not in names
