"""A local Nous Portal billing API for tests: no test ever reaches the real Portal (these routes charge a card).

Answers `main`'s `/api/billing/*` contract with fixed bodies, records every request (method, path, Idempotency-Key,
JSON body, bearer), and lets a test script one answer per (method, path) prefix: a status, a body (a dict as JSON, a
str as-is) and headers.
"""

import base64
import json
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

SCRIPT = "/__script"
SEEN = "/__seen"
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
        # The device sign-in (a Remote Spending step-up): pending until a test sets the scope the Portal grants.
        self.grant: str | None = None
        # Remote Spending enforced (the desktop E2E): a keep-going change needs billing:manage in the bearer's
        # scope, and opening the device page approves the scope the sign-in asked for.
        self.remote_spending = False
        self.keep_going = True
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
                form = "x-www-form-urlencoded" in (self.headers.get("Content-Type") or "")
                body = dict(urllib.parse.parse_qsl(raw)) if form else (json.loads(raw) if raw else None)
                outer.seen.append(Seen(self.command, self.path, self.headers.get("Idempotency-Key"), body,
                                       (self.headers.get("Authorization") or "").removeprefix("Bearer "), outer.step))
                if self.path == SEEN:  # what reached the Portal, for a driver in another process
                    answer = Answer(200, {"seen": [vars(r) for r in outer.seen[:-1]]})
                else:
                    answer = outer.answer(self.command, self.path, body)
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

    def answer(self, method: str, path: str, body: Any = None) -> Answer:
        for (m, prefix), scripted in self.scripted.items():
            if m == method and path.startswith(prefix):
                return scripted
        match method, path:
            case "POST", "/api/oauth/device/code":
                return Answer(200, {"device_code": "dev-1", "user_code": "ABCD-EFGH",
                                    "verification_uri": f"{self.url}/device",
                                    "verification_uri_complete": f"{self.url}/device?code=ABCD-EFGH",
                                    "expires_in": 60, "interval": 1})
            case "POST", "/api/oauth/token":
                if self.grant is None:
                    return Answer(400, {"error": "authorization_pending"})
                return Answer(200, {"access_token": access_token(self.grant), "refresh_token": "stepped-up-refresh",
                                    "expires_in": 7200, "token_type": "Bearer", "scope": self.grant,
                                    "inference_base_url": f"{self.url}/v1"})
            case "GET", _ if path.startswith("/device"):
                asked = next((r.body for r in reversed(self.seen) if r.path == "/api/oauth/device/code"), None)
                self.grant = str((asked or {}).get("scope") or "")
                return Answer(200, "<html>Approved</html>")
            case "GET", "/api/billing/state":
                keep_going = {"keepGoingOnCredits": {"enabled": self.keep_going}} if self.remote_spending else {}
                return Answer(200, {"org": ORG, "balanceUsd": "12.50", "autoReload": {"enabled": False}, **keep_going})
            case "PATCH", "/api/billing/keep-going-on-credits" if self.remote_spending:
                if "billing:manage" not in _scope(self.seen[-1].bearer).split():
                    return Answer(403, {"error": "insufficient_scope"})
                self.keep_going = bool((body or {}).get("enabled"))
                return Answer(200, {"enabled": self.keep_going})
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
        "access_token": "fictional-portal-token", "token_type": "Bearer", "scope": "inference:invoke",
        "expires_at": "2099-01-01T00:00:00+00:00", "obtained_at": "2026-12-15T00:00:00+00:00",
        "portal_base_url": portal, "inference_base_url": f"{portal}/v1", "client_id": "hermes-cli"}}}


def access_token(scope: str) -> str:
    """A Portal access JWT (unsigned: nothing here verifies it) valid for two hours with *scope*."""
    def part(value: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    now = int(time.time())
    return f"{part({'alg': 'none'})}.{part({'exp': now + 7200, 'iat': now, 'scope': scope})}.sig"


def _scope(token: str) -> str:
    """The scope claim of an access JWT this stand-in minted ("" for any other token)."""
    try:
        claims = token.split(".")[1]
        return str(json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4))).get("scope") or "")
    except (IndexError, ValueError):
        return ""
