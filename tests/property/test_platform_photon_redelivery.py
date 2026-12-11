"""GD-04 (inbound dedupe across reconnects and restarts) for Photon: an event the sidecar streams again
(the gRPC stream is at-least-once, and a reconnect can replay) reaches the gateway's ledger under the
same key and the same chat, whether this process read it before or a restarted one reads it fresh.

`main` dropped repeats with an in-memory `MessageDeduplicator` (48 h, 4,000 ids) that a restart
emptied (`plugins/platforms/photon/adapter.py:72,914`); the rewrite keys by Spectrum's message id,
which the durable ledger keeps, and an event without one by a digest of the event itself.
"""
from __future__ import annotations

import base64
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway.platforms.photon._inbound import Gate, Memory, translate, wake_words

CONTENTS = st.sampled_from([
    {"type": "text", "text": "hi"}, {"type": "text", "text": "hermes, go"},
    {"type": "attachment", "name": "a.jpg", "mimeType": "image/jpeg", "data": base64.b64encode(b"x").decode()},
    {"type": "voice", "mimeType": "audio/x-caf"}, {"type": "richlink", "url": "https://x.example"},
    {"type": "reaction", "emoji": "👍", "targetMessageId": "out-1", "targetDirection": "outbound"},
    {"type": "poll_option", "title": "A", "selected": True}, {"type": "sticker"},
])


@st.composite
def events(draw: st.DrawFn) -> dict[str, Any]:
    group = draw(st.booleans())
    event: dict[str, Any] = {
        "space": {"id": draw(st.sampled_from(["any;-;+15550001111", "any;+;chat1", "space:with%colon"])),
                  "type": "group" if group else "dm"},
        "sender": {"id": draw(st.sampled_from(["+15550001111", None]))}, "content": draw(CONTENTS),
        "timestamp": draw(st.sampled_from(["2026-12-01T10:00:00Z", None]))}
    if draw(st.booleans()):
        event["messageId"] = draw(st.text(min_size=1, max_size=12))
    return event


@settings(max_examples=1500, deadline=None)
@given(events(), st.booleans())
@example({"space": {"id": "any;-;+15550001111", "type": "dm"}, "sender": {"id": None},
          "content": {"type": "text", "text": "hi"}, "timestamp": None}, False)
def test_an_event_read_again_has_the_same_key_and_chat(event: dict[str, Any], mention: bool) -> None:
    gate = Gate(mention, wake_words(None))
    seen = Memory()
    first, again, fresh = translate(event, gate, seen), translate(event, gate, seen), translate(event, gate, Memory())
    assert (first is None) == (again is None) == (fresh is None)
    if first is not None and again is not None and fresh is not None:
        keys = {taken.inbound.dedupe_key for taken in (first, again, fresh)}
        assert len(keys) == 1 and first.inbound.chat == again.inbound.chat == fresh.inbound.chat
