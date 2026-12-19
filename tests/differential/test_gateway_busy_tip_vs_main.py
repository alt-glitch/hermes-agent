"""The one-time `/busy` tip on a profile's first busy acknowledgement, against `main`'s gateway.

`main` (`gateway/run_busy.py` `_busy_ack_message`, `agent/onboarding.py`): the first time a message reaches a
chat whose turn is running and the gateway acknowledges it, the acknowledgement carries a tip about `/busy` that
matches what the message did (interrupted, steered, redirected), and `onboarding.seen.busy_input_prompt: true` is
written to config.yaml so it never shows again. Each side is its real gateway with the Telegram stand-in and the
fake model (the harness of `test_slash_gateway_vs_main.py`), on a fresh home that has seen no tip.
"""

import threading
from pathlib import Path

import pytest
from main_tree import requires_main
from ruamel.yaml import YAML
from test_gateway_pause_vs_main import _since
from test_slash_gateway_vs_main import USER, started
from tests.integration.waiting import until

pytestmark = [requires_main, pytest.mark.platforms("posix")]


def _side(root: Path, main: bool, mode: str) -> tuple[list[str], object]:
    """The acknowledgement of a message sent while the first turn runs, and the config's latch after it."""
    release = threading.Event()
    script = [{"text": "First answer.", "until": release}, {"text": "Second answer."}]
    with started(root / ("main" if main else "new")) as start:
        chat = start(main, script, {"display": {"busy_input_mode": mode}},
                     environ={"HERMES_TELEGRAM_FOLLOWUP_GRACE_SECONDS": "0"})
        try:
            before = len(chat.shown())
            chat.standin.user_says("first", chat=USER, user=USER)
            until(lambda: len(chat.asked()) == 1, timeout=120, why="the first turn never reached the model")
            ack = chat.say("second")
            release.set()
            assert ack[0] in _since(chat, before)
            config = YAML(typ="safe").load((chat.home / "config.yaml").read_text()) or {}
            return ack, ((config.get("onboarding") or {}).get("seen") or {}).get("busy_input_prompt")
        finally:
            release.set()


@pytest.mark.parametrize("mode", ["interrupt", "steer"])
def test_the_first_busy_acknowledgement_carries_mains_tip(tmp_path_factory: pytest.TempPathFactory,
                                                          mode: str) -> None:
    root = tmp_path_factory.mktemp(f"busy-tip-{mode}")
    theirs, ours = _side(root, True, mode), _side(root, False, mode)
    assert ours == theirs
    assert "First-time tip" in theirs[0][0] and theirs[1] is True
