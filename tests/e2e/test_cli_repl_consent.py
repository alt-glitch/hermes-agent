"""The first-run shared-metrics question, through the real `hermes` in a pseudo-terminal (bare `hermes`, the
terminal UI, and `--cli`, the classic prompt while it ships): asked on
a profile that never answered, the answer recorded in config.yaml as main records it, Escape left
unanswered (asked again), an answered profile never asked, an old unseen "No thanks" asked once more, and
keys typed while Hermes started never answer it (`main` 57de31f8da)."""

import os
import sys
from pathlib import Path

import pytest
from tests.e2e import fake_provider
from tests.e2e.repl_pty import Terminal

from hermes.core.config.store import ConfigStore
from hermes.core.text import strip_ansi

pytestmark = pytest.mark.platforms("posix")

NEW = Path(sys.executable).parent / "hermes"
PROMPT = chr(0x276F)  # the composer glyph


def launch(root: Path, telemetry: str | None, keys: tuple[str, ...],
           early: tuple[str, ...] = (), argv: tuple[str, ...] = ("--cli",)) -> tuple[str, dict]:
    """Start the chat on a home holding *telemetry* (config text; None keeps the file as the last
    run left it, with the fake model's new port), type *early* at once (while Hermes starts), press
    *keys* once the question shows (none: expect no question), leave with Ctrl+D; the screen and the
    config written."""
    home, work = root / "home", root / "work"
    home.mkdir(exist_ok=True)
    work.mkdir(exist_ok=True)
    server = fake_provider.serve([{"text": "hi"}], root / "requests.jsonl")
    config = home / "config.yaml"
    if telemetry is None:
        ConfigStore(home).set(("model", "base_url"), f"http://127.0.0.1:{server.server_address[1]}/v1")
    else:
        config.write_text(f"model:\n  provider: custom\n  default: fake-model\n  base_url: "
                          f"http://127.0.0.1:{server.server_address[1]}/v1\n{telemetry}")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHON"))}
    env.update(HERMES_HOME=str(home), HOME=str(root), TERM="xterm-256color", LANG="C.UTF-8", LC_ALL="C.UTF-8",
               HERMES_NO_UPDATE_CHECK="1")
    try:
        with Terminal.spawn([str(NEW), *argv], env=env, cwd=work, columns=100, lines=30) as term:
            if early:
                term.press(*early, gap=0.05)
            if keys:
                term.wait_text("No thanks", timeout=60)
                term.wait_idle(300)
                term.press(*keys, gap=0.15)
            term.wait_text(PROMPT, timeout=60, screen_only=True)
            term.wait_idle(500)
            # The terminal UI takes the whole screen once it starts: what was printed before it is in the output.
            screen = term.transcript() + strip_ansi(bytes(term.raw).decode("utf-8", "replace"))
            term.press("ctrl-d")
            term.wait_exit(30)
    finally:
        server.shutdown()
        server.server_close()
    return screen, ConfigStore(home).user()


def metrics(config: dict) -> dict | None:
    return (config.get("telemetry") or {}).get("shared_metrics")


SURFACES = pytest.mark.parametrize("argv", [(), ("--cli",)], ids=["terminal-ui", "classic"])


@SURFACES
def test_sharing_is_recorded_with_the_offer_version(tmp_path: Path, argv: tuple[str, ...]) -> None:
    screen, config = launch(tmp_path, "", ("up", "enter"), argv=argv)
    assert "Help improve Hermes?" in screen and " → (○) Share with Nous" in screen
    assert "✓ Shared metrics sent to Nous once a day. Change it any time with `hermes setup telemetry`." in screen
    assert metrics(config) == {"enabled": True, "send": True, "offer_version": 2}
    again, _ = launch(tmp_path, None, (), argv=argv)    # answered: the next chat starts without the question
    assert "Help improve Hermes?" not in again


@SURFACES
def test_escape_leaves_it_unanswered_and_it_is_asked_again(tmp_path: Path, argv: tuple[str, ...]) -> None:
    screen, config = launch(tmp_path, "", ("esc",), argv=argv)
    assert "Not answered; Hermes will ask again." in screen
    assert metrics(config) is None
    screen, config = launch(tmp_path, None, ("enter",), argv=argv)   # asked again; No thanks is the default
    assert "✓ Shared metrics off." in screen
    assert metrics(config) == {"enabled": False, "send": False, "offer_version": 2}


@SURFACES
def test_an_old_no_thanks_is_asked_once_more_and_escape_keeps_it(tmp_path: Path, argv: tuple[str, ...]) -> None:
    old = "telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n"
    screen, config = launch(tmp_path, old, ("esc",), argv=argv)
    assert "Asking once more: an earlier version could save \"No thanks\" before you saw this question." in screen
    assert "Kept \"No thanks\"." in screen
    assert metrics(config) == {"enabled": False, "send": False, "offer_version": 2}


def test_keys_typed_while_hermes_starts_never_answer_it(tmp_path: Path) -> None:
    screen, config = launch(tmp_path, "", ("esc",), early=("up", "enter"))
    assert "Help improve Hermes?" in screen and "Not answered; Hermes will ask again." in screen
    assert "✓ Shared metrics" not in screen
    assert metrics(config) is None
