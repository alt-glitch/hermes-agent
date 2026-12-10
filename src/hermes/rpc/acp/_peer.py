"""JSON-RPC 2.0 over newline-delimited JSON on a byte stream, in both directions.

The editor calls us (`initialize`, `session/prompt`, ...) and we call the editor
(`session/request_permission`, `elicitation/create`), on the same pipe. Each incoming request runs
on a worker thread, because a `session/prompt` holds its thread until the turn ends; notifications
(`session/cancel`) run on the reader thread, in the order they arrive. Every frame we write goes
through one queue and one writer thread, so a handler's notifications reach the editor before its
reply, in the order it sent them.
"""
from __future__ import annotations

import itertools
import json
import logging
import queue
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, BinaryIO

log = logging.getLogger("hermes.rpc.acp")

type Json = Any
type OnRequest = Callable[[str, Json], Json]
type OnNotification = Callable[[str, Json], None]


class RpcError(Exception):
    """An error reply. The codes and messages are JSON-RPC's own (what the ACP SDK sends)."""

    def __init__(self, code: int, message: str, data: Json = None) -> None:
        super().__init__(message)
        self.code, self.message, self.data = code, message, data

    @classmethod
    def method_not_found(cls, method: str) -> RpcError:
        return cls(-32601, "Method not found", {"method": method})

    @classmethod
    def invalid_params(cls, details: str) -> RpcError:
        return cls(-32602, "Invalid params", {"details": details})

    @classmethod
    def internal(cls, details: str) -> RpcError:
        return cls(-32603, "Internal error", {"details": details})

    def to_json(self) -> dict[str, Json]:
        return {"code": self.code, "message": self.message, "data": self.data}


class PeerClosed(Exception):
    """The editor went away before it answered."""


@dataclass(eq=False)
class _Waiting:
    done: threading.Event = field(default_factory=threading.Event)
    result: Json = None
    error: RpcError | PeerClosed | None = None


class Peer:
    def __init__(self, writer: BinaryIO, workers: int = 32) -> None:
        self._writer = writer
        self._outbound: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()
        self._ids = itertools.count(1)
        self._waiting: dict[int, _Waiting] = {}
        self._lock = threading.Lock()
        self._closed = False
        self._pool = ThreadPoolExecutor(workers, thread_name_prefix="acp")
        self._thread = threading.Thread(target=self._write, name="acp-stdout", daemon=True)
        self._thread.start()

    def notify(self, method: str, params: Json) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def request(self, method: str, params: Json, abandon: threading.Event | None = None) -> Json:
        """Call the editor and wait for its answer. Raises `RpcError` for an error reply and
        `PeerClosed` when the editor is gone or *abandon* was set (the question was settled
        elsewhere); a reply that comes after that is dropped."""
        waiting = _Waiting()
        with self._lock:
            if self._closed:
                raise PeerClosed(method)
            ident = next(self._ids)
            self._waiting[ident] = waiting
        self._send({"jsonrpc": "2.0", "id": ident, "method": method, "params": params})
        try:
            while not waiting.done.wait(0.2):
                if abandon is not None and abandon.is_set():
                    raise PeerClosed(method)
        finally:
            with self._lock:
                self._waiting.pop(ident, None)
        if waiting.error is not None:
            raise waiting.error
        return waiting.result

    def serve(self, reader: BinaryIO, on_request: OnRequest, on_notification: OnNotification) -> None:
        """Read frames until the editor closes its end."""
        for line in reader:
            text = line.decode("utf-8", "replace").strip()
            if not text:
                continue
            try:
                message = json.loads(text)
            except ValueError:
                self._send({"jsonrpc": "2.0", "id": None, "error": RpcError(-32700, "Parse error").to_json()})
                continue
            if not isinstance(message, dict):
                self._send({"jsonrpc": "2.0", "id": None, "error": RpcError(-32600, "Invalid request").to_json()})
                continue
            self._receive(message, on_request, on_notification)

    def _receive(self, message: dict[str, Json], on_request: OnRequest, on_notification: OnNotification) -> None:
        method = message.get("method")
        if isinstance(method, str) and "id" in message:
            self._pool.submit(self._answer, message["id"], method, message.get("params"), on_request)
        elif isinstance(method, str):
            try:
                on_notification(method, message.get("params"))
            except Exception:
                log.exception("ACP notification %s failed", method)
        elif "id" in message:
            self._settle(message)

    def _answer(self, ident: Json, method: str, params: Json, on_request: OnRequest) -> None:
        try:
            reply: dict[str, Json] = {"jsonrpc": "2.0", "id": ident, "result": on_request(method, params)}
        except RpcError as error:
            reply = {"jsonrpc": "2.0", "id": ident, "error": error.to_json()}
        except Exception as error:
            log.exception("ACP %s failed", method)
            reply = {"jsonrpc": "2.0", "id": ident, "error": RpcError.internal(str(error) or type(error).__name__)
                     .to_json()}
        self._send(reply)

    def _settle(self, message: dict[str, Json]) -> None:
        with self._lock:
            waiting = self._waiting.get(message["id"]) if isinstance(message["id"], int) else None
        if waiting is None:
            return
        error = message.get("error")
        if isinstance(error, dict):
            waiting.error = RpcError(int(error.get("code", -32603)), str(error.get("message", "Error")),
                                     error.get("data"))
        else:
            waiting.result = message.get("result")
        waiting.done.set()

    def _send(self, frame: dict[str, Json]) -> None:
        self._outbound.put(json.dumps(frame, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")

    def _write(self) -> None:
        while (data := self._outbound.get()) is not None:
            try:
                self._writer.write(data)
                self._writer.flush()
            except (BrokenPipeError, OSError, ValueError):
                return

    def hang_up(self) -> None:
        """The editor closed its end: every question still waiting fails, and no new one is sent."""
        with self._lock:
            self._closed = True
            waiting = list(self._waiting.values())
        for each in waiting:
            each.error = PeerClosed("the editor closed the connection")
            each.done.set()

    def close(self) -> None:
        """Wait for the handlers still running, then write what they left."""
        self.hang_up()
        self._pool.shutdown(wait=True, cancel_futures=False)
        self._outbound.put(None)
        self._thread.join(timeout=5)
