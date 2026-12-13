"""Google's side of Vertex AI for tests: the OAuth2 token endpoint a service account's `token_uri` names, and an
HTTPS proxy that answers `aiplatform.googleapis.com` (global and regional hosts) with a certificate from its own CA,
relaying each chat call to `tests/e2e/fake_provider.py` as `/v1/chat/completions`.

`service_account(folder)` writes a key file whose `token_uri` is this stand-in; `env()` is what sends a process's
HTTPS through the proxy and makes it trust the CA. `grants` holds each token request's form (the signed JWT in
`assertion`), `calls` each relayed request's path and headers, `tokens` the tokens issued, in order.
"""

import datetime
import http.client
import json
import ssl
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

HOSTS = ("aiplatform.googleapis.com", "us-central1-aiplatform.googleapis.com")
EMAIL = "hermes-test@sa-project.iam.gserviceaccount.com"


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


class StandIn:
    def __init__(self, model_port: int) -> None:
        self.model_port = model_port
        self.lock = threading.Lock()
        self.grants: list[dict[str, str]] = []
        self.calls: list[tuple[str, str, dict[str, str]]] = []   # (host, path, lower-cased headers)
        self.tokens: list[str] = []
        self._folder = tempfile.TemporaryDirectory(prefix="vertex-standin-")
        self.ca_file, self._tls = _certificates(Path(self._folder.name))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._folder.cleanup()

    def env(self) -> dict[str, str]:
        return {"HTTPS_PROXY": self.url, "NO_PROXY": "127.0.0.1,localhost", "SSL_CERT_FILE": str(self.ca_file),
                "REQUESTS_CA_BUNDLE": str(self.ca_file)}

    def service_account(self, folder: Path, *, project: str = "sa-project", email: str = EMAIL) -> Path:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
        path = folder / "service-account.json"
        path.write_text(json.dumps({
            "type": "service_account", "project_id": project, "private_key_id": "k1", "private_key": pem,
            "client_email": email, "client_id": "1", "token_uri": f"{self.url}/token"}))
        return path

    def claims(self, grant: int = -1) -> dict[str, Any]:
        """The claims of a token request's JWT (not verified: the stand-in only reads them)."""
        import base64

        body = self.grants[grant]["assertion"].split(".")[1]
        return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))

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

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if not self.host and self.path == "/token":
                    form = dict(urllib.parse.parse_qsl(body.decode()))
                    with standin.lock:
                        standin.grants.append(form)
                        token = f"ya29.stand-in-{len(standin.grants)}"
                        standin.tokens.append(token)
                    self._send(200, json.dumps({"access_token": token, "expires_in": 3600,
                                                "token_type": "Bearer"}).encode(), "application/json")
                    return
                if not self.host:
                    self.send_error(404)
                    return
                with standin.lock:
                    standin.calls.append((self.host, self.path,
                                          {k.lower(): v for k, v in self.headers.items()}))
                relay = http.client.HTTPConnection("127.0.0.1", standin.model_port, timeout=60)
                relay.request("POST", "/v1/chat/completions", body, {"Content-Type": "application/json"})
                answer = relay.getresponse()
                self._send(answer.status, answer.read(), answer.getheader("Content-Type") or "application/json")
                relay.close()

            def _send(self, status: int, data: bytes, kind: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler
