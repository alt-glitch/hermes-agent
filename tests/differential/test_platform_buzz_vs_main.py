"""Buzz against `main`, in `main`'s own interpreter: the relay authentication it signs, and which relay
events become messages, with what text, reply fields and session key.

1. Identity: 40 keys (hex and nsec) give the same public key, npub and NIP-42 auth event (fixed time
   and auxiliary randomness, with and without an owner tag) through `main`'s `nostr_auth` and the
   rewrite's `_nostr`, byte for byte.
2. Events: 1,200 generated relay events, in order through one adapter per configuration (channels
   and DMs, `require_mention` on and off, an allowlist, mentions by @name, npub and hex, p-tags,
   NIP-10 replies to our message and to others in and out of threads, our own echoes, other kinds,
   empty content, repeats, malformed `imeta`) go through `main`'s `BuzzAdapter._handle_event` (its CLI
   calls answered with nothing, dispatch captured) and the rewrite's `_inbound.translate`. Both drop the
   same events; for the rest they give the same text, thread, reply fields and session key under both
   `group_sessions_per_user` settings. Valid `imeta` files are left out: `main` downloaded them before
   dispatch, the rewrite's `fetch` does it after admission (compared by the integration test).

Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""
from __future__ import annotations

import random
from typing import Any

from baseline import requires_baseline, run_baseline

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.platforms.buzz import _nostr
from hermes.gateway.platforms.buzz._inbound import Channel, Me, Policy, translate

_AUTH = r"""
import json, sys
from plugins.platforms.buzz import nostr_auth as n
from plugins.platforms.buzz.adapter import hex_to_npub
out = []
for key, tag in json.load(sys.stdin):
    pub = n.public_key_hex(key)
    out.append([pub, hex_to_npub(pub), n.build_auth_event(private_key=key, challenge="c-1", relay_url="wss://r.example",
                auth_tag_json=tag, created_at=1760000000, auxiliary_randomness=bytes(32))])
print(json.dumps(out))
"""

ME_KEY = "00" * 31 + "09"
ALICE, BOB = "a1" * 32, "b0" * 32
CHANNEL, DM = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
CONFIGS = [(True, ""), (False, ""), (True, ALICE)]

_EVENTS = r"""
import asyncio, json, os, sys
from collections import OrderedDict
from gateway.config import PlatformConfig
from gateway.session import build_session_key
from plugins.platforms.buzz.adapter import BuzzAdapter, hex_to_npub
cases = json.load(sys.stdin)
adapters, states, out = {}, {}, []
async def nothing(args, *, input_text=None):
    return 1, "", ""
for case in cases:
    mention, allowed = case["config"]
    key = f"{mention}|{allowed}"
    if key not in adapters:
        os.environ["BUZZ_RELAY_URL"] = "https://relay.example"
        os.environ["BUZZ_REQUIRE_MENTION"] = "true" if mention else "false"
        os.environ["BUZZ_ALLOWED_USERS"] = allowed
        adapter = BuzzAdapter(PlatformConfig(enabled=True, extra={"relay_url": "https://relay.example"}))
        adapter._run_cli = nothing
        adapter.set_authorization_check(lambda *a, **k: True)
        adapter._self_pubkey, adapter._display_name = case["me"], "Chip"
        adapter._self_npub = hex_to_npub(case["me"])
        adapters[key] = adapter
        states[key] = {c: adapter._new_channel_state(t) for c, t in case["channels"].items()}
        for c, s in states[key].items():
            adapter._channel_state[c] = s
    adapter, seen = adapters[key], []
    async def capture(event):
        seen.append(event)
    adapter.handle_message = adapter._message_handler = capture
    asyncio.run(adapter._handle_event(case["channel"], states[key][case["channel"]], case["event"]))
    if not seen:
        out.append(None)
        continue
    event = seen[0]
    out.append({"keys": [build_session_key(event.source, group_sessions_per_user=g) for g in (True, False)],
                "text": event.text, "thread": event.source.thread_id, "reply_to": event.reply_to_message_id,
                "reply_text": event.reply_to_text, "own": bool(event.reply_to_is_own_message)})
