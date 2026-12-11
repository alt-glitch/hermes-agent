"""Google Chat against `main`: what a reply looks like, and which conversation a message lands in.

1. Rendering: a corpus of replies and 800 seeded Markdown soups through `main`'s
   `plugins.platforms.google_chat.cards.format_message` and the rewrite's `_format.render` must give the
   same text byte for byte, except where `main` left its NUL placeholder in the output (inline code
   inside a heading, bold or link: GD-02); there the rewrite holds the code instead and no NUL.
2. Events: seeded sequences of Pub/Sub payloads (native, Workspace Add-ons and relay shapes; DMs and
   spaces; top-level messages, replies in a thread, messages in threads the bot answered in; slash
   commands; other bots; repeats) go through `main`'s `GoogleChatAdapter._prepare_inbound` and
   `_build_message_event` (one adapter, one home, so its `google_chat_thread_counts.json` evolves as in
   use, the bot's replies counted with `_track_outbound_thread`) and through the rewrite's `event_of`
   and `translate` over one `ThreadCounts`. Both must take the same payloads (a repeat `main` drops in
   memory reaches the rewrite's ledger under the key it already holds), and for each taken one the
   text and `main`'s `build_session_key` of its `SessionSource` must equal the rewrite's text and
   `session_key`, byte for byte, under both group policies.

`main`'s adapter cannot be pointed at a stand-in (it speaks gRPC Pub/Sub through `google-cloud-pubsub`),
so delivery and replies are judged by `test_platform_google_chat.py` against `main`'s recorded behavior.
Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""
from __future__ import annotations

import random
import tempfile
from pathlib import Path
from typing import Any

from baseline import requires_baseline, run_baseline

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.platforms.google_chat._format import render
from hermes.gateway.platforms.google_chat._inbound import Message, ThreadCounts, event_of, translate

CORPUS = [
    "Sure! I've set a reminder for 5 p.m. tomorrow.",
    "**Berlin, today**\n\n- 🌤️ Partly cloudy\n- 💨 Wind 12 km/h\n\nGood day for a walk!",
    "To undo:\n\n```bash\ngit reset --soft HEAD~1\n```\n\nThen check with `git status`.",
    "## Pancakes\n\n**Ingredients**\n- 200 g flour\n1. Whisk.", "```python\nx  =  1  # **not** bold\n```",
    "See [the docs](https://example.com/a) and [x](<y>) and ![img](https://i.png)", "***both*** and **one**",
    "# Title\n## Section **bold** here\n###### Deep\n#hashtag", "text​with‍zero️width  and   spaces",
    "**unclosed bold and *unclosed italic", "trailing ``` fence ```", "*", "**", "***", "`", "", "#", "# ",
    "# use `ls` here", "**run `ls` first**", "[`code`](https://x.io)", "**[a](b)**", "a  `b  c`  d",
]
TOKENS = ["word", " ", "  ", "\n", "**", "***", "*", "_", "~", "`", "```", "```py\n", "\n```\n", "# ", "## ", "#",
          "[", "](", ")", "[a](http://b)", "<", "|", "​", "️", "😀", "x2", "\t", "\\"]

_FORMAT = r"""
import json, sys
from plugins.platforms.google_chat.cards import format_message
print(json.dumps([format_message(text) for text in json.load(sys.stdin)]))
"""

_EVENTS = r"""
import asyncio, json, sys
from gateway.config import PlatformConfig
from gateway.session import build_session_key
from plugins.platforms.google_chat.adapter import GoogleChatAdapter
adapter = GoogleChatAdapter(PlatformConfig(enabled=True, extra={"project_id": "p",
                                                                  "subscription_name": "projects/p/subscriptions/s"}))
captured = []
adapter._submit_on_loop = captured.append              # the loop hand-off: keep what would be dispatched
adapter._dispatch_message = lambda *prepared: prepared
class Delivery:
    def __init__(self, envelope, ce_type):
        self.data, self.attributes = json.dumps(envelope).encode(), {"ce-type": ce_type} if ce_type else {}
    def ack(self): pass
    def nack(self): pass
out = []
for step in json.load(sys.stdin):
    if step["kind"] == "reply":
        adapter._track_outbound_thread(step["space"], {"thread": {"name": step["thread"]}})
        out.append(None)
        continue
    captured.clear()
    adapter._handle_pubsub_message(Delivery(step["envelope"], step["ce_type"]))
    if not captured:
        out.append(None)
        continue
    event = asyncio.run(adapter._build_message_event(*captured[0]))
    out.append({"text": event.text, "keys": [build_session_key(event.source, group_sessions_per_user=g)
                                             for g in (True, False)]})
