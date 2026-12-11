"""BlueBubbles webhook intake against `main`, in `main`'s own interpreter.

600 generated webhook posts (each payload shape BlueBubbles has used: the record under `data` as an
object or a list, under `message`, or the payload itself; chat guids at the record, the payload or
`data.chats[0]`, identifiers only, none; DMs and groups by `isGroup` or `;+;`; the account's own
messages, tapbacks, other event types, attachments with and without text, wake words leading or
inside the text, custom and default patterns, with and without `require_mention`, and posts with a
wrong password) go through `main`'s `BlueBubblesAdapter._handle_webhook` (an aiohttp request built
from the same bytes; downloads, read receipts and the gateway's auth answered by fixed stand-ins)
and through the rewrite's webhook handler's parts (`_inbound.parse`, `translate`, the password
check). Both answer the same status, take or drop the same messages, and for each taken one give
the same text, message id, reply id, file count and session key under both `group_sessions_per_user`
settings.

Not compared: `main`'s opt-in spoken wake word for voice memos (not reproduced, see the report).
Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""
from __future__ import annotations

import hmac
import json
import random
from typing import Any

from baseline import requires_baseline, run_baseline

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.platforms.bluebubbles._inbound import Gate, parse, translate, wake_words

PASSWORD = "s3cret pass"

_CODE = r"""
import asyncio, json, sys
from multidict import CIMultiDict, MultiDict
from gateway.config import PlatformConfig
from gateway.session import build_session_key
from plugins.platforms.bluebubbles.adapter import BlueBubblesAdapter

class Request:
    def __init__(self, query, body):
        self.query, self.headers, self._body = MultiDict(query), CIMultiDict(), body
    async def read(self):
        return self._body

async def run(case):
    extra = {"server_url": "http://127.0.0.1:9", "password": "s3cret pass", "require_mention": case["mention"]}
    if case["patterns"] is not None:
        extra["mention_patterns"] = case["patterns"]
    adapter = BlueBubblesAdapter(PlatformConfig(enabled=True, extra=extra))
    adapter.send_read_receipts = False
    adapter._is_sender_authorized = lambda *a, **k: True
    async def download(guid, meta):
        return "/tmp/x-" + guid
    adapter._download_attachment = download
    seen = []
    async def capture(event):
        seen.append(event)
    adapter.handle_message = capture
    response = await adapter._handle_webhook(Request({"password": case["password"]}, case["body"].encode()))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    out = {"status": response.status, "event": None}
    if seen:
        event = seen[0]
        out["event"] = {"keys": [build_session_key(event.source, group_sessions_per_user=g) for g in (True, False)],
                        "text": event.text, "id": event.message_id, "reply_to": event.reply_to_message_id,
                        "files": len(event.media_urls)}
    return out

print(json.dumps([asyncio.run(run(case)) for case in json.load(sys.stdin)]))
"""


def _record(rng: random.Random, index: int) -> dict[str, Any]:
    record: dict[str, Any] = {"guid": rng.choice([f"msg-{index}", "", None])}
    text = rng.choice(["hi there", "Hermes, what's up?", "hey hermes agent: do it", "@hermes", "ask Hermes later",
                       "", None, "  spaced  ", "robot: go"])
    record[rng.choice(["text", "text", "message", "body"])] = text
    chat = rng.choice(["iMessage;-;+15550001111", "iMessage;+;chat777", "SMS;-;a@b.co", None])
    where = rng.choice(["record", "chats", "snake", "none", "identifier"])
    if chat and where == "record":
        record["chatGuid"] = chat
    elif chat and where == "chats":
        record["chats"] = [{"guid": chat}]
    elif chat and where == "snake":
        record["chat_guid"] = chat
    elif where == "identifier":
        record["chatIdentifier"] = rng.choice(["+15550001111", "chat777"])
    sender = rng.choice(["+15550001111", "a@b.co", None])
    form = rng.choice(["handle", "sender", "from", "address"])
    if sender:
        record[form] = {"address": sender} if form == "handle" else sender
    if rng.random() < 0.3:
        record["isGroup"] = rng.choice([True, False])
    if rng.random() < 0.1:
        record[rng.choice(["isFromMe", "fromMe", "is_from_me"])] = True
    if rng.random() < 0.1:
        record["associatedMessageType"] = rng.choice([2000, 3003, 1000, "2001"])
    if rng.random() < 0.2:
        record["attachments"] = [{"guid": f"att-{index}", "mimeType": rng.choice(["image/jpeg", "", "video/mp4"]),
                                  "uti": rng.choice(["", "com.apple.coreaudio-format.caf"]), "transferName": "f"}]
    if rng.random() < 0.2:
        record["threadOriginatorGuid"] = "msg-earlier"
    return {key: value for key, value in record.items() if value is not None}


def _body(rng: random.Random, index: int) -> str:
    record = _record(rng, index)
    shape = rng.choice(["data", "data", "list", "message", "flat"])
    event = rng.choice(["new-message", "new-message", "updated-message", "message", "typing-indicator", ""])
    payload: dict[str, Any] = {"type": event} if event else {}
    if shape == "data":
        payload["data"] = record
    elif shape == "list":
        payload["data"] = [record]
    elif shape == "message":
        payload["message"] = record
    else:
        payload |= record
    if rng.random() < 0.1:
        payload["chatGuid"] = "iMessage;+;chat-top"
    return json.dumps(payload)


def _rewrite(case: dict[str, Any]) -> dict[str, Any]:
    if not hmac.compare_digest(case["password"].encode(), PASSWORD.encode()):
        return {"status": 401, "event": None}
    taken = translate(parse(case["body"].encode()), Gate(case["mention"], wake_words(case["patterns"])))
    inbound = taken.inbound
    event = None
    if inbound is not None and inbound.addressed:
        event = {"keys": [session_key(inbound.chat, inbound.sender, KeyPolicy(group_per_user=g), "default")
                          for g in (True, False)], "text": inbound.text,
                 "id": inbound.message_id if not inbound.message_id.startswith("bb-") else None,
                 "reply_to": inbound.reply_to, "files": len(inbound.media)}
    return {"status": taken.status, "event": event}


@requires_baseline
def test_webhook_intake_matches_main() -> None:
    rng = random.Random(9)
    cases = [{"body": _body(rng, i), "password": rng.choice([PASSWORD] * 9 + ["guess"]),
              "mention": rng.choice([False, True]), "patterns": rng.choice([None, None, '["robot"]', "robot,ask"])}
             for i in range(600)]
    expected = run_baseline(_CODE, cases)
    taken = 0
    for case, want in zip(cases, expected, strict=True):
        got = _rewrite(case)
        assert got == want, case
        taken += got["event"] is not None
    assert taken > 150
