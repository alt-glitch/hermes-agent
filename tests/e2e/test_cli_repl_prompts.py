"""Prompts inside the chat, through the real `hermes` in a pseudo-terminal with `fake_provider.py`
as the model: a `clarify` question the model asks mid-turn (shown as main's panel, answered with
the keys, the answer sent back to the model), the same question stopped by Ctrl+C (the turn ends,
the chat takes the next message), and a destructive command's confirmation (`/new`)."""

# ruff: noqa: RUF001 -- the screens hold the prompt glyph and the row cursor (U+276F)

import json
import os
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from tests.e2e import fake_provider
from tests.e2e.repl_pty import Terminal

pytestmark = pytest.mark.platforms("posix")

NEW = Path(sys.executable).parent / "hermes"
ANSWERED = "telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n    offer_version: 2\n"
ASK = {"tool_calls": [{"name": "clarify", "arguments": {"questions": [
    {"question": "Which color should the logo be?", "choices": ["Teal", "Amber", "Plum"]}]}}]}


@dataclass
class Chat:
    term: Terminal
    log: Path

    def requests(self) -> list[dict]:
        rows = [json.loads(line) for line in self.log.read_text().split("\n") if line] if self.log.exists() else []
        return [r["body"] for r in rows if r["path"].endswith("/chat/completions") and r["body"].get("tools")]

    def send(self, text: str) -> None:
        self.term.type(text, per_key=0.005)
        self.term.press("enter", gap=0.15)


def chat(root: Path, script: list[dict]) -> Iterator[Chat]:
    home, work, log = root / "home", root / "work", root / "requests.jsonl"
    home.mkdir()
    work.mkdir()
    server = fake_provider.serve(script, log)
    port = server.server_address[1]
    (home / "config.yaml").write_text(
        f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n{ANSWERED}")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHON"))}
    env.update(HERMES_HOME=str(home), HOME=str(root), TERM="xterm-256color", LANG="C.UTF-8", LC_ALL="C.UTF-8",
               TZ="UTC", HERMES_NO_UPDATE_CHECK="1")
    try:
        with Terminal.spawn([str(NEW), "--cli"], env=env, cwd=work, columns=100, lines=30) as term:
            term.wait_text("❯", timeout=60, screen_only=True)
            term.wait_idle(500, timeout=30)
            yield Chat(term, log)
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def clarifying(tmp_path: Path) -> Iterator[Chat]:
    yield from chat(tmp_path, [ASK, {"text": "Amber it is."}, {"text": "Still here."}])


def tool_result(body: dict) -> dict:
    return json.loads(next(m["content"] for m in body["messages"] if m.get("role") == "tool"))


def test_a_clarify_question_shows_mains_panel_and_its_answer_reaches_the_model(clarifying: Chat) -> None:
    term = clarifying.term
    clarifying.send("design a logo")
    term.wait_text("4. Other (type your answer)", timeout=60)
    time.sleep(0.3)   # the countdown ticks while the question waits: the screen is never idle
    screen = "\n".join(term.screen_lines())
    assert "Hermes Agent needs your input" in screen
    assert "❯ 1. Teal (Recommended)" in screen and "4. Other (type your answer)" in screen
    assert "Enter to lock" in screen and "? ❯" in screen
    term.press("down", "enter", gap=0.15)
    term.wait_text("Amber it is.", timeout=60)
    term.wait_idle(300)
    assert "? Clarify: Which color should the logo be? → Amber" in term.transcript()
    assert "needs your input" not in "\n".join(term.screen_lines())
    _, second = clarifying.requests()
    result = tool_result(second)
    assert result["outcome"] == "submitted"
    assert result["responses"][0]["status"] == "answered"
    assert result["responses"][0]["user_response"] == "Amber"


def test_ctrl_c_closes_the_question_with_its_turn_and_the_chat_goes_on(clarifying: Chat) -> None:
    term = clarifying.term
    clarifying.send("design a logo")
    term.wait_text("4. Other (type your answer)", timeout=60)
    time.sleep(0.3)   # the countdown ticks while the question waits: the screen is never idle
    term.press("ctrl-c")
    term.wait_gone("needs your input", timeout=30)
    term.wait_idle(500)
    assert len(clarifying.requests()) == 1      # the stopped turn asked the model nothing more
    clarifying.send("are you there?")
    term.wait_text("Amber it is.", timeout=60)  # the next scripted reply answers the next turn
    texts = [m.get("content") for m in clarifying.requests()[-1]["messages"] if m.get("role") == "user"]
    assert "are you there?" in str(texts[-1])


def test_a_destructive_command_asks_in_mains_panel(tmp_path: Path) -> None:
    for session in chat(tmp_path, [{"text": "Hello there, friend."}]):
        term = session.term
        session.send("hello")
        term.wait_text("Hello there, friend.", timeout=60)
        term.wait_idle(500)
        session.send("/new")
        term.wait_text("[1] Approve Once", timeout=30)
        term.wait_idle(300)
        screen = "\n".join(term.screen_lines())
        assert "/new — destroys conversation state" in screen
        assert "❯ [1] Approve Once — proceed this time only" in screen
        assert "[3] Cancel — keep current conversation" in screen
        assert "type 1/2/3, or ↑/↓ to select, Enter to confirm" in screen
        assert "⚠ ❯ type 1/2/3, or use ↑/↓ then Enter" in screen
        term.type("3")
        term.wait_text("/new cancelled. Conversation unchanged.", timeout=30)
        session.send("/new")
        term.wait_text("[1] Approve Once", timeout=30)
        term.press("down", "up", "enter", gap=0.15)
        term.wait_text("New session started", timeout=30)


def test_slash_skills_stack_once_in_a_real_turn_without_echoing_their_contents(tmp_path: Path) -> None:
    for active in chat(tmp_path, [{"text": "Travel saved."}]):
        for name, note in (("trip-log", "Record each halt."), ("night-map", "File the map.")):
            folder = tmp_path / "home" / "skills" / name
            folder.mkdir(parents=True)
            (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Travel\n---\n{note}")
        active.send("/trip-log /night-map Walk the coast.")
        active.term.wait_text("Travel saved.", timeout=45, screen_only=True)
        request, = active.requests()
        last = json.dumps(request["messages"][-1]["content"])
        assert last.count("Record each halt.") == last.count("File the map.") == 1
        assert "/trip-log /night-map Walk the coast." in last
        assert "Record each halt." not in "\n".join(active.term.screen_lines())
