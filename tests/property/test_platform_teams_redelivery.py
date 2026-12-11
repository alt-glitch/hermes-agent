"""GD-04 (inbound dedupe across redeliveries and restarts) for Microsoft Teams: an activity the Bot
Framework posts again (our 200 was lost, the gateway restarted) reaches the gateway's ledger under the
same key and chat; two different messages never share a key.

`main` dropped repeats with an in-memory `MessageDeduplicator` keyed by the activity id, which a
restart emptied, and never deduplicated an activity without an id. The rewrite keys by the activity
id, which the durable ledger keeps, and gives an id-less activity an id from what it says. The
translation (`_inbound.message`) is driven with generated activities: read once, then again as a
redelivery whose transport fields (service URL, local timing) differ, both must agree.
"""
from __future__ import annotations

from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from hermes.gateway.platforms.teams._inbound import Reading, message

APP = "00000000-0000-4000-8000-00000000b075"
READING = Reading(APP, require_mention=True, ours=lambda i: i == "1700000000009")


@st.composite
def activities(draw: st.DrawFn) -> dict[str, Any]:
    activity: dict[str, Any] = {
        "type": draw(st.sampled_from(["message", "message", "conversationUpdate", "messageReaction"])),
        "timestamp": draw(st.sampled_from(["2026-12-11T10:00:00.000Z", "2026-12-11T10:00:01.5Z", "junk", None])),
        "from": {"id": draw(st.sampled_from(["29:u1", "29:u2", f"28:{APP}", APP])),
                 "aadObjectId": draw(st.sampled_from(["aad-1", "aad-2", None]))},
        "conversation": {"id": draw(st.sampled_from(["a:1dm", "19:g@thread.v2", "19:c@thread.tacv2;messageid=5"])),
                         "conversationType": draw(st.sampled_from(["personal", "groupChat", "channel", None]))},
        "recipient": {"id": f"28:{APP}"},
        "text": draw(st.sampled_from(["hi", "<at>Hermes</at> hi", "", "/new"])),
        "replyToId": draw(st.sampled_from([None, "1700000000009", "1700000000001"])),
    }
    if draw(st.booleans()):
        activity["id"] = draw(st.sampled_from(["1700000000100", "1700000000101", "f:abc", "1:xyz"]))
    return activity


@settings(max_examples=1500, deadline=None)
@given(activities())
def test_a_redelivered_activity_has_the_same_key_and_chat(activity: dict[str, Any]) -> None:
    first = message(activity, READING, "tenant")
    again = message(activity | {"serviceUrl": "https://smba.trafficmanager.net/emea/"}, READING, "tenant")
    assert (first is None) == (again is None)
    if first is not None and again is not None:
        assert first.dedupe_key == again.dedupe_key and first.chat == again.chat and first.text == again.text


@settings(max_examples=1500, deadline=None)
@given(activities(), activities())
def test_two_different_messages_never_share_a_key(one: dict[str, Any], other: dict[str, Any]) -> None:
    a, b = message(one, READING), message(other, READING)
    if a is None or b is None or a.dedupe_key != b.dedupe_key:
        return
    if "id" in one and "id" in other:
        return   # the same id in the same conversation is the same message: Teams' own guarantee
    assert "id" not in one and "id" not in other
    said = [(m["from"]["id"], m.get("timestamp"), m.get("text"), m.get("attachments")) for m in (one, other)]
    assert said[0] == said[1]
