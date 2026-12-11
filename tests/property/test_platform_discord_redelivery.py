"""GD-04 (inbound dedupe across reconnects and restarts) for Discord: the same event, delivered
again, must reach the gateway's ledger under the same key.

Discord replays events after a resume and may deliver a message again at any time (at least once).
The gateway's durable ledger drops a message whose `(chat_id, message_id, edit)` it admitted, so the
adapter must give a redelivered event the same key: here the same MESSAGE_CREATE or INTERACTION_CREATE
is read by one adapter and again by a fresh one (a restart, with nothing in memory), also after the
auto-thread it opens exists. Both readings agree on whether it is a message at all, on its key and on
its chat (the session it continues).

The adapter's event translation is driven directly (`_message`, `_interaction`) with the guild and
channel facts learned through the same `Chats.learn` the WebSocket feeds: a property over thousands of
events cannot afford a socket per event, and the integration test covers the socket path.
"""
from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from hermes.core.secret import Secret
from hermes.gateway.platforms.discord import DiscordAdapter
from hermes.gateway.platforms.discord._chats import Channel, Chats, Joined
from hermes.gateway.platforms.discord._policy import Policy
from hermes.gateway.platforms.discord._rest import Rest
from hermes.gateway.platforms.discord._socket import Socket
from hermes.gateway.types import Identity, Inbound

BOT = {"id": "900", "username": "hermes", "bot": True}
GUILD = {"id": "500", "name": "Team", "channels": [
    {"id": "700", "type": 0, "name": "general"}, {"id": "701", "type": 0, "name": "chat"},
    {"id": "702", "type": 15, "name": "ideas"}],
    "threads": [{"id": "800", "type": 11, "name": "old thread", "parent_id": "700"}]}
CHANNELS = st.sampled_from(["610", "700", "701", "800"])
AUTHORS = st.sampled_from([{"id": "111", "username": "alice"}, {"id": "222", "username": "bob", "global_name": "Bob"},
                           {"id": "333", "username": "relay", "bot": True}])


def _adapter(home: Path, policy: Policy, *, joined: bool, opened: str | None) -> DiscordAdapter:
    rest = Rest(Secret("token"), "http://127.0.0.1:9")
    threads = Joined(home / f"threads-{joined}.json")
    adapter = DiscordAdapter(rest, Socket(Secret("token"), 0), Chats(rest), threads, policy)
    adapter.me = Identity("900", "hermes")
    adapter.chats.learn("GUILD_CREATE", GUILD)
    adapter.chats.channels["610"] = Channel("610", 1)   # a DM, as a `GET /channels/610` would say
    if joined:
        asyncio.run(threads.mark("800"))
    if opened is not None:
        adapter.chats.learn("THREAD_CREATE", {"id": opened, "type": 11, "name": "x", "parent_id": "700",
                                              "guild_id": "500"})
    return adapter


@st.composite
def messages(draw: st.DrawFn) -> dict[str, Any]:
    channel = draw(CHANNELS)
    mention = draw(st.booleans())
    text = draw(st.sampled_from(["hello", "", "/new", "a | b", "😀 hi"]))
    message: dict[str, Any] = {
        "id": str(draw(st.integers(1 << 40, 1 << 62))), "channel_id": channel, "type": draw(st.sampled_from([0, 19])),
        "author": draw(AUTHORS), "content": (f"<@900> {text}" if mention and draw(st.booleans()) else text),
        "mentions": [BOT] if mention else draw(st.sampled_from([[], [{"id": "222", "username": "bob"}]])),
        "timestamp": "2026-12-10T10:00:00.000000+00:00", "attachments": []}
    if channel != "610":
        message["guild_id"] = "500"
    if message["type"] == 19:
        message["message_reference"] = {"message_id": "42", "channel_id": channel}
    return message


POLICIES = st.sampled_from([Policy(), Policy(free=frozenset({"701"})), Policy(allow_bots="all", bots_inline=False),
                            Policy(require_mention=False, auto_thread=False)])


@settings(max_examples=1500, deadline=None)
@given(messages(), POLICIES, st.booleans())
def test_a_message_read_again_has_the_same_key_and_chat(message: dict[str, Any], policy: Policy, joined: bool) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        first = asyncio.run(_adapter(Path(tmp), policy, joined=joined, opened=None)._message(message))
        restarted = asyncio.run(_adapter(Path(tmp), policy, joined=joined, opened=None)._message(message))
        after_thread = asyncio.run(_adapter(Path(tmp), policy, joined=joined, opened=message["id"])._message(message))
    for again in (restarted, after_thread):
        assert (first is None) == (again is None), (first, again)
        if first is not None and again is not None:
            assert again.dedupe_key == first.dedupe_key
            assert again.chat == first.chat


@settings(max_examples=200, deadline=None)
@given(st.integers(1 << 40, 1 << 62), CHANNELS, st.sampled_from([2, 3]))
def test_an_interaction_read_again_has_the_same_key(ident: int, channel: str, kind: int) -> None:
    payload = {"id": str(ident), "type": kind, "token": "t", "application_id": "900", "channel_id": channel,
               "data": {"name": "stop", "options": []} if kind == 2 else {"custom_id": "sc:once:abc"}}
    if channel != "610":
        payload["guild_id"] = "500"
        payload["member"] = {"user": {"id": "111", "username": "alice"}}
    else:
        payload["user"] = {"id": "111", "username": "alice"}
    seen: list[Inbound] = []

    async def sink(inbound: Inbound) -> None:
        seen.append(inbound)

    with tempfile.TemporaryDirectory() as tmp:
        for _ in range(2):
            asyncio.run(_adapter(Path(tmp), Policy(), joined=False, opened=None)._interaction(payload, sink))
    assert len(seen) == 2 and seen[0].dedupe_key == seen[1].dedupe_key and seen[0].chat == seen[1].chat
