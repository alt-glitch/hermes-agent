"""Microsoft Graph notification intake against `main`, in `main`'s own interpreter.

Generated notifications (resources inside and outside the accepted patterns, trailing `*` and leading
`/` patterns, matching and forged `clientState`s, with and without ids and subscription ids, with and
without a prompt template) go through `main`'s `MSGraphWebhookAdapter` (`_resource_accepted`,
`_verify_client_state`, `_build_message_event`, `build_session_key`) and through the rewrite's
`accepted`, `inbound` and `session_key`: the same notifications are taken, with the same text, message
id and chat. The session key is compared after mapping `main`'s chat type `webhook` (which the
contract's `ChatType` lacks; the rewrite keys it as a group) and undoing the GD-03 escaping.

Skipped unless `HERMES_BASELINE` is set (see `baseline.py`).
"""
from __future__ import annotations

import random
from typing import Any

from baseline import requires_baseline, run_baseline

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.platforms.msgraph_webhook import accepted, genuine, inbound

STATE = "s" * 32
_CODE = r"""
import json, sys
from gateway.config import PlatformConfig
from gateway.session import build_session_key
from gateway.platforms.msgraph_webhook import MSGraphWebhookAdapter
out = []
for case in json.load(sys.stdin):
    adapter = MSGraphWebhookAdapter(PlatformConfig(enabled=True, extra={
        "client_state": case["state"], "accepted_resources": case["patterns"], "prompt": case["prompt"]}))
    n = case["notification"]
    if not adapter._resource_accepted(str(n.get("resource") or "")):
        out.append("resource")
        continue
    if not adapter._verify_client_state(n):
        out.append("auth")
        continue
    explicit = str(n.get("id") or "").strip()
    event = adapter._build_message_event(n, f"id:{explicit}" if explicit else None)
    out.append({"text": event.text, "id": event.message_id, "chat": event.source.chat_id,
                "key": build_session_key(event.source)})
print(json.dumps(out))
"""


def _case(rng: random.Random) -> dict[str, Any]:
    notification: dict[str, Any] = {
        "resource": rng.choice(["communications/onlineMeetings/abc", "/chats/19:x/messages/1", "users/u/events",
                                "communications/onlineMeetingsX", ""]),
        "changeType": rng.choice(["created", "updated"]),
        "clientState": rng.choice([STATE, " " + STATE + " ", "forged", None]),
        "tenantId": "t", "resourceData": {"id": "r1", "@odata.type": "#Microsoft.Graph.chatMessage"}}
    if rng.random() < 0.7:
        notification["id"] = rng.choice(["n-1", "n:2", " n3 "])
    if rng.random() < 0.8:
        notification["subscriptionId"] = rng.choice(["sub-1", "sub:2"])
    return {"notification": notification, "state": STATE,
            "patterns": rng.choice([[], ["communications/onlineMeetings"], ["/chats/*"], ["chats/*/messages"],
                                    ["users/*", "communications/onlineMeetings*"]]),
            "prompt": rng.choice(["", "Graph: {change_type} {resource} {notification.resourceData} {missing}"])}


def _main_shaped(key: str) -> str:
    return key.replace(":group:", ":webhook:", 1).replace("%3A", ":").replace("%25", "%")


@requires_baseline
def test_notification_intake_matches_main() -> None:
    rng = random.Random(5)
    cases = [_case(rng) for _ in range(500)]
    expected = run_baseline(_CODE, cases)
    taken = 0
    for case, want in zip(cases, expected, strict=True):
        n = case["notification"]
        if not accepted(str(n.get("resource") or ""), case["patterns"]):
            got: Any = "resource"
        elif not genuine(n, STATE):
            got = "auth"
        else:
            message = inbound(n, case["prompt"])
            got = {"text": message.text, "id": message.message_id, "chat": message.chat.chat_id,
                   "key": _main_shaped(session_key(message.chat, message.sender, KeyPolicy(), "default"))}
            taken += 1
        assert got == want, case
    assert taken > 50
