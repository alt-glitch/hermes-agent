"""TLS trust: a root the machine trusts verifies, as `main` trusts it since 2f20ceb6f7 (truststore).

The case `main` fixed: a user behind a corporate TLS proxy has the proxy's root installed in the OS store, and a
client that trusts only certifi's bundle refuses every HTTPS answer. Here a local CA stands for that root and
OpenSSL's store (`SSL_CERT_DIR`, which is where truststore's Linux backend looks) for the OS store; a local HTTPS
server presents a certificate the CA signed. Each probe runs in a fresh interpreter, because the store is read
from the process environment.
"""

import datetime
import json
import os
import ssl
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

pytestmark = pytest.mark.platforms("linux")


def _name(common: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common)])


def _ca(common: str) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate]:
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(_name(common)).issuer_name(_name(common))
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                         content_commitment=False, key_encipherment=False, data_encipherment=False,
                                         key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    return key, cert


def _leaf(ca_key: ec.EllipticCurvePrivateKey, ca: x509.Certificate) -> tuple[ec.EllipticCurvePrivateKey,
                                                                              x509.Certificate]:
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(_name("localhost")).issuer_name(ca.subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    return key, cert


def _pem(cert: x509.Certificate) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


class _Hello(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture(scope="module")
def pki(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, str]]:
    root = tmp_path_factory.mktemp("pki")
    ca_key, ca = _ca("Hermes Test Corporate Root")
    _other_key, other = _ca("Some Other Root")
    leaf_key, leaf = _leaf(ca_key, ca)
    (root / "ca.pem").write_bytes(_pem(ca))
    (root / "other.pem").write_bytes(_pem(other))
    (root / "server.pem").write_bytes(_pem(leaf) + leaf_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    store = root / "store"   # OpenSSL's hashed directory layout: <subject hash>.0
    store.mkdir()
    subject_hash = subprocess.run(["openssl", "x509", "-hash", "-noout", "-in", str(root / "ca.pem")],
                                  capture_output=True, text=True, check=True).stdout.strip()
    (store / f"{subject_hash}.0").write_bytes(_pem(ca))
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Hello)
    served = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    served.load_cert_chain(root / "server.pem")
    server.socket = served.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield {"url": f"https://localhost:{server.server_address[1]}/", "store": str(store),
           "ca": str(root / "ca.pem"), "other": str(root / "other.pem")}
    server.shutdown()


_PROBE = r"""
import json, os, sys, urllib.request
from hermes.core import tls
from hermes.tools.net import Http

url, case, bundle = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    if case == "net":
        Http(dict(os.environ)).get(url)
    elif case in {"mcp-http", "mcp-sse"}:
        from hermes.tools.mcp.client.connection import Connection, Hooks
        from hermes.tools.mcp.client.transports import _connect
        from hermes.tools.mcp.config import ServerConfig, Transport

        roots, verify = json.loads(bundle)
        cfg = ServerConfig("local", Transport(case[4:]), url=url, ssl_verify=verify)
        server = Connection(cfg, environ={"SSL_CERT_FILE": roots}, cwd=".", stderr_log=None,
                            hooks=Hooks(server_request=lambda *_: None))
        options = server._transport_for(cfg)._o
        conn, path = _connect(url, options, 10)
        try:
            conn.request("GET", path)
            assert json.loads(conn.getresponse().read()) == {"ok": True}
        finally:
            conn.close()
            server.close()
    elif case == "certifi":
        import certifi, ssl
        urllib.request.urlopen(url, context=ssl.create_default_context(cafile=certifi.where()), timeout=10).read()
    elif case == "bundle":
        urllib.request.urlopen(url, context=tls.context(os.environ, ca_bundle=bundle), timeout=10).read()
    elif case == "insecure":
        urllib.request.urlopen(url, context=tls.context(os.environ, verify=False), timeout=10).read()
    elif case == "default":
        tls.install()
        urllib.request.urlopen(url, timeout=10).read()
    print(json.dumps({"ok": True}))
except Exception as error:
    print(json.dumps({"ok": False, "error": f"{type(error).__name__}: {error}"}))
"""


def _probe(pki: dict[str, str], case: str, *, store: bool = True, bundle: str = "") -> dict[str, object]:
    environ = {k: v for k, v in os.environ.items()
               if k not in ("SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE") and not k.lower().endswith("_proxy")}
    if store:
        environ["SSL_CERT_DIR"] = pki["store"]
    out = subprocess.run([sys.executable, "-c", _PROBE, pki["url"], case, bundle], env=environ,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_root_the_machine_trusts_verifies_through_our_http_client(pki: dict[str, str]) -> None:
    assert _probe(pki, "net") == {"ok": True}


def test_a_library_building_its_own_default_context_trusts_it_after_install(pki: dict[str, str]) -> None:
    assert _probe(pki, "default") == {"ok": True}


def test_certifi_alone_refuses_it_which_is_the_case_main_fixed(pki: dict[str, str]) -> None:
    result = _probe(pki, "certifi")
    assert result["ok"] is False and "CERTIFICATE_VERIFY_FAILED" in str(result["error"])


def test_without_the_root_in_the_store_the_answer_is_refused(pki: dict[str, str]) -> None:
    result = _probe(pki, "net", store=False)
    assert result["ok"] is False and "CERTIFICATE_VERIFY_FAILED" in str(result["error"])


def test_an_endpoints_own_bundle_replaces_the_store(pki: dict[str, str]) -> None:
    assert _probe(pki, "bundle", store=False, bundle=pki["ca"]) == {"ok": True}
    refused = _probe(pki, "bundle", bundle=pki["other"])
    assert refused["ok"] is False and "CERTIFICATE_VERIFY_FAILED" in str(refused["error"])


def test_verify_off_accepts_an_untrusted_server(pki: dict[str, str]) -> None:
    assert _probe(pki, "insecure", store=False) == {"ok": True}


def test_a_missing_bundle_falls_back_to_the_store(pki: dict[str, str], tmp_path: Path) -> None:
    assert _probe(pki, "bundle", bundle=str(tmp_path / "absent.pem")) == {"ok": True}


@pytest.mark.parametrize("transport", ["mcp-http", "mcp-sse"])
def test_mcp_trusts_the_profiles_extra_root_unless_the_endpoint_pins_a_bundle(
        pki: dict[str, str], transport: str) -> None:
    assert _probe(pki, transport, store=False, bundle=json.dumps([pki["ca"], True])) == {"ok": True}
    rejected = _probe(pki, transport, store=False, bundle=json.dumps([pki["other"], True]))
    assert rejected["ok"] is False and "CERTIFICATE_VERIFY_FAILED" in str(rejected["error"])
    pinned = _probe(pki, transport, store=False, bundle=json.dumps([pki["ca"], pki["other"]]))
    assert pinned["ok"] is False and "CERTIFICATE_VERIFY_FAILED" in str(pinned["error"])
