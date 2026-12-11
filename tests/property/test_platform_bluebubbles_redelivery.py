"""GD-04 (a redelivered event maps to the same message id) over BlueBubbles' webhook reading
(`platforms/bluebubbles/_inbound`) feeding the gateway's durable inbound ledger.

BlueBubbles posts a message as `new-message` and posts it again as `updated-message` whenever its
state changes (delivered, read, edited), in whatever payload shape its version uses; after a gateway
restart nothing in memory remembers the first post. Invariant: however a message is posted again
(another event type, another shape, after a restart), it is admitted once, under its guid; a record
that names no guid gets the same id each time it is posted; the account's own messages and tapbacks
are never admitted.

Broken variant evidence: `_refs/tmp/platforms/broken/bluebubbles-GD-04.txt` (a guid-less record's id
taken from the arrival time).
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway import ReplyTarget
from hermes.gateway.inbound.ledger import Ledger
from hermes.gateway.platforms.bluebubbles.inbound import Gate, translate

RECORD = st.fixed_dictionaries({
    "guid": st.one_of(st.none(), st.from_regex(r"[A-F0-9]{8}-[A-F0-9]{4}", fullmatch=True)),
    "text": st.sampled_from(["hi", "what's on today?", "ok"]),
    "chat": st.sampled_from(["iMessage;-;+15550001111", "iMessage;+;chat777"]),
    "kind": st.sampled_from(["message", "message", "own", "tapback"]),
    "at": st.integers(1_700_000_000_000, 1_800_000_000_000),
})


def _record(spec: dict[str, Any]) -> dict[str, Any]:
    record: dict[str, Any] = {"text": spec["text"], "handle": {"address": "+15550001111"},
                              "chats": [{"guid": spec["chat"]}], "dateCreated": spec["at"]}
    if spec["guid"]:
        record["guid"] = spec["guid"]
    if spec["kind"] == "own":
        record["isFromMe"] = True
    if spec["kind"] == "tapback":
        record["associatedMessageType"] = 2001
    return record


def _payload(record: dict[str, Any], shape: int, event: str) -> dict[str, Any]:
    # A flat payload is left out: there `main` reads the payload's `guid` as the chat's (kept, and
    # compared in the differential test), so a flat post is another chat by design.
    shapes = [{"type": event, "data": record}, {"type": event, "data": [record]}, {"type": event, "message": record}]
    return shapes[shape]


def _admitted(ledger: Ledger, payload: dict[str, Any]) -> bool:
    inbound = translate(payload, Gate()).inbound
    return inbound is not None and ledger.admit("bluebubbles", "http://bb", inbound, ReplyTarget(inbound.chat),
                                                keep=False) is not None


@settings(max_examples=200, deadline=None)
@given(st.lists(RECORD, min_size=1, max_size=6, unique_by=lambda r: (r["guid"], r["at"], r["text"])),
       st.lists(st.integers(0, 2), min_size=2, max_size=2))
@example([{"guid": None, "text": "hi", "chat": "iMessage;-;+15550001111", "kind": "message",
           "at": 1_760_000_000_000}], [0, 2])
def test_each_message_is_admitted_once(specs: list[dict[str, Any]], shapes: list[int]) -> None:
    unique = {(s["guid"] or (s["at"], s["text"], s["chat"])): s for s in specs}
    ledger = Ledger(Path(tempfile.mkdtemp(prefix="bb-ledger-")) / "ledger.db")
    first = [_admitted(ledger, _payload(_record(s), shapes[0], "new-message")) for s in unique.values()]
    assert first == [s["kind"] == "message" for s in unique.values()]
    again = [_admitted(ledger, _payload(_record(s), shapes[1], "updated-message")) for s in unique.values()]
    assert not any(again)
