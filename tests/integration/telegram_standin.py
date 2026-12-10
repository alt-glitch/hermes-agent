"""A local stand-in for the Telegram Bot API: enough of it to run a real gateway against.

It keeps updates for `getUpdates` (long polling with `offset`, as Telegram does: updates before
the offset are dropped, the rest are returned again until acknowledged), records every call, and
can be told to answer a method's next calls with an error (`refuse`).
"""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class StandIn:
    def __init__(self, token: str, bot_id: int = 999, username: str = "hermes_test_bot") -> None:
        self.token = token
        self.me = {"id": bot_id, "is_bot": True, "first_name": "Hermes", "username": username}
        self.lock = threading.Condition()
        self.updates: list[dict[str, Any]] = []
        self.delivered: list[dict[str, Any]] = []
        self.next_update = 1
        self.next_message = 100
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.messages: dict[tuple[str, int], dict[str, Any]] = {}
        self.refusals: dict[str, deque[dict[str, Any]]] = {}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    # --- what a test does ---------------------------------------------------------------------

    def user_says(self, text: str, *, chat: int = 111, chat_type: str = "private", user: int = 111,
                  thread: int | None = None, forum: bool = False, reply_to: int | None = None) -> int:
        with self.lock:
            message_id = self.next_message
            self.next_message += 1
            message: dict[str, Any] = {
                "message_id": message_id, "date": int(time.time()), "text": text,
                "from": {"id": user, "is_bot": False, "first_name": "Alice"},
                "chat": {"id": chat, "type": chat_type, **({"title": "Team"} if chat_type != "private"
                                                           else {"first_name": "Alice"}),
                         **({"is_forum": True} if forum else {})}}
            if thread is not None:
                message["message_thread_id"] = thread
                message["is_topic_message"] = True
            if reply_to is not None:
                message["reply_to_message"] = {"message_id": reply_to, "text": "earlier"}
            self.updates.append({"update_id": self.next_update, "message": message})
            self.next_update += 1
            self.lock.notify_all()
            return message_id

    def replay(self, message_id: int) -> None:
        """Telegram sends an update it already sent again (as after an unacknowledged poll)."""
        with self.lock:
            original = next(u for u in self.delivered if u["message"]["message_id"] == message_id)
            self.updates.append({"update_id": self.next_update, "message": original["message"]})
            self.next_update += 1
            self.lock.notify_all()

    def refuse(self, method: str, error_code: int, description: str, retry_after: int | None = None) -> None:
        reply: dict[str, Any] = {"ok": False, "error_code": error_code, "description": description}
        if retry_after is not None:
            reply["parameters"] = {"retry_after": retry_after}
        with self.lock:
            self.refusals.setdefault(method, deque()).append(reply)

    def sent(self, method: str = "sendMessage") -> list[dict[str, Any]]:
        with self.lock:
            return [params for name, params in self.calls if name == method]

    def wait(self, check: Any, timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        with self.lock:
            while not check():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(f"not reached; calls: {[c for c in self.calls if c[0] != 'getUpdates']}")
                self.lock.wait(min(remaining, 0.2))

    # --- the API --------------------------------------------------------------------------------

    def _api(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            self.calls.append((method, params))
            self.lock.notify_all()
            queued = self.refusals.get(method)
            if queued:
                return queued.popleft()
        if method == "getMe":
            return {"ok": True, "result": self.me}
        if method == "getUpdates":
            return {"ok": True, "result": self._poll(params)}
        if method == "sendMessage":
            with self.lock:
                message_id = self.next_message
                self.next_message += 1
                self.messages[(str(params["chat_id"]), message_id)] = dict(params)
                self.lock.notify_all()
            return {"ok": True, "result": {"message_id": message_id, "chat": {"id": params["chat_id"]},
                                           "text": params.get("text")}}
        if method == "editMessageText":
            key = (str(params["chat_id"]), int(params["message_id"]))
            with self.lock:
                if key not in self.messages:
                    return {"ok": False, "error_code": 400, "description": "Bad Request: message to edit not found"}
                if self.messages[key].get("text") == params.get("text"):
                    return {"ok": False, "error_code": 400, "description": "Bad Request: message is not modified"}
                self.messages[key]["text"] = params.get("text")
            return {"ok": True, "result": True}
        return {"ok": True, "result": True}

    def _poll(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        offset = int(params.get("offset", 0) or 0)
        deadline = time.monotonic() + min(float(params.get("timeout", 0)), 2.0)
        with self.lock:
            self.updates = [u for u in self.updates if u["update_id"] >= offset]
            while not self.updates and time.monotonic() < deadline:
                self.lock.wait(0.05)
            batch = list(self.updates)
            self.delivered += batch
            return batch

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                return

            def do_POST(self) -> None:
                prefix = f"/bot{standin.token}/"
                if not self.path.startswith(prefix):
                    self._answer(404, {"ok": False, "error_code": 404, "description": "Not Found"})
                    return
                length = int(self.headers.get("Content-Length") or 0)
                params = json.loads(self.rfile.read(length) or b"{}")
                self._answer(200, standin._api(self.path[len(prefix):], params))

            def _answer(self, status: int, body: dict[str, Any]) -> None:
                data = json.dumps(body).encode()
                self.send_response(status if body.get("ok", True) else 200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler
