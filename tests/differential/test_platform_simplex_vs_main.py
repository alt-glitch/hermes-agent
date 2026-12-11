"""SimpleX against `main`, in `main`'s own interpreter: which chat items become messages, with what
text and files, in which conversation, and where a reply is sent.

1. Chat items: 1,200 generated items (contacts and groups, allowed by id, by `*` or not at all, our own
   items, deleted and unknown content, text-less files, finished and unstarted transfers, relative and
   absolute paths with and without a files folder) go through `main`'s `SimplexAdapter._handle_chat_item`
   (its text batching and dispatch captured) and the rewrite's `translate`. Both drop the same items;
   for the rest they give the same text, file path and MIME type, and the same session key under both
   `group_sessions_per_user` settings. Group keys differ in one way only, the gateway's percent-escape
   of the `:` in `group:<id>` (as for Signal), and are compared after undoing it. An unstarted
   transfer: `main` parks the item until the file lands (nothing delivered yet), the rewrite delivers it
   at once with a file that `fetch` receives; that case is checked to be exactly the parked ones.
2. Addressing: `main`'s `_send_cmd` and the rewrite's `send_command` write the same command.

Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""
from __future__ import annotations

import json
import random
from typing import Any

from baseline import requires_baseline, run_baseline

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.platforms.simplex import Policy, send_command, translate

CONFIGS = [("", ""), ("*", "/srv/files"), ("12,40", ""), ("40", "/srv/files")]

_ITEMS = r"""
import asyncio, json, sys
from gateway.config import PlatformConfig
from gateway.session import build_session_key
from plugins.platforms.simplex.adapter import SimplexAdapter
cases = json.load(sys.stdin)
adapters, out = {}, []
for case in cases:
    groups, folder = case["config"]
    key = f"{groups}|{folder}"
    if key not in adapters:
        adapter = SimplexAdapter(PlatformConfig(enabled=True, extra={
            "ws_url": "ws://127.0.0.1:9", "group_allowed": groups, "files_folder": folder}))
        adapter.set_authorization_check(lambda *a, **k: True)
        adapters[key] = adapter
    adapter, seen = adapters[key], []
    async def capture(event):
        seen.append(event)
    adapter.handle_message = capture
    adapter._enqueue_text_event = seen.append
    async def run():
        await adapter._handle_chat_item(json.loads(json.dumps(case["item"])))
    asyncio.run(run())
    if not seen:
        out.append(None)
        continue
    event = seen[0]
    out.append({"keys": [build_session_key(event.source, group_sessions_per_user=g) for g in (True, False)],
                "text": event.text, "paths": list(event.media_urls), "types": list(event.media_types)})
print(json.dumps(out))
"""

_SEND = r"""
import json, sys
from plugins.platforms.simplex.adapter import _send_cmd
print(json.dumps([_send_cmd(c, i) for c, i in json.load(sys.stdin)]))
"""


def _item(rng: random.Random, index: int) -> dict[str, Any]:
    if rng.random() < 0.5:
        info: dict[str, Any] = {"type": "direct", "contact": {"contactId": rng.choice([5, 7, 123]),
                                                              "localDisplayName": rng.choice(["alice", ""]),
                                                              "profile": {"displayName": "Alice P"}}}
        direction: dict[str, Any] = {"type": rng.choice(["directRcv"] * 6 + ["directSnd"])}
    else:
        info = {"type": "group", "groupInfo": {"groupId": rng.choice([12, 40, 99]),
                                                "groupProfile": {"displayName": "Team"}}}
        direction = {"type": rng.choice(["groupRcv"] * 6 + ["groupSnd"]),
                     "groupMember": {"memberId": rng.choice(["m1", "a/b+c==", ""]), "localDisplayName": "bob"}}
    if rng.random() < 0.05:
        info = {"type": "local"}
    kind = rng.choice(["text"] * 4 + ["image", "file", "voice", "link", "video", "unknown"])
    content = {"type": rng.choice(["rcvMsgContent"] * 8 + ["rcvDeleted", "sndMsgContent"]),
               "msgContent": {"type": kind, "text": rng.choice(["hi", "", "  spaced ", "/new", "日本 😀"])}}
    data: dict[str, Any] = {"chatDir": direction, "content": content,
                            "meta": {"itemId": 1000 + index, "itemTs": "2026-12-01T10:00:00.000Z"}}
    if rng.random() < 0.35:
        ext = rng.choice([".jpg", ".ogg", ".pdf", ".mp4", ""])
        status = rng.choice(["rcvComplete", "rcvComplete", "rcvInvitation", "rcvCancelled", ""])
        path = rng.choice([f"f{index}{ext}", f"/var/f{index}{ext}", ""]) if status != "rcvInvitation" else ""
        data["file"] = {"fileId": index, "fileName": f"name{index}{ext}", "fileStatus": {"type": status},
                        "fileSource": {"filePath": path} if path else None}
        if status == "":
            del data["file"]["fileStatus"]
    return {"chatInfo": info, "chatItem": data}


def _unescaped(key: str) -> str:
    return key.replace("%3A", ":").replace("%25", "%")


@requires_baseline
def test_items_land_where_main_puts_them() -> None:
    rng = random.Random(7)
    cases: list[dict[str, Any]] = [{"config": rng.choice(CONFIGS), "item": _item(rng, i)} for i in range(1200)]
    expected = run_baseline(_ITEMS, cases)
    taken = parked = 0
    for case, want in zip(cases, expected, strict=True):
        groups, folder = case["config"]
        inbound = translate(case["item"], Policy(frozenset(g for g in groups.split(",") if g), folder))
        if inbound is not None and want is None and inbound.media and not json.loads(inbound.media[0].ref)["path"]:
            parked += 1   # main parks it until the transfer lands; the rewrite's fetch receives it
            continue
        got = None
        if inbound is not None:
            refs = [json.loads(m.ref)["path"] for m in inbound.media]
            got = {"keys": [_unescaped(session_key(inbound.chat, inbound.sender, KeyPolicy(group_per_user=g),
                                                   "default")) for g in (True, False)],
                   "text": inbound.text, "paths": refs, "types": [m.mime for m in inbound.media]}
        assert got == want, case
        taken += got is not None
    assert taken > 300 and parked > 5


@requires_baseline
def test_replies_are_addressed_as_main_addresses_them() -> None:
    cases: list[Any] = [["5", [{"msgContent": {"type": "text", "text": 'say "hi"\n😀'}}]], ["group:12", []],
             ["group:40", [{"filePath": "/tmp/a b.png", "msgContent": {"type": "image", "image": "", "text": ""}}]]]
    assert run_baseline(_SEND, cases) == [send_command(chat, items) for chat, items in cases]
