"""GD-04 (inbound dedupe across reconnects and restarts) for Mattermost: a `posted` event the
WebSocket carries again (a reconnect, a server retry) reaches the gateway's ledger under the same
key and the same chat.

`main` dropped repeats with an in-memory `MessageDeduplicator` that a restart emptied; the rewrite
keys by the post id, which the durable ledger keeps. The adapter's event translation (`_posted`) is
driven directly with generated events: one adapter reads each event, a fresh one (a restart) reads
it again, and both must agree on whether it is a message, its key and its chat.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from hermes.core.secret import Secret
from hermes.gateway.config import PlatformSettings
from hermes.gateway.platforms.mattermost import MattermostAdapter
from hermes.gateway.types import Identity

IDS = st.text(alphabet="abcdefghijkmnopqrstuvwxyz0123456789", min_size=26, max_size=26)


@st.composite
def events(draw: st.DrawFn) -> dict[str, Any]:
    post = {"id": draw(IDS), "channel_id": draw(st.sampled_from(["chan1", "chan2"])),
            "user_id": draw(st.sampled_from(["alice", "bob", "botuser"])),
            "root_id": draw(st.sampled_from(["", "root9"])),
            "message": draw(st.sampled_from(["hi", "@hermes hi", " /new", "@botuser x", ""])),
            "type": draw(st.sampled_from(["", "", "system_join_channel"])), "create_at": draw(st.integers(0, 2**42))}
    return {"event": "posted", "data": {"channel_type": draw(st.sampled_from(["D", "O", "P", "G"])),
                                        "sender_name": "@alice", "post": json.dumps(post)}}


def _adapter(thread: bool, free: str) -> MattermostAdapter:
    settings = PlatformSettings(name="mattermost", extra={"reply_mode": "thread" if thread else "off",
                                                          "free_response_channels": free})
    adapter = MattermostAdapter("http://127.0.0.1:9", Secret("token"), proxy=None, settings=settings)
    adapter.me = Identity("botuser", "hermes")
    return adapter


@settings(max_examples=1500, deadline=None)
@given(events(), st.booleans(), st.sampled_from(["", "chan2"]))
def test_a_post_read_again_has_the_same_key_and_chat(event: dict[str, Any], thread: bool, free: str) -> None:
    first = asyncio.run(_adapter(thread, free)._posted(event))
    again = asyncio.run(_adapter(thread, free)._posted(event))
    assert (first is None) == (again is None)
    if first is not None and again is not None:
        assert first.dedupe_key == again.dedupe_key and first.chat == again.chat
