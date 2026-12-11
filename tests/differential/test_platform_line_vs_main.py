"""LINE against `main`, in `main`'s own interpreter.

1. Text: the reply corpus and 2,000 seeded Markdown soups through `main`'s
   `strip_markdown_preserving_urls` and the rewrite's `_inbound.plain` give the same text.
2. Events: 600 generated webhook events (text, image, audio, video, file, sticker with and without
   keywords, location, unknown types; postbacks, follows and joins; from users, groups and rooms,
   with and without a user id; the bot's own; under every allowlist shape) go through `main`'s
   `LineAdapter._dispatch_event` (its downloads replaced by a fixed path) and the rewrite's gate and
   `translate`: both take or drop the same events and give the same text, message id, file count and
   session key under both `group_sessions_per_user` settings. One difference is expected and
   compared as such: a room keys as `room` on `main`; the contract has no room chat type, so here it
   keys as `group` (reported to the gateway lead).

Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""
from __future__ import annotations

import random
from typing import Any

from baseline import requires_baseline, run_baseline

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.platforms.line._inbound import Gate, plain, translate

CORPUS = [
    "**Done.** See [the doc](https://x.io/a) and [local](file.md)", "```bash\nls -la\n```\nthen `git status`",
    "# Title\n## Sub\n- one\n* two\n  + three", "*italic* and **bold** and * not *", "a*b*c", "[x](http://a b)",
    "```\n**kept**\n```", "1. first\n2. second", "", "``` unclosed", "~~struck~~ _under_",
]
TOKENS = ["word", " ", "\n", "**", "*", "_", "`", "```", "```py\n", "\n```\n", "# ", "- ", "* ", "+ ", "  - ",
          "[a](https://b.c/d)", "[a](b)", "(", ")", "😀", "\t"]

_PLAIN = r"""
import json, sys
from plugins.platforms.line.adapter import strip_markdown_preserving_urls
print(json.dumps([strip_markdown_preserving_urls(t) for t in json.load(sys.stdin)]))
"""

_EVENTS = r"""
import asyncio, json, os, sys
from gateway.config import PlatformConfig
from gateway.session import build_session_key
from plugins.platforms.line.adapter import LineAdapter
out = []
for case in json.load(sys.stdin):
    for name in ("LINE_ALLOWED_USERS", "LINE_ALLOWED_GROUPS", "LINE_ALLOWED_ROOMS", "LINE_ALLOW_ALL_USERS"):
        os.environ.pop(name, None)
    os.environ.update(case["env"])
    adapter = LineAdapter(PlatformConfig(enabled=True, extra={"channel_access_token": "t", "channel_secret": "s"}))
    adapter._bot_user_id = "Ubot"
    async def download(message_id, kind, *, filename=None):
        return "/tmp/x-" + message_id, "application/octet-stream"
    adapter._download_media = download
    seen = []
    async def capture(event):
        seen.append(event)
    adapter.handle_message = capture
    asyncio.run(adapter._dispatch_event(case["event"]))
    if not seen:
        out.append(None)
        continue
    event = seen[0]
    out.append({"keys": [build_session_key(event.source, group_sessions_per_user=g) for g in (True, False)],
                "text": event.text, "id": event.message_id, "files": len(event.media_urls)})
print(json.dumps(out))
"""


def _soups(count: int) -> list[str]:
    rng = random.Random(4)
    return ["".join(rng.choice(TOKENS) for _ in range(rng.randint(1, 30))) for _ in range(count)]


@requires_baseline
def test_text_is_stripped_as_main_strips_it() -> None:
    texts = CORPUS + _soups(2000)
    expected = run_baseline(_PLAIN, texts)
    differ = [(t, w, plain(t)) for t, w in zip(texts, expected, strict=True) if plain(t) != w]
    assert not differ, differ[:3]


def _event(rng: random.Random, index: int) -> dict[str, Any]:
    kind = rng.choice(["user", "user", "group", "room", "weird"])
    source: dict[str, Any] = {"type": kind}
    if kind == "user":
        source["userId"] = rng.choice(["Ualice", "Ubob", "Ubot"])
    elif kind == "group":
        source |= {"groupId": rng.choice(["Cteam", "Cother"])}
        if rng.random() < 0.7:
            source["userId"] = rng.choice(["Ualice", "Ubob"])
    elif kind == "room":
        source |= {"roomId": "Rroom"}
        if rng.random() < 0.7:
            source["userId"] = "Ualice"
    event_type = rng.choice(["message"] * 6 + ["postback", "follow", "join", "unsend"])
    event: dict[str, Any] = {"type": event_type, "timestamp": 1_760_000_000_000, "source": source,
                             "webhookEventId": f"ev{index}", "replyToken": f"rt{index}"}
    if event_type == "message":
        mtype = rng.choice(["text", "text", "image", "audio", "video", "file", "sticker", "location", "poll"])
        message: dict[str, Any] = {"id": f"m{index}", "type": mtype}
        if mtype == "text":
            message["text"] = rng.choice(["hi", "**bold** text", "", "@file:/etc/passwd please"])
        elif mtype == "file":
            message["fileName"] = rng.choice(["report.pdf", "notes.txt"])
        elif mtype == "sticker" and rng.random() < 0.5:
            message["keywords"] = ["happy", "@file:x"]
        elif mtype == "location":
            message |= {"title": "Tokyo @diff", "address": "Japan"}
        event["message"] = message
    if event_type == "postback":
        event["postback"] = {"data": "{}"}
    return event


def _env(rng: random.Random) -> dict[str, str]:
    env = {"LINE_ALLOWED_USERS": rng.choice(["", "Ualice", "Ualice,Ubob"]),
           "LINE_ALLOWED_GROUPS": rng.choice(["", "Cteam"]), "LINE_ALLOWED_ROOMS": rng.choice(["", "Rroom"]),
           "LINE_ALLOW_ALL_USERS": rng.choice(["", "", "", "true"])}
    return {k: v for k, v in env.items() if v}


def _split(raw: str) -> frozenset[str]:
    return frozenset(x.strip() for x in raw.split(",") if x.strip())


@requires_baseline
def test_events_land_where_main_puts_them() -> None:
    rng = random.Random(6)
    cases = [{"env": _env(rng), "event": _event(rng, i)} for i in range(600)]
    expected = run_baseline(_EVENTS, cases)
    taken = rooms = 0
    for case, want in zip(cases, expected, strict=True):
        env = case["env"]
        gate = Gate(allow_all=env.get("LINE_ALLOW_ALL_USERS") == "true",
                    users=_split(env.get("LINE_ALLOWED_USERS", "")),
                    groups=_split(env.get("LINE_ALLOWED_GROUPS", "")),
                    rooms=_split(env.get("LINE_ALLOWED_ROOMS", "")))
        event, got = case["event"], None
        if event["source"].get("userId") != "Ubot" and gate.admits(event["source"]):
            inbound = translate(event)
            if inbound is not None:
                got = {"keys": [session_key(inbound.chat, inbound.sender, KeyPolicy(group_per_user=g), "default")
                                for g in (True, False)], "text": inbound.text, "id": inbound.message_id,
                       "files": len(inbound.media)}
        if want is not None and event["source"]["type"] == "room":
            want["keys"] = [k.replace(":line:room:", ":line:group:") for k in want["keys"]]
            rooms += 1
        assert got == want, case
        taken += got is not None
    assert taken > 100 and rooms > 5
