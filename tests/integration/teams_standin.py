"""A local stand-in for Microsoft's side of a Teams bot, and a Teams client that posts signed activities.

One HTTP server plays three services, as `main`'s SDK (`microsoft-teams-apps` 2.1.1) and the Bot
Framework docs define them: Azure AD (the tenant's `/<tenant>/v2.0/.well-known/openid-configuration`,
which msal reads first, the instance metadata it reads before its token cache, and the token endpoint
`POST /<tenant>/oauth2/v2.0/token`, client credentials; a wrong secret is refused with AADSTS7000215),
the Bot Framework's signing keys
(`GET /v1/.well-known/keys`, one RSA key), and the connector (`POST /v3/conversations/<id>/activities`
with the bearer token, answering `{"id"}`; `refuse` queues failures with a `Retry-After`). It also
serves files for attachments (`/files/<name>`). `activity` builds a message activity; `deliver` posts
one to a bot's webhook with a token signed by the stand-in's key, as the Bot Framework does.

msal speaks only HTTPS, and only to an authority it knows (any other host is first checked with
login.microsoftonline.com itself), so Azure AD is reached under its own name: the server is also an HTTPS
proxy (`CONNECT login.microsoftonline.com:443`, `proxy_env`) that answers that host with a certificate
from its own CA (`ca_file`, trusted through `REQUESTS_CA_BUNDLE`, which msal's requests session reads).
"""

import datetime
import itertools
import json
import ssl
import tempfile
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
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from jwt.algorithms import RSAAlgorithm

APP_ID = "00000000-0000-4000-8000-00000000b075"
TENANT = "11111111-2222-4333-8444-555555555555"
SECRET = "client-secret"
KID = "standin-key"
LOGIN_HOST = "login.microsoftonline.com"
CONNECTOR_HOST = "smba.trafficmanager.net"   # the connector's public host; its service URL is `/teams/` on it
CONNECTOR = f"https://{CONNECTOR_HOST}/teams/"


def _certificates(folder: str) -> tuple[str, ssl.SSLContext]:
    """A CA (its PEM file) and a server context presenting a certificate it signed for Azure AD's and the
    connector's hosts."""
    def name(common: str) -> x509.Name:
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common)])

    now = datetime.datetime.now(datetime.UTC)
    ca_key, leaf_key = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))
    ca = (x509.CertificateBuilder().subject_name(name("stand-in CA")).issuer_name(name("stand-in CA"))
          .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now - datetime.timedelta(hours=1)).not_valid_after(now + datetime.timedelta(days=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                       data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                       crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    leaf = (x509.CertificateBuilder().subject_name(name(LOGIN_HOST)).issuer_name(ca.subject)
            .public_key(leaf_key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(hours=1)).not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(LOGIN_HOST), x509.DNSName(CONNECTOR_HOST)]),
                           critical=False)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    ca_file, chain, key = (f"{folder}/{n}" for n in ("ca.pem", "chain.pem", "key.pem"))
    with open(ca_file, "wb") as out:
        out.write(ca.public_bytes(pem))
    with open(chain, "wb") as out:
        out.write(leaf.public_bytes(pem) + ca.public_bytes(pem))
    with open(key, "wb") as out:
        out.write(leaf_key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(chain, key)
    return ca_file, context


class StandIn:
    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.scope = "https://api.botframework.com/.default"   # the one Azure AD grants (Entra tests set Foundry's)
        self.lock = threading.Lock()
        self.activities: list[tuple[str, dict[str, Any]]] = []   # (conversation id, activity)
        self.posts: list[str] = []
        self.refusals: deque[tuple[int, dict[str, Any], str | None, Callable[[str], bool]]] = deque()
        self.files: dict[str, bytes] = {}
        self.ids = itertools.count(1700000000001)
        now = int(time.time())   # Azure AD's bot tokens are JWTs, and the SDK reads their claims
        self.token = jwt.encode({"aud": "https://api.botframework.com", "iss": f"https://sts.windows.net/{TENANT}/",
                                 "appid": APP_ID, "tid": TENANT, "iat": now, "nbf": now, "exp": now + 3600},
                                self.key, algorithm="RS256", headers={"kid": "aad-key"})
        self._folder = tempfile.TemporaryDirectory(prefix="teams-standin-")
        self.ca_file, self._tls = _certificates(self._folder.name)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._folder.cleanup()

    def proxy_env(self) -> dict[str, str]:
        """The environment that sends a process's HTTPS to Azure AD and the connector through the stand-in,
        trusting its CA (msal's requests reads `REQUESTS_CA_BUNDLE`, httpx `SSL_CERT_FILE`)."""
        return {"HTTPS_PROXY": self.url, "NO_PROXY": "127.0.0.1,localhost", "REQUESTS_CA_BUNDLE": self.ca_file,
                "SSL_CERT_FILE": self.ca_file}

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

            def do_CONNECT(self) -> None:
                if self.path not in (f"{LOGIN_HOST}:443", f"{CONNECTOR_HOST}:443"):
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
                Handler(tunnel, self.client_address, self.server)   # serves the tunnel's requests, then returns
                self.close_connection = True

            def do_GET(self) -> None:
                if self.path == f"/{TENANT}/v2.0/.well-known/openid-configuration":
                    base = f"https://{LOGIN_HOST}/{TENANT}"
                    self.answer(200, {"issuer": f"{base}/v2.0", "token_endpoint": f"{base}/oauth2/v2.0/token",
                                      "authorization_endpoint": f"{base}/oauth2/v2.0/authorize",
                                      "jwks_uri": f"{base}/discovery/v2.0/keys"})
                elif self.path.startswith("/common/discovery/instance?"):   # msal's cache aliases, as Azure AD has them
                    self.answer(200, {"api-version": "1.1", "metadata": [
                        {"preferred_network": LOGIN_HOST, "preferred_cache": "login.windows.net",
                         "aliases": [LOGIN_HOST, "login.windows.net", "login.microsoft.com", "sts.windows.net"]}]})
                elif self.path == "/v1/.well-known/keys":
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
                    elif form.get("scope") != standin.scope:
                        self.answer(400, {"error": "invalid_scope"})
                    else:
                        self.answer(200, {"token_type": "Bearer", "expires_in": 3599, "access_token": standin.token})
                    return
                prefix, suffix = "/v3/conversations/", "/activities"
                self.path = self.path.removeprefix("/teams")   # the connector's service URL, reached by name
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
