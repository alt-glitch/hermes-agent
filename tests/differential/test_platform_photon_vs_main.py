"""Photon against `main`, in `main`'s own interpreter: which sidecar events become messages, with what
text, files and quoted message, in which conversation, and how a reply's text is sent.

1. Events: 1,000 generated sidecar events, in order through one adapter per configuration (DMs and
   groups, `require_mention` with the default and custom wake words, text, the U+FFFC placeholder,
   attachments and voice notes with and without their bytes, mixed groups, rich links and the preview
   art iMessage sends after a link, threaded replies to our message and to others, tapbacks on our
   message and on others, read receipts, poll votes, unknown types) go through `main`'s
   `PhotonAdapter._dispatch_inbound` (dispatch captured) and the rewrite's `_inbound.translate`. Both
   drop the same events (an unaddressed group message counts as dropped); for the rest they give the
   same text, the same number of files, the same reply fields and the same session key under both
   `group_sessions_per_user` settings.
2. Payload text: `main`'s `_sidecar_payload_text` and the rewrite's `render` agree on a Markdown
   corpus with and without URLs, with Markdown on and off.

Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""
from __future__ import annotations

import base64
import random
from typing import Any

from baseline import requires_baseline, run_baseline

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.platforms.photon import render
from hermes.gateway.platforms.photon._inbound import Gate, Memory, translate, wake_words

ALICE, BOB = "+15550001111", "+15550002222"
DM, GROUP = f"any;-;{ALICE}", "any;+;chat98765"
CONFIGS = [(False, None), (True, None), (True, '["^bot\\\\b"]')]

_EVENTS = r"""
import asyncio, json, os, sys
from gateway.config import PlatformConfig
from gateway.session import build_session_key
from plugins.platforms.photon.adapter import PhotonAdapter, _record_sent_text_async
cases = json.load(sys.stdin)
adapters, out = {}, []
for case in cases:
    mention, patterns = case["config"]
    key = f"{mention}|{patterns}"
    if key not in adapters:
        extra = {"require_mention": mention}
        if patterns is not None:
            extra["mention_patterns"] = patterns
        adapter = PhotonAdapter(PlatformConfig(enabled=True, extra=extra))
        adapter._record_sent_message("out-1")
        asyncio.run(_record_sent_text_async(case["dm"], "out-1", "earlier reply"))
        adapters[key] = adapter
    adapter, seen = adapters[key], []
    async def capture(event):
        seen.append(event)
    adapter.handle_message = capture
    asyncio.run(adapter._dispatch_inbound(case["event"]))
    if not seen:
        out.append(None)
        continue
    event = seen[0]
    out.append({"keys": [build_session_key(event.source, group_sessions_per_user=g) for g in (True, False)],
                "text": event.text, "files": len(event.media_urls), "reply_to": event.reply_to_message_id,
                "reply_text": event.reply_to_text, "own": bool(event.reply_to_is_own_message)})
