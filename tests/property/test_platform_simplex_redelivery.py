"""GD-04 (inbound dedupe across reconnects and restarts) and GD-15 (where a reply goes) for SimpleX.

GD-04: a chat item the daemon sends again (after a reconnect, or read by a restarted gateway) reaches
the gateway's durable ledger under the same key and the same chat. `main` kept no message id at all for
SimpleX (`plugins/platforms/simplex/adapter.py:628`); the rewrite keys by the item's `meta.itemId`.
GD-15: the `/_send` a reply to an item makes addresses that item's own conversation (`@<contactId>` for a
contact, `#<groupId>` for a group), never a contact that happens to share a group's number.

The translation (`translate`) is driven directly with generated items: a pure function of the item and
the policy is what makes a restart agree with the process before it.
"""
from __future__ import annotations

from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway.platforms.simplex import Policy, send_command, translate

NUMBERS = st.integers(0, 10**6)


@st.composite
def items(draw: st.DrawFn) -> dict[str, Any]:
    if draw(st.booleans()):
        info: dict[str, Any] = {"type": "direct", "contact": {"contactId": draw(NUMBERS), "localDisplayName": "a"}}
        direction: dict[str, Any] = {"type": draw(st.sampled_from(["directRcv", "directSnd"]))}
    else:
        info = {"type": "group", "groupInfo": {"groupId": draw(NUMBERS)}}
        direction = {"type": draw(st.sampled_from(["groupRcv", "groupSnd"])),
                     "groupMember": {"memberId": draw(st.sampled_from(["", "m1", "a/b+c==", "x:y%z"]))}}
    meta: dict[str, Any] = {"itemTs": draw(st.sampled_from(["2026-12-01T10:00:00Z", "", "garbage"]))}
    data: dict[str, Any] = {
        "chatDir": direction, "meta": meta,
        "content": {"type": draw(st.sampled_from(["rcvMsgContent", "rcvMsgContent", "rcvDeleted"])),
                    "msgContent": {"type": draw(st.sampled_from(["text", "image", "file", "link", "unknown"])),
                                   "text": draw(st.sampled_from(["", "hi", "/new"]))}}}
    if draw(st.booleans()):
        meta["itemId"] = draw(NUMBERS)
    if draw(st.booleans()):
        data["file"] = {"fileId": draw(NUMBERS), "fileName": "f.jpg",
                        "fileStatus": {"type": draw(st.sampled_from(["rcvInvitation", "rcvComplete"]))},
                        "fileSource": {"filePath": draw(st.sampled_from(["", "f.jpg", "/abs/f.jpg"]))}}
    return {"chatInfo": info, "chatItem": data}


POLICIES = st.builds(Policy, st.sampled_from([frozenset(), frozenset({"*"}), frozenset({"0", "12"})]),
                     st.sampled_from(["", "/srv/files"]))


@settings(max_examples=1500, deadline=None)
@given(items(), POLICIES)
def test_an_item_read_again_has_the_same_key_and_chat(item: dict[str, Any], policy: Policy) -> None:
    first, again = translate(item, policy), translate(item, policy)
    assert (first is None) == (again is None)
    if first is not None and again is not None:
        assert first.dedupe_key == again.dedupe_key and first.chat == again.chat and first.media == again.media


@settings(max_examples=800, deadline=None)
@given(items(), POLICIES)
@example({"chatInfo": {"type": "group", "groupInfo": {"groupId": 12}},
          "chatItem": {"chatDir": {"type": "groupRcv", "groupMember": {"memberId": "m1"}}, "meta": {"itemId": 1},
                       "content": {"type": "rcvMsgContent", "msgContent": {"type": "text", "text": "hi"}}}},
         Policy(frozenset({"*"})))
def test_a_reply_goes_to_the_items_own_conversation(item: dict[str, Any], policy: Policy) -> None:
    inbound = translate(item, policy)
    if inbound is None:
        return
    target = send_command(inbound.chat.chat_id, []).split(" ")[1]
    info = item["chatInfo"]
    expected = (f"@{info['contact']['contactId']}" if info["type"] == "direct"
                else f"#{info['groupInfo']['groupId']}")
    assert target == expected
