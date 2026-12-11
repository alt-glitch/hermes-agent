"""A local stand-in for a signal-cli daemon in HTTP mode (`signal-cli daemon --http`), shaped after
signal-cli's JSON-RPC and server-sent-event interface as `main`'s Signal adapter uses it:

- `GET /api/v1/check` answers 200 with the versions;
- `GET /api/v1/events?account=<number>` streams `event:receive` / `data:<envelope JSON>` blocks, one
  per envelope the test pushes, with keepalive comments;
- `POST /api/v1/rpc` takes JSON-RPC 2.0: `send` (recorded; answered with a timestamp and per-recipient
  results, or with a scripted error), `sendTyping`, `sendReaction`, `getAttachment` (base64 of a blob
  the test stored), `listContacts`, `listAccounts`.

`echo` makes the daemon behave as a linked device of the account's own phone: every message sent
comes back on the stream as a `syncMessage.sentMessage` with the send's timestamp.
"""
from __future__ import annotations

import base64
import itertools
import json
import queue
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class StandIn:
    def __init__(self, account: str, *, accounts: list[str] | None = None, echo: bool = False) -> None:
        self.account = account
        self.accounts = accounts if accounts is not None else [account]
        self.echo = echo
        self.lock = threading.Lock()
        self.calls: list[dict[str, Any]] = []
        self.fates: list[dict[str, Any]] = []
        self.blobs: dict[str, bytes] = {}
        self.contacts: list[dict[str, Any]] = []
        self.streams: list[queue.Queue[dict[str, Any] | None]] = []
        self.clock = itertools.count(1_760_000_100_000, 1000)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.drop_streams()
        self.server.shutdown()
        self.server.server_close()

    # --- what the test does ---------------------------------------------------------------------

    def push(self, envelope: dict[str, Any]) -> None:
        with self.lock:
            for stream in self.streams:
                stream.put({"envelope": envelope, "account": self.account})

    def drop_streams(self) -> None:
        with self.lock:
            for stream in self.streams:
                stream.put(None)
            self.streams.clear()

    def listening(self) -> int:
        with self.lock:
            return len(self.streams)

    def refuse(self, error: dict[str, Any]) -> None:
        """The next `send` is answered with this JSON-RPC error."""
        with self.lock:
            self.fates.append(error)

    def sent(self) -> list[dict[str, Any]]:
        with self.lock:
            return [c["params"] | {"timestamp": c["timestamp"]} for c in self.calls
                    if c["method"] == "send" and "timestamp" in c]

    def methods(self) -> list[str]:
        with self.lock:
            return [c["method"] for c in self.calls]

    def wait(self, condition: Callable[[], object], timeout: float = 30) -> Any:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if found := condition():
                return found
            time.sleep(0.05)
        raise AssertionError("the stand-in never saw what the test waited for")

    @staticmethod
    def dm(text: str, *, number: str = "+15550001111", uuid: str = "8f7e6d5c-0000-4000-8000-000000000001",
           ts: int = 1_760_000_000_000, **data: Any) -> dict[str, Any]:
        return {"source": number, "sourceNumber": number, "sourceUuid": uuid, "sourceName": "Alice",
                "sourceDevice": 1, "timestamp": ts, "dataMessage": {"timestamp": ts, "message": text, **data}}

    # --- the daemon -----------------------------------------------------------------------------

    def _rpc(self, request: dict[str, Any]) -> dict[str, Any]:
        method, params = request.get("method"), request.get("params") or {}
        call: dict[str, Any] = {"method": method, "params": params}
        reply: dict[str, Any] = {"jsonrpc": "2.0", "id": request.get("id")}
        with self.lock:
            self.calls.append(call)
            fate = self.fates.pop(0) if method == "send" and self.fates else None
        if fate is not None:
            return reply | {"error": fate}
        if method == "send":
            call["timestamp"] = stamp = next(self.clock)
            if self.echo:   # the account's other device syncs the sent message back, just after
                threading.Timer(0.2, self.push, [{
                    "sourceNumber": self.account, "sourceUuid": "self-uuid", "timestamp": stamp,
                    "syncMessage": {"sentMessage": {"destinationNumber": self.account, "timestamp": stamp,
                                                    "message": params.get("message", "")}}}]).start()
            target = {"groupId": params["groupId"]} if "groupId" in params else {"uuid": params["recipient"][0]}
            return reply | {"result": {"timestamp": stamp, "results": [{"recipientAddress": target,
                                                                         "type": "SUCCESS"}]}}
        if method == "getAttachment":
            blob = self.blobs.get(params.get("id", ""))
            if blob is None:
                return reply | {"error": {"code": -1, "message": "Attachment not found"}}
            return reply | {"result": {"data": base64.b64encode(blob).decode()}}
        if method == "listContacts":
            return reply | {"result": self.contacts}
        if method == "listAccounts":
            return reply | {"result": [{"number": n} for n in self.accounts]}
        return reply | {"result": {}}

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: object) -> None:
                pass

            def answer(self, status: int, body: dict[str, Any] | list[Any]) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                if self.path == "/api/v1/check":
                    self.answer(200, {"versions": {"signal-cli": "0.13.22"}})
                    return
                if not self.path.startswith("/api/v1/events"):
                    self.answer(404, {})
                    return
                stream: queue.Queue[dict[str, Any] | None] = queue.Queue()
                with standin.lock:
                    standin.streams.append(stream)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(b":\n\n")
                self.wfile.flush()
                while True:
                    try:
                        event = stream.get(timeout=5)
                    except queue.Empty:
                        self.wfile.write(b":\n\n")   # keepalive
                        self.wfile.flush()
                        continue
                    if event is None:
                        return
                    self.wfile.write(b"event:receive\ndata:" + json.dumps(event).encode() + b"\n\n")
                    self.wfile.flush()

            def do_POST(self) -> None:
                if self.path != "/api/v1/rpc":
                    self.answer(404, {})
                    return
                request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                self.answer(200, standin._rpc(request))

        return Handler
