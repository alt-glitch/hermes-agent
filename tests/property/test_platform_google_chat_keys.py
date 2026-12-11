"""GD-03 (session-key encoding) and GD-04 (inbound dedupe across redeliveries) for Google Chat.

GD-03: Chat's ids are resource names holding `/` (`spaces/A`, `spaces/A/threads/T`, `users/1`); a
relay may hand over anything. Two messages in different conversations (another space, another group
thread, another sender where a group keys by sender) never resolve to one route (session and label,
through the gateway's route store, `tests/property/routes_world.py`), and two in the same
conversation always do, with ids drawn from an alphabet holding `:`, `%` and `/` (the separators of
`main`'s colon-joined key).

GD-04: Chat publishes a message again (Pub/Sub redelivers it under a new delivery id, or Chat sends it
twice); `main` dropped the repeat with an in-memory cache a restart emptied. Here the repeat reaches the
gateway's durable ledger under the same `(chat, message, edit)` key, whatever its delivery id; a
message without a name (a relay's) is keyed by its Pub/Sub id, which a redelivery keeps. A message the
sink did not admit is counted out of its thread again, so its redelivery reads the same chat.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st
from tests.property.routes_world import conversations

from hermes.gateway import KeyPolicy
from hermes.gateway.platforms.google_chat._inbound import Message, ThreadCounts, translate

IDS = st.text(alphabet="Ab1:%/-_", min_size=1, max_size=8)
CONVERSATION = st.tuples(IDS, st.sampled_from(["DIRECT_MESSAGE", "SPACE"]), st.one_of(st.none(), IDS), IDS)


def _event(space: str, kind: str, thread: str | None, user: str, name: str) -> Message:
    message: dict[str, Any] = {"name": name, "text": "hi",
                               "sender": {"name": f"users/{user}", "email": f"{user}@example.com", "type": "HUMAN"}}
    if thread is not None:
        message["thread"] = {"name": f"spaces/{space}/threads/{thread}"}
    return Message(message, {"name": f"spaces/{space}", "spaceType": kind})


def _counts() -> ThreadCounts:
    return ThreadCounts(Path(tempfile.mkdtemp(prefix="gchat-counts-")) / "google_chat_thread_counts.json")


def _conversation(space: str, kind: str, thread: str | None, user: str, per_user: bool) -> tuple[object, ...]:
    if kind == "DIRECT_MESSAGE":
        return ("dm", space)    # a first message in a DM thread is the DM's main flow
    if thread is not None:
        return ("group", space, "thread", thread)
    return ("group", space, "user", user) if per_user else ("group", space)


@settings(max_examples=300, deadline=None)
@given(CONVERSATION, CONVERSATION, st.booleans())
def test_different_conversations_never_share_a_route(one: tuple[str, str, str | None, str],
                                                     other: tuple[str, str, str | None, str], per_user: bool) -> None:
    policy = KeyPolicy(group_per_user=per_user)
    chats = []
    for space, kind, thread, user in (one, other):
        inbound = translate(_event(space, kind, thread, user, "spaces/x/messages/1"), _counts(), 0.0, "1").inbound
        chats.append((inbound.chat, inbound.sender))
    (label, session), (label2, session2) = conversations(chats, policy)
    same = _conversation(*one, per_user) == _conversation(*other, per_user)
    assert (session == session2) == same and (label == label2) == same


@settings(max_examples=500, deadline=None)
@given(st.lists(st.tuples(CONVERSATION, st.booleans(), st.booleans()), min_size=1, max_size=12),
       st.lists(st.integers(0, 11), max_size=12))
def test_a_redelivered_message_keeps_its_dedupe_key(sent: list[tuple[tuple[str, str, str | None, str], bool, bool]],
                                                    again: list[int]) -> None:
    counts = _counts()
    first: dict[int, tuple[str, str, int]] = {}
    for index, (conversation, named, admitted) in enumerate(sent):
        event = _event(*conversation, name=f"spaces/{conversation[0]}/messages/{index}" if named else "")
        done = translate(event, counts, 0.0, f"delivery-{index}")
        if not admitted:   # the sink raised: the adapter takes the count back, Pub/Sub redelivers
            if done.counted:
                counts.undo(done.inbound.chat.chat_id, done.counted)
            retry = translate(event, counts, 0.0, f"delivery-{index}").inbound
            assert retry.chat == done.inbound.chat
        first[index] = done.inbound.dedupe_key
        assert list(first.values()).count(done.inbound.dedupe_key) == 1
    for index in again:
        if index in first:
            conversation, named, _ = sent[index]
            event = _event(*conversation, name=f"spaces/{conversation[0]}/messages/{index}" if named else "")
            delivery = f"republished-{index}" if named else f"delivery-{index}"   # Pub/Sub keeps its own id
            assert translate(event, counts, 0.0, delivery).inbound.dedupe_key == first[index]
