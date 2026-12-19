"""A local stand-in for a Discord voice server: the voice WebSocket (over TLS, as discord.py only dials
`wss://`) and the UDP socket, enough for discord.py's `VoiceClient` to connect and play.

Shapes follow Discord's voice documentation (gateway v8) and what discord.py 2.7.1 sends and reads: HELLO,
then IDENTIFY answered with READY (an SSRC, this host's UDP port, one encryption mode), heartbeats answered
with HEARTBEAT_ACK, SELECT_PROTOCOL answered with SESSION_DESCRIPTION (a secret key, `dave_protocol_version`
0: no end-to-end encryption, so no MLS here), and SPEAKING recorded. The UDP socket answers the IP discovery
packet and counts the RTP packets a playing client sends (`packets`). DAVE itself is discord.py's and davey's
and is not exercised here.

The certificate is made for 127.0.0.1 by a CA of its own (`ca`, shared by every server made in one directory):
the process that connects trusts it through `SSL_CERT_FILE`.
"""

import datetime
import ipaddress
import json
import socket
import ssl
import struct
import threading
import time
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from websockets.sync.server import ServerConnection, serve

SSRC = 4242
MODE = "aead_xchacha20_poly1305_rtpsize"
HELLO, IDENTIFY, SELECT, READY, HEARTBEAT, SESSION, SPEAKING, ACK, RESUME, RESUMED = 8, 0, 1, 2, 3, 4, 5, 6, 7, 9


def _certificates(directory: Path) -> tuple[Path, Path]:
    """A CA and its certificate for 127.0.0.1 in *directory*, made once: every server made there shares them."""
    if (directory / "voice-ca.pem").is_file() and (directory / "voice-leaf.pem").is_file():
        return directory / "voice-ca.pem", directory / "voice-leaf.pem"

    def name(text: str) -> x509.Name:
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])

    now = datetime.datetime.now(datetime.UTC)
    ca_key, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    ca = (x509.CertificateBuilder().subject_name(name("voice stand-in root")).issuer_name(name("voice stand-in root"))
          .public_key(ca_key.public_key()).serial_number(1).not_valid_before(now - datetime.timedelta(days=1))
          .not_valid_after(now + datetime.timedelta(days=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    leaf = (x509.CertificateBuilder().subject_name(name("127.0.0.1")).issuer_name(ca.subject)
            .public_key(key.public_key()).serial_number(2).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    (directory / "voice-ca.pem").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    (directory / "voice-leaf.pem").write_bytes(leaf.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return directory / "voice-ca.pem", directory / "voice-leaf.pem"


class VoiceServer:
    def __init__(self, directory: Path) -> None:
        self.ca, leaf = _certificates(directory)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(leaf)
        self.lock = threading.Condition()
        self.frames: list[dict[str, Any]] = []    # what the client sent on the voice WebSocket
        self.packets = 0                           # RTP packets received on UDP
        self.connections = 0
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind(("127.0.0.1", 0))
        self.udp.settimeout(0.2)
        self._closed = threading.Event()
        self._udp_thread = threading.Thread(target=self._receive, name="voice-udp", daemon=True)
        self._udp_thread.start()
        self.ws = serve(self._socket, "127.0.0.1", 0, ssl=context)
        self._ws_thread = threading.Thread(target=self.ws.serve_forever, name="voice-ws", daemon=True)
        self._ws_thread.start()

    @property
    def endpoint(self) -> str:
        return f"127.0.0.1:{self.ws.socket.getsockname()[1]}"

    def ops(self, op: int) -> list[dict[str, Any]]:
        with self.lock:
            return [f.get("d") or {} for f in self.frames if f.get("op") == op]

    def wait(self, check: Any, timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        with self.lock:
            while not check():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(f"not reached; voice frames: {self.frames}, packets: {self.packets}")
                self.lock.wait(min(remaining, 0.1))

    def close(self) -> None:
        if self._closed.is_set():
            return
        self.ws.shutdown()
        self._ws_thread.join(timeout=10)
        self._closed.set()
        self._udp_thread.join(timeout=10)
        self.udp.close()

    def _socket(self, conn: ServerConnection) -> None:
        with self.lock:
            self.connections += 1
        conn.send(json.dumps({"op": HELLO, "d": {"heartbeat_interval": 41250.0}}))
        try:
            for raw in conn:
                frame = json.loads(raw) if isinstance(raw, str) else {"op": raw[2] if len(raw) > 2 else -1}
                with self.lock:
                    self.frames.append(frame)
                    self.lock.notify_all()
                op, data = frame.get("op"), frame.get("d") or {}
                if op == IDENTIFY:
                    conn.send(json.dumps({"op": READY, "d": {"ssrc": SSRC, "ip": "127.0.0.1",
                                                              "port": self.udp.getsockname()[1], "modes": [MODE],
                                                              "heartbeat_interval": 1}}))
                elif op == HEARTBEAT:
                    conn.send(json.dumps({"op": ACK, "d": {"t": data.get("t") if isinstance(data, dict) else data}}))
                elif op == SELECT:
                    mode = (data.get("data") or {}).get("mode", MODE)
                    conn.send(json.dumps({"op": SESSION, "d": {"mode": mode, "secret_key": list(range(32)),
                                                                "dave_protocol_version": 0}}))
                elif op == RESUME:
                    conn.send(json.dumps({"op": RESUMED, "d": None}))
        except Exception:   # the client went away: nothing to answer
            return

    def _receive(self) -> None:
        while not self._closed.is_set():
            try:
                data, peer = self.udp.recvfrom(4096)
            except TimeoutError:
                continue
            except OSError:
                return
            if len(data) == 74 and data[:2] == b"\x00\x01":   # IP discovery: tell the client its address
                answer = bytearray(74)
                struct.pack_into(">HHI", answer, 0, 2, 70, SSRC)
                address = peer[0].encode()
                answer[8:8 + len(address)] = address
                struct.pack_into(">H", answer, 72, peer[1])
                self.udp.sendto(bytes(answer), peer)
            elif data[:1] in (b"\x80", b"\x90"):   # RTP: version 2
                with self.lock:
                    self.packets += 1
                    self.lock.notify_all()
