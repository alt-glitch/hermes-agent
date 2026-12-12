"""WhatsApp (bridge) against `main`, on the same inputs, in `main`'s own interpreter.

1. Markup: `main`'s `WhatsAppBehaviorMixin.format_message` and the rewrite's `render` give the same
   text for a corpus of model replies and for generated Markdown soups (inputs holding NUL are left
   out: there `main` swaps text for code through its fixed placeholders, GD-02, which the property
   test covers).
2. Intake and keys: bridge events (DMs and groups; phone JIDs, LIDs, device ids and `+` forms; with
   and without the session dir's `lid-mapping` files; policies, mention rules) go through `main`'s
   `WhatsAppAdapter._build_message_event` and `build_session_key`, and through the rewrite's
   `translate` and `session_key`. Both must take or drop the same events (the rewrite hands an
   unaddressed group message on marked `addressed=False`, which the gateway drops), give the same
   text, reply fields and session key byte for byte.

Skipped unless `HERMES_BASELINE` is set (see `baseline.py`).
"""
# ruff: noqa: RUF001 -- the inputs hold the look-alike spaces models write

import json
import random
import re
import tempfile
from pathlib import Path
from typing import Any

from baseline import requires_baseline, run_baseline

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.platforms.whatsapp.inbound import Gate, Where, translate
from hermes.gateway.platforms.whatsapp.markup import render
from hermes.gateway.platforms.whatsapp.settings import ids

CORPUS = [
    "Sure! I've set a reminder for 5 p.m. tomorrow.",
    "**Berlin, today**\n\n- 🌤️ Partly cloudy\n- 💨 Wind 12 km/h\n\nGood day for a walk!",
    "To undo:\n\n```bash\ngit reset --soft HEAD~1\n```\n\nThen check with `git status`.",
    "## Pancakes\n\n**Ingredients**\n- 200 g flour\n* 2 eggs\n\n1. Whisk *gently*.\n2. Fry.",
    "### Summary\n\nThe PR fixes **two bugs**: a race in `worker.py` (see _line 42_) and ~~a typo~~.",
    "# **Bold title**\n__also bold__ and *it* and * not italic * and **unclosed",
    "See [the docs](https://example.com/a_(b)) or [x](y).",
    "Use `*args, **kwargs`, `[x](y)` and ```inline fence``` freely.",
    "```python\ndef f(*a, **k):\n    return a  # *not* italic\n```\n**after**",
    "Unclosed fence:\n```\ncode *here*\n",
    "Odd spaces and​zero⁠width﻿ here　.",
    "*a* *b* **c** ***d*** ****e**** *f g* *\n*",
    "~~strike~~ ~single~ ___triple___ __a__b__",
    "#Not a heading\n####### seven\n# H1 *x*\n   # indented",
    "**bold `code` bold** and *it `c` it*",
]
_CODE = r"""
import json, sys
from gateway.platforms.whatsapp_common import WhatsAppBehaviorMixin
class Fmt(WhatsAppBehaviorMixin):
    pass
fmt = Fmt()
print(json.dumps([fmt.format_message(text) for text in json.load(sys.stdin)]))
"""


def _soups(count: int) -> list[str]:
    rng = random.Random(11)
    tokens = ["word", " ", "\n", "**", "__", "*", "_", "~~", "~", "`", "```", "```py\n", "\n```\n", "# ", "## ",
              "[", "]", "(", ")", "[t](u)", "😀", " ", "​", "- ", "x2", "\\"]
    return ["".join(rng.choice(tokens) for _ in range(rng.randint(0, 40))) for _ in range(count)]


def _sanitized(text: str) -> str:
    text = re.sub("[\u200b\u2060\u2063\ufeff]", "", text)
    return re.sub("[\u00a0\u1680\u180e\u2000-\u200a\u202f\u205f\u3000]", " ", text)


@requires_baseline
def test_markup_matches_main() -> None:
    texts = CORPUS + _soups(3000)
    expected = run_baseline(_CODE, texts)
    leaked = joined = 0
    for text, want in zip(texts, expected, strict=True):
        fences = re.findall(r"```[\s\S]*?```", _sanitized(text))
        if "\x00" in want:
            # `main` showed its own placeholder where an inline span held a fence's token (GD-02): the
            # rewrite shows the code the placeholder stood for, and is otherwise the same.
            leaked += 1
            want = re.sub(r"\x00FENCE(\d+)\x00", lambda match, fences=fences: fences[int(match.group(1))], want)
        if "`[```" in text and re.findall(r"```[\s\S]*?```", want) != fences:
            # Link conversion erased the opening bracket and joined a stray tick to the fence.
            # Preserve every other character of the original comparison, including the link.
            joined += 1
            assert "````" in want
            want = want.replace("````", "` ```", 1)
            assert re.findall(r"```[\s\S]*?```", want) == fences
        assert render(text) == want, text
    assert joined == 2
    assert leaked < len(texts) // 20


