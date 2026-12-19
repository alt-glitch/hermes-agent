"""SMS (Twilio) against `main`: both adapters connected for real, each against its own Twilio stand-in
(`tests/integration/twilio_standin.py`), the same webhook posts made to each side's server and the same replies
sent through each.

1. Inbound: generated posts (signed for the public URL, for it with the default port added, for the wrong URL,
   with the wrong token, unsigned; from the user, from our own number, with an empty body; a repeated
   `MessageSid`) answer with the same HTTP status on both sides, and both admit the same messages with the same
   chat, sender, message id and text. `main` drops a repeated `MessageSid` in the adapter; the rewrite's adapter
   admits it and the gateway's ledger drops it (`Inbound.message_id` is the sid), so admitted messages are
   compared once per sid.
2. Outbound: a reply corpus (Markdown, emoji) reaches Twilio as the same `From`, `To` and `Body`; a reply longer
   than one 1,600-character message as the same number of numbered messages with the same words. `main`'s `send`
   strips and cuts in the adapter; the rewrite's gateway cuts (`delivery.writes.Lane.cut`, the adapter's caps)
   and the adapter strips each part. A long reply full of Markdown is cut from its source, so it can take one
   message more than on `main` (a strict xfail, plans/gateway-platforms.md item 13).

`main` runs in its own interpreter (`HERMES_BASELINE`); its module constant `TWILIO_API_BASE` is rebound to its
stand-in in that process, as the LINE rig rebinds LINE's hosts (nothing in `main`'s tree changes).
"""

import asyncio
import random
import re
import socket
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import pytest
from baseline import requires_baseline, run_baseline
from tests.integration.twilio_standin import StandIn, signature
from tests.integration.waiting import until_async

from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, Outbound, PlatformSettings, ReplyTarget
from hermes.gateway.delivery.writes import Lane
from hermes.gateway.platforms.sms import create
from hermes.gateway.types import ids

NUMBER = "+15559990000"
TOKEN = "auth-token"
USER = "+15550001111"
PUBLIC = "https://sms.example.com/webhooks/twilio"
LONG = " ".join(f"Paragraph {n}: step {n} of the plan to follow." for n in range(80))
MARKED = " ".join(f"Paragraph {n}: **step** `{n}` of the [plan](https://x.io/{n}) to follow." for n in range(60))
REPLIES = ["**Done.** See `notes.md` and [the doc](https://x.io)", "# Title\n- one\n- two\n\n```\ncode()\n```",
           "Plain words, nothing to strip.", "émoji 🎉 and ünïcode"]
_NUMBERED = re.compile(r" \((\d+)/(\d+)\)$")

_MAIN = r"""
import asyncio, json, os, sys, urllib.error, urllib.request
from gateway.config import PlatformConfig
from plugins.platforms.sms import adapter as sms


def post(port, body, headers):
    request = urllib.request.Request(f"http://127.0.0.1:{port}/webhooks/twilio", data=body.encode(), method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded", **headers})
    try:
        with urllib.request.urlopen(request, timeout=30) as reply:
            return reply.status
    except urllib.error.HTTPError as error:
        return error.code


async def run(case):
    os.environ.update(case["env"])
    sms.TWILIO_API_BASE = case["api"]
    adapter = sms.SmsAdapter(PlatformConfig(enabled=True))
    seen = []

    async def capture(event):
        s = event.source
        seen.append({"chat": s.chat_id, "type": s.chat_type, "user": s.user_id, "name": s.user_name,
                     "id": event.message_id, "text": event.text})
    adapter.handle_message = capture
    assert await adapter.connect()
    try:
        statuses = [await asyncio.to_thread(post, case["port"], p["body"], p["headers"]) for p in case["posts"]]
        await asyncio.gather(*list(adapter._background_tasks))
        sent = [(await adapter.send(case["to"], text)).success for text in case["replies"]]
    finally:
        await adapter.disconnect()
    return {"statuses": statuses, "seen": seen, "sent": sent}


print(json.dumps(asyncio.run(run(json.load(sys.stdin)))))
"""


