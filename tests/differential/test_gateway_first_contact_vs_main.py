"""The first-contact note in a chat, against `main`'s gateway.

`main` appends a one-shot note to the very first message a profile ever gets from a person in a DM on a human
platform (gateway/run_turn_prepare.py `_hmwa_first_contact_notes`, agent/onboarding.py): the offer to build a
profile of them once (latched as `onboarding.seen.profile_build_offered` in config.yaml), else, or with
`onboarding.profile_build: off`, a plain introduction; never in a group, never once the profile has another
conversation stored. With no home channel set, the first message of a conversation also gets the one-time
`/sethome` nudge, but only for a sender who may run `/sethome` (`main` 192a857931). Each side is its real gateway
process on the Telegram stand-in (the harness of `test_slash_gateway_vs_main.py`); the prompts the model is asked
are compared with `main`'s notices in the intended envelope (`intended.as_intended`), every other byte equal.
"""

from pathlib import Path
from typing import Any

import pytest
from intended import as_intended
from main_tree import requires_main
from ruamel.yaml import YAML
from test_slash_gateway_vs_main import USER, Chat, started
from tests.integration.waiting import until

from hermes.gateway.inbound.first_contact import PLAIN_INTRO, PROFILE_BUILD_OFFER

pytestmark = [requires_main, pytest.mark.platforms("posix")]

GROUP = -100777
SCRIPT = [{"text": "Hello there, friend."}, {"text": "Second answer."}, {"text": "Third answer."}]

Asked = dict[str, tuple[list[str], Any, list[str]]]
RUNS: dict[str, dict[str, Any]] = {
    "fresh": {}, "off": {"config": {"onboarding": {"profile_build": "off"}}}, "group": {},
    "nudge": {"home_channel": False},
    "gated": {"home_channel": False, "block": {"allow_admin_from": ["999"]}},   # USER is no admin here
}


def _offered(home: Path) -> Any:
    tree = YAML(typ="safe").load((home / "config.yaml").read_text(encoding="utf-8")) or {}
    return ((tree.get("onboarding") or {}).get("seen") or {}).get("profile_build_offered")


def _in_group(chat: Chat, text: str) -> None:
    """*text* from the user in a group the bot sits in, and the group's answer."""
    def answered() -> bool:
        return any(str(params.get("chat_id")) == str(GROUP) for params in chat.standin.sent())

    chat.standin.user_says(text, chat=GROUP, chat_type="group", user=USER)
    until(answered, timeout=120, why=f"no answer in the group to {text!r}")


def _run(chat: Chat, run: str) -> list[str]:
    match run:
        case "fresh":     # the offer, once; after /new the profile has a conversation stored: no note
            chat.say("Hello there.")
            chat.say("/new")
            chat.say("And again.")
        case "off":       # the plain intro
            chat.say("Hello there.")
        case "nudge" | "gated":   # the nudge then the answer, or the answer alone
            chat.say("Hello there.", 2 if run == "nudge" else 1)
        case "group":     # a group conversation first: the DM after it is no first contact
            _in_group(chat, "Hello, team.")
            chat.say("Hello there.")
    until(lambda: len(chat.asked()) == (2 if run in ("fresh", "group") else 1), timeout=120,
          why="the model was not asked for every message")
    return chat.asked()


@pytest.fixture(scope="module")
def asked(tmp_path_factory: pytest.TempPathFactory) -> dict[bool, Asked]:
    root = tmp_path_factory.mktemp("gateway-first-contact")
    out: dict[bool, Asked] = {True: {}, False: {}}
    for run, options in RUNS.items():
        for main in (True, False):
            with started(root / run / ("main" if main else "new")) as start:
                chat = start(main, SCRIPT, options.get("config"), block=options.get("block"),
                             home_channel=options.get("home_channel", True))
                out[main][run] = (_run(chat, run), _offered(chat.home), chat.shown())
    return out


def _note(words: str, note: str) -> str:
    """*words* as `main` sends them with its first-contact *note*."""
    return f"{words}\n\n[System note: {note}]"


def test_the_first_dm_carries_the_offer_once_as_main(asked: dict[bool, Asked]) -> None:
    (theirs, latched, _), (ours, ours_latched, _) = asked[True]["fresh"], asked[False]["fresh"]
    assert theirs[0] == _note("Hello there.", PROFILE_BUILD_OFFER)
    assert theirs[1] == "And again."
    assert ours == [as_intended(text) for text in theirs]
    assert latched is True and ours_latched is True


def test_with_the_offer_off_the_first_dm_carries_the_plain_intro(asked: dict[bool, Asked]) -> None:
    (theirs, latched, _), (ours, ours_latched, _) = asked[True]["off"], asked[False]["off"]
    assert theirs == [_note("Hello there.", PLAIN_INTRO)]
    assert ours == [as_intended(text) for text in theirs]
    assert latched is None and ours_latched is None


def test_a_group_conversation_first_leaves_the_dm_without_a_note(asked: dict[bool, Asked]) -> None:
    (theirs, _, _), (ours, _, _) = asked[True]["group"], asked[False]["group"]
    assert [text.endswith("Hello, team.") for text in theirs] == [True, False] and theirs[1] == "Hello there."
    assert ours == [as_intended(text) for text in theirs]


def test_the_sethome_nudge_goes_only_to_who_may_run_it(asked: dict[bool, Asked]) -> None:
    nudge, gated = asked[True]["nudge"][2], asked[True]["gated"][2]
    assert len(nudge) == 2 and "/sethome" in nudge[0] and nudge[1] == "Hello there, friend."
    assert gated == ["Hello there, friend."]
    assert asked[False]["nudge"][2] == nudge and asked[False]["gated"][2] == gated
