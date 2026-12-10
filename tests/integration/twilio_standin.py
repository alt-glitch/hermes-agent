"""A local stand-in for Twilio: its Messages REST endpoint, and a phone that posts signed webhooks.

`Messages.json` takes the form Twilio takes (`From`, `To`, `Body`), checks HTTP Basic auth, records
each message and answers with a `sid`; `refuse` makes the next posts fail with a status, Twilio's
error JSON and an optional `Retry-After`. `text` posts an inbound SMS to a webhook the way Twilio
does: form-encoded, signed with `X-Twilio-Signature` (base64 HMAC-SHA1 of the URL followed by the
sorted field names and values, keyed by the auth token).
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
import urllib.parse
import urllib.request
from collections import deque
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


def signature(token: str, url: str, fields: dict[str, str]) -> str:
    signed = url + "".join(key + fields[key] for key in sorted(fields))
    return base64.b64encode(hmac.new(token.encode(), signed.encode(), hashlib.sha1).digest()).decode()


class StandIn:
    def __init__(self, account: str = "AC123", token: str = "auth-token") -> None:
        self.account, self.token = account, token
        self.lock = threading.Lock()
        self.messages: list[dict[str, str]] = []
        self.posts: list[dict[str, str]] = []
        self.refusals: deque[tuple[int, dict[str, Any], str | None]] = deque()
        self.sids = itertools.count(1)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def refuse(self, status: int, code: int, message: str, retry_after: str | None = None) -> None:
        with self.lock:
            self.refusals.append((status, {"code": code, "message": message, "status": status}, retry_after))

    def sent(self) -> list[dict[str, str]]:
        with self.lock:
            return list(self.messages)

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
            def log_message(self, *args: object) -> None:
                pass

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                fields = {k: v[0] for k, v in urllib.parse.parse_qs(body.decode()).items()}
                expected = "Basic " + base64.b64encode(f"{standin.account}:{standin.token}".encode()).decode()
                with standin.lock:
                    standin.posts.append(fields)
                    refusal = standin.refusals.popleft() if standin.refusals else None
                if self.path != f"/{standin.account}/Messages.json" or self.headers.get("Authorization") != expected:
                    self.answer(401, {"code": 20003, "message": "Authenticate", "status": 401})
                elif refusal is not None:
                    self.answer(refusal[0], refusal[1], refusal[2])
                else:
                    sid = f"SM{next(standin.sids):032d}"
                    with standin.lock:
                        standin.messages.append(fields | {"sid": sid})
                    self.answer(201, {"sid": sid, "status": "queued", "body": fields.get("Body", "")})

            def answer(self, status: int, payload: dict[str, Any], retry_after: str | None = None) -> None:
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                if retry_after is not None:
                    self.send_header("Retry-After", retry_after)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler


def text(webhook: str, token: str, body: str, *, sender: str = "+15550001111", to: str = "+15559990000",
         sid: str | None = None, signed_url: str | None = None, sign: bool = True) -> int:
    """Post an inbound SMS to *webhook* as Twilio would; the HTTP status of the answer."""
    fields = {"From": sender, "To": to, "Body": body, "MessageSid": sid or f"SMin{time.monotonic_ns()}",
              "AccountSid": "AC123", "NumMedia": "0"}
    request = urllib.request.Request(webhook, data=urllib.parse.urlencode(fields).encode(), method="POST")
    request.add_header("Content-Type", "application/x-www-form-urlencoded")
    if sign:
        request.add_header("X-Twilio-Signature", signature(token, signed_url or webhook, fields))
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
