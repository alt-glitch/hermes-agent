"""GD-03 (the session key is a lossy colon-join) over resolved routes: `Router.route` on a real
`state.db`.

Invariants: (1) two chats share a conversation, and a label, exactly when they differ in no part
the conversation is told apart by (platform, chat type, workspace, chat, thread, participant), whatever
characters the ids hold; (2) the first chat to ask for a label gets `main`'s raw join unchanged, so
only a true newcomer ever gets another; (3) a route `main` stored is found under its label, with
nothing written, by the chat that made it, in any order and next to colliding chats.

Baseline counterexample (`notes/bugclasses/gateway-delivery.md` GD-03): `main` keys a Matrix room
`!abc:example.org` with sender `@u:example.org` as `agent:main:matrix:group:!abc:example.org:@u:example.org`,
which is also the key of chat `!abc`, thread `example.org`, sender `@u:example.org` under
`thread_sessions_per_user`; the first `@example` reproduces it. The second is a collision with no `:`
at all: a shared thread `t` against a per-user session of a sender named `t`.

Broken variant (the origin check skipped, `_routing._same` always true) fails (1):
`_refs/tmp/gateway/broken/run3/gd03-origin-skipped.txt`. Byte compatibility of the label with
`main`'s `build_session_key` is checked against `main` itself in
`tests/differential/test_gateway_keys_vs_main.py`.
"""

from hypothesis import example, given, settings
from hypothesis import strategies as st
from tests.property.routes_world import assert_told_apart, conversations, router, store_as_main

from hermes.gateway import ChatRef, ChatType, KeyPolicy, Sender, session_key
from hermes.gateway.inbound.routing import Router

IDS = st.text(alphabet="ab:%!@.#t", min_size=1, max_size=5)
THREADS = st.text(alphabet="t:a.", min_size=1, max_size=4)   # overlaps user ids on purpose