print(json.dumps(out))
"""

_RENDER = r"""
import json, os, sys
from plugins.platforms.photon.adapter import _sidecar_payload_text
print(json.dumps([_sidecar_payload_text(t, m) for t, m in json.load(sys.stdin)]))
"""

JPEG = base64.b64encode(b"\xff\xd8\xff\xe0jpeg").decode()


def _content(rng: random.Random) -> dict[str, Any]:
    kind = rng.choice(["text"] * 6 + ["fffc", "attachment", "voice", "richlink", "group", "preview", "reply",
                                      "reaction", "read", "poll", "weird"])
    if kind == "text":
        return {"type": "text", "text": rng.choice(["hi", "hermes, are you there?", "Hermes agent: plan it",
                                                    "bot do it", "https://x.example/a", "see https://x.example",
                                                    "", "@hermes  hello"])}
    if kind == "fffc":
        return {"type": "text", "text": "￼"}
    if kind in ("attachment", "voice"):
        payload: dict[str, Any] = {"type": kind, "name": rng.choice(["cat.jpg", "memo.caf", None, "doc.pdf"]),
                                   "mimeType": rng.choice(["image/jpeg", "audio/x-caf", None, "application/pdf"])}
        if rng.random() < 0.7:
            payload |= {"data": JPEG, "encoding": "base64", "size": 8}
        if kind == "voice":
            payload["duration"] = 3
        return payload
    if kind == "richlink":
        return {"type": "richlink", "url": "https://x.example/r", "title": rng.choice(["T", ""]), "summary": "S"}
    if kind in ("group", "preview"):
        art = {"type": "attachment", "name": "x.pluginPayloadAttachment", "mimeType": "image/png", "data": JPEG}
        if kind == "preview":
            return {"type": "group", "items": [{"id": "a", "content": art}]} if rng.random() < 0.5 else art
        items = [{"id": "t", "content": {"type": "text", "text": rng.choice(["look", "hermes look"])}},
                 {"id": "f", "content": {"type": "attachment", "name": "cat.jpg", "mimeType": "image/jpeg",
                                         **({"data": JPEG} if rng.random() < 0.6 else {})}}]
        return {"type": "group", "items": items + ([{"id": "x", "content": {"type": "sticker"}}]
                                                   if rng.random() < 0.2 else [])}
    if kind == "reply":
        return {"type": "reply", "content": {"type": "text", "text": rng.choice(["yes", "hermes yes"])},
                "targetMessageId": rng.choice(["out-1", "other-9"]), "targetDirection": rng.choice([None, "outbound"]),
                "targetText": rng.choice([None, "quoted words"])}
    if kind == "reaction":
        return {"type": "reaction", "emoji": "❤️", "targetMessageId": rng.choice(["out-1", "other-9"]),
                "targetDirection": rng.choice([None, "outbound", "inbound"]), "targetText": rng.choice([None, "t"])}
    if kind == "read":
        return {"type": "read", "targetMessageId": "out-1"}
    if kind == "poll":
        return {"type": "poll_option", "title": rng.choice(["Option A", ""]), "selected": rng.random() < 0.8}
    return {"type": "sticker"}


def _event(rng: random.Random, index: int) -> dict[str, Any]:
    group = rng.random() < 0.4
    return {"messageId": f"m{index}", "space": {"id": GROUP if group else DM, "type": "group" if group else "dm",
                                                "phone": None if group else ALICE},
            "sender": {"id": rng.choice([ALICE, BOB, None])}, "content": _content(rng),
            "timestamp": "2026-12-01T10:00:00.000Z"}


@requires_baseline
def test_events_land_where_main_puts_them() -> None:
    rng = random.Random(3)
    cases: list[dict[str, Any]] = [{"config": rng.choice(CONFIGS), "dm": DM, "event": _event(rng, i)}
                                   for i in range(1000)]
    expected = run_baseline(_EVENTS, cases)
    memories: dict[str, Memory] = {}
    taken = 0
    for case, want in zip(cases, expected, strict=True):
        mention, patterns = case["config"]
        memory = memories.get(str(case["config"]))
        if memory is None:
            memory = memories[str(case["config"])] = Memory()
            memory.sent_one(DM, "out-1", "earlier reply")
        found = translate(case["event"], Gate(mention, wake_words(patterns)), memory)
        got = None
        if found is not None and found.inbound.addressed:
            inbound = found.inbound
            got = {"keys": [session_key(inbound.chat, inbound.sender, KeyPolicy(group_per_user=g), "default")
                            for g in (True, False)],
                   "text": inbound.text, "files": len(inbound.media), "reply_to": inbound.reply_to,
                   "reply_text": inbound.reply_text, "own": inbound.reply_own}
        assert got == want, case
        taken += got is not None
    assert taken > 400


@requires_baseline
def test_reply_text_is_sent_as_main_sends_it() -> None:
    texts = ["**Done.**", "see [page](https://x.example/a) **now**", "# Title\n- one\n- `two`", "plain",
             "```py\nprint(1)\n```", "https://x.example/b", "*it* and __bold__", ""]
    cases = [(t, m) for t in texts for m in (True, False)]
    assert run_baseline(_RENDER, [list(c) for c in cases]) == [render(t, markdown=m) for t, m in cases]
