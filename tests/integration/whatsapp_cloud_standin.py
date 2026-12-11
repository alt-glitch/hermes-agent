"""A local stand-in for Meta's side of the WhatsApp Cloud API: the Graph API the adapter calls, and the
webhook deliveries Meta makes to the adapter.

Graph (`graph_base_url` points here), in the shapes Meta documents and `main`'s adapter reads:
`GET /<ver>/<phone id>` (the number; a wrong token is OAuth error 190), `POST /<ver>/<phone id>/messages`
(`{"messages": [{"id": "wamid.…"}]}`, or a scripted Graph error), `POST /<ver>/<phone id>/media` (multipart
upload -> `{"id"}`), `GET /<ver>/<media id>` (`{"url", "mime_type"}`) and that URL (the bytes, bearer required).
Meta's side: `deliver(payload)` POSTs a webhook signed with the app secret, as Meta does.
"""
from __future__ import annotations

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

VERSION = "v20.0"
PHONE_ID = "106540352242922"
WABA_ID = "102290129340398"
DISPLAY = "15550001111"


class StandIn:
    def __init__(self, token: str) -> None:
        self.token = token
        self.calls: list[tuple[str, str, Any]] = []
        self.failures: list[tuple[int, dict[str, Any], dict[str, str]]] = []
        self.blobs: dict[str, tuple[bytes, str]] = {}
        self.uploads: list[dict[str, Any]] = []
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        standin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _answer(self, status: int, value: Any, headers: dict[str, str] | None = None) -> None:
                body = value if isinstance(value, bytes) else json.dumps(value).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                for name, text in (headers or {}).items():
                    self.send_header(name, text)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                standin.calls.append(("GET", self.path, None))
                if self.headers.get("Authorization") != f"Bearer {standin.token}":
                    self._answer(401, {"error": {"message": "Invalid OAuth access token.", "type": "OAuthException",
                                                 "code": 190}})
                    return
                path = self.path.split("?")[0]
                if path == f"/{VERSION}/{PHONE_ID}":
                    self._answer(200, {"display_phone_number": DISPLAY, "verified_name": "Hermes Test", "id": PHONE_ID})
                elif path.startswith("/blob/") and path[6:] in standin.blobs:
                    self._answer(200, standin.blobs[path[6:]][0])
                elif path.startswith(f"/{VERSION}/") and path.split("/")[2] in standin.blobs:
                    media = path.split("/")[2]
                    host = standin.url
                    self._answer(200, {"url": f"{host}/blob/{media}", "mime_type": standin.blobs[media][1],
                                       "id": media})
                else:
                    self._answer(404, {"error": {"message": "Unsupported get request.", "code": 100}})

            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.path.endswith("/media"):
                    standin.uploads.append({"content_type": self.headers.get("Content-Type"), "size": len(raw),
                                            "raw": raw})
                    self._answer(200, {"id": f"MEDIA{next(standin._ids)}"})
                    return
                body = json.loads(raw or b"{}")
                standin.calls.append(("POST", self.path, body))
                with standin._lock:
                    failure = standin.failures.pop(0) if standin.failures and body.get("type") else None
                if failure is not None:
                    self._answer(failure[0], failure[1], failure[2])
                    return
                sent = [{"id": f"wamid.OUT{next(standin._ids)}"}]
                self._answer(200, {"messaging_product": "whatsapp", "messages": sent})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def fail(self, status: int, code: int, message: str, headers: dict[str, str] | None = None) -> None:
        self.failures.append((status, {"error": {"message": message, "type": "OAuthException", "code": code}},
                              headers or {}))

    def sent(self) -> list[dict[str, Any]]:
        return [body for method, path, body in self.calls
                if method == "POST" and path.endswith("/messages") and body.get("type")]

    @staticmethod
    def message(text: str, *, sender: str = "15551234567", wamid: str | None = None, **extra: Any) -> dict[str, Any]:
        found: dict[str, Any] = {"from": sender, "id": wamid or f"wamid.IN{time.monotonic_ns()}",
                                 "timestamp": "1760000000", "type": "text", "text": {"body": text}}
        return found | extra

    @staticmethod
    def payload(*messages: dict[str, Any], phone_id: str = PHONE_ID) -> dict[str, Any]:
        senders = {m["from"] for m in messages}
        value = {"messaging_product": "whatsapp",
                 "metadata": {"display_phone_number": DISPLAY, "phone_number_id": phone_id},
                 "contacts": [{"profile": {"name": "Alice"}, "wa_id": wa_id} for wa_id in sorted(senders)],
                 "messages": list(messages)}
        return {"object": "whatsapp_business_account",
                "entry": [{"id": WABA_ID, "changes": [{"field": "messages", "value": value}]}]}


def deliver(port: int, payload: dict[str, Any], secret: str, *, path: str = "/whatsapp/webhook",
            signature: str | None = None) -> int:
    """POST a webhook as Meta does; the status the adapter answered."""
    body = json.dumps(payload).encode()
    signed = signature or "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "X-Hub-Signature-256": signed})
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return answer.status
    except urllib.error.HTTPError as error:
        return error.code


def get(port: int, path: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as answer:
            return answer.status, answer.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()
    except (urllib.error.URLError, OSError):
        return 0, ""


def wait(check: Callable[[], Any], timeout: float = 30.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if found := check():
            return found
        time.sleep(0.05)
    raise AssertionError("never happened")
