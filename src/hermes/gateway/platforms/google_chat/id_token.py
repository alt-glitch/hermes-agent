"""The Google-signed ID token on each Chat HTTP push request, checked as `main` checked it.

Chat signs every push with an OpenID Connect ID token of its service account (`Authorization: Bearer`).
`main` handed it to google-auth's `id_token.verify_oauth2_token` and then matched the `email` claim
(`plugins/platforms/google_chat/adapter.py` `verify_http_event_request`); this module performs the same
checks in the same order: three base64url segments with JSON objects for header and claims, `alg`
RS256, the certificate named by `kid` (every certificate when there is no `kid`) verifies the PKCS#1
v1.5 SHA-256 signature, `iat` is not in the future and `exp` not in the past (whole seconds, no skew),
`aud` equals the configured audience, `iss` is Google's, and `email` (trimmed, lowercased) is one of
the configured service accounts. Google's certificates (`{kid: PEM X.509}`) are fetched over HTTP and
kept five minutes, as `main` kept them. The refusal codes are `main`'s, as its API server answers them.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from collections.abc import Callable, Mapping
from typing import Any

from hermes.gateway.platforms.http_client import Lost, NotSent, Web

log = logging.getLogger("hermes.gateway.platforms.google_chat")

CERTS = "https://www.googleapis.com/oauth2/v1/certs"
CERTS_TTL = 300.0   # `main`'s `_GOOGLE_ID_TOKEN_CERTS_TTL_SECONDS`: a rotated key is picked up within it
ISSUERS = ("accounts.google.com", "https://accounts.google.com")
NOT_CONFIGURED = "google_chat_http_events_not_configured"
MISSING = "missing_google_bearer"
INVALID = "invalid_google_bearer"
IDENTITY = "unexpected_google_bearer_identity"


class Invalid(Exception):
    """The token is not one Google signed for this audience, now."""


class Certificates:
    """Google's token-signing public keys by key id, fetched at most once per `CERTS_TTL`."""

    def __init__(self, web: Web, url: str = CERTS, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self.web, self.url, self.monotonic = web, url, monotonic
        self._held: tuple[float, dict[str, Any]] | None = None
        self._lock: asyncio.Lock | None = None

    async def get(self) -> dict[str, Any]:
        self._lock = self._lock or asyncio.Lock()
        async with self._lock:
            if self._held is not None and self._held[0] > self.monotonic():
                return self._held[1]
            try:
                reply = await self.web.request("GET", self.url, timeout=10.0)
            except (NotSent, Lost) as error:
                raise Invalid(f"could not fetch Google's certificates: {error}") from None
            found = reply.json()
            if reply.status != 200 or not isinstance(found, dict):
                raise Invalid(f"could not fetch Google's certificates at {self.url}: HTTP {reply.status}")
            if "keys" in found:   # a JWK set; Google's v1 endpoint serves PEM certificates
                raise Invalid("the certificate endpoint answered a JWK set, not PEM certificates")
            keys = {kid: key for kid, pem in found.items() if (key := _public_key(pem)) is not None}
            self._held = (self.monotonic() + CERTS_TTL, keys)
            return keys


class Verifier:
    """Whether a push request's `Authorization` header carries Chat's token for this app."""

    def __init__(self, certs: Certificates, *, audience: str, emails: str,
                 clock: Callable[[], float] = time.time) -> None:
        self.certs, self.audience, self.clock = certs, audience, clock
        self.configured = bool(audience and emails)
        self.emails = frozenset(e.strip().lower() for e in emails.split(",") if e.strip())

    async def refusal(self, authorization: str) -> str | None:
        """`main`'s refusal code, or None when the request is Chat's."""
        if not self.configured:
            return NOT_CONFIGURED
        token = authorization[7:].strip() if authorization.startswith("Bearer ") else ""
        if not token:
            return MISSING
        try:
            claims = decode(token, await self.certs.get(), self.audience, int(self.clock()))
        except Invalid as error:
            log.warning("[GoogleChat] HTTP event bearer verification failed: %s", error)
            return INVALID
        if str(claims.get("email") or "").strip().lower() not in self.emails:
            return IDENTITY
        return None


def decode(token: str, keys: Mapping[str, Any], audience: str, now: int) -> Mapping[str, Any]:
    """The claims of *token* when it passes every check but the identity; `Invalid` otherwise."""
    try:
        parts = token.encode().split(b".")
    except UnicodeEncodeError:
        raise Invalid("the token is not text") from None
    if len(parts) != 3:
        raise Invalid("wrong number of segments in token")
    header, claims = _segment(parts[0]), _segment(parts[1])
    alg, kid = header.get("alg"), header.get("kid")
    if alg != "RS256":
        raise Invalid(f"unsupported signature algorithm {alg!r}")
    if kid and (not isinstance(kid, str) or kid not in keys):
        raise Invalid(f"certificate for key id {kid!r} not found")
    candidates = [keys[kid]] if kid else list(keys.values())
    signature = _unb64(parts[2])
    if not any(_verifies(key, parts[0] + b"." + parts[1], signature) for key in candidates):
        raise Invalid("could not verify token signature")
    for claim in ("iat", "exp"):
        if not isinstance(claims.get(claim, None), int | float):
            raise Invalid(f"token lacks a numeric {claim}")
    if now < claims["iat"]:
        raise Invalid(f"token used too early, {now} < {claims['iat']}")
    if claims["exp"] < now:
        raise Invalid(f"token expired, {claims['exp']} < {now}")
    if claims.get("aud") != audience:
        raise Invalid(f"token has wrong audience {claims.get('aud')!r}")
    if claims.get("iss") not in ISSUERS:
        raise Invalid(f"wrong issuer {claims.get('iss')!r}")
    return claims


def _segment(raw: bytes) -> Mapping[str, Any]:
    try:
        value = json.loads(_unb64(raw).decode("utf-8"))
    except ValueError as error:
        raise Invalid(f"can't parse segment: {error}") from None
    if not isinstance(value, dict):
        raise Invalid("a token segment is not a JSON object")
    return value


def _unb64(raw: bytes) -> bytes:
    try:
        return base64.urlsafe_b64decode(raw + b"=" * (-len(raw) % 4))
    except ValueError as error:
        raise Invalid(f"bad base64: {error}") from None


def _public_key(pem: object) -> Any:
    """The RSA public key of a PEM certificate (or bare public key); None when it is not one."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    if not isinstance(pem, str):
        return None
    data = pem.encode()
    try:
        key = (x509.load_pem_x509_certificate(data).public_key() if b"-----BEGIN CERTIFICATE" in data
               else serialization.load_pem_public_key(data))
    except ValueError:
        log.warning("google_chat: skipped a signing certificate that does not parse")
        return None
    return key if isinstance(key, rsa.RSAPublicKey) else None


def _verifies(key: Any, signed: bytes, signature: bytes) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    try:
        key.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
    except (InvalidSignature, ValueError):
        return False
    return True
