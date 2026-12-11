"""A self-signed certificate for the https loopback listener, made with the standard library alone.

The previous version used the `cryptography` package. Python's `ssl` module can serve a certificate but
not make one, so this module writes the two files itself: an RSA-2048 key (primes from `secrets`, checked
with Miller-Rabin) and an X.509 v3 certificate for CN=127.0.0.1 with `SAN IP:127.0.0.1, DNS:localhost`,
signed with SHA-256 (PKCS #1 v1.5), both DER-encoded by hand and written as PEM. The certificate is only
ever presented to the user's own browser on 127.0.0.1, which warns once because nobody vouches for it.
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

_E = 65537
_SMALL_PRIMES = tuple(p for p in range(3, 2000, 2) if all(p % d for d in range(3, int(p ** 0.5) + 1, 2)))
_SHA256_RSA = bytes.fromhex("06092a864886f70d01010b")  # OID 1.2.840.113549.1.1.11
_RSA = bytes.fromhex("06092a864886f70d010101")  # OID 1.2.840.113549.1.1.1
_CN = bytes.fromhex("0603550403")  # OID 2.5.4.3
_SAN = bytes.fromhex("0603551d11")  # OID 2.5.29.17
_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


# -- DER --------------------------------------------------------------------------------------------------

def _tlv(tag: int, body: bytes) -> bytes:
    n = len(body)
    if n < 0x80:
        return bytes((tag, n)) + body
    size = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes((tag, 0x80 | len(size))) + size + body


def _int(value: int) -> bytes:
    return _tlv(0x02, value.to_bytes(value.bit_length() // 8 + 1, "big"))  # +1 keeps the sign bit clear


def _seq(*parts: bytes) -> bytes:
    return _tlv(0x30, b"".join(parts))


def _time(moment: datetime) -> bytes:
    return _tlv(0x17, moment.strftime("%y%m%d%H%M%SZ").encode())  # UTCTime: fine until 2050


def _name(common_name: str) -> bytes:
    return _seq(_tlv(0x31, _seq(_CN, _tlv(0x0C, common_name.encode()))))


# -- RSA --------------------------------------------------------------------------------------------------

def _probably_prime(n: int, rounds: int = 40) -> bool:
    if any(n % p == 0 for p in _SMALL_PRIMES):
        return n in _SMALL_PRIMES
    d, r = n - 1, 0
    while d % 2 == 0:
        d, r = d // 2, r + 1
    for _ in range(rounds):
        x = pow(2 + secrets.randbelow(n - 3), d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime(bits: int) -> int:
    while True:
        candidate = secrets.randbits(bits) | (0b11 << (bits - 2)) | 1  # top two bits set: n has 2*bits bits
        if candidate % _E != 1 and _probably_prime(candidate):
            return candidate


def _rsa_key(bits: int = 2048) -> tuple[int, int, int, int, int]:
    """(n, d, p, q, e) for a new RSA key."""
    while True:
        p, q = _prime(bits // 2), _prime(bits // 2)
        if p != q:
            break
    phi = (p - 1) * (q - 1)
    return p * q, pow(_E, -1, phi), p, q, _E


def _sign(message: bytes, n: int, d: int) -> bytes:
    """RSASSA-PKCS1-v1_5 with SHA-256."""
    size = (n.bit_length() + 7) // 8
    digest = _SHA256_DIGEST_INFO + hashlib.sha256(message).digest()
    encoded = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    return pow(int.from_bytes(encoded, "big"), d, n).to_bytes(size, "big")


# -- the pair ---------------------------------------------------------------------------------------------

def _pem(label: str, der: bytes) -> bytes:
    body = base64.encodebytes(der).replace(b"\n", b"")
    lines = b"\n".join(body[i:i + 64] for i in range(0, len(body), 64))
    return b"-----BEGIN " + label.encode() + b"-----\n" + lines + b"\n-----END " + label.encode() + b"-----\n"


def make_pair(now: datetime | None = None) -> tuple[bytes, bytes]:
    """(certificate PEM, private key PEM) for 127.0.0.1 and localhost, valid from 5 minutes ago for 397 days."""
    n, d, p, q, e = _rsa_key()
    key = _seq(_int(0), _int(n), _int(e), _int(d), _int(p), _int(q), _int(d % (p - 1)), _int(d % (q - 1)),
               _int(pow(q, -1, p)))
    now = now or datetime.now(UTC)
    algorithm = _seq(_SHA256_RSA, b"\x05\x00")
    public_key = _seq(_seq(_RSA, b"\x05\x00"), _tlv(0x03, b"\x00" + _seq(_int(n), _int(e))))
    alt_names = _seq(_tlv(0x87, bytes((127, 0, 0, 1))), _tlv(0x82, b"localhost"))
    extensions = _tlv(0xA3, _seq(_seq(_SAN, _tlv(0x04, alt_names))))
    tbs = _seq(_tlv(0xA0, _int(2)), _int(secrets.randbits(63) | 1), algorithm, _name("127.0.0.1"),
               _seq(_time(now - timedelta(minutes=5)), _time(now + timedelta(days=397))), _name("127.0.0.1"),
               public_key, extensions)
    certificate = _seq(tbs, algorithm, _tlv(0x03, b"\x00" + _sign(tbs, n, d)))
    return _pem("CERTIFICATE", certificate), _pem("RSA PRIVATE KEY", key)


def _write_owner_only(path: Path, payload: bytes) -> None:
    """Write *payload* owner-only (0600) and whole: never a half-written key, never a wider mode."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.part")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def write_pair(cert_path: Path, key_path: Path) -> None:
    cert_path.parent.mkdir(parents=True, exist_ok=True)
    certificate, key = make_pair()
    _write_owner_only(key_path, key)
    _write_owner_only(cert_path, certificate)
