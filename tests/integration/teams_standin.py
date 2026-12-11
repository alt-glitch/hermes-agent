"""A local stand-in for Microsoft's side of a Teams bot, and a Teams client that posts signed activities.

One HTTP server plays three services, as `main`'s SDK (`microsoft-teams-apps` 2.1.1) and the Bot
Framework docs define them: Azure AD's token endpoint (`POST /<tenant>/oauth2/v2.0/token`, client
credentials; a wrong secret is refused with AADSTS7000215), the Bot Framework's signing keys
(`GET /v1/.well-known/keys`, one RSA key), and the connector (`POST /v3/conversations/<id>/activities`
with the bearer token, answering `{"id"}`; `refuse` queues failures with a `Retry-After`). It also
serves files for attachments (`/files/<name>`). `activity` builds a message activity; `deliver` posts
one to a bot's webhook with a token signed by the stand-in's key, as the Bot Framework does.
"""
from __future__ import annotations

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

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

APP_ID = "00000000-0000-4000-8000-00000000b075"
TENANT = "11111111-2222-4333-8444-555555555555"
SECRET = "client-secret"
KID = "standin-key"


class StandIn:
    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.lock = threading.Lock()
        self.activities: list[tuple[str, dict[str, Any]]] = []   # (conversation id, activity)
        self.posts: list[str] = []
        self.refusals: deque[tuple[int, dict[str, Any], str | None, Callable[[str], bool]]] = deque()
        self.files: dict[str, bytes] = {}
        self.ids = itertools.count(1700000000001)
        self.token = "bf-token-1"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def refuse(self, status: int, code: str, message: str, retry_after: str | None = None,
               when: Callable[[str], bool] = lambda _conversation: True) -> None:
        with self.lock:
            self.refusals.append((status, {"error": {"code": code, "message": message}}, retry_after, when))

    def sent(self, kind: str = "message") -> list[tuple[str, dict[str, Any]]]:
        with self.lock:
            return [(c, a) for c, a in self.activities if a.get("type") == kind]

    def jwks(self) -> dict[str, Any]:
        public = json.loads(RSAAlgorithm.to_jwk(self.key.public_key()))
        return {"keys": [public | {"kid": KID, "use": "sig", "endorsements": ["msteams"]}]}

    def bearer(self, *, service_url: str | None = None, audience: str = APP_ID, key: Any = None,
               issuer: str = "https://api.botframework.com", kid: str = KID) -> str:
        now = int(time.time())
        claims = {"iss": issuer, "aud": audience, "iat": now, "nbf": now, "exp": now + 3600,
                  "serviceurl": service_url or self.url}
        return jwt.encode(claims, key or self.key, algorithm="RS256", headers={"kid": kid})

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                if self.path == "/v1/.well-known/keys":
                    self.answer(200, standin.jwks())
                elif self.path.startswith("/files/") and self.path[7:] in standin.files:
                    data = standin.files[self.path[7:]]
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self.answer(404, {})

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if self.path == f"/{TENANT}/oauth2/v2.0/token":
                    form = {k: v[0] for k, v in urllib.parse.parse_qs(body.decode()).items()}
                    if form.get("client_id") != APP_ID or form.get("client_secret") != SECRET:
                        self.answer(401, {"error": "invalid_client", "error_description":
                                          "AADSTS7000215: Invalid client secret provided. Ensure the secret being "
                                          "sent in the request is the client secret value.\r\nTrace ID: 1"})
                    elif form.get("scope") != "https://api.botframework.com/.default":
                        self.answer(400, {"error": "invalid_scope"})
                    else:
                        self.answer(200, {"token_type": "Bearer", "expires_in": 3599, "access_token": standin.token})
                    return
                prefix, suffix = "/v3/conversations/", "/activities"
                if not (self.path.startswith(prefix) and self.path.endswith(suffix)):
                    self.answer(404, {})
                    return
                conversation = urllib.parse.unquote(self.path[len(prefix):-len(suffix)])
                if self.headers.get("Authorization") != f"Bearer {standin.token}":
                    self.answer(401, {"message": "Authorization has been denied for this request."})
                    return
                with standin.lock:
                    standin.posts.append(conversation)
                    refusal = standin.refusals[0] if standin.refusals and standin.refusals[0][3](conversation) \
                        else None
                    if refusal is not None:
                        standin.refusals.popleft()
                if refusal is not None:
                    self.answer(refusal[0], refusal[1], refusal[2])
                    return
                activity = json.loads(body)
                with standin.lock:
                    standin.activities.append((conversation, activity))
                self.answer(201 if activity.get("type") == "message" else 200,
                            {"id": str(next(standin.ids))} if activity.get("type") == "message" else {})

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


def activity(text: str, *, conversation: str = "a:1personal", kind: str = "personal", message_id: str | None = None,
             user: str = "aad-user-1", service_url: str, **extra: Any) -> dict[str, Any]:
    """A message activity as Teams posts it to a bot."""
    return {"type": "message", "id": message_id or str(time.time_ns() // 1000), "timestamp": "2026-12-11T10:00:00.000Z",
            "serviceUrl": service_url, "channelId": "msteams",
            "from": {"id": f"29:{user}", "name": "Ada", "aadObjectId": user},
            "conversation": {"id": conversation, "conversationType": kind, "tenantId": TENANT},
            "recipient": {"id": f"28:{APP_ID}", "name": "Hermes"}, "text": text, "textFormat": "plain"} | extra


def deliver(port: int, body: dict[str, Any], bearer: str | None) -> tuple[int, bytes]:
    """POST *body* to the bot's webhook; the HTTP status and body of its answer."""
    request = urllib.request.Request(f"http://127.0.0.1:{port}/api/messages", data=json.dumps(body).encode(),
                                     method="POST", headers={"Content-Type": "application/json"})
    if bearer is not None:
        request.add_header("Authorization", f"Bearer {bearer}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (ConnectionError, urllib.error.URLError):
        return 0, b""
