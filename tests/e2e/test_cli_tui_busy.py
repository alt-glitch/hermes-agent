"""Text typed while a turn runs, through the real `hermes` (the terminal UI) in a pseudo-terminal with
`fake_provider.py` as the model. With `display.busy_input_mode: interrupt` a message sent while the model is
still answering redirects the running turn, as `main` does: the request in flight is cut, the correction joins the
conversation and the same turn asks again, so nothing completed is thrown away and no second turn
starts (`main`'s `_tui_enter_while_busy`: `agent.redirect`). With no mode in config.yaml the terminal UI queues,
as main's Ink TUI does (`useConfigSync.ts` `TUI_BUSY_DEFAULT`): the running turn ends whole, then the message is
sent as the next turn. Moved from the classic REPL's test before the REPL is deleted; the REPL's own
`↪ Redirected current turn` line and tip are the REPL's words, not the UI's."""



import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.e2e import fake_provider
from tests.e2e.repl_pty import IDE_VARIABLES, Terminal

pytestmark = pytest.mark.platforms("posix")

NEW = Path(sys.executable).parent / "hermes"
ANSWERED = "telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n    offer_version: 2\n"


def user_texts(body: dict) -> list[str]:
    return [str(m.get("content")) for m in body.get("messages", []) if m.get("role") == "user"]


@pytest.fixture(params=["display:\n  busy_input_mode: interrupt\n"])
def chat(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[tuple[Terminal, Path]]:
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home.mkdir()
    work.mkdir()
    # The first answer is held back long enough for a correction to arrive while it is awaited.
    server = fake_provider.serve([{"delay": 4, "text": "Too late."}, {"text": "Corrected answer."}], log)
    port = server.server_address[1]
    (home / "config.yaml").write_text(
        f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n{ANSWERED}"
        + request.param)
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHON", *IDE_VARIABLES))}
    env.update(HERMES_HOME=str(home), HOME=str(tmp_path), TERM="xterm-256color", LANG="C.UTF-8", LC_ALL="C.UTF-8",
               TZ="UTC", HERMES_NO_UPDATE_CHECK="1")
    try:
        with Terminal.spawn([str(NEW)], env=env, cwd=work, columns=100, lines=30) as term:
            term.wait_text("\u25cf ", timeout=60, screen_only=True)  # the status dot: the backend answered
            yield term, log
    finally:
        server.shutdown()
        server.server_close()


def requests(log: Path) -> list[dict]:
    rows = [json.loads(line) for line in log.read_text().split("\n") if line] if log.exists() else []
    return [r["body"] for r in rows if r["path"].endswith("/chat/completions") and r["body"].get("tools")]


def test_a_message_sent_while_the_model_answers_redirects_the_turn(chat: tuple[Terminal, Path]) -> None:
    term, log = chat
    term.type("first", per_key=0.005)
    term.press("enter", gap=0.15)
    term.wait_for(lambda _: len(requests(log)) >= 1, timeout=60, what="the first request")
    term.type("second", per_key=0.005)
    term.press("enter", gap=0.15)
    term.wait_text("Corrected answer.", timeout=60)
    term.wait_idle(800, timeout=30)
    screen = "\n".join(term.screen_lines())
    assert "Too late." not in screen
    sent = requests(log)
    assert len(sent) == 2   # one turn asked twice, no turn of its own for the correction
    assert user_texts(sent[1])[0] == "first"
    assert user_texts(sent[1])[-1].endswith("\n\nsecond")


@pytest.mark.parametrize("chat", [""], indirect=True)
def test_with_no_mode_in_the_profile_a_message_sent_mid_turn_waits_for_the_turn_to_end(
        chat: tuple[Terminal, Path]) -> None:
    term, log = chat
    term.type("first", per_key=0.005)
    term.press("enter", gap=0.15)
    term.wait_for(lambda _: len(requests(log)) >= 1, timeout=60, what="the first request")
    term.type("second", per_key=0.005)
    term.press("enter", gap=0.15)
    term.wait_text("Corrected answer.", timeout=60)
    term.wait_idle(800, timeout=30)
    assert "Too late." in "\n".join(term.screen_lines())   # the first turn was not cut
    sent = requests(log)
    assert len(sent) == 2   # two turns: the second message waited for the first to end
    assert user_texts(sent[0]) == ["first"]
    assert user_texts(sent[1]) == ["first", "second"]
