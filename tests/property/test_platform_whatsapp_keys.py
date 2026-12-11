"""GD-03 (session keys) over the WhatsApp bridge adapter's intake (`platforms/whatsapp/_inbound.translate`)
feeding the gateway's `session_key`.

WhatsApp names one person by a phone JID or a LID, with or without a device part, and the bridge's
session dir says which LID belongs to which phone (`lid-mapping-*.json`). Invariant: two people never
share a session key, in a DM or in a group; one person whose forms the mapping files tie together
keeps one key whichever form a message carries; every key has the layout's number of parts (no id
smuggles a `:` in).

Baseline counterexample: `main`'s e39de2e752 ("match `_quick_key` to `_generate_session_key` for
WhatsApp DMs") fixed a DM keyed by its raw `…@lid` JID in one path and by the canonical number in
another, which split one person's conversation; the `@example` is that person.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.platforms.whatsapp._inbound import Gate, Where, translate
from hermes.gateway.types import Inbound

GATE = Gate(dm_policy="pairing", group_policy="open")
# A person: (phone digits, LID digits, whether the bridge has recorded the pair)
PEOPLE = st.lists(st.tuples(st.from_regex(r"[1-9][0-9]{9,11}", fullmatch=True),
                            st.from_regex(r"[1-9][0-9]{13,14}", fullmatch=True), st.booleans()),
                  min_size=1, max_size=4, unique_by=(lambda p: p[0], lambda p: p[1]))
FORMS = st.sampled_from(["phone", "lid", "phone_device", "lid_device"])


def _jid(person: tuple[str, str, bool], form: str) -> str:
    phone, lid, _mapped = person
    return {"phone": f"{phone}@s.whatsapp.net", "lid": f"{lid}@lid", "phone_device": f"{phone}:3@s.whatsapp.net",
            "lid_device": f"{lid}:12@lid"}[form]


def _session(people: list[tuple[str, str, bool]]) -> Path:
    session = Path(tempfile.mkdtemp(prefix="wa-keys-"))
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


def _person(people: list[tuple[str, str, bool]], jid: str) -> int:
    """Which person a JID belongs to, as far as the session dir can tell: a person without a
    recorded pair is two principals (`main` keyed them apart too)."""
    number = jid.split(":")[0].split("@")[0]
    for index, (phone, lid, mapped) in enumerate(people):
        if number == phone:
            return 2 * index
        if number == lid:
            return 2 * index if mapped else 2 * index + 1
    raise AssertionError(jid)


@settings(max_examples=300, deadline=None)
@given(PEOPLE, st.lists(st.tuples(st.integers(0, 3), FORMS, st.booleans()), min_size=2, max_size=12))
@example([("15551234567", "99990001234567", True)], [(0, "lid", False), (0, "phone", False)])
def test_one_person_one_key_two_people_two_keys(people: list[tuple[str, str, bool]],
                                               messages: list[tuple[int, str, bool]]) -> None:
    session = _session(people)
    keys: dict[tuple[bool, int], set[str]] = {}
    for number, (who, form, group) in enumerate(messages):
        person = people[who % len(people)]
        jid = _jid(person, form)
        chat = "120363001234567890@g.us" if group else jid
        inbound = _inbound(_event(chat, jid, f"3EB0{number}", group=group), session)
        key = session_key(inbound.chat, inbound.sender, KeyPolicy(), "default")
        assert len(key.split(":")) == (6 if group else 5), key
        keys.setdefault((group, _person(people, jid)), set()).add(key)
    assert all(len(found) == 1 for found in keys.values()), keys
    every = [key for found in keys.values() for key in found]
    assert len(every) == len(set(every)), keys
