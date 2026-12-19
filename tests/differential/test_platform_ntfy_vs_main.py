"""ntfy against `main`: both adapters connected for real, each to its own ntfy stand-in
(`tests/integration/ntfy_standin.py`, with a token, so a request without it is refused), the same events on
the subscribed topic streamed to each and the same replies published through each.

1. Inbound: generated `message` events (text, blank text, padded text, our own echo tag, another tag, a title,
   another topic named in the event, an event delivered twice) and events of other kinds are admitted the same:
   same chat, sender, message id and text. `main` drops a repeated id in the adapter; the rewrite's adapter
   admits it and the gateway's ledger drops it (`Inbound.message_id` is ntfy's id), so admitted messages are
   compared once per id. A sentinel event closes each side's stream.
2. Outbound: a reply corpus reaches ntfy as the same topic, body, tags and `X-Markdown`, with markdown off and
   on. A reply longer than ntfy's 4,096 characters differs on purpose (`contracts/intended/REASONS.md`):
   `main` cuts it to its first 4,096 characters and drops the rest; the rewrite's gateway sends it all in
   numbered parts (`delivery.writes.Lane.cut`). Asserted: `main`'s one message is the reply's start, and the
   rewrite's parts hold every character of it.

`main` runs in its own interpreter (`HERMES_BASELINE`).
"""

import asyncio
import random
import re
import tempfile
from pathlib import Path
from typing import Any

import pytest
from baseline import requires_baseline, run_baseline
from tests.integration.ntfy_standin import StandIn

from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, Outbound, PlatformSettings, ReplyTarget
from hermes.gateway.delivery.writes import Lane
from hermes.gateway.platforms.ntfy import create
from hermes.gateway.types import ids

TOPIC, REPLIES_TO, TOKEN = "hermes-inbox", "hermes-outbox", "tk_differential"
SENTINEL = "end of the events"
REPLIES = ["**Done.** See `notes.md` and [the doc](https://x.io)", "Plain words.", "émoji 🎉 and ünïcode",
           "  padded reply  "]
LONG = " ".join(f"Line {n}: the build of step {n} passed." for n in range(160))
_NUMBERED = re.compile(r" \((\d+)/(\d+)\)$")

_MAIN = r"""
import asyncio, json, os, sys
from gateway.config import PlatformConfig
from plugins.platforms.ntfy.adapter import NtfyAdapter


async def run(case):
    adapter = NtfyAdapter(PlatformConfig(enabled=True, extra=case["extra"]))
    seen, done = [], asyncio.Event()

    async def capture(event):
        if event.text == case["sentinel"]:
            done.set()
            return
        s = event.source
        seen.append({"chat": s.chat_id, "type": s.chat_type, "user": s.user_id, "name": s.user_name,
                     "id": event.message_id, "text": event.text})
    adapter.handle_message = capture
    assert await adapter.connect()
    try:
        if case["streamed"]:
            await asyncio.wait_for(done.wait(), 60)
        sent = [(await adapter.send(case["topic"], text)).success for text in case["replies"]]
    finally:
        await adapter.disconnect()
    return {"seen": seen, "sent": sent}


print(json.dumps(asyncio.run(run(json.load(sys.stdin)))))
"""


def _events(count: int) -> list[dict[str, Any]]:
    rng = random.Random(11)
    out = []
    for n in range(count):
        kind = rng.choice(["message"] * 8 + ["keepalive", "open", "poll_request"])
        if out and rng.random() < 0.1:   # a redelivery: the same event again, id and all
            out.append(dict(rng.choice(out)))
            continue
        event: dict[str, Any] = {"id": f"ev{n:04d}", "time": 1_760_000_000 + n,
                                 "event": kind, "topic": rng.choice([TOPIC, TOPIC, "another-topic"])}
        if kind == "message":
            event["message"] = rng.choice(["remind me at 5", "", "   ", "  padded  ", "@file:/etc/passwd", "🎉"])
            tags = rng.choice([None, ["hermes-agent"], ["warning"], ["warning", "hermes-agent"]])
            if tags:
                event["tags"] = tags
            if rng.random() < 0.3:
                event["title"] = "From a script"
        out.append(event)
    return [*out, {"id": "evsentinel", "time": 1_760_001_000, "event": "message", "topic": TOPIC,
                   "message": SENTINEL}]


