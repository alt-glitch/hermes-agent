"""A local stand-in for LINE's Messaging API, shaped after LINE's API reference and `main`'s adapter:
`GET /v2/bot/info` (401 for a wrong token), `POST /v2/bot/message/reply` (a reply token works once,
then 400 "Invalid reply token"), `POST /v2/bot/message/push`, `POST /v2/bot/chat/loading/start`,
and the data host's `GET /v2/bot/message/<id>/content`. `deliver` posts signed webhook events to
the adapter as LINE does (`X-Line-Signature`: base64 HMAC-SHA256 of the body with the channel secret).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import itertools
import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

TOKEN, SECRET = "line-token-123", "line-secret-456"


class StandIn:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.tokens: set[str] = set()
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

    def refuse_push(self, status: int, retry_after: str | None = None) -> None:
        with self.lock:
            self.fates.append((status, retry_after))

    def sent(self, kind: str | None = None) -> list[tuple[str, dict[str, Any]]]:
        """(reply|push, message object) for every message LINE accepted, in order."""
        with self.lock:
            return [(path.rsplit("/", 1)[1], m) for path, body in self.calls if path.endswith(("/reply", "/push"))
                    and body.get("_ok") for m in body["messages"] if kind is None or m["type"] == kind]

    def called(self, path: str) -> list[dict[str, Any]]:
        with self.lock:
            return [body for where, body in self.calls if where == path]

    def wait(self, condition: Callable[[], object], timeout: float = 30) -> Any:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if found := condition():
                return found
            time.sleep(0.05)
        raise AssertionError("the stand-in never saw what the test waited for")

    def deliver(self, port: int, events: list[dict[str, Any]], *, secret: str = SECRET) -> int:
        body = json.dumps({"destination": "Ubot", "events": events}).encode()
        signature = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
        request = urllib.request.Request(f"http://127.0.0.1:{port}/line/webhook", data=body, method="POST", headers={
            "Content-Type": "application/json", "X-Line-Signature": signature})
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                return reply.status
        except urllib.error.HTTPError as error:
            return error.code

    def message(self, text: str, *, message_id: str = "m1", user: str = "Ualice", source: dict[str, Any] | None = None,
                redelivery: bool = False, **message: Any) -> dict[str, Any]:
        token = f"rt-{next(self.ids)}"
        with self.lock:
            self.tokens.add(token)
        body = {"id": message_id, "type": "text", "text": text, **message}
        return {"type": "message", "mode": "active", "timestamp": 1_760_000_000_000, "replyToken": token,
                "webhookEventId": f"ev-{message_id}", "deliveryContext": {"isRedelivery": redelivery},
                "source": source or {"type": "user", "userId": user}, "message": body}

    def tap(self, data: str, *, user: str = "Ualice") -> dict[str, Any]:
        token = f"rt-{next(self.ids)}"
        with self.lock:
            self.tokens.add(token)
        return {"type": "postback", "timestamp": 1_760_000_000_000, "replyToken": token,
                "webhookEventId": f"ev-{token}", "source": {"type": "user", "userId": user},
                "postback": {"data": data}}

    # --- the API ---------------------------------------------------------------------------------

    def _answer(self, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any], dict[str, str]]:
        if path == "/v2/bot/message/reply":
            if body.get("replyToken") not in self.tokens:
                return 400, {"message": "Invalid reply token"}, {}
            self.tokens.discard(body["replyToken"])
            body["_ok"] = True
            return 200, {}, {}
        if path == "/v2/bot/message/push":
            if self.fates:
                status, wait = self.fates.pop(0)
                return status, {"message": "Too Many Requests"}, {"Retry-After": wait} if wait else {}
            body["_ok"] = True
            return 200, {}, {}
        return 200, {}, {}

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: object) -> None:
                pass

            def reply(self, status: int, body: bytes | dict[str, Any], headers: dict[str, str] | None = None) -> None:
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def authorized(self) -> bool:
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    self.reply(401, {"message": "Authentication failed. Confirm that the access token in the "
                                                "authorization header is valid."})
                    return False
                return True

            def do_GET(self) -> None:
                if not self.authorized():
                    return
                if self.path == "/v2/bot/info":
                    self.reply(200, {"userId": "Ubot", "basicId": "@hermes", "displayName": "Hermes"})
                elif self.path.endswith("/content"):
                    self.reply(200, standin.blobs.get(self.path.split("/")[4], b""))
                else:
                    self.reply(404, {})

            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if not self.authorized():
                    return
                body = json.loads(raw or b"{}")
                with standin.lock:
                    standin.calls.append((self.path, body))
                    status, answer, headers = standin._answer(self.path, body)
                self.reply(status, answer, headers)

        return Handler
