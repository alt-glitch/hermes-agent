"""GD-04 (a redelivered event maps to the same message id) and GD-03 (ids holding `:` or `%` keep
conversations apart) over Signal's envelope reading (`platforms/signal/_inbound.translate`) feeding
the gateway's durable inbound ledger and its route store.

signal-cli streams an envelope once, but a stream re-opened after a drop, or a daemon restarted
before it marked the envelope received, sends it again, and after a gateway restart nothing in memory
remembers it (`main` kept no Signal message ids at all). Invariants: an envelope seen again, by the
same process or a fresh one, is admitted once; an edit of a message is admitted as its own event; two
messages with different timestamps are never one. Group ids are base64 (`/`, `+`, `=`) and phone
numbers or service ids name people; whatever they hold (here also `:` and `%`), two different groups
or two different members of one group never resolve to one route (session and label,
`tests/property/routes_world.py`; broken variant: `_refs/tmp/gateway/broken/run3/gd03-origin-skipped.txt`).

Broken variant evidence: `_refs/tmp/platforms/broken/signal-GD-04.txt` (the message id taken from the
local arrival time).
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st
from tests.property.routes_world import assert_told_apart, conversations

from hermes.gateway import KeyPolicy, ReplyTarget
from hermes.gateway.inbound.ledger import Ledger
from hermes.gateway.platforms.signal.inbound import Memory, Policy, translate

ACCOUNT = "+15559990000"
POLICY = Policy(ACCOUNT, frozenset({"*"}), False)
STAMP = st.integers(1_700_000_000_000, 1_800_000_000_000)
SENDER = st.sampled_from([("+15550001111", "8f7e6d5c-0000-4000-8000-000000000001"), ("+15550002222", None),
                          (None, "8f7e6d5c-0000-4000-8000-000000000003")])
ENVELOPE = st.fixed_dictionaries({
    "stamp": STAMP, "sender": SENDER, "group": st.sampled_from([None, "grp/A+b9z==", "x:y%z=="]),
    "kind": st.sampled_from(["data", "data", "edit", "receipt", "empty"]),
})


def _envelope(spec: dict[str, Any]) -> dict[str, Any]:
    number, service = spec["sender"]
    data: dict[str, Any] = {"timestamp": spec["stamp"], "message": "" if spec["kind"] == "empty" else "hello"}
    if spec["group"]:
        data["groupInfo"] = {"groupId": spec["group"]}
    envelope: dict[str, Any] = {"timestamp": spec["stamp"], "sourceNumber": number, "sourceUuid": service}
    if spec["kind"] == "edit":
        return envelope | {"editMessage": {"targetSentTimestamp": spec["stamp"] - 7, "dataMessage": data}}
    if spec["kind"] == "receipt":
        return envelope | {"receiptMessage": {"isDelivery": True, "timestamps": [spec["stamp"]]}}
    return envelope | {"dataMessage": data}


def _admit(ledger: Ledger, memory: Memory, envelope: dict[str, Any]) -> bool:
    inbound = translate({"envelope": envelope}, POLICY, memory)
    return inbound is not None and ledger.admit("signal", ACCOUNT, inbound, ReplyTarget(inbound.chat),
                                                keep=False) is not None


@settings(max_examples=200, deadline=None)
@given(st.lists(ENVELOPE, min_size=1, max_size=8, unique_by=lambda e: (e["stamp"], e["kind"] == "edit")))
@example([{"stamp": 1_760_000_000_000, "sender": ("+15550001111", None), "group": None, "kind": "data"},
          {"stamp": 1_760_000_000_007, "sender": ("+15550001111", None), "group": None, "kind": "edit"}])
def test_an_envelope_seen_again_is_admitted_once(specs: list[dict[str, Any]]) -> None:
    ledger = Ledger(Path(tempfile.mkdtemp(prefix="signal-ledger-")) / "ledger.db")
    envelopes = [_envelope(s) for s in specs]
    first = [_admit(ledger, Memory(), e) for e in envelopes]
    assert first == [s["kind"] in ("data", "edit") for s in specs]
    assert not any(_admit(ledger, Memory(), e) for e in reversed(envelopes))   # after a restart, any order


IDS = st.text(st.sampled_from("ab09/+=:%"), min_size=1, max_size=6)


@settings(max_examples=300, deadline=None)
@given(IDS, IDS, st.sampled_from(["+15550001111", "a:b", "a%3Ab"]), st.sampled_from(["+15550002222", "a%b", "a:b"]),
       st.booleans())
@example("a:b", "a%3Ab", "+15550001111", "+15550002222", True)
def test_different_groups_and_members_never_share_a_route(one: str, two: str, alice: str, bob: str,
                                                           per_user: bool) -> None:
    chats, places = [], []
    for group in sorted({one, two}):
        for person in sorted({alice, bob}):
            envelope = {"timestamp": 1, "sourceNumber": person,
                        "dataMessage": {"timestamp": 1, "message": "hi", "groupInfo": {"groupId": group}}}
            inbound = translate({"envelope": envelope}, POLICY, Memory())
            assert inbound is not None
            chats.append((inbound.chat, inbound.sender))
            places.append((group, person if per_user else ""))
    assert_told_apart(places, conversations(chats, KeyPolicy(group_per_user=per_user)))
