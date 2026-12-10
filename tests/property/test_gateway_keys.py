"""GD-03 (the session key is a lossy colon-join) over `hermes.gateway.keys.session_key`.

Invariant: two conversations that differ in any part the key isolates on (platform, chat type,
workspace, chat, thread, participant, profile) never share a key, whatever characters the ids
hold. The one collision the stored format forces (a shared group thread `t` against a per-user
session of a sender whose id is `t`, see `keys.py`) is excluded by drawing thread and user ids from
disjoint alphabets, as every served platform does.

Baseline counterexample (`notes/bugclasses/gateway-delivery.md` GD-03): `main` keys a Matrix room
`!abc:example.org` with sender `@u:example.org` as `agent:main:matrix:group:!abc:example.org:@u:example.org`,
which is also the key of chat `!abc`, thread `example.org`, sender `@u:example.org` under
`thread_sessions_per_user`; the `@example` reproduces it.

Byte compatibility with `main` for ids without `:` is checked against `main` itself in
`tests/differential/test_gateway_keys_vs_main.py`.
"""
from __future__ import annotations

from hypothesis import example, given
from hypothesis import strategies as st

from hermes.gateway import ChatRef, ChatType, KeyPolicy, Sender, session_key

IDS = st.text(alphabet="ab:%!@.-_1", min_size=1, max_size=6)
THREADS = st.text(alphabet="xyz:%7", min_size=1, max_size=4)  # disjoint from user ids, as on every platform

chats = st.builds(
    ChatRef,
    platform=st.sampled_from(["telegram", "slack", "matrix", "discord"]),
    chat_id=st.one_of(st.just(""), IDS),
    chat_type=st.sampled_from(list(ChatType)),
    thread_id=st.one_of(st.none(), THREADS),
    scope_id=st.one_of(st.none(), IDS),
    prospective_thread_id=st.one_of(st.none(), THREADS),
    shared=st.booleans(),
)
senders = st.builds(Sender, id=st.one_of(st.none(), IDS), id_alt=st.one_of(st.none(), IDS))
policies = st.builds(KeyPolicy, group_per_user=st.booleans(), thread_per_user=st.booleans())
profiles = st.sampled_from(["default", "main", "work"])


def _identity(chat: ChatRef, sender: Sender, policy: KeyPolicy, profile: str) -> tuple[object, ...]:
    """What the key must distinguish: the parts it keys on, after the same isolation rules."""
    from hermes.gateway.keys import SCOPED, isolates_sender

    thread = chat.thread_id or (None if chat.is_dm else chat.prospective_thread_id)
    slot = "thread" if thread and not chat.thread_id else chat.chat_type.value
    participant = (sender.id_alt or sender.id) if isolates_sender(chat, policy) else None
    scope = chat.scope_id if chat.platform in SCOPED else None
    namespace = "main" if profile == "default" else profile
    return (namespace, chat.platform, slot, scope or None, chat.chat_id or None, thread, participant)


@given(chats, senders, policies, profiles, chats, senders, policies, profiles)
@example(ChatRef("matrix", "!abc:example.org", ChatType.GROUP), Sender("@u:example.org"), KeyPolicy(), "default",
         ChatRef("matrix", "!abc", ChatType.GROUP, thread_id="example.org"), Sender("@u:example.org"),
         KeyPolicy(thread_per_user=True), "default")
def test_distinct_conversations_get_distinct_keys(c1, s1, p1, f1, c2, s2, p2, f2) -> None:
    if _identity(c1, s1, p1, f1) != _identity(c2, s2, p2, f2):
        assert session_key(c1, s1, p1, f1) != session_key(c2, s2, p2, f2)


@given(chats, senders, policies, profiles)
def test_every_id_is_one_part(chat, sender, policy, profile) -> None:
    """No id contributes a `:` of its own, so the parts of a key are the parts it was built from."""
    key = session_key(chat, sender, policy, profile)
    present = [part for part in _identity(chat, sender, policy, profile)[3:] if part]
    assert len(key.split(":")) == 4 + len(present)