PHONE, LID, OTHER, OTHER_LID = "15551234567", "99990001234", "4915112345678", "77770004321"
BOTS = ["15550001111:7@s.whatsapp.net", "88880001111:7@lid"]
_INTAKE = r"""
import asyncio, json, os, sys
from pathlib import Path
from gateway.config import PlatformConfig
from gateway.session import build_session_key
from plugins.platforms.whatsapp.adapter import WhatsAppAdapter
WhatsAppAdapter._DEFAULT_BRIDGE_DIR = Path("/nonexistent-bridge")   # no write probe into the checkout
out = []
for case in json.load(sys.stdin):
    for name in ("WHATSAPP_DM_POLICY", "WHATSAPP_GROUP_POLICY", "WHATSAPP_ALLOWED_USERS", "WHATSAPP_REQUIRE_MENTION",
                 "WHATSAPP_ALLOW_ALL_USERS", "WHATSAPP_GROUP_ALLOWED_USERS", "WHATSAPP_MENTION_PATTERNS"):
        os.environ.pop(name, None)
    os.environ.update(case["env"])
    adapter = WhatsAppAdapter(PlatformConfig(enabled=True, extra=case["extra"]))
    event = asyncio.run(adapter._build_message_event(case["event"]))
    if event is None:
        out.append(None)
        continue
    out.append({"key": build_session_key(event.source), "text": event.text, "reply_to": event.reply_to_message_id,
                "reply_text": event.reply_to_text, "own": event.reply_to_is_own_message})
print(json.dumps(out))
"""


def _event(rng: random.Random, index: int) -> dict[str, Any]:
    group = rng.random() < 0.5
    person = rng.choice([f"{PHONE}@s.whatsapp.net", f"{LID}@lid", f"{PHONE}:12@s.whatsapp.net", f"{LID}:3@lid",
                         f"{OTHER}@s.whatsapp.net", f"{OTHER_LID}@lid", PHONE])
    chat = rng.choice(["120363001234567890@g.us", "120363009999@g.us"]) if group else rng.choice(
        [person, f"{PHONE}@s.whatsapp.net", f"{LID}@lid", "status@broadcast", "123@newsletter"])
    body = rng.choice(["hello", "/new", "@15550001111, what is up?", "ping 15550001111", "hey bot", "  ",
                       "@88880001111 hi", "[ptt received]"])
    quoted = rng.random() < 0.3
    return {"messageId": f"3EB0{index:05d}", "chatId": chat, "senderId": person, "senderName": "Alice",
            "chatName": "Chat", "isGroup": group, "body": body, "hasMedia": False, "mediaType": "", "mime": "",
            "mediaUrls": [], "mentionedIds": rng.choice([[], ["15550001111@s.whatsapp.net"], ["1@lid"]]),
            "quotedMessageId": "3EB0Q" if quoted else None,
            "quotedParticipant": rng.choice([BOTS[0], "4400@s.whatsapp.net"]) if quoted else None,
            "quotedText": "earlier" if quoted else "", "hasQuotedMessage": quoted, "quotedMediaUrls": [],
            "botIds": BOTS, "fromOwner": rng.random() < 0.1, "timestamp": 1760000000}


def _config(rng: random.Random) -> tuple[dict[str, str], dict[str, Any]]:
    env = {"WHATSAPP_DM_POLICY": rng.choice(["pairing", "allowlist", "open", "disabled"]),
           "WHATSAPP_GROUP_POLICY": rng.choice(["pairing", "open", "allowlist"]),
           "WHATSAPP_ALLOWED_USERS": rng.choice(["", PHONE, f"+{PHONE}", LID, "*"]),
           "WHATSAPP_ALLOW_ALL_USERS": rng.choice(["", "true"]),
           "WHATSAPP_GROUP_ALLOWED_USERS": rng.choice(["", "120363001234567890@g.us"])}
    extra: dict[str, Any] = {}
    if rng.random() < 0.5:
        extra["require_mention"] = True
    if rng.random() < 0.2:
        extra["mention_patterns"] = ["hey bot"]
    return {k: v for k, v in env.items() if v}, extra


def _gate(env: dict[str, str], extra: dict[str, Any]) -> Gate:
    """The gate `_setup` builds from these settings (only the keys this test varies)."""
    return Gate(dm_policy=env.get("WHATSAPP_DM_POLICY", "pairing"), group_policy=env.get("WHATSAPP_GROUP_POLICY",
                                                                                         "pairing"),
                allow=ids(env.get("WHATSAPP_ALLOWED_USERS")), group_allow=ids(env.get("WHATSAPP_GROUP_ALLOWED_USERS")),
                open_dms=env.get("WHATSAPP_ALLOW_ALL_USERS") == "true",
                require_mention=bool(extra.get("require_mention")),
                patterns=tuple(re.compile(p, re.IGNORECASE) for p in extra.get("mention_patterns", [])))


@requires_baseline
def test_intake_and_session_keys_match_main() -> None:
    rng = random.Random(5)
    with tempfile.TemporaryDirectory(prefix="wa-diff-") as tmp:
        home = Path(tmp) / "home"
        session = home / "platforms" / "whatsapp" / "session"
        session.mkdir(parents=True)
        (session / f"lid-mapping-{PHONE}.json").write_text(json.dumps(LID))
        (session / f"lid-mapping-{LID}_reverse.json").write_text(json.dumps(PHONE))
        cases = []
        for index in range(800):
            env, extra = _config(rng)
            cases.append({"env": env, "extra": extra, "event": _event(rng, index)})
        expected = run_baseline(_INTAKE, cases, home=str(home))
        taken = 0
        for case, want in zip(cases, expected, strict=True):
            inbound = translate(case["event"], _gate(case["env"], case["extra"]), Where(session))
            got = None if inbound is None or not inbound.addressed else {
                "key": session_key(inbound.chat, inbound.sender, KeyPolicy(), "default"), "text": inbound.text,
                "reply_to": inbound.reply_to, "reply_text": inbound.reply_text, "own": inbound.reply_own}
            assert got == want, case
            taken += got is not None
        assert taken > 100
