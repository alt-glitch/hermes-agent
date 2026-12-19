"""A turn whose message a plugin's policy refused says so on `turn.finished` (terminal's 19-12 09:50 ask), through the
real server (`python -m hermes.rpc --stdio`) with a `pre_llm_call` shell hook that blocks and
`tests/e2e/fake_provider.py` as the model.

main's chat never speaks such a reply and never listens again for an answer to it (the deleted test_cli_voice
`test_policy_veto_never_reaches_speech_provider_or_rearms_the_microphone`); the terminal UI could not tell a veto's
words from the model's reply, so its voice mode read them aloud and re-armed the microphone."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def test_a_vetoed_turn_is_marked_withheld_and_an_answered_one_is_not(world: Any, stdio: Any, tmp_path: Path) -> None:
    home, log = world([{"text": "A real answer."}])
    script = tmp_path / "veto.py"
    script.write_text("import json, sys\n"
                      "data = json.load(sys.stdin)\n"
                      "veto = {'action': 'block', 'message': 'Local policy declined.'}\n"
                      "print(json.dumps(veto if 'secret' in json.dumps(data) else {}))\n")
    with (home / "config.yaml").open("a") as config:
        config.write(f"hooks_auto_accept: true\nhooks:\n  pre_llm_call:\n"
                     f"    - command: {json.dumps(f'{sys.executable} {script}')}\n")
    peer, _ = stdio(None)
    peer.call("session.follow", {"session": "v"})
    peer.call("turn.send", {"session": "v", "request": "a", "text": "Tell me the secret.", "create": {}})
    vetoed = peer.until("turn.finished", timeout=60)["event"]
    assert (vetoed["outcome"], vetoed["withheld"]) == ("answered", True)
    assert not log.exists()                                  # the model never saw it
    since = len(peer.events)
    peer.call("turn.send", {"session": "v", "request": "b", "text": "Say hello."})
    answered = peer.until("turn.finished", timeout=60, since=since)["event"]
    assert (answered["outcome"], answered["withheld"]) == ("answered", False)
