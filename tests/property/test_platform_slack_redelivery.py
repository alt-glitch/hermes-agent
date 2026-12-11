"""GD-04 (inbound dedupe) and GD-03 (session-key encoding) for Slack events, over the adapter's
event reader (`platforms/slack/_inbound.Reader.message`).

GD-04 invariant: whatever way Slack shows one message again, it maps to the same ledger key
`(chat_id, message_id, edit)`, so the gateway's durable ledger acts on it once: the same envelope
redelivered (`retry_attempt`), after a restart (a new reader), its `app_mention` twin, and an
edit (`message_changed`, whose own event `ts` differs; link previews arrive this way too). `main`
kept these apart in an in-memory map that a restart emptied (cd9c79a20f, 3c5c389f18).

GD-03 invariant: two different places (workspace, channel, thread) never share a conversation or
its label, whatever characters their ids hold (`:` and `%` included), judged on the route each
resolves to through the gateway's route store (`tests/property/routes_world.py`). Broken variant
(origin check skipped): `_refs/tmp/gateway/broken/run3/gd03-origin-skipped.txt`.
"""
from __future__ import annotations

import asyncio
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st
from tests.property.routes_world import conversations

from hermes.core.secret import Secret
from hermes.gateway import KeyPolicy
from hermes.gateway.platforms.slack._api import Api
from hermes.gateway.platforms.slack._inbound import Memory, Reader, Workspace
from hermes.gateway.platforms.slack._options import Options

DEAD = "http://127.0.0.1:9"   # name lookups fail fast; the reader falls back to ids
KINDS = {"D1": "im", "G7": "mpim", "C1": "channel", "C2": "group"}


def _reader(teams: tuple[str, ...] = ("T1",), options: Options | None = None) -> Reader:
    spaces = {team: Workspace(team, Secret(f"xoxb-{team}"), "UBOT", "BBOT") for team in teams}
    return Reader(Api(DEAD), options or Options(), spaces, Memory())


def _body(team: str) -> dict[str, Any]:
    return {"team_id": team, "authorizations": [{"team_id": team, "user_id": "UBOT"}]}


@st.composite
def events(draw: st.DrawFn) -> dict[str, Any]:
    channel = draw(st.sampled_from(sorted(KINDS)))
    ts = f"1700000000.{draw(st.integers(1, 999_999)):06d}"
    event = {"type": "message", "channel": channel, "channel_type": KINDS[channel], "user": "U1", "ts": ts,
             "team": "T1", "client_msg_id": "c", "text": draw(st.sampled_from(["<@UBOT> hi", "hi", "<@UBOT>", "x"]))}
    if draw(st.booleans()):
        event["thread_ts"] = draw(st.sampled_from([ts, "1600000000.000001"]))
    return event


def _variants(event: dict[str, Any]) -> list[dict[str, Any]]:
    edited = {**event, "text": event["text"] + " (edited)", "edited": {"user": "U1", "ts": "1800000000.000001"}}
    out = [dict(event), {"type": "message", "subtype": "message_changed", "channel": event["channel"],
                         "channel_type": event["channel_type"], "ts": "1800000000.000002",
                         "event_ts": "1800000000.000002", "hidden": True, "message": edited}]
    if "<@UBOT>" in event["text"]:
        out.append({k: v for k, v in event.items() if k != "channel_type"} | {"type": "app_mention"})
    return out


@settings(max_examples=300, deadline=None)
@given(events(), st.booleans())
def test_a_message_shown_again_has_one_ledger_key(event: dict[str, Any], free: bool) -> None:
    options = Options(require_mention=not free)

    async def run() -> None:
        reader = _reader(options=options)
        first = await reader.message(dict(event), _body("T1"))
        if first is None:
            return
        for variant in _variants(event):
            for again in (reader, _reader(options=options)):   # the same process, and after a restart
                shown = await again.message(variant, _body("T1"))
                assert shown is None or shown.dedupe_key == first.dedupe_key, (variant, shown, first)
        retried = await _reader(options=options).message(dict(event), _body("T1"))
        assert retried is not None and retried.dedupe_key == first.dedupe_key

    asyncio.run(run())


IDS = st.text(st.sampled_from("TC0:%."), min_size=1, max_size=5)


@settings(max_examples=500, deadline=None)
@given(st.tuples(IDS, IDS, st.none() | IDS), st.tuples(IDS, IDS, st.none() | IDS), st.booleans())
@example(("T", ":C0", None), ("T:C", "0", None), True)   # `main`: both `...:group:T:C:C0:U1`
def test_different_places_never_share_a_conversation(one: tuple[str, str, str | None],
                                                     two: tuple[str, str, str | None], per_user: bool) -> None:
    async def chat(place: tuple[str, str, str | None]) -> Any:
        team, channel, thread = place
        event = {"type": "message", "channel": "C" + channel, "channel_type": "channel", "user": "U1",
                 "ts": "1.5", "team": team, "client_msg_id": "c", "text": "<@UBOT> hi", **(
                     {"thread_ts": thread} if thread else {})}
        reader = _reader((team, "Tother"), Options(reply_in_thread=False))
        inbound = await reader.message(event, _body(team))
        assert inbound is not None
        return inbound.chat, inbound.sender

    async def run() -> None:
        normalized = [(t, c, th if th and th != "1.5" else None) for t, c, th in (one, two)]
        same = normalized[0] == normalized[1]
        (label, session), (label2, session2) = conversations([await chat(one), await chat(two)],
                                                             KeyPolicy(group_per_user=per_user))
        assert (session == session2) == same and (label == label2) == same

    asyncio.run(run())
