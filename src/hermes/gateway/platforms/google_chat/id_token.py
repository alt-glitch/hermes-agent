"""The Google-signed ID token on each Chat HTTP push request, checked as `main` checked it.

Chat signs every push with an OpenID Connect ID token of its service account (`Authorization: Bearer`).
As on `main` (`plugins/platforms/google_chat/adapter.py` `verify_http_event_request`), google-auth's
`id_token.verify_oauth2_token` checks it (signature against Google's published certificates, `iat`/`exp`
with no skew, the audience, Google's issuer), then the `email` claim (trimmed, lowercased) must be one of
the configured service accounts. Google's certificates are fetched through `CertsRequest`, google-auth's
requests transport keeping a successful GET five minutes, as `main`'s `_CachedGoogleAuthRequest` did; a
stand-in's certificate URL (the block's `certs_url`) is reached by that transport, in place of Google's.
The refusal codes are `main`'s, as its API server answers them.
"""

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import google.auth.transport
import google.auth.transport.requests
from google.oauth2 import id_token

log = logging.getLogger("hermes.gateway.platforms.google_chat")

CERTS = "https://www.googleapis.com/oauth2/v1/certs"   # google-auth's `_GOOGLE_OAUTH2_CERTS_URL`
CERTS_TTL = 300.0   # `main`'s `_GOOGLE_ID_TOKEN_CERTS_TTL_SECONDS`: a rotated key is picked up within it
NOT_CONFIGURED = "google_chat_http_events_not_configured"
MISSING = "missing_google_bearer"
INVALID = "invalid_google_bearer"
IDENTITY = "unexpected_google_bearer_identity"


class CertsRequest(google.auth.transport.Request):
    """google-auth's requests transport; a successful GET is kept `CERTS_TTL` seconds, and Google's
    certificate URL is answered from *certs_url*."""

    def __init__(self, certs_url: str = CERTS, *, monotonic: Callable[[], float] = time.monotonic) -> None:
        self.certs_url, self.monotonic = certs_url, monotonic
        self._request = google.auth.transport.requests.Request()
        self._lock = threading.Lock()
        self._held: dict[str, tuple[float, google.auth.transport.Response]] = {}

    def __call__(self, url: str, method: str = "GET", body: bytes | None = None,
                 headers: dict[str, str] | None = None, timeout: float | None = None,
                 **kwargs: Any) -> google.auth.transport.Response:
        url = self.certs_url if url == CERTS else url
        timeout = 10.0 if timeout is None else timeout
        if method.upper() != "GET":
            return self._request(url, method=method, body=body, headers=headers, timeout=timeout, **kwargs)
        with self._lock:
            held = self._held.get(url)
            if held is not None and held[0] > self.monotonic():
                return held[1]
        response = self._request(url, method=method, body=body, headers=headers, timeout=timeout, **kwargs)
        if response.status == 200:
            with self._lock:
                self._held[url] = (self.monotonic() + CERTS_TTL, response)
        return response


class Verifier:
    """Whether a push request's `Authorization` header carries Chat's token for this app."""

    def __init__(self, request: CertsRequest, *, audience: str, emails: str) -> None:
        self.request, self.audience = request, audience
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
            claims = await asyncio.to_thread(id_token.verify_oauth2_token, token, self.request, self.audience)
        except Exception as error:   # google-auth raises ValueError, GoogleAuthError, and TypeError on odd claims
            log.warning("[GoogleChat] HTTP event bearer verification failed: %s", error)
            return INVALID
        if str(claims.get("email") or "").strip().lower() not in self.emails:
            return IDENTITY
        return None
