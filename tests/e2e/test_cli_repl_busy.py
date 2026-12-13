"""Text typed while a turn runs, through the real `hermes` in a pseudo-terminal with `fake_provider.py`
as the model. In the default busy mode (`interrupt`) a message sent while the model is still answering
redirects the running turn, as `main` does: the request in flight is cut, the correction joins the
conversation and the same turn asks again, so nothing completed is thrown away and no second turn
starts (`main`'s `_tui_enter_while_busy`: `agent.redirect`)."""

# ruff: noqa: RUF001 -- the screens hold the prompt glyph (U+276F)

import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.e2e import fake_provider
from tests.e2e.repl_pty import Terminal

pytestmark = pytest.mark.platforms("posix")

NEW = Path(sys.executable).parent / "hermes"
ANSWERED = "telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n    offer_version: 2\n"


def user_texts(body: dict) -> list[str]:
    return [str(m.get("content")) for m in body.get("messages", []) if m.get("role") == "user"]


@pytest.fixture
def chat(tmp_path: Path) -> Iterator[tuple[Terminal, Path]]:
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home.mkdir()
    work.mkdir()
    # The first answer is held back long enough for a correction to arrive while it is awaited.
    server = fake_provider.serve([{"delay": 4, "text": "Too late."}, {"text": "Corrected answer."}], log)
    port = server.server_address[1]
    (home / "config.yaml").write_text(
        f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n{ANSWERED}")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHON"))}
    env.update(HERMES_HOME=str(home), HOME=str(tmp_path), TERM="xterm-256color", LANG="C.UTF-8", LC_ALL="C.UTF-8",
               TZ="UTC", HERMES_NO_UPDATE_CHECK="1")
    try:
        with Terminal.spawn([str(NEW), "--cli"], env=env, cwd=work, columns=100, lines=30) as term:
            term.wait_text("❯", timeout=60, screen_only=True)
            term.wait_idle(500, timeout=30)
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
    screen = term.transcript()
    assert "↪ Redirected current turn: 'second'" in screen
    assert "(tip) Your correction redirected the current run without discarding completed work." in screen
    assert "Sending after interrupt" not in screen and "New message detected" not in screen
    assert "Too late." not in screen
    sent = requests(log)
    assert len(sent) == 2   # one turn asked twice, no turn of its own for the correction
    assert user_texts(sent[1])[0] == "first"
    assert user_texts(sent[1])[-1].endswith("\n\nsecond")