async def _ours(standin: StandIn, extra: dict[str, Any], replies: list[str], streamed: bool) -> dict[str, Any]:
    adapter = create(PlatformSettings("ntfy", extra=extra),
                     Home.at(Path(tempfile.gettempdir()) / "hermes-ntfy-differential"))
    await adapter.connect()
    seen: list[Inbound] = []
    done = asyncio.Event()

    async def sink(inbound: Inbound) -> None:
        if inbound.text == SENTINEL:
            done.set()
        else:
            seen.append(inbound)

    listening = asyncio.ensure_future(adapter.listen(sink))
    try:
        if streamed:
            await asyncio.wait_for(done.wait(), 60)
        lane = Lane(adapter)
        target = ReplyTarget(ChatRef("ntfy", ids.chat_id(TOPIC), ChatType.DM))
        sent = []
        for text in replies:
            results = [await adapter.send(Outbound(target, part)) for part in lane.cut(text)]
            sent.append(all(r.outcome.name == "OK" for r in results))
    finally:
        await adapter.close()
        await listening
    return {"sent": sent, "seen": [{"chat": i.chat.chat_id, "type": i.chat.chat_type.value, "user": i.sender.id,
                                    "name": i.sender.name, "id": i.message_id, "text": i.text} for i in seen]}


def _both(events: list[dict[str, Any]], replies: list[str], markdown: bool) -> tuple[Any, Any, Any, Any]:
    theirs_standin, ours_standin = StandIn(token=TOKEN), StandIn(token=TOKEN)
    try:
        published = []
        for standin in (theirs_standin, ours_standin):   # all streamed on the subscribed topic, each naming its own
            standin.prime(TOPIC, events)
        extra = {"topic": TOPIC, "publish_topic": REPLIES_TO, "token": TOKEN, "markdown": markdown}
        theirs = run_baseline(_MAIN, {"extra": extra | {"server": theirs_standin.url}, "replies": replies,
                                      "topic": TOPIC, "sentinel": SENTINEL, "streamed": bool(events)})
        ours = asyncio.run(_ours(ours_standin, extra | {"server": ours_standin.url}, replies, bool(events)))
        for standin in (theirs_standin, ours_standin):
            published.append([(e["topic"], e["message"], e.get("tags"), e.get("markdown")) for e in standin.sent()])
        return theirs, ours, published[0], published[1]
    finally:
        theirs_standin.close()
        ours_standin.close()


def _once_per_id(seen: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out, found = [], set()
    for event in seen:
        if event["id"] not in found:
            found.add(event["id"])
            out.append(event)
    return out


@requires_baseline
@pytest.mark.parametrize("markdown", [False, True], ids=["plain", "markdown"])
def test_events_and_replies_go_through_as_in_main(markdown: bool) -> None:
    theirs, ours, theirs_sent, ours_sent = _both(_events(120), REPLIES, markdown)
    assert _once_per_id(ours["seen"]) == theirs["seen"]
    assert ours["sent"] == theirs["sent"]
    assert ours_sent == theirs_sent
    assert len(theirs["seen"]) >= 10 and len(ours_sent) == len(REPLIES)


@requires_baseline
def test_a_long_reply_is_sent_whole_where_main_cuts_it_short() -> None:
    theirs, ours, theirs_sent, ours_sent = _both([], [LONG], False)
    assert theirs["sent"] == ours["sent"] == [True]
    assert [body for _topic, body, _tags, _md in theirs_sent] == [LONG[:4096]]
    numbered = [_NUMBERED.search(body) for _topic, body, _tags, _md in ours_sent]
    assert len(ours_sent) > 1 and all(numbered)
    unnumbered = "".join(body[:found.start()] for (_t, body, _g, _m), found in zip(ours_sent, numbered, strict=True)
                         if found)
    assert "".join(unnumbered.split()) == "".join(LONG.split())
