"""Google's side of the Google AI Ultra plan for tests: an HTTPS proxy that answers Google's hosts and Nous Portal's
desktop-config route with a certificate from its own CA (`env()` sends a process's HTTPS through it and makes it
trust the CA), so the google port and main's plugin both run unchanged against it.

- `portal.nousresearch.com/api/oauth/gemini-auth/desktop-config`: the public Desktop OAuth client.
- `oauth2.googleapis.com/token`: the authorization-code exchange and the refresh, each with a DPoP proof (kept in
  `grants`), single-use rotating refresh tokens (a reused one is `invalid_grant`), an optional `use_dpop_nonce`
  challenge on the next refresh (`challenge_nonce`), and an ID token naming `email` with the sign-in's nonce
  (`nonce`, which the test reads off the authorize address as a browser would).
- `oauth2.googleapis.com/revoke`: kept in `revoked`.
- `generativelanguage.googleapis.com/v1beta/interactions:createPerUserQuota`: each request (body and headers) in
  `requests`; the reply is the next of `replies` (a list of SSE events, or `(status, body)` for an error), else a
  short text answer.
- The Gemini API key routes on the same host: `/v1beta/interactions` (Interactions) and
  `/v1beta/models/<model>:streamGenerateContent` / `:generateContent`, keyed by `x-goog-api-key` (one of
  `api_keys`, else 400 API_KEY_INVALID): each request in `requests` with its `path`; the reply is the next of
  `replies`, else a short text answer in that API's shape. `tier_limit` is the per-day request limit header a
  generateContent answer carries (main's tier probe reads it).
"""

import base64
import datetime
import json
import ssl
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

HOSTS = ("oauth2.googleapis.com", "generativelanguage.googleapis.com", "portal.nousresearch.com")
CLIENT_ID = "362107531596-6im69aj88ts1deig50d8gqr3b5k3664j.apps.googleusercontent.com"
CLIENT_SECRET = "GOCSPX-stand-in-secret"
SCOPE = "openid https://www.googleapis.com/auth/userinfo.email https://www.googleapis.com/auth/generative-language.peruserquota"