chats = st.builds(
    ChatRef,
    platform=st.sampled_from(["telegram", "slack", "matrix"]),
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
pairs = st.lists(st.tuples(chats, senders), min_size=2, max_size=6)


def identity(chat: ChatRef, sender: Sender, policy: KeyPolicy) -> tuple[object, ...]:
    """What a conversation is told apart by, written from `main`'s rules (gateway/session.py
    `build_session_key`) independently of `keys.Address`."""
    dm = chat.chat_type is ChatType.DM
    thread = chat.thread_id or (None if dm else chat.prospective_thread_id)
    slot = "thread" if thread and not chat.thread_id else chat.chat_type.value
    isolate = not chat.chat_id if dm else (
        policy.group_per_user and not (thread and not policy.thread_per_user) and not chat.shared)
    participant = (sender.id_alt or sender.id) if isolate else None
    scope = chat.scope_id if chat.platform == "slack" else None
    return (chat.platform, slot, scope or None, chat.chat_id or None, thread, participant or None)


MATRIX_PAIR = [(ChatRef("matrix", "!abc:example.org", ChatType.GROUP), Sender("@u:example.org")),
               (ChatRef("matrix", "!abc", ChatType.GROUP, thread_id="example.org"), Sender("@u:example.org"))]
THREAD_PAIR = [(ChatRef("telegram", "-100", ChatType.GROUP, thread_id="t", shared=True), Sender("u")),
               (ChatRef("telegram", "-100", ChatType.GROUP), Sender("t"))]


@settings(max_examples=150, deadline=None)
@given(pairs, policies, profiles)
@example(MATRIX_PAIR, KeyPolicy(thread_per_user=True), "default")
@example(THREAD_PAIR, KeyPolicy(), "default")
def test_distinct_conversations_resolve_apart(chat_list, policy, profile) -> None:
    resolved = conversations(chat_list, policy, profile)
    assert_told_apart([identity(c, s, policy) for c, s in chat_list], resolved)
    claimed: set[str] = set()
    for (chat, sender), (label, _session) in zip(chat_list, resolved, strict=True):
        raw = session_key(chat, sender, policy, profile)
        if raw not in claimed:
            assert label == raw   # the first chat to ask keeps `main`'s label
        claimed.add(raw)
        assert label == raw or label.startswith(raw + "#")


@settings(max_examples=100, deadline=None)
@given(pairs, policies, st.randoms(use_true_random=False))
@example(MATRIX_PAIR, KeyPolicy(thread_per_user=True), None)
def test_routes_main_stored_keep_their_label(chat_list, policy, rng) -> None:
    with router(policy) as routes:
        owners: dict[str, tuple[ChatRef, Sender]] = {}
        stored: dict[str, str] = {}
        for chat, sender in chat_list:
            key = session_key(chat, sender, policy, "default")
            if key not in owners:
                owners[key] = (chat, sender)
                stored[key] = store_as_main(routes, chat, sender)[1]
        before = routes.routes.scope(routes.scope)
        order = list(owners.items())
        if rng is not None:
            rng.shuffle(order)
        for key, (chat, sender) in order:
            route = routes.route(chat, sender, "2")
            assert (route.key, route.session, route.created) == (key, stored[key], False)
        assert routes.routes.scope(routes.scope) == before
        for chat, sender in chat_list:   # the newcomers next to them are told apart
            route = routes.route(chat, sender, "3")
            owner = owners[session_key(chat, sender, policy, "default")]
            same = identity(*owner, policy) == identity(chat, sender, policy)
            assert (route.session == stored[session_key(chat, sender, policy, "default")]) == same


def test_a_slack_route_from_before_keys_carried_the_workspace_is_adopted_once() -> None:
    """`main`'s `_adopt_legacy_slack_entry`: a route keyed without the team moves to the scoped key
    when its origin names the same team (or none, for a DM); a team-less channel route is not
    taken, and a second workspace cannot take a route the first already moved."""
    policy = KeyPolicy()
    with router(policy) as routes:
        dm = ChatRef("slack", "D1", ChatType.DM)
        legacy_dm, session_dm = store_as_main(routes, dm, Sender("U1"))       # team-less: `main` before scoping
        channel = ChatRef("slack", "C1", ChatType.GROUP, thread_id="17.1")
        legacy_ch, session_ch = store_as_main(routes, channel, Sender("U1"))
        first = routes.route(ChatRef("slack", "D1", ChatType.DM, scope_id="T1"), Sender("U1"), "2")
        assert (first.key, first.session, first.created) == ("agent:main:slack:dm:T1:D1", session_dm, False)
        assert routes.routes.get(routes.scope, legacy_dm) is None              # moved, not copied
        other = routes.route(ChatRef("slack", "D1", ChatType.DM, scope_id="T2"), Sender("U1"), "3")
        assert other.created and other.session != session_dm
        scoped = routes.route(ChatRef("slack", "C1", ChatType.GROUP, thread_id="17.1", scope_id="T1"), Sender("U1"),
                              "4")
        assert scoped.created and scoped.session != session_ch                 # a team-less channel stays put
        assert routes.routes.get(routes.scope, legacy_ch) is not None


def test_slack_migration_checks_the_participant_and_thread_before_moving() -> None:
    """A sender-only DM and a threaded DM can have the very same pre-workspace key."""
    with router(KeyPolicy()) as routes:
        dm = ChatRef("slack", "", ChatType.DM)
        old, session = store_as_main(routes, dm, Sender(None, id_alt="t"))
        thread = ChatRef("slack", "", ChatType.DM, thread_id="t", scope_id="T1")
        other = routes.route(thread, Sender(None), "2")
        assert other.session != session
        assert routes.routes.get(routes.scope, old)["session_id"] == session
        owner = routes.route(ChatRef("slack", "", ChatType.DM, scope_id="T1"), Sender(None, id_alt="t"), "3")
        assert owner.session == session and owner.key != other.key


def test_a_live_slack_dm_is_not_a_legacy_route() -> None:
    with router(KeyPolicy()) as routes:
        dm = ChatRef("slack", "D1", ChatType.DM)
        sender = Sender("U1")
        first = routes.route(dm, sender, "1")
        scoped = routes.route(ChatRef("slack", "D1", ChatType.DM, scope_id="T"), sender, "2")
        assert scoped.session != first.session
        assert routes.routes.get(routes.scope, first.key)["session_id"] == first.session


def test_a_thread_probe_does_not_claim_an_unused_label() -> None:
    with router(KeyPolicy()) as routes:
        thread, group = THREAD_PAIR
        assert not routes.exists(*thread)
        user = routes.route(*group, "1")
        assert not routes.exists(*thread)
        assert routes.route(*thread, "2").session != user.session


def test_a_raw_id_cannot_take_a_collision_suffix() -> None:
    with router(KeyPolicy()) as routes:
        thread, group = THREAD_PAIR
        first = routes.route(*thread, "1")
        other = routes.route(*group, "2")
        assert other.key == first.key + "#2"
        literal = routes.route(group[0], Sender("t#2"), "3")
        assert literal.session not in {first.session, other.session}
        restarted = Router(routes.routes, routes.scope, routes.profile, routes.policy)
        assert restarted.route(group[0], Sender("t#2"), "4").session == literal.session
        assert restarted.route(*group, "5").session == other.session
        assert restarted.route(*thread, "6").session == first.session
