"""GD-14 (authorization decided by duplicated gates that drift) over `hermes.gateway._access.Access`,
the one decision every adapter's messages pass.

Invariants: the same allowlist written as CSV, as a JSON list in a string, or as a YAML list
decides every sender the same way; an entry admits exactly the sender whose id equals it (no
prefix, suffix or case match), or on a platform whose ids are case-insensitive (`fold_ids`: email,
IRC) the sender whose id equals it in ASCII lower case, and no other; with no list set and no open
flag, nobody is admitted; `*` admits everyone; a group whose chat id is allowed admits everyone in
it, and only in that chat; a trusted platform (its adapter authenticated the inbound) admits all.

Baseline counterexample (GD-14 history, 3e2d5b66bb): `main`'s allowlist once admitted any user id
sharing an `@` localpart with an entry; the `@example` is that pair.
"""
from __future__ import annotations

import json

from hypothesis import example, given
from hypothesis import strategies as st

from hermes.gateway import ChatRef, ChatType, PlatformSettings, Sender
from hermes.gateway._access import Access, Verdict

IDS = st.sampled_from(["111", "1111", "11", "alice", "Alice", "ALİCE", "@u:a.org", "@U:a.org", "-100222", "*"])
LISTS = st.lists(IDS, max_size=4, unique=True)


def _settings(spelling: str, users: list[str], chats: list[str], allow_all: bool) -> PlatformSettings:
    secrets: dict[str, str] = {}
    extra: dict[str, object] = {}
    if users:
        if spelling == "csv":
            secrets["TELEGRAM_ALLOWED_USERS"] = ",".join(users)
        elif spelling == "json":
            secrets["TELEGRAM_ALLOWED_USERS"] = json.dumps(users)
        else:
            extra["allow_from"] = list(users)
    if chats:
        secrets["TELEGRAM_GROUP_ALLOWED_CHATS"] = ",".join(chats)
    if allow_all:
        secrets["TELEGRAM_ALLOW_ALL_USERS"] = "true"
    return PlatformSettings(name="telegram", extra=extra, secrets=secrets)


def _decide(spelling: str, users: list[str], chats: list[str], allow_all: bool, chat: ChatRef, sender: Sender,
            fold: bool = False) -> Verdict:
    return Access.build(_settings(spelling, users, chats, allow_all), "TELEGRAM", lambda _u: False,
                        fold=fold).decide(chat, sender)


def _ascii_lower(text: str) -> str:
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in text)


@given(LISTS, LISTS, st.booleans(), IDS, st.sampled_from([ChatType.DM, ChatType.GROUP]), IDS, st.booleans())
@example(["@u:a.org"], [], False, "@u:b.org", ChatType.DM, "111", False)
@example(["Alice"], [], False, "alice", ChatType.DM, "111", True)   # main folds email/IRC entries (email A:796)
def test_one_decision_whatever_the_spelling(users, chats, allow_all, sender_id, kind, chat_id, fold) -> None:
    chat, sender = ChatRef("telegram", chat_id, kind), Sender(sender_id)
    verdicts = {_decide(s, users, chats, allow_all, chat, sender, fold) for s in ("csv", "json", "yaml")}
    assert len(verdicts) == 1
    allowed = verdicts.pop() is Verdict.ALLOW
    listed = ({_ascii_lower(u) for u in users} if fold else set(users))
    expected = (allow_all or "*" in users or (_ascii_lower(sender_id) if fold else sender_id) in listed
                or (kind is not ChatType.DM and chat_id in chats))
    assert allowed == expected


@given(LISTS, IDS, st.sampled_from([ChatType.DM, ChatType.GROUP]))
def test_a_trusted_platform_admits_every_inbound_as_an_event_source(users, sender_id, kind) -> None:
    """Admitted whatever the lists say, as events (text only), never as a person the lists allow."""
    access = Access.build(_settings("csv", users, [], False), "WEBHOOK", lambda _u: False, trusted=True)
    assert access.decide(ChatRef("webhook", "c", kind), Sender(sender_id)) is Verdict.EVENTS


def test_nobody_without_a_list_or_an_open_flag() -> None:
    nobody = Access.build(PlatformSettings(name="telegram"), "TELEGRAM", lambda _u: False)
    assert nobody.decide(ChatRef("telegram", "1", ChatType.DM), Sender("1")) is Verdict.DENY
    paired = Access.build(PlatformSettings(name="telegram"), "TELEGRAM", lambda user: user == "1")
    assert paired.decide(ChatRef("telegram", "1", ChatType.DM), Sender("1")) is Verdict.ALLOW
