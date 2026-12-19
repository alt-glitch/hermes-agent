"""What the terminal UI says about the parts of `main` this version leaves out (SPEC-v1 section 6), through the real
`hermes` in a pseudo-terminal with `fake_provider.py` as the model.

A profile `main` left with a left-out chat-platform plugin enabled (weixin, which `main` enabled by default) and an
external memory provider (honcho) opens the terminal UI as usual: each is named once in a plain sentence saying it
is not available in this version and what happens instead, the first message is answered with built-in memory, the
UI quits cleanly, and the profile's config, the plugin's folder and its data are left byte for byte. (The Codex
app-server runtime applies only to OpenAI/Codex routes: tests/integration/test_slash_left_out.py.)
"""

import os
import re
import sys
from pathlib import Path

import pytest
from tests.e2e import fake_provider
from tests.e2e.repl_pty import IDE_VARIABLES, Terminal

from hermes.plugins.scope import LEFT_OUT, LEFT_OUT_MEMORY

pytestmark = pytest.mark.platforms("posix")

NEW = Path(sys.executable).parent / "hermes"
ANSWERED = "telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n    offer_version: 2\n"


def kept(home: Path) -> dict[str, bytes]:
    return {str(p.relative_to(home)): p.read_bytes() for p in sorted(home.rglob("*"))
            if p.is_file() and p.relative_to(home).parts[0] in ("plugins", "plugin-data", "config.yaml", ".env")}


def said(term: Terminal) -> str:
    """Everything drawn so far as one line of words: the UI wraps prose, so a sentence may span rows."""
    rows = term.scrollback_lines() + term.screen_lines()
    return re.sub(r"\s+", " ", " ".join(row.strip(" │┊") for row in rows))


def test_a_profile_with_left_out_parts_opens_says_each_once_and_answers(tmp_path: Path) -> None:
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home.mkdir()
    work.mkdir()
    plugin = home / "plugins" / "weixin"
    plugin.mkdir(parents=True)
    (plugin / "plugin.yaml").write_text("name: weixin\nversion: 1.0.0\ndescription: main's plugin\n")
    (plugin / "__init__.py").write_text("def register(ctx):\n    raise SystemExit('must never be imported')\n")
    (home / "plugin-data" / "weixin").mkdir(parents=True)
    (home / "plugin-data" / "weixin" / "state.json").write_text('{"kept": true}\n')
    server = fake_provider.serve([{"text": "Hello from the built-in loop."}], log)
    port = server.server_address[1]
    (home / "config.yaml").write_text(
        f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n"
        "memory:\n  provider: honcho\n  honcho:\n    workspace: kept\n"
        "plugins:\n  enabled: [weixin]\n"
        # main's default-plugin installer ran on this home (weixin came from it), so its record names main's defaults
        "_default_plugins_installed:\n  - google\n  - hermes-mobile-app-connector\n  - qqbot\n  - weixin\n" + ANSWERED)
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    before = kept(home)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHON", *IDE_VARIABLES))}
    env.update(HERMES_HOME=str(home), HOME=str(tmp_path), TERM="xterm-256color", LANG="C.UTF-8", LC_ALL="C.UTF-8",
               TZ="UTC", HERMES_NO_UPDATE_CHECK="1")
    try:
        with Terminal.spawn([str(NEW)], env=env, cwd=work, columns=120, lines=40) as term:
            term.wait_text("● ", timeout=60, screen_only=True)  # the status dot: the backend answered
            term.type("Say hello.", per_key=0.005)
            term.press("enter", gap=0.15)
            term.wait_text("Hello from the built-in loop.", timeout=60)
            term.wait_idle(800, timeout=30)
            words = said(term)
            for sentence in (
                f"{LEFT_OUT['weixin']} is not available in this version of Hermes: the plugin stays off.",
                f"{LEFT_OUT_MEMORY['honcho']} is not available in this version of Hermes: built-in memory is used "
                "instead.",
            ):
                assert words.count(sentence) == 1, f"{sentence!r} in {words!r}"
            assert "Traceback" not in words
            term.press("ctrl-d")
            assert term.wait_exit(30) == 0
    finally:
        server.shutdown()
        server.server_close()
    assert kept(home) == before
