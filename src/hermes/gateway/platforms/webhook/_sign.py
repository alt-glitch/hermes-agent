"""Whether a webhook request was signed with its route's secret, in the scheme its sender uses.

The first header family present commits the request to that scheme (a request cannot fall back to a
weaker one): Standard Webhooks / Svix (`svix-*`, or `webhook-*` once `webhook-signature` is there;
base64 HMAC-SHA256 of `<id>.<timestamp>.<body>`, a `whsec_` secret is base64), Linear
(`Linear-Signature`, hex HMAC of the body), GitHub (`X-Hub-Signature-256: sha256=<hex>`), GitLab
(`X-Gitlab-Token`, the secret itself), generic V2 (`X-Webhook-Signature-V2`, hex HMAC of
`<timestamp>.<body>` with `X-Webhook-Timestamp`). Timestamps must be within five minutes. The body-only
V1 header (`X-Webhook-Signature`) is always refused: a captured request would stay valid forever.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import logging
import time
from collections.abc import Callable, Mapping

from hermes.gateway.platforms.webhook._routes import SCHEMES, UNPINNED

log = logging.getLogger("hermes.gateway.platforms.webhook")

WINDOW = 300


def matches(provided: str, expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8", "surrogatepass"), expected.encode("utf-8", "surrogatepass"))


def _hex(secret: str, data: bytes) -> str:
    return hmac.new(secret.encode(), data, hashlib.sha256).hexdigest()


def fresh(raw: str, clock: Callable[[], float] = time.time) -> bool:
    try:
        return abs(clock() - int(raw)) <= WINDOW
    except (TypeError, ValueError, OverflowError):
        return False


def _standard(body: bytes, secret: str, msg_id: str, stamp: str, header: str, clock: Callable[[], float]) -> bool:
    if not (msg_id and stamp and header and secret):
        return False
    if not fresh(stamp, clock):
        log.warning("[webhook] Svix signature timestamp outside replay window")
        return False
    if secret.startswith("whsec_"):
        try:
            key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
        except (binascii.Error, ValueError):
            return False
        if not key.strip(b"\x00 \t\r\n\x0b\x0c"):   # an empty (or all-NUL) key signs like no key
            return False
    else:
        key = secret.encode()
    expected = base64.b64encode(hmac.new(key, msg_id.encode() + b"." + stamp.encode() + b"." + body,
                                         hashlib.sha256).digest()).decode()
    for part in header.split():
        version, comma, signature = part.partition(",")
        if comma and version == "v1" and matches(signature, expected):
            return True
    return False


def family(headers: Mapping[str, str]) -> tuple[str | None, list[str]]:
    """The signature family a request commits to, and the Standard Webhooks headers it carried."""
    standard = [headers.get(name, "") for name in ("svix-id", "svix-timestamp", "svix-signature")]
    if not any(standard) and headers.get("webhook-signature"):
        standard = [headers.get(name, "") for name in ("webhook-id", "webhook-timestamp", "webhook-signature")]
    present = (("standard", any(standard)), ("linear", headers.get("linear-signature")),
               ("github", headers.get("x-hub-signature-256")), ("gitlab", headers.get("x-gitlab-token")),
               ("v2", headers.get("x-webhook-signature-v2")), ("v1", headers.get("x-webhook-signature")))
    return next((name for name, value in present if value), None), standard


def valid(headers: Mapping[str, str], body: bytes, secret: str, pin: str | None, route: str,
          warned: set[str], clock: Callable[[], float] = time.time) -> bool:
    """Whether the request (lowercase *headers*) is signed with *secret* in a family its route's
    `signature` *pin* allows (every family when unpinned)."""
    allowed = UNPINNED if pin is None else SCHEMES.get(pin, frozenset())
    kind, standard = family(headers)
    if kind is None:
        return False
    if kind == "v1":
        if route not in warned:
            warned.add(route)
            log.warning("[webhook] Route '%s' sent legacy body-only HMAC, which is rejected because it is replayable. "
                        "Add an 'X-Webhook-Timestamp' header and switch to 'X-Webhook-Signature-V2' (HMAC-SHA256 of "
                        "'<timestamp>.<body>').", route)
        return False
    if kind not in allowed:
        log.warning("[webhook] Route '%s' is pinned to signature '%s'; rejecting a %s signature", route, pin, kind)
        return False
    if kind == "standard":
        return _standard(body, secret, *standard, clock=clock)
    if kind == "linear":
        return matches(headers.get("linear-signature", ""), _hex(secret, body))
    if kind == "github":
        return matches(headers.get("x-hub-signature-256", ""), "sha256=" + _hex(secret, body))
    if kind == "gitlab":
        return matches(headers.get("x-gitlab-token", ""), secret)
    stamp = headers.get("x-webhook-timestamp", "")
    if not stamp:
        log.warning("[webhook] Route '%s' sent X-Webhook-Signature-V2 with no X-Webhook-Timestamp — rejecting rather "
                    "than falling back to legacy V1", route)
        return False
    if not fresh(stamp, clock):
        log.warning("[webhook] Route '%s' generic HMAC V2 timestamp outside replay window", route)
        return False
    return matches(headers.get("x-webhook-signature-v2", ""), _hex(secret, stamp.encode() + b"." + body))