print(json.dumps(out))
"""


@requires_baseline
def test_identity_and_auth_event_match_main() -> None:
    rng = random.Random(11)
    keys = [f"{rng.randrange(1, _nostr.N):064x}" for _ in range(20)]
    keys += [_nostr.encode("nsec", bytes.fromhex(k)) for k in keys]
    tag = '["auth","' + "aa" * 32 + '","kind=9","' + "bb" * 64 + '"]'
    cases = [[key, tag if i % 3 == 0 else ""] for i, key in enumerate(keys)]
    expected = run_baseline(_AUTH, cases)
    for (key, owner), (pub, npub, event) in zip(cases, expected, strict=True):
        mine = _nostr.auth_event(key, "c-1", "wss://r.example", _nostr.auth_tag(owner) if owner else None,
                                 at=1760000000, aux=bytes(32))
        assert (_nostr.public_key(key), _nostr.npub(pub), mine) == (pub, npub, event)


def _event(rng: random.Random, index: int, me: str, sent: list[str]) -> dict[str, Any]:
    names = ["hello", "@Chip hi", "@chip, help", f"ping {_nostr.npub(me)}", f"hey {me}", "email@Chip", "@Chipper x",
             "", "  ", "/new"]
    tags: list[list[str]] = []
    if rng.random() < 0.3:
        tags.append(["p", rng.choice([me, BOB])])
    if rng.random() < 0.35 and sent:
        target = rng.choice(sent)
        tags += rng.choice([[["e", target, "", "reply"]], [["e", "f0" * 32, "", "root"], ["e", target, "", "reply"]],
                            [["e", target]], [["e", target, "", "root"]]])
    if rng.random() < 0.08:
        tags.append(["imeta", "url http://bad.example/x", "x nothex", "size 9"])
    event_id = rng.choice(sent) if sent and rng.random() < 0.05 else f"{index:064x}"
    return {"id": event_id, "pubkey": rng.choice([ALICE] * 6 + [BOB, me]), "created_at": 1760000000 + index,
            "kind": rng.choice([9] * 8 + [45001, 45003, 7]), "content": rng.choice(names), "tags": tags}


@requires_baseline
def test_events_land_where_main_puts_them() -> None:
    rng = random.Random(4)
    me = _nostr.public_key(ME_KEY)
    sent: list[str] = []
    cases: list[dict[str, Any]] = []
    for index in range(1200):
        channel = rng.choice([CHANNEL, CHANNEL, DM])
        cases.append({"config": rng.choice(CONFIGS), "me": me, "channels": {CHANNEL: "group", DM: "dm"},
                      "channel": channel, "event": _event(rng, index, me, sent)})
        sent.append(cases[-1]["event"]["id"])
    expected = run_baseline(_EVENTS, cases)
    channels: dict[str, dict[str, Channel]] = {}
    who = Me(me, _nostr.npub(me) or "", "Chip")
    taken = 0
    for case, want in zip(cases, expected, strict=True):
        mention, allowed = case["config"]
        mine = channels.setdefault(str(case["config"]), {CHANNEL: Channel("group"), DM: Channel("dm")})
        policy = Policy("https://relay.example", mention, frozenset([allowed]) if allowed else frozenset())
        seen = translate(case["channel"], mine[case["channel"]], case["event"], who, policy)
        got = None
        if seen.inbound is not None:
            inbound = seen.inbound
            got = {"keys": [session_key(inbound.chat, inbound.sender, KeyPolicy(group_per_user=g), "default")
                            for g in (True, False)],
                   "text": inbound.text, "thread": inbound.chat.thread_id, "reply_to": inbound.reply_to,
                   "reply_text": inbound.reply_text, "own": inbound.reply_own}
        assert got == want, case
        taken += got is not None
    assert taken > 300
