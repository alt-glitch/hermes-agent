"""GD-04 (a redelivered event is one turn) and GD-05 (only provider-supplied fields form an inbound's
identity) for generic webhooks: a provider retries a delivery it got no answer for, minutes later, with a
fresh signature timestamp and its headers in another order. Every retry must reach the gateway's ledger
as the same inbound (chat, message id, text and timestamp), and two deliveries with different ids must
never share a chat or a message id.

`main` set the event's timestamp to the epoch so a retry's digest matched the original (its admission
refused a digest mismatch as a conflict, GD-05); the rewrite does the same, and its ledger keys by
(chat, delivery id). Driven through the adapter's HTTP handler (`WebhookAdapter._handle`) with
requests signed in every scheme a route accepts.

Broken variant evidence: `_refs/tmp/platforms/broken/webhook-GD-04.txt` (the arrival time as `at`).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import tempfile
import time
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from hermes.core.home import Home
from hermes.gateway.listener.server import Request
from hermes.gateway.config import PlatformSettings
from hermes.gateway.platforms.webhook import create
from hermes.gateway.types import Inbound

SECRET = "s3cret"
PAYLOADS = st.fixed_dictionaries({"number": st.integers(1, 99), "title": st.text(max_size=12),
                                  "event_type": st.sampled_from(["push", "alert"])})
IDS = st.text(alphabet="abc:%/-_.0123456789", min_size=1, max_size=16)


def _request(payload: dict[str, Any], delivery: str, stamp: int, header: str, flip: bool) -> Request:
    body = json.dumps(payload).encode()
    mac = hmac.new(SECRET.encode(), str(stamp).encode() + b"." + body, hashlib.sha256).hexdigest()
    headers = [("x-webhook-signature-v2", mac), ("x-webhook-timestamp", str(stamp)), (header, delivery)]
    return Request("POST", "/webhooks/alerts", {}, dict(reversed(headers) if flip else headers), body, "127.0.0.1")


def _admitted(requests: list[Request]) -> list[Inbound]:
    with tempfile.TemporaryDirectory() as root:
        adapter = create(PlatformSettings("webhook", extra={"routes": {"alerts": {
            "secret": SECRET, "signature": "generic", "prompt": "#{number} {title}"}}}), Home.at(root))
        seen: list[Inbound] = []

        async def sink(inbound: Inbound) -> None:
            seen.append(inbound)

        async def run() -> None:
            for request in requests:
                answer = await adapter._handle(request, sink)
                assert answer.status == 202, answer.body

        asyncio.run(run())
        return seen


@settings(max_examples=300, deadline=None)
# `svix-id` / `webhook-id` commit a request to the Standard Webhooks scheme, so they are not mixed in here.
@given(PAYLOADS, IDS, st.sampled_from(["x-github-delivery", "x-request-id"]),
       st.integers(0, 280), st.booleans())
def test_a_retry_is_the_same_inbound(payload: dict[str, Any], delivery: str, header: str, later: int,
                                     flip: bool) -> None:
    now = int(time.time())
    first, again = _admitted([_request(payload, delivery, now - later, header, False),
                              _request(payload, delivery, now, header, flip)])
    assert (first.chat, first.message_id, first.text, first.at) == (again.chat, again.message_id, again.text,
                                                                     again.at)
    assert first.dedupe_key == again.dedupe_key


@settings(max_examples=300, deadline=None)
@given(PAYLOADS, IDS, IDS)
def test_two_deliveries_never_share_a_chat(payload: dict[str, Any], one: str, other: str) -> None:
    now = int(time.time())
    a, b = _admitted([_request(payload, one, now, "x-request-id", False),
                      _request(payload, other, now, "x-request-id", False)])
    assert (a.chat.chat_id == b.chat.chat_id) == (one == other)
