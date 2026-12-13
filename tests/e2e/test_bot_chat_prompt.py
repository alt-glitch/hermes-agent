"""A Bot Chat's system prompt on a Bot Mode install, through a real `hermes chat -c "Bot Chat" --create-if-missing -Q`
turn (main's local delivery runs exactly this) against the scripted model.

The teammate section (`Roster.section()`, equal to main's: test_tools_bot_roster_vs_main.py) is in the prompt of the
profile's Bot Chat, and the start date is replaced by the time zone (the conversation lasts months). Another
conversation of the same profile, and a Bot Chat on an install that does not run Bot Mode, get neither.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.e2e import fake_provider

from hermes.core.home import Home
from hermes.tools.bots.roster import PROTOCOL_HEADING, Roster

HERMES = Path(sys.executable).with_name("hermes")


def _turn(root: Path, tmp_path: Path, *args: str) -> str:
    log = tmp_path / f"model-{len(list(tmp_path.glob('model-*')))}.jsonl"
    model = fake_provider.serve([{"text": "Hi."}], log)
    try:
        (root / "config.yaml").write_text("model:\n  provider: custom\n  default: fake\n"
                                          f"  base_url: http://127.0.0.1:{model.server_address[1]}/v1\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env |= {"HERMES_HOME": str(root), "OPENAI_API_KEY": "sk-fake", "TZ": "UTC", "HOME": str(tmp_path)}
        done = subprocess.run([str(HERMES), "chat", *args, "-Q", "-q", "hello"], env=env, cwd=tmp_path,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120, check=False)
    finally:
        model.shutdown()
        model.server_close()
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(log.read_text().splitlines()[0])["body"]["messages"][0]["content"]


@pytest.mark.parametrize("managed", [True, False])
def test_the_bot_chat_prompt_carries_the_roster(tmp_path: Path, managed: bool) -> None:
    root = tmp_path / "root"
    root.mkdir()
    if managed:
        (root / "profile.yaml").write_text("ui_meta:\n  hermes-bots:\n    title: Chief of staff\n")
    bot_chat = _turn(root, tmp_path, "-c", "Bot Chat", "--create-if-missing")
    other = _turn(root, tmp_path)
    section = Roster.of(Home.at(root)).section()
    assert (PROTOCOL_HEADING in bot_chat) is managed and PROTOCOL_HEADING not in other
    assert ("Conversation started:" not in bot_chat) is managed and "Conversation started:" in other
    if managed:
        assert section in bot_chat and "Timezone: " in bot_chat
