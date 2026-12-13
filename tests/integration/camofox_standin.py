"""A camofox-browser stand-in: the REST routes the Camofox plugin calls (camofox-browser's server.js), in-process, so
the tools make their real HTTP calls end to end. Every request is recorded; `overrides` answers one route with a
fixed reply."""

import json
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

PNG = b"\x89PNG\r\n\x1a\nstand-in"


class Camofox:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.tabs: dict[str, dict[str, Any]] = {}      # tabId -> userId, listItemId, url, title
        self.snapshot = '- heading "Example Domain" [e1]\n- link "Learn more" [e2]\n- img "Logo"\n  - /url: /logo.png'
        self.health: dict[str, Any] = {"ok": True}
        self.overrides: dict[tuple[str, str], tuple[int, Any]] = {}
        self.storage: dict[str, dict[str, Any]] = {}    # userId -> Playwright storage state
        self.evaluate: Any = "Example Domain"
        # A real page behind the tab (camofox-browser evaluates in Playwright): `evaluator(expression) -> value`.
        self.evaluator: Callable[[str], Any] | None = None
        self.before: Callable[[str, str], None] | None = None   # called with (method, path) before each reply
        self.counter = 0
        self.lock = threading.Lock()
        standin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send(self, status: int, payload: Any) -> None:
                body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "image/png" if isinstance(payload, bytes) else "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _handle(self, method: str) -> None:
                url = urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw) if raw else None
                query = parse_qs(url.query)
                with standin.lock:
                    if standin.before is not None:
                        standin.before(method, url.path)
                    standin.requests.append({"method": method, "path": url.path, "query": query, "body": body,
                                             "authorization": self.headers.get("Authorization")})
                    reply = standin.overrides.get((method, url.path)) or standin.route(method, url.path, query,
                                                                                       body or {})
                self._send(*reply)

            def do_GET(self) -> None:
                self._handle("GET")

            def do_POST(self) -> None:
                self._handle("POST")

            def do_DELETE(self) -> None:
                self._handle("DELETE")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def route(self, method: str, path: str, query: dict[str, list[str]], body: dict[str, Any]) -> tuple[int, Any]:
        parts = path.strip("/").split("/")
        if path == "/health":
            return 200, self.health
        if method == "GET" and path == "/tabs":
            user = query.get("userId", [""])[0]
            return 200, {"running": True, "tabs": [{"tabId": tid, "listItemId": t["listItemId"], "url": t["url"],
                                                    "title": t["title"]}
                                                   for tid, t in self.tabs.items() if t["userId"] == user]}
        if method == "POST" and path == "/tabs":
            self.counter += 1
            tid = f"tab-{self.counter}"
            self.tabs[tid] = {"userId": body.get("userId"), "listItemId": body.get("listItemId") or
                              body.get("sessionKey"), "url": body.get("url", "about:blank"), "title": "Example Domain"}
            return 200, {"tabId": tid, "url": body.get("url")}
        if method == "DELETE" and parts[0] == "sessions" and len(parts) == 2:
            for tid in [t for t, v in self.tabs.items() if v["userId"] == parts[1]]:
                del self.tabs[tid]
            return 200, {"ok": True}
        if parts[0] == "sessions" and len(parts) == 3:
            if method == "POST" and parts[2] == "cookies":
                return 200, {"ok": True, "userId": parts[1], "count": len(body.get("cookies", []))}
            if method == "GET" and parts[2] == "storage_state":
                if parts[1] not in self.storage or not any(t["userId"] == parts[1] for t in self.tabs.values()):
                    return 404, {"error": f'No active session for userId="{parts[1]}"'}
                return 200, self.storage[parts[1]]
        if parts[0] == "tabs" and len(parts) == 3:
            tab = self.tabs.get(parts[1])
            if tab is None:
                return 404, {"error": "Tab not found"}
            action = parts[2]
            if action == "navigate":
                tab["url"] = body.get("url")
                return 200, {"ok": True, "url": body.get("url")}
            if action == "snapshot":
                return 200, {"url": tab["url"], "snapshot": self.snapshot, "refsCount": self.snapshot.count("[e")}
            if action == "screenshot":
                return 200, PNG
            if action == "evaluate":
                if self.evaluator is not None:
                    return 200, {"ok": True, "result": self.evaluator(body.get("expression", ""))}
                return 200, {"ok": True, "result": self.evaluate}
            return 200, {"ok": True, "url": tab["url"]}
        return 404, {"error": "not found"}

    def calls(self, method: str | None = None, suffix: str | None = None) -> list[dict[str, Any]]:
        return [r for r in self.requests if (method is None or r["method"] == method)
                and (suffix is None or r["path"].endswith(suffix))]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
