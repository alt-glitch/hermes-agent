"""A local stand-in for a BlueBubbles server's REST API, shaped after BlueBubbles Server's API docs
and `main`'s adapter: every call needs `?password=`; `ping`, `server/info` (Private API and helper
on), `webhook` (list, register, delete), `chat/query`, `message/text`, `chat/new`,
`message/attachment` (multipart), `attachment/<guid>/download`, `chat/<guid>/typing|read`.
`deliver` posts an event to the webhook URL the adapter registered, as the server does.
"""
from __future__ import annotations

import itertools
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class StandIn:
    def __init__(self, password: str = "s3cret pass") -> None:
        self.password = password
        self.lock = threading.Lock()
        self.calls: list[tuple[str, str, Any]] = []
        self.hooks: dict[int, dict[str, Any]] = {}
        self.chats = [{"guid": "iMessage;-;+15550001111", "chatIdentifier": "+15550001111"},
                      {"guid": "iMessage;+;chat777", "chatIdentifier": "chat777"}]
        self.blobs: dict[str, bytes] = {}
        self.fates: list[tuple[int, str | None]] = []
        self.ids = itertools.count(1)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def refuse(self, status: int, retry_after: str | None = None) -> None:
        with self.lock:
            self.fates.append((status, retry_after))

    def sent(self, path: str = "/api/v1/message/text") -> list[Any]:
        with self.lock:
            return [body for method, where, body in self.calls if method == "POST" and where == path]

    def called(self, method: str, prefix: str) -> list[str]:
        with self.lock:
            return [where for m, where, _ in self.calls if m == method and where.startswith(prefix)]

    def wait(self, condition: Callable[[], object], timeout: float = 30) -> Any:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if found := condition():
                return found
            time.sleep(0.05)
        raise AssertionError("the stand-in never saw what the test waited for")

    def deliver(self, record: dict[str, Any], *, password: str | None = None, event: str = "new-message") -> int:
        """POST an event to the registered webhook (its password swapped for *password* when given)."""
        with self.lock:
            url = next(iter(self.hooks.values()))["url"]
        if password is not None:
            parts = urllib.parse.urlsplit(url)
            url = urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode({"password": password})))
        data = json.dumps({"type": event, "data": record}).encode()
        request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                return reply.status
        except urllib.error.HTTPError as error:
            return error.code

    @staticmethod
    def message(text: str, *, guid: str = "msg-in-1", chat: str = "iMessage;-;+15550001111",
                sender: str = "+15550001111", **extra: Any) -> dict[str, Any]:
        return {"guid": guid, "text": text, "isFromMe": False, "dateCreated": 1_760_000_000_000,
                "handle": {"address": sender}, "chats": [{"guid": chat}], **extra}

    # --- the server -----------------------------------------------------------------------------

    def _answer(self, method: str, path: str, body: Any) -> tuple[int, Any, dict[str, str]]:
        if path == "/api/v1/ping":
            return 200, {"status": 200, "message": "Ping received!", "data": "pong"}, {}
        if path == "/api/v1/server/info":
            return 200, {"status": 200, "data": {"private_api": True, "helper_connected": True,
                                                 "detected_icloud": "me@icloud.com"}}, {}
        if path == "/api/v1/webhook":
            if method == "POST":
                hook_id = next(self.ids)
                self.hooks[hook_id] = {"id": hook_id, "url": body["url"], "events": body["events"]}
            return 200, {"status": 200, "data": list(self.hooks.values())}, {}
        if path.startswith("/api/v1/webhook/") and method == "DELETE":
            self.hooks.pop(int(path.rsplit("/", 1)[1]), None)
            return 200, {"status": 200}, {}
        if path == "/api/v1/chat/query":
            return 200, {"status": 200, "data": self.chats}, {}
        if path in ("/api/v1/message/text", "/api/v1/chat/new", "/api/v1/message/attachment"):
            if self.fates:
                status, wait = self.fates.pop(0)
                return status, {"status": status, "message": "Too many requests"}, {"Retry-After": wait} if wait else {}
            return 200, {"status": 200, "data": {"guid": f"msg-out-{next(self.ids)}"}}, {}
        return 200, {"status": 200, "data": {}}, {}

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: object) -> None:
                pass

            def handle_any(self, method: str) -> None:
                parts = urllib.parse.urlsplit(self.path)
                query = urllib.parse.parse_qs(parts.query)
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0) or 0))
                if query.get("password", [""])[0] != standin.password:
                    self.reply(401, {"status": 401, "message": "Unauthorized"}, {})
                    return
                if parts.path.startswith("/api/v1/attachment/") and parts.path.endswith("/download"):
                    blob = standin.blobs.get(urllib.parse.unquote(parts.path.split("/")[4]), b"")
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(blob)))
                    self.end_headers()
                    self.wfile.write(blob)
                    return
                kind = self.headers.get("Content-Type", "")
                body: Any = json.loads(raw) if kind.startswith("application/json") and raw else raw
                with standin.lock:
                    standin.calls.append((method, urllib.parse.unquote(parts.path), body))
                    status, answer, headers = standin._answer(method, parts.path, body)
                self.reply(status, answer, headers)

            def reply(self, status: int, answer: Any, headers: dict[str, str]) -> None:
                data = json.dumps(answer).encode()
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self.handle_any("GET")

            def do_POST(self) -> None:
                self.handle_any("POST")

            def do_DELETE(self) -> None:
                self.handle_any("DELETE")

        return Handler
