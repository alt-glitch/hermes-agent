"""Vault: `<HERMES_HOME>/vault/vault.json.enc`, a Fernet token (key in `vault.key`, 0600, or the OS keychain) over
`{"version": 1, "items": [...]}`, the file `main` and `hermes vault` read and write.

An item is `{"id": "vault_<12 hex>", "kind", "label", "origin", "identifier_type", "identifier",
"secret": {...}, "created_at"}`. A login's identifier is metadata the model may see; its password and
authenticator seed, and every card or address field, are the encrypted `secret`. Reads and writes take
the vault's lock (`.vault.lock`), the one `main` takes, so a concurrent `hermes vault add` is never lost.
"""

import base64
import hashlib
import hmac
import ipaddress
import json
import re
import struct
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from cryptography.fernet import InvalidToken

from hermes.core import fs
from hermes.core.json import JsonMapping, JsonObject, as_object, as_str
from hermes.tools.browser.vault.keys import Backend, Keys, Location, VaultError

KINDS = ("login", "payment", "address")
IDENTIFIER_TYPES = ("email", "phone", "username")
PAYMENT_FIELDS = {"card_number": "cc-number", "cardholder_name": "cc-name", "exp_month": "cc-exp-month",
                  "exp_year": "cc-exp-year", "cvc": "cc-csc", "billing_postal_code": "postal-code"}
REQUIRED_FIELDS = {
    "payment": ("card_number", "exp_month", "exp_year", "cvc"),
    "address": ("address_line1", "city", "postal_code", "country"),
}
ADDRESS_FIELDS = {"address_line1": "address-line1", "address_line2": "address-line2", "city": "address-level2",
                  "state": "address-level1", "postal_code": "postal-code", "country": "country-name"}
_DEFAULT_PORTS = {"http": 80, "https": 443}
_ALGOS = {"SHA1": "sha1", "SHA256": "sha256", "SHA512": "sha512"}


def normalize_origin(url: str) -> str:
    """`scheme://host[:port]` as a browser serializes `location.origin` (default ports dropped, an IPv6
    host compressed and bracketed)."""
    value = (url or "").strip()
    if "://" not in value:
        raise VaultError(f"origin must include a scheme (got {value!r})")
    parts = urlsplit(value)
    scheme, host = parts.scheme.lower(), (parts.hostname or "").lower()
    if not scheme or not host:
        raise VaultError(f"could not parse origin from {value!r}")
    if ":" in host:
        try:
            address = ipaddress.IPv6Address(host)
            host = address.compressed if address.ipv4_mapped is None else \
                "::ffff:" + format(int(address) >> 16 & 0xFFFF, "x") + ":" + format(int(address) & 0xFFFF, "x")
        except ValueError:
            pass
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError as exc:
        raise VaultError(f"invalid port in origin {value!r}") from exc
    return f"{scheme}://{host}" if port is None or port == _DEFAULT_PORTS.get(scheme) else f"{scheme}://{host}:{port}"


def normalize_otp(value: str) -> str:
    """A base32 seed or an `otpauth://totp/...` URI, stored as the bare seed, or `seed|digits|period|algo`
    when the URI departs from RFC 6238's 6 digits, 30 seconds, SHA1."""
    value = (value or "").strip()
    if not value:
        return ""
    digits, period, algo = 6, 30, "SHA1"
    if "|" in value:
        found = re.fullmatch(r"([A-Za-z2-7]+)\|([0-9]+)\|([0-9]+)\|([A-Za-z0-9]+)", value)
        if not found:
            raise VaultError("authenticator key must be a base32 secret or an otpauth:// URI")
        value, digits, period, algo = found[1], int(found[2]), int(found[3]), found[4].upper()
    elif value.lower().startswith("otpauth://"):
        parsed = urlsplit(value)
        if parsed.netloc.lower() != "totp":
            raise VaultError("only otpauth://totp links are supported (counter-based HOTP is not)")
        query = {k.lower(): v[0] for k, v in parse_qs(parsed.query).items()}
        value = query.get("secret", "")
        try:
            digits, period = int(query.get("digits", digits)), int(query.get("period", period))
        except ValueError as exc:
            raise VaultError("otpauth:// digits/period must be integers") from exc
        algo = query.get("algorithm", algo).upper().replace("-", "")
    if digits not in (6, 7, 8) or period <= 0 or algo not in _ALGOS:
        raise VaultError("unsupported authenticator parameters (digits 6-8, period > 0, SHA1/SHA256/SHA512)")
    seed = re.sub(r"[\s-]", "", value).upper().rstrip("=")
    if not seed or re.search(r"[^A-Z2-7]", seed):
        raise VaultError("authenticator key must be a base32 secret or an otpauth:// URI")
    return seed if (digits, period, algo) == (6, 30, "SHA1") else f"{seed}|{digits}|{period}|{algo}"


