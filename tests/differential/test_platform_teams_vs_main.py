"""Microsoft Teams intake against `main`, in `main`'s own interpreter with its SDK.

Generated message activities (personal, group and channel conversations, channel threads, senders with
and without an Azure AD object id, the bot's own posts, `<at>` mentions with and without mention
entities, replies, `require_mention` on and off) go through `main`'s `TeamsAdapter._on_message` (its
activity parsed by the SDK it ran with, `microsoft-teams-apps` 2.1.1, installed under
`_refs/tmp/platforms/teams/site`) and `build_session_key`, and through the rewrite's `_inbound.message`
and `session_key`. Both must take or drop the same activities (the rewrite hands an unaddressed group
message to the gateway, which drops it) and give the same text and session key, the rewrite's key
compared after undoing its GD-03 escaping of `:` and `%` (every Teams conversation id holds a `:`).

Skipped unless `HERMES_BASELINE` is set (see `baseline.py`) and the SDK site exists.
"""
from __future__ import annotations

import os
import random
from pathlib import Path
from typing import Any

import pytest
from baseline import requires_baseline, run_baseline

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.platforms.teams._inbound import Reading, message

SITE = os.environ.get("HERMES_TEAMS_SITE", "/home/dev/workspaces/_refs/tmp/platforms/teams/site")
APP = "00000000-0000-4000-8000-00000000b075"

_CODE = r"""
import asyncio, json, sys, types
cases = json.load(sys.stdin)
sys.path.insert(0, cases["site"])
from microsoft_teams.api import MessageActivity
from gateway.config import PlatformConfig
from gateway.session import build_session_key
from plugins.platforms.teams.adapter import TeamsAdapter
out = []
for case in cases["cases"]:
    adapter = TeamsAdapter(PlatformConfig(enabled=True, extra={
        "client_id": "c", "client_secret": "s", "tenant_id": "t", "require_mention": case["require_mention"]}))
    seen = []
    async def handle(event, seen=seen):
        seen.append(event)
    adapter.handle_message = handle
    adapter._app = types.SimpleNamespace(id=cases["app"])   # what `connect` sets; `_on_message` reads only its id
    class Ctx:
        activity = MessageActivity.model_validate(case["activity"])
        conversation_ref = None
    asyncio.run(adapter._on_message(Ctx()))
    out.append({"key": build_session_key(seen[0].source, group_sessions_per_user=case["per_user"]),
                "text": seen[0].text} if seen else None)
print(json.dumps(out))
"""


def _activity(rng: random.Random, index: int) -> dict[str, Any]:
    kind = rng.choice(["personal", "groupChat", "channel", None])
    conversation = rng.choice(["a:1Abc-personal", "19:group_x@thread.v2", "19:chan@thread.tacv2",
                               "19:chan@thread.tacv2;messageid=1700000000500"])
    user = rng.choice(["aad-1", "aad-2", None])
    sender = rng.choice([f"29:{user or 'x'}", f"28:{APP}", APP, "29:other"])
    text = rng.choice(["hello", "<at>Hermes</at> hi there", "<at>Ada</at> look", "", "  spaced  ", "/new"])
    activity: dict[str, Any] = {
        "type": "message", "id": str(1700000000000 + index), "channelId": "msteams",
        "serviceUrl": "https://smba.trafficmanager.net/teams/", "timestamp": "2026-12-11T10:00:00.000Z",
        "from": {"id": sender, "name": "Ada"} | ({"aadObjectId": user} if user else {}),
        "conversation": {"id": conversation, "tenantId": "t"} | ({"conversationType": kind} if kind else {}),
        "recipient": {"id": f"28:{APP}", "name": "Hermes"}, "text": text}
    mention = rng.choice([None, f"28:{APP}", "29:aad-2"])
    if mention:
        activity["entities"] = [{"type": "mention", "mentioned": {"id": mention, "name": "Hermes"},
                                 "text": "<at>x</at>"}]
    if rng.random() < 0.3:
        activity["replyToId"] = "1700000000001"
    return activity


def _unescaped(key: str) -> str:
    return key.replace("%3A", ":").replace("%25", "%")


@requires_baseline
@pytest.mark.skipif(not Path(SITE).is_dir(), reason="main's Teams SDK site is not installed")
def test_intake_and_session_keys_match_main() -> None:
    rng = random.Random(7)
    cases: list[dict[str, Any]] = [
        {"activity": _activity(rng, index), "require_mention": rng.random() < 0.5, "per_user": rng.random() < 0.7}
        for index in range(600)]
    expected = run_baseline(_CODE, {"site": SITE, "app": APP, "cases": cases})
    taken = 0
    for case, want in zip(cases, expected, strict=True):
        inbound = message(case["activity"], Reading(APP, case["require_mention"]), "t")
        delivered = inbound is not None and (inbound.addressed or inbound.chat.is_dm)
        got = None if inbound is None or not delivered else {
            "key": _unescaped(session_key(inbound.chat, inbound.sender, KeyPolicy(group_per_user=case["per_user"]),
                                          "default")), "text": inbound.text}
        assert got == want, case
        taken += got is not None
    assert taken > 200