print(json.dumps(out))
"""


def _soup(rng: random.Random) -> str:
    return "".join(rng.choice(TOKENS) for _ in range(rng.randint(1, 30)))


@requires_baseline
def test_rendering_matches_main() -> None:
    rng = random.Random(11)
    texts = CORPUS + [_soup(rng) for _ in range(800)]
    expected = run_baseline(_FORMAT, texts)
    leaked = 0
    for text, want in zip(texts, expected, strict=True):
        got = render(text)
        if "\x00" in want:   # GD-02: main's placeholder reached the user
            leaked += 1
            assert "\x00" not in got and len(got) <= len(text), text
            continue
        assert got == want, text
    assert 0 < leaked < len(texts) // 4


def _message(rng: random.Random, index: int, space: str, dm: bool, thread: str) -> dict[str, Any]:
    user = rng.choice(["users/1", "users/2"])
    text = rng.choice(["hello", "  spaced  ", "/new", "", "what's up"])
    message: dict[str, Any] = {
        "name": f"{space}/messages/m{index}", "text": text, "createTime": "2026-12-11T10:00:00.5Z",
        "sender": {"name": user, "email": f"{user[6:]}@example.com" if rng.random() < 0.8 else "",
                   "displayName": rng.choice(["Ada", ""]), "type": "BOT" if rng.random() < 0.1 else "HUMAN"},
        "thread": {"name": thread}}
    if rng.random() < 0.7:
        message["argumentText"] = text.replace("hello", " hello there ")
    if rng.random() < 0.1:
        message["slashCommand"] = {"commandId": rng.choice(["1", "7"])}
    return message


def _step(rng: random.Random, index: int, threads: dict[str, list[str]]) -> dict[str, Any]:
    space = rng.choice(["spaces/DM1", "spaces/DM2", "spaces/TEAM"])
    dm = space != "spaces/TEAM"
    known = threads.setdefault(space, [])
    thread = rng.choice(known) if known and rng.random() < 0.5 else f"{space}/threads/t{index}"
    known.append(thread)
    if rng.random() < 0.2:
        return {"kind": "reply", "space": space, "thread": thread}
    space_obj = {"name": space, "spaceType": "DIRECT_MESSAGE" if dm else "SPACE", "displayName": "" if dm else "Team"}
    message = _message(rng, index, space, dm, thread)
    shape = rng.choice(["native", "addons", "relay", "other"])
    if shape == "native":
        envelope: dict[str, Any] = {"type": "MESSAGE", "message": message, "space": space_obj}
    elif shape == "addons":
        envelope = {"chat": {"messagePayload": {"message": message, "space": space_obj}}}
    elif shape == "relay":
        envelope = {"event_type": "MESSAGE", "sender_email": message["sender"]["email"], "text": message["text"],
                    "thread_name": thread, "space_name": space, "space_type": space_obj["spaceType"],
                    "message_name": message["name"], "sender_type": message["sender"]["type"]}
    else:
        envelope = {"type": rng.choice(["ADDED_TO_SPACE", "CARD_CLICKED"]), "message": message, "space": space_obj}
    ce_type = rng.choice(["", "", "google.workspace.chat.message.v1.created",
                          "google.workspace.chat.membership.v1.created", "google.workspace.chat.card.v1.clicked"])
    return {"kind": "message", "envelope": envelope, "ce_type": ce_type}


@requires_baseline
def test_intake_and_session_keys_match_main() -> None:
    rng = random.Random(5)
    threads: dict[str, list[str]] = {}
    steps: list[dict[str, Any]] = []
    for index in range(500):
        earlier = [step for step in steps if step["kind"] == "message"]
        steps.append(dict(rng.choice(earlier)) if earlier and rng.random() < 0.1 else _step(rng, index, threads))
    expected = run_baseline(_EVENTS, steps)
    counts = ThreadCounts(Path(tempfile.mkdtemp(prefix="gchat-diff-")) / "google_chat_thread_counts.json")
    seen: dict[str, tuple[str, ...]] = {}
    taken = repeats = 0
    for index, (step, want) in enumerate(zip(steps, expected, strict=True)):
        if step["kind"] == "reply":
            counts.bump(step["space"], step["thread"])
            continue
        event = event_of(step["envelope"], step["ce_type"])
        if not isinstance(event, Message):
            assert want is None, step
            continue
        inbound = translate(event, counts, 0.0, str(index)).inbound
        keys = tuple(session_key(inbound.chat, inbound.sender, KeyPolicy(group_per_user=g), "default")
                     for g in (True, False))
        if inbound.message_id in seen and want is None:   # main's in-memory dedupe; the ledger holds the first
            repeats += 1
            continue
        assert want == {"text": inbound.text, "keys": list(keys)}, step
        seen[inbound.message_id] = keys
        taken += 1
    assert taken > 150 and repeats > 10
