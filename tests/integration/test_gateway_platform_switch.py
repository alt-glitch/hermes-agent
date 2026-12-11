"""Which platforms a real home turns on, read by the real `hermes gateway run` (a temp home shaped
like the homes users have, nothing reaches a real platform: Telegram points at a closed local port).

`main`'s rule (`gateway/config_loader.py`, `gateway/config_env.py`): an `enabled` the user wrote
decides; without one, the platform's credential variables do. A block without `enabled` only
carries settings: the `webhook:` block of a home that never turned the listener on opens no port
(the listener faces the internet: e140c02d51), and a top-level `slack:` block of display options
or a lone `EMAIL_ADDRESS` starts nothing. A bundled platform listed in `plugins.disabled`
(`platforms/<name>`, the key `hermes plugins disable` writes, 643dea487b) is not started even with
its token in `.env`.

Baseline counterexample (compat, real homes): before this, the gateway started every platform with
a block (a home with display-only `slack:`/`discord:`/`mattermost:` blocks got three "stays down"
errors and an email adapter `main` never ran), opened the webhook port of a block without
`enabled`, and connected Telegram although `plugins.disabled` listed `platforms/telegram`.
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

pytestmark = pytest.mark.platforms("posix")
HERMES = [sys.executable, "-m", "hermes.cli.entry"] if not (Path(sys.executable).parent / "hermes").exists() else [
    str(Path(sys.executable).parent / "hermes")]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _listening(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _home(tmp_path: Path, *, webhook: str, disabled: bool) -> tuple[Path, int]:
    home = tmp_path / "home"
    home.mkdir()
    port = _free_port()
    (home / "config.yaml").write_text(
        f"telegram:\n  base_url: http://127.0.0.1:{_free_port()}\n"
        "slack:\n  require_mention: true\n"
        f"platforms:\n  webhook:\n{webhook}    extra:\n      port: {port}\n"
        + ("plugins:\n  disabled:\n    - platforms/telegram\n" if disabled else ""))
    (home / ".env").write_text("TELEGRAM_BOT_TOKEN=123456789:AAHfakefakefakefakefakefakefake\n"
                               "EMAIL_ADDRESS=bot@example.org\n")
    return home, port


def _run(home: Path, until: Callable[[str], bool]) -> tuple[str, dict[str, object], int]:
    """Start the gateway, wait until *until* holds for its log, return the log, the platforms in
    `gateway_state.json` and the exit code after Ctrl+C."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "TELEGRAM_", "EMAIL_", "WEBHOOK_"))}
    env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(home / "locks"), "NO_COLOR": "1"}
    proc = subprocess.Popen([*HERMES, "gateway", "run"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True)
    log = home / "logs" / "gateway.log"
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            text = log.read_text() if log.exists() else ""
            if until(text):
                break
            assert proc.poll() is None, proc.communicate()
            time.sleep(0.1)
        else:
            raise AssertionError(f"the gateway never got there:\n{text}")
        state = json.loads((home / "gateway_state.json").read_text())
    finally:
        proc.send_signal(signal.SIGINT)
        proc.communicate(timeout=30)
    return log.read_text(), state["platforms"], proc.returncode


def test_a_block_without_enabled_and_a_disabled_plugin_start_nothing(tmp_path: Path) -> None:
    home, port = _home(tmp_path, webhook="", disabled=True)
    text, platforms, code = _run(home, lambda log: "Telegram stays off: plugins.disabled lists platforms/telegram"
                                 in log and "Press Ctrl+C to stop" in log)
    time.sleep(1.5)   # Telegram's first attempt comes at once (the control below shows it within this window)
    text = (home / "logs" / "gateway.log").read_text()
    assert code == 0
    assert platforms == {}
    assert not _listening(port)
    assert "telegram disconnected" not in text
    assert not any(name in text for name in ("Slack stays down", "Email stays down", "Webhook"))


def test_the_same_home_with_enabled_written_and_no_disable_starts_both(tmp_path: Path) -> None:
    """Control for the test above. The route `hermes webhook subscribe` wrote is announced at start,
    as `main` announces it (a real home's start line said "(none configured)" for its one route)."""
    home, port = _home(tmp_path, webhook="    enabled: true\n", disabled=False)
    (home / "webhook_subscriptions.json").write_text(json.dumps({"ci": {"secret": "s3cret-value", "prompt": "x"}}))
    text, platforms, code = _run(home, lambda log: "telegram disconnected" in log and _listening(port))
    assert code == 0
    assert set(platforms) == {"telegram", "webhook"}
    assert "plugins.disabled" not in text
    assert f":{port} — routes: ci" in text
