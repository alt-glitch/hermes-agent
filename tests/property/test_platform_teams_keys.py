"""GD-03 (session-key encoding) for Microsoft Teams: every Teams conversation id holds `:` (`a:1...`,
`19:...@thread.v2`, a channel thread's `19:...@thread.tacv2;messageid=...`), the case `main`'s
colon-joined key could not tell apart. Two activities from different conversations, conversation
kinds or (in a per-user group) senders never share a session key; the same conversation and sender
always do. Driven through the adapter's translation (`_inbound.message`) and the gateway's route
store (`Router.route` on a real `state.db`, `tests/property/routes_world.py`), with ids drawn from an
alphabet holding `:`, `;`, `@`, `%` and `=`; labels stay `main`'s raw join for the first chat to ask.
Broken variant (origin check skipped): `_refs/tmp/gateway/broken/run3/gd03-origin-skipped.txt`.
"""
from __future__ import annotations

from hypothesis import example, given, settings
from hypothesis import strategies as st
from tests.property.routes_world import conversations

from hermes.gateway import KeyPolicy
from hermes.gateway.platforms.teams._inbound import Reading, message

IDS = st.text(alphabet="19a:;@%=.xt", min_size=1, max_size=12)
KINDS = st.sampled_from(["personal", "groupChat", "channel"])
READING = Reading("app")


def _chat(conversation: str, kind: str, user: str):
    inbound = message({"type": "message", "id": "1", "text": "hi", "from": {"id": f"29:{user}", "aadObjectId": user},
                       "conversation": {"id": conversation, "conversationType": kind}}, READING)
    assert inbound is not None
    return inbound.chat, inbound.sender


@settings(max_examples=300, deadline=None)
@example(("a", "groupChat"), ("a:x", "groupChat"), "x:y", "y", True)   # main: both `agent:main:teams:group:a:x:y`
@given(st.tuples(IDS, KINDS), st.tuples(IDS, KINDS), IDS, IDS, st.booleans())
def test_different_chats_or_senders_never_share_a_conversation(one: tuple[str, str], other: tuple[str, str], user: str,
                                                       user2: str, per_user: bool) -> None:
    policy = KeyPolicy(group_per_user=per_user)
    isolated = per_user and one[1] != "personal"
    same = one == other and (user == user2 or not isolated)
    (label, session), (label2, session2) = conversations([_chat(*one, user), _chat(*other, user2)], policy)
    assert (session == session2) == same and (label == label2) == same
