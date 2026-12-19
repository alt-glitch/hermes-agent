"""A local stand-in for an ntfy server: `GET /<topic>/json` streams one JSON event per line (an
`open` event, then each message published to the topic, as ntfy does with `poll=false`), and
`POST /<topic>` publishes the body (its `X-Tags` kept), records it and answers with the event.
With a token set, a request without `Authorization: Bearer <token>` gets 401.
"""

import itertools
import json
import queue
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class StandIn:
    def __init__(self, token: str | None = None) -> None:
        self.token = token
        self.lock = threading.Lock()
        self.published: list[dict[str, Any]] = []
        self.subscribers: list[tuple[str, queue.Queue[dict[str, Any] | None]]] = []
        self.primed: dict[str, list[dict[str, Any]]] = {}   # topic -> events its next subscriber is sent at once
        self.ids = itertools.count(1)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        with self.lock:
            for _, inbox in self.subscribers:
                inbox.put(None)
        self.server.shutdown()
        self.server.server_close()

    def publish(self, topic: str, message: str, *, tags: list[str] | None = None,
                event_id: str | None = None) -> dict[str, Any]:
        event = {"id": event_id or f"ev{next(self.ids)}", "time": int(time.time()), "event": "message",
                 "topic": topic, "message": message, **({"tags": tags} if tags else {})}
        with self.lock:
            for subscribed, inbox in self.subscribers:
                if subscribed == topic:
                    inbox.put(event)
        return event

    def prime(self, topic: str, events: list[dict[str, Any]]) -> None:
        """*events* (ntfy's event JSON, each naming its own topic) are streamed to the next subscriber of *topic*
        right after `open`, as ntfy sends what was published before a client's `since`: a test needs no wait for
        the subscription."""
        with self.lock:
            self.primed.setdefault(topic, []).extend(events)

    def drop_subscribers(self) -> None:
        """The server closes every stream (a restart, a load balancer timeout)."""
        with self.lock:
            for _, inbox in self.subscribers:
                inbox.put(None)
            self.subscribers.clear()

    def subscribed(self) -> int:
        with self.lock:
            return len(self.subscribers)

    def sent(self) -> list[dict[str, Any]]:
        with self.lock:
            return list(self.published)

    def wait(self, condition: Callable[[], object], timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.05)
        raise AssertionError("the stand-in never saw what the test waited for")

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: object) -> None:
                pass

            def authorized(self) -> bool:
                if standin.token and self.headers.get("Authorization") != f"Bearer {standin.token}":
                    self.send_response(401)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return False
                return True

            def do_GET(self) -> None:
                if not self.authorized():
                    return
                topic = self.path.split("?")[0].strip("/").removesuffix("/json")
                inbox: queue.Queue[dict[str, Any] | None] = queue.Queue()
                with standin.lock:
                    standin.subscribers.append((topic, inbox))
                    for event in standin.primed.pop(topic, []):
                        inbox.put(event)
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Connection", "close")
                self.end_headers()
                self.line({"id": "open1", "time": int(time.time()), "event": "open", "topic": topic})
                while (event := inbox.get()) is not None:
                    self.line(event)

            def line(self, event: dict[str, Any]) -> None:
                self.wfile.write(json.dumps(event).encode() + b"\n")
                self.wfile.flush()

            def do_POST(self) -> None:
                if not self.authorized():
                    return
                body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
                topic = self.path.strip("/")
                tags = [t for t in (self.headers.get("X-Tags") or "").split(",") if t]
                event = standin.publish(topic, body, tags=tags)
                with standin.lock:
                    standin.published.append(event | {"markdown": self.headers.get("X-Markdown")})
                data = json.dumps(event).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler
