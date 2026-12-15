"""A local Nous Portal billing API for tests: no test ever reaches the real Portal (these routes charge a card).

Answers `main`'s `/api/billing/*` contract with fixed bodies, records every request (method, path, Idempotency-Key,
JSON body, bearer), and lets a test script one answer per (method, path) prefix: a status, a body (a dict as JSON, a
str as-is) and headers.
"""

import json
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

SCRIPT = "/__script"
ORG = {"id": "org-1", "slug": "acme", "name": "Acme", "role": "ADMIN"}


@dataclass
class Seen:
    method: str
    path: str
    idempotency_key: str | None
    body: Any
    bearer: str
    step: int  # how many scripts the driver had sent before this request


@dataclass
class Answer:
    status: int
    body: dict[str, Any] | str = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)


class PortalStandIn:
    def __init__(self) -> None:
        self.seen: list[Seen] = []
        self.step = 0
        self.scripted: dict[tuple[str, str], Answer] = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _answer(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode() if length else ""
                if self.path == SCRIPT:  # a driver in another process scripts the next answers
                    outer.step += 1
                    outer.scripted = {(row["method"], row["path"]): Answer(row["status"], row["body"], row["headers"])
                                      for row in json.loads(raw)}
                    self.send_response(204)
                    self.end_headers()
                    return
                outer.seen.append(Seen(self.command, self.path, self.headers.get("Idempotency-Key"),
                                       json.loads(raw) if raw else None,
                                       (self.headers.get("Authorization") or "").removeprefix("Bearer "), outer.step))
                answer = outer.answer(self.command, self.path)
                data = answer.body.encode() if isinstance(answer.body, str) else json.dumps(answer.body).encode()
                self.send_response(answer.status)
                kind = "text/html" if isinstance(answer.body, str) else "application/json"
                for name, value in {"Content-Type": kind, **answer.headers}.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = _answer

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()

    def answer(self, method: str, path: str) -> Answer:
        for (m, prefix), scripted in self.scripted.items():
            if m == method and path.startswith(prefix):
                return scripted
        match method, path:
            case "GET", "/api/billing/state":
                return Answer(200, {"org": ORG, "balanceUsd": "12.50", "autoReload": {"enabled": False}})
            case "GET", "/api/billing/subscription":
                return Answer(200, {"org": ORG})
            case "POST", "/api/billing/charge":
                return Answer(202, {"chargeId": "ch_1"})
            case "GET", _ if path.startswith("/api/billing/charge/"):
                return Answer(200, {"status": "settled", "amountUsd": "25.5", "settledAt": "2026-12-15T00:00:00Z"})
            case "PATCH", "/api/billing/auto-top-up":
                return Answer(200, {})
            case "PATCH", "/api/billing/keep-going-on-credits":
                return Answer(200, {"enabled": True})
        return Answer(404, {"error": "not_found"})

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(5)


def signed_in(portal: str) -> dict[str, Any]:
    """auth.json for a Nous account signed in to `portal` (a fixed, far-future grant: no refresh is needed)."""
    return {"version": 1, "active_provider": "nous", "providers": {"nous": {
        "access_token": "fictional-portal-token", "token_type": "Bearer", "scope": "inference:invoke billing:manage",
        "expires_at": "2099-01-01T00:00:00+00:00", "obtained_at": "2026-12-15T00:00:00+00:00",
        "portal_base_url": portal, "inference_base_url": f"{portal}/v1", "client_id": "hermes-cli"}}}
