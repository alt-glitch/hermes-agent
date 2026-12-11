"""GD-04 (a redelivered event maps to the same message id) over the WhatsApp Cloud adapter's webhook
parsing (`platforms/whatsapp_cloud/_inbound`) feeding the gateway's durable inbound ledger.

Meta retries a webhook it got no 200 for, for days, and after a gateway restart nothing in memory
remembers the first delivery (`main` deduped wamids in a 5000-entry in-memory cache, so a retry after
a restart was answered again). Invariant: however Meta batches the retries (one message per POST or
several, in another order), each message is admitted by the ledger once, under its `wamid`; messages
for another phone number id, status receipts and contentless envelopes are never admitted.

Broken variant evidence: `_refs/tmp/platforms/broken/whatsapp_cloud-GD04.txt` (a message id that is not
the wamid alone).
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway import ReplyTarget
from hermes.gateway.inbound.ledger import Ledger
from hermes.gateway.platforms.whatsapp_cloud.inbound import Gate, messages, translate

PHONE_ID = "106540352242922"
GATE = Gate(dm_policy="pairing")
MESSAGE = st.fixed_dictionaries({
    "from": st.sampled_from(["15551234567", "4915112345678", "US.13491208655302741918"]),
    "id": st.from_regex(r"wamid\.[A-Za-z0-9]{6,12}", fullmatch=True),
    "timestamp": st.integers(1_700_000_000, 1_800_000_000).map(str),
    "type": st.sampled_from(["text", "text", "image", "reaction", "system", "interactive"]),
})


def _shaped(message: dict[str, Any]) -> dict[str, Any]:
    kind = message["type"]
    body: dict[str, Any] = {"text": {"body": "hi"}, "image": {"id": "1234", "mime_type": "image/jpeg"},
                            "reaction": {"message_id": "wamid.x", "emoji": "👍"}, "system": {"body": "changed"},
                            "interactive": {"type": "button_reply",
                                            "button_reply": {"id": "b:1", "title": "Yes"}}}[kind]
    return message | {kind: body}


def _payload(batch: list[dict[str, Any]], phone_id: str = PHONE_ID) -> dict[str, Any]:
    value = {"metadata": {"display_phone_number": "15550001111", "phone_number_id": phone_id},
             "contacts": [{"wa_id": m["from"], "profile": {"name": "A"}} for m in batch], "messages": batch,
             "statuses": [{"id": "wamid.s", "status": "read"}]}
    return {"object": "whatsapp_business_account", "entry": [{"id": "waba", "changes": [{"field": "messages",
                                                                                          "value": value}]}]}


def _admitted(ledger: Ledger, payload: dict[str, Any]) -> list[str]:
    taken = []
    for message, names, metadata in messages(payload, PHONE_ID, ""):
        inbound = translate(message, names, metadata, GATE)
        if inbound is not None and ledger.admit("whatsapp_cloud", PHONE_ID, inbound, ReplyTarget(inbound.chat),
                                                keep=False) is not None:
            taken.append(inbound.message_id)
    return taken


@settings(max_examples=200, deadline=None)
@given(st.lists(MESSAGE, min_size=1, max_size=8, unique_by=lambda m: m["id"]), st.randoms(use_true_random=False),
       st.integers(1, 4))
@example([{"from": "15551234567", "id": "wamid.ABCDEF", "timestamp": "1760000000", "type": "text"}], None, 1)
def test_each_message_is_admitted_once_however_meta_retries(batch: list[dict[str, Any]], rng: Any,
                                                            size: int) -> None:
    shaped = [_shaped(m) for m in batch]
    ledger = Ledger(Path(tempfile.mkdtemp(prefix="wac-ledger-")) / "ledger.db")
    wanted = [m["id"] for m in shaped if m["type"] in ("text", "image", "interactive")]
    assert _admitted(ledger, _payload(shaped, phone_id="999")) == []
    assert _admitted(ledger, _payload(shaped)) == wanted
    retried = list(shaped)
    if rng is not None:
        rng.shuffle(retried)
    for start in range(0, len(retried), size):   # the retry, in other batches and another order
        assert _admitted(ledger, _payload(retried[start:start + size])) == []