def _port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _bound(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _posts(token: str, count: int) -> list[dict[str, Any]]:
    """Webhook posts as Twilio and others would make them: the form body and the headers."""
    rng = random.Random(7)
    out = []
    for n in range(count):
        fields = {"From": rng.choice([USER, USER, "+15552223333", NUMBER, ""]), "To": NUMBER,
                  "Body": rng.choice(["remind me at 5", "  padded  ", "", "@file:/etc/passwd", "🎉"]),
                  "MessageSid": rng.choice([f"SM{n:032d}", "SMrepeat"]), "AccountSid": "AC123", "NumMedia": "0"}
        how = rng.choice(["signed", "signed", "signed", "port", "local", "token", "none"])
        url = {"port": PUBLIC.replace("sms.example.com", "sms.example.com:443"),
               "local": "http://127.0.0.1/webhooks/twilio"}.get(how, PUBLIC)
        headers = {} if how == "none" else {
            "X-Twilio-Signature": signature("wrong-token" if how == "token" else token, url, fields)}
        out.append({"body": urllib.parse.urlencode(fields), "headers": headers})
    return out


def _post(port: int, post: dict[str, Any]) -> int:
    request = urllib.request.Request(f"http://127.0.0.1:{port}/webhooks/twilio", data=post["body"].encode(),
                                     method="POST", headers={"Content-Type": "application/x-www-form-urlencoded",
                                                             **post["headers"]})
    try:
        with urllib.request.urlopen(request, timeout=30) as reply:
            return reply.status
    except urllib.error.HTTPError as error:
        return error.code


def _env(standin: StandIn, port: int) -> dict[str, str]:
    return {"TWILIO_ACCOUNT_SID": standin.account, "TWILIO_AUTH_TOKEN": standin.token,
            "TWILIO_PHONE_NUMBER": NUMBER, "SMS_WEBHOOK_URL": PUBLIC, "SMS_WEBHOOK_PORT": str(port)}


async def _ours(standin: StandIn, posts: list[dict[str, Any]], replies: list[str]) -> dict[str, Any]:
    port = _port()
    settings = PlatformSettings("sms", extra={"base_url": standin.url}, secrets=_env(standin, port))
    adapter = create(settings, Home.at(Path(tempfile.gettempdir()) / "hermes-sms-differential"))
    await adapter.connect()
    seen: list[Inbound] = []

    async def sink(inbound: Inbound) -> None:
        seen.append(inbound)

    listening = asyncio.ensure_future(adapter.listen(sink))
    try:
        await until_async(lambda: _bound(port), why="the webhook server never bound its port")
        statuses = [await asyncio.to_thread(_post, port, post) for post in posts]
        lane = Lane(adapter)
        target = ReplyTarget(ChatRef("sms", ids.chat_id(USER), ChatType.DM))
        sent = []
        for text in replies:
            results = [await adapter.send(Outbound(target, part)) for part in lane.cut(text)]
            sent.append(all(r.outcome.name == "OK" for r in results))
    finally:
        await adapter.close()
        await listening
    return {"statuses": statuses, "sent": sent,
            "seen": [{"chat": i.chat.chat_id, "type": i.chat.chat_type.value, "user": i.sender.id,
                      "name": i.sender.name, "id": i.message_id, "text": i.text} for i in seen]}


def _once_per_sid(seen: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out, ids_seen = [], set()
    for event in seen:
        if event["id"] not in ids_seen:
            ids_seen.add(event["id"])
            out.append(event)
    return out


def _both(posts: list[dict[str, Any]], replies: list[str]) -> tuple[dict[str, Any], dict[str, Any], list[Any],
                                                                   list[Any]]:
    """What each side's adapter did with *posts* and *replies*, and what each stand-in Twilio was sent."""
    theirs_standin, ours_standin = StandIn(token=TOKEN), StandIn(token=TOKEN)
    try:
        theirs = run_baseline(_MAIN, {"env": _env(theirs_standin, port := _port()), "port": port,
                                      "api": theirs_standin.url, "posts": posts, "to": USER, "replies": replies})
        ours = asyncio.run(_ours(ours_standin, posts, replies))
        return theirs, ours, [(m["From"], m["To"], m["Body"]) for m in theirs_standin.sent()], \
            [(m["From"], m["To"], m["Body"]) for m in ours_standin.sent()]
    finally:
        theirs_standin.close()
        ours_standin.close()


@requires_baseline
def test_posts_and_replies_reach_twilio_and_the_agent_as_in_main() -> None:
    theirs, ours, theirs_sent, ours_sent = _both(_posts(TOKEN, 80), REPLIES)
    assert ours["statuses"] == theirs["statuses"]
    assert _once_per_sid(ours["seen"]) == theirs["seen"]
    assert ours["sent"] == theirs["sent"]
    assert ours_sent == theirs_sent
    assert len(theirs["seen"]) >= 10 and len(ours_sent) == len(REPLIES)


def _unnumbered(sent: list[Any]) -> tuple[list[tuple[str, str, int, int]], str]:
    """The parts of one long reply as (From, To, i, n), and its characters but whitespace, the numbering taken off
    (a cut inside a word or at a space keeps every other character)."""
    parts, words = [], []
    for sender, to, body in sent:
        found = _NUMBERED.search(body)
        assert found is not None, body
        parts.append((sender, to, int(found[1]), int(found[2])))
        words.append(body[:found.start()])
    return parts, "".join("".join(words).split())


@requires_baseline
@pytest.mark.parametrize("reply", [LONG, "a" * 1601], ids=["words", "one-word"])
def test_a_long_reply_is_cut_into_as_many_numbered_messages_as_in_main(reply: str) -> None:
    """The same number of messages, each numbered ` (i/n)`, holding the same words. Where each cut falls differs
    by a few characters: `main` keeps 10 characters for the numbering, the gateway's cut (`Lane.cut`) what the
    widest numbering of the platform's most parts takes."""
    _theirs, _ours, theirs_sent, ours_sent = _both([], [reply])
    assert _unnumbered(ours_sent) == _unnumbered(theirs_sent)
    assert len(ours_sent) > 1


@requires_baseline
@pytest.mark.xfail(strict=True, reason="plans/gateway-platforms.md item 13: main strips Markdown before it cuts a "
                   "long reply at 1,600 characters; the rewrite's gateway cuts the Markdown source "
                   "(delivery.writes.Lane), so a long marked-up reply takes more messages than on main")
def test_a_long_marked_up_reply_takes_as_many_messages_as_in_main() -> None:
    _theirs, _ours, theirs_sent, ours_sent = _both([], [MARKED])
    assert ours_sent == theirs_sent
