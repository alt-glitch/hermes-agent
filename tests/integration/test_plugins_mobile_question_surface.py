"""Which surfaces' questions ping the phone (main: `on_session_prompt` fires for Hermes' own `local` sessions only, the
CLI, the terminal UI and the Desktop, never for a messaging platform's chat, whose person is asked there).

The connector's real handlers with the SDK's stand-in host, paired to a stand-in relay: a turn starts on a surface,
it asks a question, and the relay gets one "Question" notification or none. The end-to-end path (a real `hermes`
asking) is test_plugins_mobile_prompts_vs_main.py; a messaging platform's turn cannot be driven there (loopback
runs its turns as the terminal's), so the rule for them is held here.
"""

import importlib
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from hermes_plugin import testing
from hermes_plugin.hooks import Asked, QuestionOpen, TurnStart
from tests.differential.test_plugins_mobile_push_vs_main import INSTALL_KEY, Relay, _paired, opened

PORT = Path(__file__).resolve().parents[2] / "plugins" / "hermes-mobile-app-connector"
LOADED = testing.load(PORT)
push: Any = importlib.import_module(f"{LOADED.package}.push")


@pytest.fixture
def relay() -> Iterator[Relay]:
    server = Relay()
    yield server
    server.server.shutdown()
    server.server.server_close()


@pytest.mark.parametrize(("surface", "pings"), [("cli", True), ("tui", True), ("desktop", True),
                                                ("telegram", False), ("discord", False), ("", False)])
def test_a_question_pings_the_phone_from_hermes_own_surfaces_only(tmp_path: Path, relay: Relay, surface: str,
                                                                  pings: bool) -> None:
    home = tmp_path / "home"
    _paired(home, relay)
    shutil.rmtree(home / "plugins")   # the stand-in host loads the port itself
    plugin = testing.FakePlugin(id="hermes-mobile-app-connector", root=PORT, data_dir=tmp_path / "data", home=home,
                                secrets={"HERMES_MOBILE_PUSH_RELAY_URL": relay.url,
                                         "HERMES_MOBILE_PUSH_INSTALL_KEY": INSTALL_KEY})
    session = f"s-{surface or 'none'}"
    push.turn_started(TurnStart(session, 1, "Plan my week.", surface), plugin)
    push.question_opened(QuestionOpen(session, "q-1", "clarify", "Which days?",
                                      (Asked("days", "Which days?", ("Mon", "Tue")),)), plugin)
    push.DELIVERIES.close(5.0)   # sent, and its worker stopped
    sent = [opened(note) for note in relay.received]
    assert [note["private"]["title"] for note in sent] == (["Question"] if pings else [])
