"""The status line under the composer, through the real `hermes` in a pseudo-terminal with
`fake_provider.py` as the model: the context gauge counts against the model's own window (the model
tables, as compaction counts it), not the fallback window every unknown model gets."""

# ruff: noqa: RUF001 -- the screens hold the prompt glyph (U+276F)

import os
import sys
from pathlib import Path

import pytest
from tests.e2e import fake_provider
from tests.e2e.repl_pty import Terminal

pytestmark = pytest.mark.platforms("posix")

NEW = Path(sys.executable).parent / "hermes"
ANSWERED = "telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n    offer_version: 2\n"


def test_the_context_gauge_counts_against_the_models_own_window(tmp_path: Path) -> None:
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home.mkdir()
    work.mkdir()
    server = fake_provider.serve([{"text": "Hello there, friend."}], log)
    port = server.server_address[1]
    # gpt-4.1-nano's window is 1,047,576 tokens in the model tables; an unknown model counts 256K.
    (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: openai/gpt-4.1-nano\n"
                                      f"  base_url: http://127.0.0.1:{port}/v1\n{ANSWERED}")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHON"))}
    env.update(HERMES_HOME=str(home), HOME=str(tmp_path), TERM="xterm-256color", LANG="C.UTF-8", LC_ALL="C.UTF-8",
               TZ="UTC", HERMES_NO_UPDATE_CHECK="1")
    try:
        with Terminal.spawn([str(NEW), "--cli"], env=env, cwd=work, columns=100, lines=30) as term:
            term.wait_text("❯", timeout=60, screen_only=True)
            term.wait_idle(500, timeout=30)
            term.type("hello", per_key=0.005)
            term.press("enter", gap=0.15)
            term.wait_text("Hello there, friend.", timeout=60)
            term.wait_idle(800, timeout=30)
            status = next(row for row in term.screen_lines() if row.startswith(" ☤ "))
            assert "15/1M" in status, status
    finally:
        server.shutdown()
        server.server_close()
