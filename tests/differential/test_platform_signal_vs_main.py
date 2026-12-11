"""Signal against `main`, in `main`'s own interpreter: how a reply looks and which conversation a
message lands in.

1. Styles: the reply corpus and 3,000 seeded Markdown soups through `main`'s `markdown_to_signal` and
   the rewrite's `_format.to_signal` give the same text and the same `start:length:STYLE` ranges
   (UTF-16), byte for byte. The one intended difference: a `#` line whose marker runs over a line break
   into a second heading line; `main` writes that second heading's text twice (GD-02, text the model
   never wrote reaches the user).
2. Envelopes: 800 generated signal-cli envelopes (DMs from numbers and from service ids only, groups
   allowed by id, by `*` or not at all, with and without `require_mention`, mentions of the bot by
   number and by service id, Note to Self and group syncs, echoes of our own replies, stories,
   receipts, edits, quotes of the bot and of others, attachments, empty messages) go through `main`'s
   `SignalAdapter._handle_envelope` (its attachment download replaced by a fixed path) and the
   rewrite's `_inbound.translate`, each in order through one adapter per configuration: both drop the
   same envelopes, and for the rest give the same text, reply fields and session key under both
   `group_sessions_per_user` settings. Session keys of group chats differ in one way only, the
   gateway's percent-escape of the `:` in `group:<id>` (reported to the gateway lead), and are
   compared after undoing it. Mentions are placed after ASCII text: `main` counts mention offsets in
   code points, Signal in UTF-16 units (the rewrite), which differ only after an astral character.

Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""
from __future__ import annotations

import random
import re
from typing import Any

from baseline import requires_baseline, run_baseline

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.platforms.signal._format import to_signal
from hermes.gateway.platforms.signal._inbound import Memory, Policy, translate

CORPUS = [
    "Sure! I've set a reminder for 5 p.m. tomorrow.",
    "**Berlin, today**\n\n- 🌤️ Partly cloudy\n- 💨 Wind 12 km/h\n\nGood day for a walk!",
    "To undo:\n\n```bash\ngit reset --soft HEAD~1\n```\n\nThen check with `git status`.",
    "## Pancakes\n\n**Ingredients**\n- 200 g flour\n1. Whisk.\n2. Fry ~2 min.",
    "```python\ndef add(a, b):\n    return a + b  # *not* bold\n```", "````\n```nested```\n````",
    "Use `*args`, `[x](y)` freely.", "**bold**, *italic*, ***both***, ~~struck~~.", "a * b * c and 2*3*4",
    "_under_ and __double__ and ___triple___", "Call my_function_name() in __init__.py",
    "**bold *nested* bold** and *italic **inside** italic*", "# Title\n## Section **bold** here\n#hashtag",
    "| Name | Qty |\n|---|---:|\n| apple | 3 |\n| 日本語 | 12 |\n\nafter",
    "| Name | Description | Price |\n|---|---|---|\n| Widget | far too long a description for a phone | $3 |",
    "```\n| a | b |\n|---|---|\n```", "| `a|b` | c |\n|---|---|\n| 1 | 2 |", "emoji 😀 **bold 😀** _it_ ~~st😀~~",
    "1. one\n   - two\n     * three", "line\n\n\n\nfar below", "", "*", "**", "`", "```",
]
TOKENS = ["word", " ", "\n", "**", "*", "_", "__", "~~", "`", "```", "```py\n", "\n```\n", "> ", "# ", "## ", "|",
          "---", "😀", "日本", "\\", "1. ", "- ", "* ", "+ ", "x2", "\t", "| a | b |\n|---|---|\n| 1 | 2 |\n",
          "\n\n\n", "#"]
_HEADING_INTO_HEADING = re.compile(r"(?m)^#{1,6}[ \t]*\n\s*#")

_FORMAT = r"""
import json, sys
from plugins.platforms.signal.signal_format import markdown_to_signal
print(json.dumps([list(markdown_to_signal(t)) for t in json.load(sys.stdin)]))
"""


def _soups(count: int) -> list[str]:
    rng = random.Random(1)
    return ["".join(rng.choice(TOKENS) for _ in range(rng.randint(1, 40))) for _ in range(count)]


def _prepared(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", text).strip()


@requires_baseline
def test_styles_match_main() -> None:
    texts = CORPUS + _soups(3000)
    expected = run_baseline(_FORMAT, texts)
    differ = [(t, w, list(to_signal(t))) for t, w in zip(texts, expected, strict=True) if list(to_signal(t)) != w]
    unexplained = [d for d in differ if not _HEADING_INTO_HEADING.search(_prepared(d[0]))]
    assert not unexplained, unexplained[:3]
    assert len(differ) < 20


# --- envelopes -----------------------------------------------------------------------------------

ACCOUNT, BOT_UUID = "+15559990000", "0b0b0b0b-0000-4000-8000-00000000b07a"
PEOPLE = [("+15550001111", "8f7e6d5c-0000-4000-8000-000000000001"), ("+15550002222", ""),
          ("", "8f7e6d5c-0000-4000-8000-000000000003")]
GROUPS = ["grp/A+b9z==", "other+/=="]
CONFIGS = [("", False), ("*", False), ("grp/A+b9z==", True), ("*", True)]
OUR_STAMP = 1_760_000_999_000

_ENVELOPES = r"""
import asyncio, json, os, sys
from gateway.config import PlatformConfig
from gateway.session import build_session_key
from plugins.platforms.signal.adapter import SignalAdapter
cases = json.load(sys.stdin)
adapters, out = {}, []
async def path(attachment_id):
    return "/tmp/cached-" + attachment_id + ".bin", ".bin"
