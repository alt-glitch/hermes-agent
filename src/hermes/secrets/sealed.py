"""Bitwarden's opt-in encrypted last-good cache (`secrets.bitwarden.encrypted_cache`), in `main`'s file and format.

`<home>/bws_cache.enc.json` holds one AES-GCM sealed pull: the key is derived (HKDF-SHA256) from the access token and a
random salt, and the cache key is the associated data, so the file opens only with the token that wrote it and only
for the same token, project and endpoint. A pull from it is fresh within `cache_ttl_seconds`; when Bitwarden cannot
be reached (network, timeout, rate limit) one up to `max_stale_seconds` old stands in. Writing it removes the plain
`bws_cache.json`: with the encrypted cache on, no value rests on disk in the clear. A file `main` wrote opens here and
the other way round (agent/secret_sources/bitwarden.py `_write_encrypted_disk_cache`).
"""

import base64
import json
import os
import time
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from hermes.core.units import EpochSeconds, Seconds, epoch_seconds

BASENAME = "bws_cache.enc.json"
PLAIN = "bws_cache.json"
_VERSION = 1
_INFO = b"hermes-bws-encrypted-cache-v1"


def _key(token: str, salt: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=_INFO).derive(token.encode("utf-8"))


def write(home: Path, key: str, token: str, secrets: dict[str, str], fetched_at: EpochSeconds) -> None:
    """Seal *secrets* for *key* (best-effort: a pull that cannot be cached is still used) and drop the plain file."""
    salt, nonce = os.urandom(16), os.urandom(12)
    plain = json.dumps({"secrets": secrets, "fetched_at": fetched_at}, separators=(",", ":")).encode("utf-8")
    sealed = AESGCM(_key(token, salt)).encrypt(nonce, plain, key.encode("utf-8"))
    payload = {"version": _VERSION, "key": key, **{name: base64.b64encode(raw).decode("ascii") for name, raw in
                                                   (("salt", salt), ("nonce", nonce), ("ciphertext", sealed))}}
    path = home / BASENAME
    partial = path.with_name(f".{BASENAME}.{os.getpid()}.tmp")
    try:
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(payload, out)
        os.replace(partial, path)
    except OSError:
        partial.unlink(missing_ok=True)
        return
    (home / PLAIN).unlink(missing_ok=True)


def read(home: Path, key: str, token: str, max_age: Seconds) -> tuple[dict[str, str], EpochSeconds] | None:
    """The sealed pull for *key* and when it was made, when it opens with *token* and is at most *max_age* old."""
    if max_age <= 0:
        return None
    try:
        payload = json.loads((home / BASENAME).read_text(encoding="utf-8-sig"))
        if not isinstance(payload, dict) or payload.get("version") != _VERSION or payload.get("key") != key:
            return None
        salt, nonce, sealed = (base64.b64decode(str(payload.get(name, "")).encode("ascii"), validate=True)
                               for name in ("salt", "nonce", "ciphertext"))
        opened = json.loads(AESGCM(_key(token, salt)).decrypt(nonce, sealed, key.encode("utf-8")))
    except (OSError, ValueError, InvalidTag):   # a missing, torn or foreign file, or another token
        return None
    secrets, fetched = (opened.get("secrets"), opened.get("fetched_at")) if isinstance(opened, dict) else (None, None)
    if not isinstance(secrets, dict) or not isinstance(fetched, (int, float)) or isinstance(fetched, bool):
        return None
    age = time.time() - fetched
    if age < 0 or age > max_age:
        return None
    return {k: v for k, v in secrets.items() if isinstance(k, str) and isinstance(v, str)}, epoch_seconds(fetched)
