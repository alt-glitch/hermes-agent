"""Nostr identity with the standard library: bech32 keys (`npub`, `nsec`), BIP-340 Schnorr signatures
over secp256k1, and the NIP-42 authentication event a Buzz relay asks for.

`main` signed with its own pure-Python secp256k1 (no package), so this needs none either: one
signature per connection, where speed does not matter. Secret-dependent branches are acceptable for
the same reason they were on `main`: the key signs a handful of challenges, never attacker-chosen data
in volume.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from typing import Any

P = 2**256 - 2**32 - 977
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
     0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)
CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
AUTH_KIND = 22242

type Point = tuple[int, int] | None


# --- bech32 (BIP-173) -------------------------------------------------------------------------

def _polymod(values: list[int]) -> int:
    check = 1
    for value in values:
        top = check >> 25
        check = ((check & 0x1FFFFFF) << 5) ^ value
        for bit, gen in enumerate((0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)):
            check ^= gen if (top >> bit) & 1 else 0
    return check


def _expand(hrp: str) -> list[int]:
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def _regroup(data: bytes | list[int], source: int, target: int, *, pad: bool) -> list[int] | None:
    acc = bits = 0
    out: list[int] = []
    for value in data:
        acc = (acc << source) | value
        bits += source
        while bits >= target:
            bits -= target
            out.append((acc >> bits) & ((1 << target) - 1))
    if pad and bits:
        out.append((acc << (target - bits)) & ((1 << target) - 1))
    elif not pad and (bits >= source or (acc << (target - bits)) & ((1 << target) - 1)):
        return None
    return out


def encode(hrp: str, raw: bytes) -> str:
    data = _regroup(raw, 8, 5, pad=True) or []
    check = _polymod(_expand(hrp) + data + [0] * 6) ^ 1
    return hrp + "1" + "".join(CHARSET[d] for d in data + [(check >> 5 * (5 - i)) & 31 for i in range(6)])


def decode(text: str, hrp: str) -> bytes | None:
    """The 32 bytes a bech32 string of prefix *hrp* holds, or None when it is not one."""
    if text.lower() != text and text.upper() != text:
        return None
    text = text.lower()
    cut = text.rfind("1")
    if text[:cut] != hrp or cut + 7 > len(text) or any(c not in CHARSET for c in text[cut + 1:]):
        return None
    data = [CHARSET.index(c) for c in text[cut + 1:]]
    if _polymod(_expand(hrp) + data) != 1:
        return None
    raw = _regroup(data[:-6], 5, 8, pad=False)
    return bytes(raw) if raw is not None and len(raw) == 32 else None


def npub(pubkey_hex: str) -> str | None:
    try:
        raw = bytes.fromhex(pubkey_hex)
    except ValueError:
        return None
    return encode("npub", raw) if len(raw) == 32 else None


def hex_pubkey(ref: str) -> str | None:
    """A user reference (64 hex characters or an `npub`) as lowercase hex, or None."""
    ref = (ref or "").strip().lower()
    if ref.startswith("npub1"):
        raw = decode(ref, "npub")
        return raw.hex() if raw is not None else None
    return ref if len(ref) == 64 and all(c in "0123456789abcdef" for c in ref) else None


# --- secp256k1 and BIP-340 -------------------------------------------------------------------

def _add(a: Point, b: Point) -> Point:
    if a is None or b is None:
        return b if a is None else a
    if a[0] == b[0] and (a[1] + b[1]) % P == 0:
        return None
    slope = (3 * a[0] * a[0] * pow(2 * a[1], -1, P) if a == b else (b[1] - a[1]) * pow(b[0] - a[0], -1, P)) % P
    x = (slope * slope - a[0] - b[0]) % P
    return x, (slope * (a[0] - x) - a[1]) % P


def _mul(k: int, point: Point = G) -> Point:
    result: Point = None
    while k:
        if k & 1:
            result = _add(result, point)
        point = _add(point, point)
        k >>= 1
    return result


def _tagged(tag: str, data: bytes) -> bytes:
    prefix = hashlib.sha256(tag.encode()).digest()
    return hashlib.sha256(prefix + prefix + data).digest()


def secret_key(text: str) -> int:
    """An `nsec` or 64 hex characters as the secret scalar; `ValueError` for anything else."""
    raw = text.strip()
    data = decode(raw, "nsec") if raw.lower().startswith("nsec1") else None
    if data is None:
        try:
            data = bytes.fromhex(raw) if not raw.lower().startswith("nsec1") else None
        except ValueError:
            data = None
    if data is None or len(data) != 32:
        raise ValueError("the Buzz private key must be an nsec or 64 hex characters")
    key = int.from_bytes(data, "big")
    if not 0 < key < N:
        raise ValueError("the Buzz private key is outside the secp256k1 range")
    return key


def public_key(secret: str) -> str:
    point = _mul(secret_key(secret))
    assert point is not None
    return f"{point[0]:064x}"


def sign(message: bytes, secret: str, aux: bytes | None = None) -> bytes:
    """BIP-340 Schnorr signature of a 32-byte message."""
    d0 = secret_key(secret)
    point = _mul(d0)
    assert point is not None and len(message) == 32
    d = d0 if point[1] % 2 == 0 else N - d0
    px = point[0].to_bytes(32, "big")
    t = d ^ int.from_bytes(_tagged("BIP0340/aux", aux if aux is not None else secrets.token_bytes(32)), "big")
    k0 = int.from_bytes(_tagged("BIP0340/nonce", t.to_bytes(32, "big") + px + message), "big") % N
    nonce = _mul(k0)
    assert k0 and nonce is not None
    k = k0 if nonce[1] % 2 == 0 else N - k0
    rx = nonce[0].to_bytes(32, "big")
    e = int.from_bytes(_tagged("BIP0340/challenge", rx + px + message), "big") % N
    return rx + ((k + e * d) % N).to_bytes(32, "big")


def verify(message: bytes, pubkey_hex: str, signature: bytes) -> bool:
    """BIP-340 verification (tests check `sign` against it and against the BIP's vectors)."""
    x = int(pubkey_hex, 16)
    if x >= P or len(signature) != 64:
        return False
    y = pow((pow(x, 3, P) + 7) % P, (P + 1) // 4, P)
    if (y * y - x * x * x - 7) % P:
        return False
    r, s = int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big")
    if r >= P or s >= N:
        return False
    e = int.from_bytes(_tagged("BIP0340/challenge", signature[:32] + bytes.fromhex(pubkey_hex) + message), "big") % N
    point = _add(_mul(s), _mul(N - e, (x, y if y % 2 == 0 else P - y)))
    return point is not None and point[1] % 2 == 0 and point[0] == r


def auth_tag(raw: object) -> list[str]:
    """A NIP-OA owner-attestation tag (JSON text or list) checked to be `["auth", a, b, c]`."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise ValueError("the Buzz auth tag is not valid JSON") from None
    if not (isinstance(raw, list) and len(raw) == 4 and raw[0] == "auth" and all(isinstance(p, str) for p in raw)):
        raise ValueError("the Buzz auth tag must be a four-string auth tag")
    return raw


def auth_event(secret: str, challenge: str, relay: str, tag: list[str] | None = None, *,
               at: int | None = None, aux: bytes | None = None) -> dict[str, Any]:
    """The signed NIP-42 `kind 22242` answer to a relay's challenge."""
    tags = [["relay", relay], ["challenge", challenge], *([tag] if tag else [])]
    pubkey = public_key(secret)
    created = int(time.time()) if at is None else at
    body = json.dumps([0, pubkey, created, AUTH_KIND, tags, ""], separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(body.encode()).digest()
    return {"id": digest.hex(), "pubkey": pubkey, "created_at": created, "kind": AUTH_KIND, "tags": tags,
            "content": "", "sig": sign(digest, secret, aux).hex()}
