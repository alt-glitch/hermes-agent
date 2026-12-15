"""A long command's approval card, on every platform that draws its own card: never cut with Allow still offered.

`main` (#62359) sent the whole command just before a card whose preview it had to shorten, or offered only Deny
when it could not. The rewrite's adapters draw `main`'s card from the gateway's parts; where that card would pass
the platform's limit, the command still reaches the user whole (the gateway's own card, several Slack sections,
the whole command on Teams and Matrix) or the card says it was shortened and offers only Deny (WhatsApp Cloud's
1024-character body). Each platform runs against its capability stand-in, with the longest command whose card
the gateway still sends as one message (`Lane.pieces`; a longer card goes as several messages of the gateway's own
Markdown card, the command whole), and with one past 2000 characters where that still fits one message.
"""

import json
from pathlib import Path

import pytest
from capabilities import discord, matrix, slack, teams, telegram, whatsapp_cloud
from capabilities.harness import Rig, Step, run_ours

from hermes.gateway import texts
from hermes.gateway.delivery.writes import Lane

RIGS: dict[str, Rig] = {m.PLATFORM: m.RIG for m in (telegram, slack, discord, matrix, teams, whatsapp_cloud)
                        if m.RIG is not None}
DENY_ONLY = "so only Deny is offered"


def _longest(rig: Rig) -> int:
    """The longest `echo qqq...` whose Markdown card the gateway sends as one message on *rig*'s platform."""
    standin = rig.standin()
    try:
        lane = Lane(rig.ours(standin))
        low, high = 1, 40_000
        while low < high:
            middle = (low + high + 1) // 2
            card = texts.approval_buttons_card("echo " + "q" * middle, "recursive delete", "5 minutes")
            low, high = (middle, high) if len(lane.pieces(card)) == 1 else (low, middle - 1)
        return low
    finally:
        standin.close()


@pytest.mark.parametrize("platform", sorted(RIGS))
def test_a_long_commands_card_shows_it_whole_or_offers_only_deny(platform: str, tmp_path: Path) -> None:
    rig = RIGS[platform]
    longest = _longest(rig)
    for size in sorted({longest, min(2100, longest)}):   # past 2000: Discord's, Teams' and Matrix's own limits
        standin = rig.standin()
        try:
            ours = run_ours(rig, standin, Step("approval", {"command": "echo " + "q" * size}), tmp_path)
            seen = json.dumps(rig.received(standin, Step("approval")), ensure_ascii=False)
        finally:
            standin.close()
        assert ours.get("ok") is True, (size, ours)
        if DENY_ONLY in seen:
            assert "Approve" not in seen and "Allow" not in seen, (size, seen[:2000])
        else:
            assert seen.count("q") >= size, (size, seen.count("q"))