for case in cases:
    groups, mention = case["config"]
    key = f"{groups}|{mention}"
    if key not in adapters:
        os.environ["SIGNAL_GROUP_ALLOWED_USERS"] = groups
        adapter = SignalAdapter(PlatformConfig(enabled=True, extra={
            "http_url": "http://127.0.0.1:9", "account": case["account"], "require_mention": mention}))
        adapter.set_authorization_check(lambda *a, **k: True)
        adapter._fetch_attachment = path
        adapter._track_sent_timestamp({"timestamp": case["quoted"]})
        adapters[key] = adapter
    adapter, seen = adapters[key], []
    adapter._track_sent_timestamp({"timestamp": case["ours"]})
    async def capture(event):
        seen.append(event)
    adapter.handle_message = capture
    asyncio.run(adapter._handle_envelope({"envelope": case["envelope"]}))
    if not seen:
        out.append(None)
        continue
    event = seen[0]
    out.append({"keys": [build_session_key(event.source, group_sessions_per_user=g) for g in (True, False)],
                "text": event.text, "reply_to": event.reply_to_message_id, "reply_text": event.reply_to_text,
                "own": event.reply_to_is_own_message, "files": len(event.media_urls)})
print(json.dumps(out))
"""


def _envelope(rng: random.Random, index: int) -> dict[str, Any]:
    number, service = rng.choice(PEOPLE)
    stamp = 1_760_000_000_000 + index * 1000
    data: dict[str, Any] = {"timestamp": stamp, "message": rng.choice(["hi", "hello there", "", None, "/new"])}
    if rng.random() < 0.4:
        data["groupInfo"] = {"groupId": rng.choice(GROUPS), "groupName": "Team", "type": "DELIVER"}
    if rng.random() < 0.3:
        who = rng.choice([{"number": ACCOUNT}, {"uuid": BOT_UUID}, {"number": ACCOUNT, "uuid": BOT_UUID},
                          {"number": "+15550002222"}])
        data["message"] = "hey ￼ look"
        data["mentions"] = [{"start": 4, "length": 1, **who}]
    if rng.random() < 0.15:
        data["message"] = f"ping @{ACCOUNT} now"
    if rng.random() < 0.2:
        data["quote"] = {"id": rng.choice([OUR_STAMP, 1_700_000_000_123]), "text": "earlier words",
                         "author": rng.choice([ACCOUNT, BOT_UUID, "+15550001111"])}
    if rng.random() < 0.15:
        data["attachments"] = [{"id": f"att{index}", "contentType": rng.choice(["image/jpeg", "audio/aac",
                                                                                 "application/pdf"]), "size": 10}]
    envelope: dict[str, Any] = {"timestamp": stamp, "sourceName": rng.choice(["Alice", ""])}
    if number:
        envelope |= {"source": number, "sourceNumber": number}
    if service:
        envelope |= {"sourceUuid": service}
        envelope.setdefault("source", service)
    shape = rng.choice(["data"] * 8 + ["sync_self", "sync_group", "sync_other", "echo", "story", "receipt", "edit",
                                         "own"])
    if shape in ("sync_self", "sync_group", "sync_other", "echo"):
        sent = dict(data, destinationNumber={"sync_self": ACCOUNT, "echo": ACCOUNT}.get(shape, "+15550001111"))
        if shape == "sync_group":
            sent |= {"destinationNumber": None, "groupInfo": {"groupId": rng.choice(GROUPS)}}
        if shape == "echo":
            sent["timestamp"] = OUR_STAMP + 1 + index   # the reply we sent just before this case
        return {"sourceNumber": ACCOUNT, "sourceUuid": BOT_UUID, "source": ACCOUNT, "timestamp": stamp,
                "syncMessage": {"sentMessage": sent}}
    if shape == "story":
        return envelope | {"storyMessage": {"allowsReplies": True}}
    if shape == "receipt":
        return envelope | {"receiptMessage": {"isRead": True, "timestamps": [OUR_STAMP]}}
    if shape == "edit":
        return envelope | {"editMessage": {"targetSentTimestamp": stamp - 500, "dataMessage": data}}
    if shape == "own":
        return {"sourceNumber": ACCOUNT, "source": ACCOUNT, "timestamp": stamp, "dataMessage": data}
    return envelope | {"dataMessage": data}


def _unescaped(key: str) -> str:
    return key.replace("%3A", ":").replace("%25", "%")


@requires_baseline
def test_envelopes_land_where_main_puts_them() -> None:
    rng = random.Random(5)
    cases = [{"config": rng.choice(CONFIGS), "account": ACCOUNT, "quoted": OUR_STAMP, "ours": OUR_STAMP + 1 + i,
              "envelope": _envelope(rng, i)} for i in range(800)]
    expected = run_baseline(_ENVELOPES, cases)
    memories: dict[tuple[str, bool], Memory] = {}
    taken = 0
    for case, want in zip(cases, expected, strict=True):
        groups, mention = case["config"]
        policy = Policy(ACCOUNT, frozenset(g for g in groups.split(",") if g), mention)
        memory = memories.setdefault((groups, mention), Memory())
        memory.sent_one(OUR_STAMP)
        memory.sent_one(case["ours"])
        inbound = translate({"envelope": case["envelope"]}, policy, memory)
        got = None
        if inbound is not None and inbound.addressed:
            got = {"keys": [_unescaped(session_key(inbound.chat, inbound.sender, KeyPolicy(group_per_user=g),
                                                   "default")) for g in (True, False)],
                   "text": inbound.text, "reply_to": inbound.reply_to, "reply_text": inbound.reply_text,
                   "own": inbound.reply_own, "files": len(inbound.media)}
        assert got == want, case
        taken += got is not None
    assert taken > 250
