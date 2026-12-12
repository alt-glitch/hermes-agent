"""A2A detached JWS signatures. The operator supplies a JWKS, never the remote Agent Card."""

import json
import logging
from collections.abc import Mapping
from pathlib import Path

from hermes.core.json import JsonObject, JsonValue, as_array, as_object, as_str, parse_object
from hermes.core.paths import expand_user
from hermes.core.scalars import parse_bool

_ALGORITHMS = frozenset({"RS256", "RS384", "RS512", "PS256", "PS384", "PS512",
                          "ES256", "ES256K", "ES384", "ES512", "EdDSA"})
log = logging.getLogger(__name__)


class Rejected(ValueError):
    """Neither endpoints nor skills in this card may be used."""


def _keys(raw: str, environ: Mapping[str, str], cwd: Path) -> list[JsonObject]:
    if not raw:
        return []
    try:
        source = raw if raw.startswith("{") else (cwd / expand_user(raw, environ)).read_text(encoding="utf-8-sig")
        keys = as_array(parse_object(source).get("keys")) or []
        return [k for k in keys if isinstance(k, dict)]
    except (OSError, ValueError):
        log.warning("Unable to load A2A_TRUSTED_SIGNERS as a JSON Web Key Set")
        return []


def _canonical(value: JsonValue) -> JsonValue:
    """JCS for the A2A schema. It has no floating-point fields. Sort property names by UTF-16."""
    if isinstance(value, float):
        raise ValueError("card contains a floating-point value")
    if isinstance(value, dict):
        return {key: _canonical(value[key]) for key in sorted(value, key=lambda k: k.encode("utf-16-be"))}
    if isinstance(value, list):
        return [_canonical(item) for item in value]
    return value


def _matches(entry: JsonObject, payload: str, keys: list[JsonObject]) -> bool:
    import jwt

    protected, signature = as_str(entry.get("protected")), as_str(entry.get("signature"))
    if not protected or not signature:
        return False
    compact = f"{protected}.{payload}.{signature}"
    try:
        alg = as_str(jwt.get_unverified_header(compact).get("alg"))
    except (jwt.PyJWTError, ValueError, TypeError):
        return False
    if not alg or alg not in _ALGORITHMS:
        return False
    # A kid supplied by the peer is no authority. Try each configured key allowed for this algorithm.
    for jwk in keys:
        if jwk.get("alg", alg) != alg:
            continue
        try:
            key = jwt.PyJWK.from_json(json.dumps(jwk), algorithm=alg)
            jwt.api_jws.decode_complete(compact, key=key, algorithms=[alg])
            return True
        except (jwt.PyJWTError, TypeError, ValueError, KeyError, OverflowError):
            continue
    return False


def verify(card: JsonObject | None, environ: Mapping[str, str], cwd: Path) -> None:
    required = parse_bool(environ.get("A2A_REQUIRE_CARD_SIGNATURE"))
    if card is None:
        if required:
            raise Rejected("the Agent Card could not be fetched, so no signature can be verified")
        return
    signatures = as_array(card.get("signatures")) or []
    keys = _keys(environ.get("A2A_TRUSTED_SIGNERS", "").strip(), environ, cwd)
    if not keys:
        if required:
            raise Rejected("A2A_REQUIRE_CARD_SIGNATURE is set but no A2A_TRUSTED_SIGNERS are configured")
        if signatures:
            log.warning("Peer Agent Card signature unverified because A2A_TRUSTED_SIGNERS is unset")
        return
    if not signatures:
        if required or card.get("signatures") not in (None, []):
            raise Rejected("card has no signatures and A2A_TRUSTED_SIGNERS is configured")
        return
    from jwt.utils import base64url_encode

    try:
        canonical = _canonical({k: v for k, v in card.items() if k != "signatures"})
        payload = base64url_encode(json.dumps(canonical, ensure_ascii=False, separators=(",", ":")).encode())
    except (ValueError, RecursionError) as exc:
        raise Rejected("card could not be canonicalised") from exc
    if not any(_matches(as_object(entry) or {}, payload.decode("ascii"), keys) for entry in signatures):
        raise Rejected("no signature verified against a trusted signer (forged card or unknown key)")