def totp(seed: str, at: float | None = None) -> str:
    """RFC 6238 for a stored seed."""
    digits, period, algo = 6, 30, "sha1"
    if "|" in seed:
        seed, d, p, a = seed.split("|", 3)
        digits, period, algo = int(d), int(p), _ALGOS.get(a.upper(), "sha1")
    key = base64.b32decode(seed + "=" * (-len(seed) % 8), casefold=True)
    counter = int((time.time() if at is None else at) // period)
    digest = hmac.new(key, struct.pack(">Q", counter), getattr(hashlib, algo)).digest()
    offset = digest[-1] & 0x0F
    return str((struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 10 ** digits).zfill(digits)


@dataclass(frozen=True, slots=True)
class Identifier:
    """What a login signs in with: metadata the model may see. `kind` is one of `IDENTIFIER_TYPES` as stored."""

    value: str
    kind: str | None


@dataclass(frozen=True, slots=True)
class Item:
    """An item's metadata: never a secret value."""

    id: str
    kind: str
    label: str
    origin: str | None
    created_at: str
    identifier: Identifier | None = None
    has_otp: bool = False

    @classmethod
    def of(cls, record: JsonMapping) -> Item:
        value = as_str(record.get("identifier"))
        identifier = Identifier(value, as_str(record.get("identifier_type"))) if value else None
        return cls(str(record.get("id", "")), str(record.get("kind", "")), str(record.get("label", "")),
                   as_str(record.get("origin")), str(record.get("created_at", "")), identifier,
                   bool((as_object(record.get("secret")) or {}).get("otp_secret")))


class VaultStore:
    def __init__(self, home: Path, *, storage: str = "file", backend: Backend | None = None) -> None:
        self.base = Path(home) / "vault"
        self.keys = Keys(self.base, storage=storage.strip().lower(), backend=backend)
        self.path, self.key_path = self.keys.ciphertext, self.keys.file

    def _lock(self) -> fs.FileLock:
        self.base.mkdir(mode=0o700, parents=True, exist_ok=True)
        return fs.FileLock(str(self.base / ".vault.lock"))

    def location(self) -> Location:
        with self._lock():
            return self.keys.location()

    def migrate_key(self, target: str) -> Location:
        with self._lock():
            self.keys.migrate(target)
            return self.keys.location()

    def _read(self) -> list[JsonObject]:
        if not self.path.exists() or not self.path.stat().st_size:
            return []
        try:
            raw = self.keys.cipher().decrypt(self.path.read_bytes())
            data = json.loads(raw.decode("utf-8"))
        except InvalidToken as exc:
            raise VaultError("vault file could not be decrypted (key mismatch or corruption)") from exc
        except (ValueError, AttributeError) as exc:
            raise VaultError("vault file is corrupted (invalid JSON)") from exc
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise VaultError("vault file is corrupted (invalid items)")
        return items

    def _write(self, items: list[JsonObject]) -> None:
        payload = json.dumps({"version": 1, "items": items}).encode()
        fs.write_secret(self.path, self.keys.cipher().encrypt(payload))

    def items(self) -> list[Item]:
        with self._lock():
            return [Item.of(r) for r in self._read()]

    def snapshot(self) -> dict[str, tuple[Item, JsonObject]]:
        """Every item with its secret from one locked read: a fill checks and resolves the same edit."""
        with self._lock():
            return {str(r.get("id")): (Item.of(r), dict(as_object(r.get("secret")) or {})) for r in self._read()}

    def add(self, kind: str, label: str, secret: JsonMapping, origin: str | None) -> Item:
        record: JsonObject = {"id": f"vault_{uuid.uuid4().hex[:12]}", "kind": kind,
                              **_validated(kind, label, secret, origin), "created_at": datetime.now(UTC).isoformat()}
        with self._lock():
            items = self._read()
            self._write([*items, record])
        return Item.of(record)

    def update(self, handle: str, *, label: str | None = None, origin: str | None = None,
               secret: dict[str, str] | None = None) -> Item | None:
        """Merge under the same lock as add and remove. Never return the saved fields to an editor."""
        with self._lock():
            items = self._read()
            for item in items:
                if item.get("id") != handle:
                    continue
                current = Item.of(item)
                fields: JsonObject = dict(as_object(item.get("secret")) or {})
                if current.kind == "login":
                    login = current.identifier
                    fields.update(identifier_type=login.kind if login else None,
                                  identifier=login.value if login else None)
                fields.update(secret or {})
                next_label = current.label if label is None else label
                next_origin = current.origin if origin is None else origin
                validated = _validated(current.kind, next_label, fields, next_origin)
                item.update(validated)
                self._write(items)
                return Item.of(item)
            return None

    def remove(self, handle: str) -> bool:
        with self._lock():
            items = self._read()
            kept = [item for item in items if item.get("id") != handle]
            if len(kept) == len(items):
                return False
            self._write(kept)
            return True


def _validated(kind: str, label: str, secret: JsonMapping, origin: str | None) -> JsonObject:
    if kind not in KINDS:
        raise VaultError(f"unknown vault kind {kind!r} (expected one of {KINDS})")
    if not (label or "").strip():
        raise VaultError("label is required")
    payload = dict(secret)
    fields: JsonObject = {"label": label.strip(), "origin": None, "identifier_type": None, "identifier": None}
    if kind == "login":
        if not origin:
            raise VaultError("origin is required for login items")
        id_type, identifier = payload.pop("identifier_type", None), str(payload.pop("identifier", "") or "").strip()
        if id_type not in IDENTIFIER_TYPES:
            raise VaultError(f"identifier_type must be one of {IDENTIFIER_TYPES}")
        if not identifier or not payload.get("password"):
            raise VaultError("login items require identifier and password")
        otp = normalize_otp(str(payload.get("otp_secret") or ""))
        fields.update(origin=normalize_origin(origin), identifier_type=id_type, identifier=identifier)
        login: JsonObject = {"password": payload["password"], **({"otp_secret": otp} if otp else {})}
        return {**fields, "secret": login}
    allowed = PAYMENT_FIELDS if kind == "payment" else ADDRESS_FIELDS
    kept: JsonObject = {k: str(v) for k, v in payload.items() if k in allowed and str(v or "").strip()}
    missing = [f for f in REQUIRED_FIELDS[kind] if f not in kept]
    if missing:
        raise VaultError(f"{kind} items require {', '.join(missing)}")
    if origin:
        fields["origin"] = normalize_origin(origin)
    return {**fields, "secret": kept}
