"""WhatsApp Cloud API intake against `main`, in `main`'s own interpreter.

Webhook messages (text, captioned media, documents, reactions and other contentless envelopes,
group-shaped payloads, quoted replies; senders as phone numbers and business-scoped ids) under DM
policies and allowlists go through `main`'s `WhatsAppCloudAdapter._build_message_event_from_cloud` and
`build_session_key`, and through the rewrite's `translate` and `session_key`: both take or drop the
same messages and give the same text, reply fields and session key. Button taps are left out: `main`
routed its own button ids to resolvers inside the adapter, the rewrite hands the id to the gateway as
the message text (the contract), and the loopback/Cloud integration tests cover what the user sees.

Skipped unless `HERMES_BASELINE` is set (see `baseline.py`).
"""
from __future__ import annotations

import random
from typing import Any

from baseline import requires_baseline, run_baseline

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.platforms.whatsapp.settings import ids
from hermes.gateway.platforms.whatsapp_cloud.inbound import Gate, translate

_CODE = r"""
import asyncio, json, os, sys
from gateway.config import PlatformConfig
from gateway.session import build_session_key
from plugins.platforms.whatsapp_cloud.adapter import WhatsAppCloudAdapter
out = []
for case in json.load(sys.stdin):
    for name in ("WHATSAPP_CLOUD_DM_POLICY", "WHATSAPP_DM_POLICY", "WHATSAPP_CLOUD_ALLOWED_USERS",
                 "WHATSAPP_CLOUD_ALLOW_ALL_USERS", "WHATSAPP_ALLOW_ALL_USERS", "GATEWAY_ALLOW_ALL_USERS"):
        os.environ.pop(name, None)
    os.environ.update(case["env"])
    adapter = WhatsAppCloudAdapter(PlatformConfig(enabled=True, extra={"phone_number_id": "1", "access_token": "t"}))
    event = asyncio.run(adapter._build_message_event_from_cloud(case["message"], {"15551234567": "Alice"},
                                                                {"display_phone_number": "15550001111"}))
    out.append(None if event is None else {"key": build_session_key(event.source), "text": event.text,
                                           "reply_to": event.reply_to_message_id, "own": event.reply_to_is_own_message})
print(json.dumps(out))
"""


def _message(rng: random.Random, index: int) -> dict[str, Any]:
    kind = rng.choice(["text", "text", "image", "document", "document", "reaction", "system", "unsupported", "button"])
    sender = rng.choice(["15551234567", "4915112345678", "US.13491208655302741918", ""])
    message: dict[str, Any] = {"from": sender, "id": f"wamid.{index}", "timestamp": "1760000000", "type": kind}
    message[kind] = {"text": {"body": rng.choice(["hi", "/new", "**bold**"])},
                     "image": {"id": "77", "mime_type": "image/jpeg", "caption": rng.choice(["", "look"])},
                     "document": {"id": "78", "filename": rng.choice(["", "a.pdf"]), "caption": rng.choice(["", "c"])},
                     "reaction": {"emoji": "👍"}, "system": {"body": "x"}, "unsupported": {},
                     "button": {"text": "Yes", "payload": "y"}}[kind]
    if rng.random() < 0.2:
        message["chat"] = "group-1"
    if rng.random() < 0.3:
        message["context"] = {"id": "wamid.Q", "from": rng.choice(["15550001111", "15551234567"])}
    return message


def _env(rng: random.Random) -> dict[str, str]:
    env = {"WHATSAPP_CLOUD_DM_POLICY": rng.choice(["", "open", "allowlist", "pairing", "disabled"]),
           "WHATSAPP_CLOUD_ALLOWED_USERS": rng.choice(["", "15551234567", "+1 555 123 4567", "US.13491208655302741918",
                                                       "*"]),
           "WHATSAPP_CLOUD_ALLOW_ALL_USERS": rng.choice(["", "true"])}
    return {k: v for k, v in env.items() if v}


def _gate(env: dict[str, str]) -> Gate:
    """The gate `create` builds from these variables (the ones this test varies)."""
    allow = ids(env.get("WHATSAPP_CLOUD_ALLOWED_USERS"))
    opted = env.get("WHATSAPP_CLOUD_ALLOW_ALL_USERS") == "true"
    policy = env.get("WHATSAPP_CLOUD_DM_POLICY") or ("allowlist" if allow and not opted else "open")
    return Gate(dm_policy=policy, allow=allow, open_dms=opted)


@requires_baseline
def test_intake_and_session_keys_match_main() -> None:
    rng = random.Random(3)
    cases = [{"env": _env(rng), "message": _message(rng, index)} for index in range(600)]
    expected = run_baseline(_CODE, cases)
    taken = 0
    for case, want in zip(cases, expected, strict=True):
        inbound = translate(case["message"], {"15551234567": "Alice"}, {"display_phone_number": "15550001111"},
                            _gate(case["env"]))
        got = None if inbound is None else {"key": session_key(inbound.chat, inbound.sender, KeyPolicy(), "default"),
                                            "text": inbound.text, "reply_to": inbound.reply_to,
                                            "own": inbound.reply_own}
        assert got == want, case
        taken += got is not None
    assert taken > 100
