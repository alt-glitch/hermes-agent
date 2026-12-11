"""GD-04 (a redelivered event maps to the same message id) over LINE's webhook reading
(`platforms/line/_inbound`) feeding the gateway's durable inbound ledger, and GD-07 (a reply is
never silently lost) over the answers held behind LINE's "Get answer" button (`_answers`).

LINE redelivers a webhook it got no 2xx for (`deliveryContext.isRedelivery`), with a new reply
token, and after a gateway restart nothing in memory remembers the first delivery (`main` kept a
1000-entry in-memory set of webhook event ids). Invariant: a message event delivered again, in
another batch or after a restart, is admitted once; follows, joins, postbacks and other event types
are never admitted as messages.

Held answers: whatever order answers, taps and new buttons come in, an answer handed to the adapter
is either held for exactly one PENDING button of its chat (and a tap delivers it at most once) or
goes out on the wire; it is never held behind a button that no longer waits (`main` #106446).

Broken variant evidence: `_refs/tmp/platforms/broken/line-GD-04.txt` (the message id taken from the
webhook event id, which a redelivery may change) and `line-GD-07.txt` (an answer held whatever the
button's state).
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway import ReplyTarget
from hermes.gateway.inbound.ledger import Ledger
from hermes.gateway.platforms.line.answers import Answers, State
from hermes.gateway.platforms.line.inbound import translate

EVENT = st.fixed_dictionaries({
    "id": st.from_regex(r"[0-9]{14,18}", fullmatch=True),
    "type": st.sampled_from(["message", "message", "message", "postback", "follow", "join"]),
    "kind": st.sampled_from(["text", "image", "sticker", "location"]),
    "source": st.sampled_from([{"type": "user", "userId": "Ualice"}, {"type": "group", "groupId": "Cteam"},
                               {"type": "room", "roomId": "Rroom", "userId": "Ubob"}]),
})


def _event(spec: dict[str, Any], delivery: int) -> dict[str, Any]:
    event = {"type": spec["type"], "timestamp": 1_760_000_000_000, "source": spec["source"],
             "replyToken": f"rt-{spec['id']}-{delivery}", "webhookEventId": f"ev-{spec['id']}-{delivery}",
             "deliveryContext": {"isRedelivery": delivery > 0}}
    if spec["type"] == "message":
        event["message"] = {"id": spec["id"], "type": spec["kind"], "text": "hi"}
    return event


def _admitted(ledger: Ledger, event: dict[str, Any]) -> bool:
    inbound = translate(event)
    return inbound is not None and ledger.admit("line", "Ubot", inbound, ReplyTarget(inbound.chat),
                                                keep=False) is not None


@settings(max_examples=200, deadline=None)
@given(st.lists(EVENT, min_size=1, max_size=8, unique_by=lambda e: e["id"]), st.randoms(use_true_random=False))
@example([{"id": "100001", "type": "message", "kind": "text", "source": {"type": "user", "userId": "Ualice"}}], None)
def test_a_redelivered_message_is_admitted_once(specs: list[dict[str, Any]], rng: Any) -> None:
    ledger = Ledger(Path(tempfile.mkdtemp(prefix="line-ledger-")) / "ledger.db")
    assert [_admitted(ledger, _event(s, 0)) for s in specs] == [s["type"] == "message" for s in specs]
    again = list(specs)
    if rng is not None:
        rng.shuffle(again)
    assert not any(_admitted(ledger, _event(s, 1)) for s in again)


STEP = st.tuples(st.sampled_from(["button", "answer", "tap", "close"]), st.sampled_from(["Ualice", "Cteam"]))


@settings(max_examples=400, deadline=None)
@given(st.lists(STEP, max_size=30))
@example([("button", "Ualice"), ("answer", "Ualice"), ("answer", "Ualice")])
def test_an_answer_is_held_once_or_sent(steps: list[tuple[str, str]]) -> None:
    answers, buttons, wire, shown = Answers(), {}, [], []
    for number, (action, chat) in enumerate(steps):
        if action == "button" and not answers.has_button(chat):
            buttons[chat] = answers.open(chat)
        elif action == "answer":
            text = f"answer {number}"
            held = answers.hold(chat, text)
            if held is None:
                wire.append(text)
            else:
                assert held == buttons[chat]
                assert answers.tapped(chat, held) is not None
        elif action == "tap" and chat in buttons:
            answer = answers.tapped(chat, buttons[chat])
            if answer is not None and answer.state is State.READY:
                shown.append(answer.text)
                answers.delivered(chat, buttons[chat])
        elif action == "close":
            answers.close(chat)
    answered = [f"answer {n}" for n, (action, _) in enumerate(steps) if action == "answer"]
    held = [a.text for a in answers._answers.values() if a.state is State.READY]
    assert sorted(wire + shown + held) == sorted(answered)
    assert len(shown) == len(set(shown))
