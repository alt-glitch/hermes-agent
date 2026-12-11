"""GD-04 (a redelivered event maps to the same message id) over the WhatsApp bridge adapter's intake
(`platforms/whatsapp/_inbound.translate`) feeding the gateway's durable inbound ledger.

Invariant: a message WhatsApp delivers again (the same `key.id`, at another time, its chat or sender
shown in another of the same person's forms: phone JID or LID, with or without a device part) is
admitted once; another message is admitted. The dedupe key is `(chat, message id, edit)`, so the
DM's chat must be the person's canonical number, not the JID the delivery happened to carry.

Baseline counterexample: none recorded for WhatsApp in `main` (its adapter had no durable ledger);
the `@example` is the alias flip that would answer twice if the chat were the raw JID (broken
variant evidence: `_refs/tmp/platforms/broken/whatsapp-GD04.txt`).
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway import ReplyTarget
from hermes.gateway.inbound.ledger import Ledger
from hermes.gateway.platforms.whatsapp.inbound import Gate, Where, translate
from hermes.gateway.types import Inbound

GATE = Gate(dm_policy="pairing", group_policy="open")
PEOPLE = st.lists(st.tuples(st.from_regex(r"[1-9][0-9]{9,11}", fullmatch=True),
                            st.from_regex(r"[1-9][0-9]{13,14}", fullmatch=True), st.booleans()),
                  min_size=1, max_size=4, unique_by=(lambda p: p[0], lambda p: p[1]))
FORMS = st.sampled_from(["phone", "lid", "phone_device", "lid_device"])


def _jid(person: tuple[str, str, bool], form: str) -> str:
    phone, lid, _mapped = person
    return {"phone": f"{phone}@s.whatsapp.net", "lid": f"{lid}@lid", "phone_device": f"{phone}:3@s.whatsapp.net",
            "lid_device": f"{lid}:12@lid"}[form]


def _session(people: list[tuple[str, str, bool]]) -> Path:
    session = Path(tempfile.mkdtemp(prefix="wa-redelivery-"))
    for phone, lid, mapped in people:
        if mapped:
            (session / f"lid-mapping-{phone}.json").write_text(json.dumps(lid))
            (session / f"lid-mapping-{lid}_reverse.json").write_text(json.dumps(phone))
    return session


def _event(chat: str, sender: str, ident: str, *, group: bool, at: int = 1760000000) -> dict[str, object]:
    return {"messageId": ident, "chatId": chat, "senderId": sender, "isGroup": group, "body": "hi",
            "botIds": [], "timestamp": at}


def _inbound(event: dict[str, object], session: Path) -> Inbound:
    found = translate(event, GATE, Where(session))
    assert found is not None
    return found


@settings(max_examples=200, deadline=None)
@given(PEOPLE, st.integers(0, 3), FORMS, FORMS, st.booleans(), st.integers(0, 10**6))
@example([("15551234567", "99990001234567", True)], 0, "lid", "phone_device", False, 5)
def test_a_redelivered_message_is_admitted_once(people: list[tuple[str, str, bool]], who: int, first: str,
                                                again: str, group: bool, later: int) -> None:
    session = _session(people)
    person = people[who % len(people)]
    if not person[2] and first.split("_")[0] != again.split("_")[0]:
        again = first   # without a recorded pair a phone and a LID are two principals, in `main` too
    chat = "120363001234567890@g.us"
    ledger = Ledger(session / "ledger.db")
    original = _inbound(_event(chat if group else _jid(person, first), _jid(person, first), "3EB0AA", group=group),
                        session)
    replay = _inbound(_event(chat if group else _jid(person, again), _jid(person, again), "3EB0AA", group=group,
                             at=1760000000 + later), session)
    other = _inbound(_event(chat if group else _jid(person, first), _jid(person, first), "3EB0BB", group=group),
                     session)
    assert ledger.admit("whatsapp", "bot", original, ReplyTarget(original.chat), keep=False) is not None
    assert ledger.admit("whatsapp", "bot", replay, ReplyTarget(replay.chat), keep=False) is None
    assert ledger.admit("whatsapp", "bot", other, ReplyTarget(other.chat), keep=False) is not None
