"""A local HTTP stand-in for an outside service: it records every request (method, path, query,
headers, body) and answers from a table of canned replies in the vendor's recorded shape.

Vendors are told apart by the first path segment: a client pointed at the stand-in for
`https://api.exa.ai` sends `/api.exa.ai/search`, so one server stands in for many vendors and each
recorded request still names the host it was meant for. `rebase(origins)` is that mapping, for
`hermes.tools.web.Endpoints` and for the rewrite `main`'s side applies in the differential tests.
"""
from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit


@dataclass(frozen=True)
class Recorded:
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]      # lowercased names
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body) if self.body else None

    @property
    def host(self) -> str:
        return self.path.split("/")[1] if self.path.count("/") >= 1 else ""

    @property
    def vendor_path(self) -> str:
        return "/" + "/".join(self.path.split("/")[2:])


@dataclass
class Reply:
    body: Any = b""
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    delay: float = 0.0

    def encoded(self) -> tuple[bytes, str]:
        if isinstance(self.body, bytes):
            return self.body, self.headers.get("Content-Type", "application/octet-stream")
        if isinstance(self.body, str):
            return self.body.encode(), self.headers.get("Content-Type", "text/plain; charset=utf-8")
        return json.dumps(self.body).encode(), "application/json"


Router = Callable[[Recorded], Reply | None]


class StandIn:
    """`routes` maps `"METHOD /host/path"` (or `"/host/path"` for any method) to a `Reply`, or a
    callable taking the request; `fallback` answers anything else (404 by default)."""

    def __init__(self, routes: Mapping[str, Reply | Router] | None = None, fallback: Router | None = None) -> None:
        self.routes: dict[str, Reply | Router] = dict(routes or {})
        self.fallback = fallback
        self.requests: list[Recorded] = []
        self._lock = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def base(self, origin: str) -> str:
        return f"{self.url}/{urlsplit(origin).netloc}"

    def rebase(self, origins: Iterable[str]) -> dict[str, str]:
        return {origin: self.base(origin) for origin in origins}

    def __enter__(self) -> StandIn:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()

    def to(self, host: str) -> list[Recorded]:
        return [r for r in self.requests if r.host == host]

    def _answer(self, request: Recorded) -> Reply:
        for key in (f"{request.method} {request.path}", request.path):
            route = self.routes.get(key)
            if route is not None:
                reply = route(request) if callable(route) else route
                if reply is not None:
                    return reply
        if self.fallback is not None and (reply := self.fallback(request)) is not None:
            return reply
        return Reply({"error": f"no stand-in route for {request.method} {request.path}"}, 404)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _serve(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                parts = urlsplit(self.path)
                request = Recorded(self.command, parts.path, parse_qs(parts.query),
                                   {k.lower(): v for k, v in self.headers.items()}, body)
                with owner._lock:
                    owner.requests.append(request)
                reply = owner._answer(request)
                if reply.delay:
                    threading.Event().wait(reply.delay)
                data, kind = reply.encoded()
                self.send_response(reply.status)
                headers = {"Content-Type": kind, **reply.headers, "Content-Length": str(len(data))}
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = do_PATCH = _serve

        return Handler
