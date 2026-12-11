"""GD-04 (inbound dedupe) and GD-03 (session-key encoding) for Matrix events, over the adapter's
event reader (`platforms/matrix/_inbound.Reader`).

GD-04 invariant: an event the homeserver delivers again (the same sync batch twice, a catch-up
replay after a restart) maps to the same ledger key `(chat_id, message_id, edit)`, whatever the
reader learned in between (threads it took part in, voices waiting for a mention) and whether it
is the same reader or a fresh one. `main` kept a 1,000-event deque in memory (`adapter.py:685`),
which a restart emptied (5e5ad634a1 "Matrix duplicate messages").

GD-03 invariant: two different conversations (room, thread, sender) never share a conversation or
a label, though every Matrix id holds `:` (`!room:server`, `@user:server`, `$event:server`), judged on
the route each resolves to through the gateway's route store (`tests/property/routes_world.py`); the
first to ask keeps `main`'s raw label. Broken variant (origin check skipped):
`_refs/tmp/gateway/broken/run3/gd03-origin-skipped.txt`. Baseline counterexample (`bugclasses/gateway-delivery.md`
GD-03): `main`'s `agent:main:matrix:group:!abc:example.org:@u:example.org` decodes to chat `!abc`.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st
from tests.property.routes_world import conversations

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.platforms.matrix._inbound import VOICE_KEY, Reader
from hermes.gateway.platforms.matrix._options import Options
from hermes.gateway.platforms.matrix._rooms import Rooms, Threads

ME = "@hermes:local"
DM, ROOM = "!dm:local", "!team:local"
SERVER = st.sampled_from(["local", "example.org", "matrix.org:8448", "a%3Ab", "x:y"])
# `main` drops senders with a bridge (`_`) or empty localpart.
LOCAL = st.text("abcxyz019_=-./%:", min_size=1, max_size=8).filter(lambda s: not s.startswith(("_", ":")))
ROOMS = st.builds(lambda a, s: f"!{a}:{s}", LOCAL, SERVER)
USERS = st.builds(lambda a, s: f"@{a}:{s}", LOCAL, SERVER).filter(lambda u: u.lower() != ME)
EVENTS = st.builds(lambda a, s: f"${a}:{s}", LOCAL, SERVER)


def _reader(options: Options | None = None, *, rooms: tuple[str, ...] = (DM, ROOM)) -> Reader:
    known = Rooms()
    for room_id in rooms:
        members = {"type": "m.room.member", "content": {"membership": "join"}}
        others = ["@alice:local"] if room_id == DM else ["@alice:local", "@bob:local"]
        known.absorb({"rooms": {"join": {room_id: {"state": {"events": [
            {**members, "state_key": user, "sender": user} for user in (ME, *others)]}}}}})
    threads = Threads(Path(tempfile.mkdtemp(prefix="matrix-threads-")) / "matrix_threads.json")
    return Reader(options or Options(), known, threads, me=ME)


@st.composite
def events(draw: st.DrawFn) -> tuple[str, list[dict[str, Any]]]:
    """A room and a batch: a message, sometimes after an unmentioned voice note it may claim."""
    room = draw(st.sampled_from([DM, ROOM]))
    sender = draw(USERS)
    body = draw(st.sampled_from([f"{ME} hi", "hello", ME, "!new", "> <@x:y> quoted\n\nreply", "@hermes ok"]))
    content: dict[str, Any] = {"msgtype": "m.text", "body": body}
    if draw(st.booleans()):
        content["m.relates_to"] = {"rel_type": "m.thread", "event_id": draw(EVENTS)}
    if draw(st.booleans()):
        content["m.mentions"] = {"user_ids": [ME]}
    batch = []
    if draw(st.booleans()):
        batch.append({"type": "m.room.message", "sender": sender, "event_id": draw(EVENTS), "origin_server_ts": 1,
                      "content": {"msgtype": "m.audio", "body": "voice.ogg", "url": "mxc://local/v", VOICE_KEY: {}}})
    batch.append({"type": "m.room.message", "sender": sender, "event_id": draw(EVENTS), "origin_server_ts": 2,
                  "content": content})
    return room, batch


def _keys(reader: Reader, room: str, batch: list[dict[str, Any]]) -> list[tuple[str, str, int]]:
    found = []
    for event in batch:
        seen = reader.admit(room, event)
        read = reader.read(seen) if seen is not None else None
        if read is not None:
            found.append(read[0].dedupe_key)
            if read[0].chat.thread_id:
                reader.threads._ids[read[0].chat.thread_id] = None   # what the adapter marks after admitting
    return found


@settings(max_examples=300, deadline=None)
@given(case=events())
@example(case=(ROOM, [{"type": "m.room.message", "sender": "@alice:local", "event_id": "$v:local",
                       "origin_server_ts": 1, "content": {"msgtype": "m.audio", "body": "v.ogg",
                                                          "url": "mxc://local/v", VOICE_KEY: {}}},
                      {"type": "m.room.message", "sender": "@alice:local", "event_id": "$m:local",
                       "origin_server_ts": 2, "content": {"msgtype": "m.text", "body": ME}}]))
def test_a_redelivered_event_is_the_same_message(case: tuple[str, list[dict[str, Any]]]) -> None:
    room, batch = case
    reader = _reader()
    first = _keys(reader, room, batch)
    again = _keys(reader, room, batch)            # the same batch on the same connection
    after_restart = _keys(_reader(), room, batch)
    assert set(again) <= set(first) or not first
    assert after_restart == first
    for chat_id, message_id, edit in first:
        assert chat_id == room and edit == 0 and message_id in {e["event_id"] for e in batch}


@settings(max_examples=300, deadline=None)
@given(a=st.tuples(ROOMS, USERS, st.none() | EVENTS), b=st.tuples(ROOMS, USERS, st.none() | EVENTS),
       per_user=st.booleans())
@example(a=("!r:s", "@u:t", None), b=("!r:s:@u", "@w:z", "t"), per_user=True)   # raw: both `group:!r:s:@u:t`
def test_different_conversations_never_share_a_route(a: tuple[str, str, str | None], b: tuple[str, str, str | None],
                                                   per_user: bool) -> None:
    policy = KeyPolicy(group_per_user=per_user)
    chats = []
    for room, sender, thread in (a, b):
        reader = _reader(Options(auto_thread=False), rooms=(room,))
        content: dict[str, Any] = {"msgtype": "m.text", "body": f"{ME} hi"}
        if thread:
            content["m.relates_to"] = {"rel_type": "m.thread", "event_id": thread}
        seen = reader.admit(room, {"type": "m.room.message", "sender": sender, "event_id": "$x:y",
                                   "origin_server_ts": 1, "content": content})
        assert seen is not None
        read = reader.read(seen)
        assert read is not None
        inbound = read[0]
        chats.append((inbound.chat, inbound.sender))
        parts = ["agent", "main", "matrix", "group", room]
        parts += [thread] if thread else ([sender] if per_user else [])
        assert session_key(inbound.chat, inbound.sender, policy, "default") == ":".join(parts)   # `main`'s key
    (label_a, session_a), (label_b, session_b) = conversations(chats, policy)
    assert label_a == session_key(*chats[0], policy, "default")
    conversation_a = (a[0], a[2] or (a[1] if per_user else None))
    conversation_b = (b[0], b[2] or (b[1] if per_user else None))
    same = conversation_a == conversation_b
    assert (session_a == session_b) == same and (label_a == label_b) == same, (label_a, label_b)
