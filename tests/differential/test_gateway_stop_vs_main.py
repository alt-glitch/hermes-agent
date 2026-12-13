"""`/stop` in a Telegram chat while a turn runs and the chat has more waiting, against `main`'s gateway.

`main` (`gateway/run_inbound.py` `_hm_stop_owner_turn`, e69cda137a): `/stop` ends the turn and cancels
every follow-up the chat queued; a steer the turn had not delivered is dropped, never run as a turn of its
own (34f2ce4cbd, 58d380ced5, #159085). The next message runs as usual. The harness is the pause
differential's (`test_gateway_pause_vs_main.py`): a turn held open in the fake model, a follow-up the
gateway acknowledged (a steer: the turn never reaches a tool, so it is left undelivered), then `/stop`.
In queue mode `main`'s Telegram batcher joins a follow-up and a `/stop` typed within its window into one
text, so that mode cannot be driven this way; the queued case is `tests/integration`'s.
"""

import threading

import pytest
from main_tree import requires_main
from test_gateway_pause_vs_main import SEEN, Shown, _step
from test_slash_gateway_vs_main import USER, Chat, started
from tests.integration.waiting import until

pytestmark = [requires_main, pytest.mark.platforms("posix")]


def _conversation(chat: Chat) -> Shown:
    chat.standin.user_says("first", chat=USER, user=USER)
    until(lambda: len(chat.asked()) == 1, timeout=120, why="the first turn never reached the model")
    chat.say("second")
    return [("/stop", _step(chat, "/stop")), ("and now", _step(chat, "and now"))]


@pytest.fixture(scope="module")
def sides(tmp_path_factory: pytest.TempPathFactory) -> dict[bool, tuple[Shown, list[str]]]:
    root = tmp_path_factory.mktemp("gateway-stop")
    out: dict[bool, tuple[Shown, list[str]]] = {}
    for main in (True, False):
        release = threading.Event()
        script = [{"text": "First answer.", "until": release}, {"text": "After stop."}, {"text": "Spare."}]
        with started(root / ("main" if main else "new")) as start:
            chat = start(main, script, {"display": {"busy_input_mode": "steer"}, **SEEN},
                         environ={"HERMES_TELEGRAM_FOLLOWUP_GRACE_SECONDS": "0"})
            try:
                out[main] = (_conversation(chat), chat.asked())
            finally:
                release.set()
    return out


def test_stop_answers_as_mains(sides: dict[bool, tuple[Shown, list[str]]]) -> None:
    assert sides[False][0] == sides[True][0]


def test_what_was_waiting_never_reaches_the_model(sides: dict[bool, tuple[Shown, list[str]]]) -> None:
    """Two turns reach the model on both sides and the steer never does. (The second prompt itself differs:
    after a stop `main` stores a placeholder answer for the stopped turn, while the rewrite sends the stopped
    turn's words with the next ones: plans/core-v1.md, "From gateway" 2026-12-14.)"""
    for _shown, asked in sides.values():
        assert len(asked) == 2 and asked[-1].endswith("and now") and not any("second" in text for text in asked)
