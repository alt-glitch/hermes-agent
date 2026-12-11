"""Mattermost against `main`: the same `posted` events through `main`'s adapter
(`MattermostAdapter._handle_ws_event`, its own gate and `build_source`) and the rewrite's; both must
admit the same posts, with the same session keys (default, shared groups, per-user threads), chat
ids, types, thread ids, sender names and text. Thread mode on and off, a free-response channel.

`main` runs in its own interpreter (`HERMES_BASELINE`), once per batch; its REST calls (none are
needed for these events) would go to a closed port.
"""
from __future__ import annotations

import asyncio
import json
import random
from typing import Any

from baseline import requires_baseline, run_baseline

from hermes.core.secret import Secret
from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.config import PlatformSettings
from hermes.gateway.platforms.mattermost import MattermostAdapter
from hermes.gateway.types import Identity

_CODE = r"""
import asyncio, json, os, sys
from gateway.config import PlatformConfig
from gateway.session import build_session_key
from plugins.platforms.mattermost.adapter import MattermostAdapter

async def run(case):
    os.environ["MATTERMOST_REPLY_MODE"] = case["mode"]
    os.environ["MATTERMOST_FREE_RESPONSE_CHANNELS"] = case["free"]
    adapter = MattermostAdapter(PlatformConfig(enabled=True, token="t", extra={"url": "http://127.0.0.1:9"}))
    adapter._bot_user_id, adapter._bot_username = "botuserid", "hermes"
    seen = []
    async def capture(event):
        s = event.source
        seen.append({"text": event.text, "id": event.message_id, "source": s.to_dict(),
                     "keys": [build_session_key(s, g, t) for g, t in ((True, False), (False, False), (True, True))]})
    adapter.handle_message = capture
    await adapter._handle_ws_event(case["event"])
    return seen[0] if seen else None

print(json.dumps([asyncio.run(run(case)) for case in json.load(sys.stdin)]))
"""


def _cases(count: int) -> list[dict[str, Any]]:
    rng = random.Random(5)
    out = []
    for n in range(count):
        kind = rng.choice("DOPG")
        post = {"id": f"post{n:022d}", "channel_id": rng.choice(["chanaaa", "chanfree"]), "user_id": rng.choice(
            ["alice", "bob", "botuserid"]), "root_id": rng.choice(["", "", "rootpost1"]), "type": rng.choice(
            ["", "", "", "system_add_to_channel"]), "create_at": 1796900000000 + n, "message": rng.choice(
            ["hello", "@hermes hello", "hey @HERMES there", "@botuserid ping", " /new", "@other hi", ""]),
            "file_ids": []}
        out.append({"mode": rng.choice(["off", "thread"]), "free": rng.choice(["", "chanfree"]),
                    "event": {"event": "posted", "seq": n, "data": {"channel_type": kind, "sender_name": rng.choice(
                        ["@alice", "", "@bob"]), "post": json.dumps(post)}}})
    return out


@requires_baseline
def test_posts_are_admitted_and_keyed_as_main() -> None:
    cases = _cases(300)
    expected = run_baseline(_CODE, cases)
    admitted = 0
    for case, want in zip(cases, expected, strict=True):
        settings = PlatformSettings(name="mattermost", extra={"free_response_channels": case["free"]},
                                    secrets={"MATTERMOST_REPLY_MODE": case["mode"]})
        adapter = MattermostAdapter("http://127.0.0.1:9", Secret("t"), proxy=None, settings=settings)
        adapter.me = Identity("botuserid", "hermes")
        got = asyncio.run(adapter._posted(case["event"]))
        assert (got is None) == (want is None), (case, want)
        if got is None or want is None:
            continue
        admitted += 1
        source = want["source"]
        keys = [session_key(got.chat, got.sender, p, "default")
                for p in (KeyPolicy(), KeyPolicy(group_per_user=False), KeyPolicy(thread_per_user=True))]
        assert keys == want["keys"], (case, source)
        assert (got.chat.chat_id, got.chat.chat_type.value, got.chat.thread_id, got.sender.id, got.sender.name,
                got.message_id, got.text) == (source["chat_id"], source["chat_type"], source["thread_id"],
                                              source["user_id"], source["user_name"], want["id"], want["text"]), case
    assert admitted > 60