def _certificates(folder: Path) -> tuple[Path, ssl.SSLContext]:
    def name(common: str) -> x509.Name:
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common)])

    now = datetime.datetime.now(datetime.UTC)
    ca_key, leaf_key = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))
    usage = x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                          data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                          encipher_only=False, decipher_only=False)
    ca = (x509.CertificateBuilder().subject_name(name("stand-in CA")).issuer_name(name("stand-in CA"))
          .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now - datetime.timedelta(hours=1)).not_valid_after(now + datetime.timedelta(days=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(usage, critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    leaf = (x509.CertificateBuilder().subject_name(name(HOSTS[0])).issuer_name(ca.subject)
            .public_key(leaf_key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(hours=1)).not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(h) for h in HOSTS]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    ca_file, chain, key = folder / "ca.pem", folder / "chain.pem", folder / "key.pem"
    ca_file.write_bytes(ca.public_bytes(pem))
    chain.write_bytes(leaf.public_bytes(pem) + ca.public_bytes(pem))
    key.write_bytes(leaf_key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(chain, key)
    return ca_file, context


def _b64(data: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


def jwt_claims(token: str) -> dict[str, Any]:
    """The claims of a JWT (not verified: the stand-in only reads them)."""
    body = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def text_reply(text: str, *, signature: str = "sig-text") -> list[dict[str, Any]]:
    return [
        {"event_type": "interaction.created", "interaction": {"id": "i-1"}},
        {"event_type": "step.start", "index": 0, "step": {"type": "thought", "signature": signature}},
        {"event_type": "step.delta", "index": 0, "delta": {"type": "thought_summary",
                                                           "content": {"type": "text", "text": "Thinking it over."}}},
        {"event_type": "step.start", "index": 1, "step": {"type": "model_output", "content": []}},
        {"event_type": "step.delta", "index": 1, "delta": {"type": "text", "text": text}},
        {"event_type": "interaction.completed", "interaction": {
            "id": "i-1", "status": "completed",
            "usage": {"total_input_tokens": 12, "total_output_tokens": 5, "total_thought_tokens": 3,
                      "total_tokens": 20}}},
    ]


def call_reply(name: str, arguments: dict[str, Any], *, call_id: str = "fc-1",
               signature: str = "sig-call") -> list[dict[str, Any]]:
    return [
        {"event_type": "interaction.created", "interaction": {"id": "i-2"}},
        {"event_type": "step.start", "index": 0, "step": {"type": "thought", "signature": signature}},
        {"event_type": "step.start", "index": 1, "step": {"type": "function_call", "id": call_id, "name": name,
                                                          "arguments": arguments}},
        {"event_type": "step.stop", "index": 1},
        {"event_type": "interaction.completed", "interaction": {
            "id": "i-2", "status": "requires_action",
            "usage": {"total_input_tokens": 12, "total_output_tokens": 4, "total_tokens": 16}}},
    ]


def unary_interaction(events: list[dict[str, Any]]) -> dict[str, Any]:
    """The Interactions API's answer to a request without `stream: true` (main's side tasks): the interaction the
    stream *events* would have built (its steps with their text, the completed status and usage)."""
    steps: dict[int, dict[str, Any]] = {}
    done: dict[str, Any] = {}
    for event in events:
        kind, index = event.get("event_type"), event.get("index", 0)
        if kind == "step.start":
            steps[index] = json.loads(json.dumps(event["step"]))
        elif kind == "step.delta" and event["delta"].get("type") == "text":
            steps[index].setdefault("content", []).append({"type": "text", "text": event["delta"]["text"]})
        elif kind == "interaction.completed":
            done = event["interaction"]
    return {**done, "steps": [steps[i] for i in sorted(steps)]}


def content_call_reply(name: str, arguments: dict[str, Any], *, call_id: str = "fc-1",
                       signature: str = "sig-call") -> list[dict[str, Any]]:
    """generateContent's streamed answer with a thought, some text and one signed function call."""
    return [
        {"candidates": [{"content": {"role": "model", "parts": [{"text": "weigh \u00e9", "thought": True}]}}]},
        {"candidates": [{"content": {"role": "model", "parts": [{"text": "Looking"}]}}]},
        {"candidates": [{"content": {"role": "model", "parts": [
            {"functionCall": {"id": call_id, "name": name, "args": arguments}, "thoughtSignature": signature}]},
            "finishReason": "STOP"}],
         "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 4, "thoughtsTokenCount": 3,
                           "totalTokenCount": 16, "cachedContentTokenCount": 2}},
    ]


def content_reply(text: str, *, stream: bool = True) -> Any:
    """generateContent's answer: one SSE event per part when streamed, else the whole response."""
    event = {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}],
             "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 4, "totalTokenCount": 13}}
    return [event] if stream else event


class StandIn:
    def __init__(self, *, expires_in: int = 3600) -> None:
        self.lock = threading.Lock()
        self.expires_in = expires_in
        self.email, self.sub = "ultra.user@example.com", "1100223344"
        self.nonce = ""
        self.grants: list[dict[str, Any]] = []        # {"form": ..., "dpop": header} per token request
        self.revoked: list[str] = []
        self.requests: list[dict[str, Any]] = []      # {"body": ..., "headers": ...} per inference request
        self.replies: list[Any] = []
        self.challenge_nonce = ""                     # set: the next refresh is answered `use_dpop_nonce` once
        self.config_status = 200                      # the desktop-config route's status (451: region, 404: none)
        self.exchange_error = ""                      # set: the code exchange is refused with this OAuth error
        self.live_refresh = ""
        self.issued = 0
        self.live_access: set[str] = set()            # bearer tokens Google still honours (the latest two)
        self.api_keys: set[str] = set()               # Gemini API keys Google accepts
        self.tier_limit = ""                          # x-ratelimit-limit-requests-per-day on generateContent
        self._folder = tempfile.TemporaryDirectory(prefix="google-standin-")
        self.ca_file, self._tls = _certificates(Path(self._folder.name))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)
        self._folder.cleanup()

    def env(self) -> dict[str, str]:
        return {"HTTPS_PROXY": self.url, "https_proxy": self.url, "NO_PROXY": "127.0.0.1,localhost",
                "no_proxy": "127.0.0.1,localhost", "SSL_CERT_FILE": str(self.ca_file),
                "REQUESTS_CA_BUNDLE": str(self.ca_file)}

    def id_token(self) -> str:
        claims = {"iss": "https://accounts.google.com", "aud": CLIENT_ID, "azp": CLIENT_ID, "sub": self.sub,
                  "email": self.email, "email_verified": True, "exp": int(time.time()) + 3600,
                  "iat": int(time.time()), "nonce": self.nonce}
        return f"{_b64({'alg': 'RS256', 'typ': 'JWT'})}.{_b64(claims)}.c2lnbmF0dXJl"

    def _tokens(self, *, id_token: bool) -> dict[str, Any]:
        self.issued += 1
        self.live_refresh = f"1//stand-in-refresh-{self.issued}"
        self.live_access = {f"ya29.stand-in-{self.issued - 1}", f"ya29.stand-in-{self.issued}"}
        reply = {"access_token": f"ya29.stand-in-{self.issued}", "expires_in": self.expires_in,
                 "refresh_token": self.live_refresh, "refresh_token_expires_in": 604800, "scope": SCOPE,
                 "token_type": "DPoP"}
        if id_token:
            reply["id_token"] = self.id_token()
        return reply

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            host = ""

            def log_message(self, format: str, *args: Any) -> None:
                pass

            def do_CONNECT(self) -> None:
                host = self.path.rsplit(":", 1)[0]
                if host not in HOSTS:
                    self.send_error(403)
                    return
                self.send_response(200, "Connection established")
                self.end_headers()
                self.wfile.flush()
                try:
                    tunnel = standin._tls.wrap_socket(self.connection, server_side=True)
                except (ssl.SSLError, OSError):
                    self.close_connection = True
                    return
                inner = type("Tunnel", (Handler,), {"host": host})
                inner(tunnel, self.client_address, self.server)
                self.close_connection = True

            def do_GET(self) -> None:
                if self.host == "portal.nousresearch.com" and self.path.startswith(
                        "/api/oauth/gemini-auth/desktop-config"):
                    if standin.config_status != 200:
                        self._json(standin.config_status, {"error": "unavailable"})
                        return
                    self._json(200, {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET},
                               {"Cache-Control": "max-age=300"})
                    return
                self._json(404, {"error": "not found"})

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.host == "oauth2.googleapis.com" and self.path == "/token":
                    self._token(dict(urllib.parse.parse_qsl(body.decode())))
                elif self.host == "oauth2.googleapis.com" and self.path == "/revoke":
                    with standin.lock:
                        standin.revoked.append(dict(urllib.parse.parse_qsl(body.decode())).get("token", ""))
                    self._json(200, {})
                elif self.host == "generativelanguage.googleapis.com" and self.path.endswith(
                        "/interactions:createPerUserQuota"):
                    self._interaction(json.loads(body or b"{}"))
                elif self.host == "generativelanguage.googleapis.com":
                    self._keyed(json.loads(body or b"{}"))
                else:
                    self._json(404, {"error": {"code": 404, "message": f"no route {self.host}{self.path}"}})

            def _token(self, form: dict[str, str]) -> None:
                with standin.lock:
                    standin.grants.append({"form": form, "dpop": self.headers.get("DPoP", "")})
                    if form.get("client_secret") != CLIENT_SECRET or form.get("client_id") != CLIENT_ID:
                        self._json(401, {"error": "invalid_client"})
                        return
                    if form.get("grant_type") == "authorization_code" and standin.exchange_error:
                        self._json(400, {"error": standin.exchange_error})
                        return
                    if form.get("grant_type") == "authorization_code":
                        self._json(200, standin._tokens(id_token=True), {"DPoP-Nonce": "nonce-0"})
                        return
                    if form.get("refresh_token") != standin.live_refresh:
                        standin.live_access.clear()   # a revoked grant takes its access tokens with it
                        self._json(400, {"error": "invalid_grant", "error_description": "Token has been expired"})
                        return
                    if standin.challenge_nonce:
                        nonce, standin.challenge_nonce = standin.challenge_nonce, ""
                        self._json(400, {"error": "use_dpop_nonce"}, {"DPoP-Nonce": nonce})
                        return
                    self._json(200, standin._tokens(id_token=False))

            def _interaction(self, body: dict[str, Any]) -> None:
                bearer = self.headers.get("Authorization", "").removeprefix("Bearer ")
                with standin.lock:
                    standin.requests.append({"body": body, "headers": {k.lower(): v for k, v in self.headers.items()}})
                    if bearer not in standin.live_access:
                        self._json(401, {"error": {"code": 401, "status": "UNAUTHENTICATED",
                                                   "message": "Request had invalid authentication credentials."}})
                        return
                    reply = standin.replies.pop(0) if standin.replies else text_reply("Hello from Gemini.")
                if isinstance(reply, tuple):
                    self._json(reply[0], reply[1], reply[2] if len(reply) > 2 else {})
                    return
                data = "".join(f"data: {json.dumps(event)}\n\n" for event in reply).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _keyed(self, body: dict[str, Any]) -> None:
                """A Gemini API key request: Interactions (`/interactions`) or generateContent (`/models/...`)."""
                key = self.headers.get("x-goog-api-key", "")
                with standin.lock:
                    standin.requests.append({"body": body, "path": self.path,
                                             "headers": {k.lower(): v for k, v in self.headers.items()}})
                    if key not in standin.api_keys:
                        self._json(400, {"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                                   "message": "API key not valid. Please pass a valid API key.",
                                                   "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo",
                                                                "reason": "API_KEY_INVALID"}]}})
                        return
                    reply = standin.replies.pop(0) if standin.replies else None
                if isinstance(reply, tuple):
                    self._json(reply[0], reply[1], reply[2] if len(reply) > 2 else {})
                    return
                path = self.path.split("?", 1)[0]
                if path.endswith("/interactions") and body.get("stream") is not True:
                    self._json(200, unary_interaction(reply or text_reply("Hello from Gemini.")))
                    return
                if path.endswith(":generateContent"):
                    extra = {"x-ratelimit-limit-requests-per-day": standin.tier_limit} if standin.tier_limit else {}
                    self._json(200, reply or content_reply("Hello from Gemini.", stream=False), extra)
                    return
                events = reply or (text_reply("Hello from Gemini.") if path.endswith("/interactions")
                                   else content_reply("Hello from Gemini."))
                data = "".join(f"data: {json.dumps(event)}\n\n" for event in events).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _json(self, status: int, payload: Any, headers: dict[str, str] | None = None) -> None:
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

        return Handler
