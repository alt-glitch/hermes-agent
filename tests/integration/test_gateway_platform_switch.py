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


def _home(tmp_path: Path, *, webhook: str, disabled: bool, more: str = "") -> tuple[Path, int]:
    home = tmp_path / "home"
    home.mkdir()
    port = _free_port()
    (home / "config.yaml").write_text(
        f"telegram:\n  base_url: http://127.0.0.1:{_free_port()}\n"
        "slack:\n  require_mention: true\n"
        f"platforms:\n  webhook:\n{webhook}    extra:\n      port: {port}\n"
        + ("plugins:\n  disabled:\n    - platforms/telegram\n" if disabled else "") + more)
    (home / ".env").write_text("TELEGRAM_BOT_TOKEN=123456789:AAHfakefakefakefakefakefakefake\n"
                               "EMAIL_ADDRESS=bot@example.org\n")
    return home, port


def _env(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "TELEGRAM_", "EMAIL_", "WEBHOOK_",
                                                                      "DISCORD_"))}
    return env | {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(home / "locks"), "NO_COLOR": "1"}


def _status(home: Path) -> str:
    return subprocess.run([*HERMES, "gateway", "status"], env=_env(home), capture_output=True, text=True,
                          timeout=90).stdout


def _run(home: Path, until: Callable[[str], bool], settle: float = 0.0
         ) -> tuple[str, dict[str, dict[str, object]], int, str]:
    """Start the gateway, wait until *until* holds for its log and *settle* seconds more; return the
    log, the platforms in `gateway_state.json` then, the exit code after Ctrl+C, and what
    `hermes gateway status` said while it ran."""
    proc = subprocess.Popen([*HERMES, "gateway", "run"], env=_env(home), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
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
        time.sleep(settle)
        state = json.loads((home / "gateway_state.json").read_text())
        status = _status(home)
    finally:
        proc.send_signal(signal.SIGINT)
        proc.communicate(timeout=30)
    return log.read_text(), state["platforms"], proc.returncode, status


def test_a_block_without_enabled_and_a_disabled_plugin_start_nothing(tmp_path: Path) -> None:
    home, port = _home(tmp_path, webhook="", disabled=True)
    # Telegram's first attempt comes at once: the control below sees it within this window.
    text, platforms, code, _status_text = _run(
        home, lambda log: "Telegram stays off: plugins.disabled lists platforms/telegram" in log
        and "Press Ctrl+C to stop" in log, settle=1.5)
    assert code == 0
    assert platforms == {}
    assert not _listening(port)
    assert "telegram disconnected" not in text
    assert not any(name in text for name in ("Slack stays down", "Email stays down", "Webhook"))


def test_disconnect_warning_observes_the_published_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A log follower must see the same outage when it immediately reads gateway_state.json."""
    import asyncio

    from hermes.gateway.platforms.loopback import LoopbackAdapter
    from hermes.gateway.process import supervisor

    adapter = LoopbackAdapter()
    adapter.connect_failures = 1
    published: list[tuple[supervisor.LinkState, str | None]] = [(supervisor.LinkState.CONNECTING, None)]
    observed: list[tuple[supervisor.LinkState, str | None]] = []

    async def sink(_event: object) -> None:
        raise AssertionError("The first connection should fail.")

    async def stop(_pause: float) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(supervisor.log, "warning", lambda *_args: observed.append(published[-1]))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(supervisor.supervise("loopback", adapter, sink, token=None, locks=tmp_path,
                                         commands=(), connected=lambda _identity: None, sleep=stop,
                                         changed=lambda state, reason: published.append((state, reason))))
    assert observed == [(supervisor.LinkState.RETRYING, "loopback: connection refused")]


def test_the_same_home_with_enabled_written_and_no_disable_starts_both(tmp_path: Path) -> None:
    """Control for the test above. The route `hermes webhook subscribe` wrote is announced at start,
    as `main` announces it (a real home's start line said "(none configured)" for its one route).

    Each platform's state says why it is not connected, as `main`'s `gateway_state.json` does:
    Telegram `retrying` with its last error, Discord (switched on without a token) `fatal` with the
    reason, which `hermes gateway status` prints while the gateway runs and after it stopped (a real
    home's status listed nothing: the states were `connecting` forever and the list was emptied at
    the stop)."""
    home, port = _home(tmp_path, webhook="    enabled: true\n", disabled=False, more="discord:\n  enabled: true\n")
    (home / "webhook_subscriptions.json").write_text(json.dumps({"ci": {"secret": "s3cret-value", "prompt": "x"}}))
    text, platforms, code, running = _run(home, lambda log: "telegram disconnected" in log and _listening(port))
    assert code == 0
    assert set(platforms) == {"telegram", "webhook", "discord"}
    assert "plugins.disabled" not in text
    assert f":{port} — routes: ci" in text
    assert platforms["telegram"]["state"] == "retrying"
    # main's text for a start that failed (plugins/platforms/telegram/adapter.py), here a refused connection
    assert str(platforms["telegram"]["error_message"]).startswith("Telegram startup failed: httpx.ConnectError")
    assert (platforms["webhook"]["state"], platforms["webhook"]["error_message"]) == ("connected", None)
    assert platforms["discord"] == platforms["discord"] | {"state": "fatal",
                                                           "error_message": "Discord needs DISCORD_BOT_TOKEN"}
    assert "  ⚠ discord: Discord needs DISCORD_BOT_TOKEN\n" in running
    after = _status(home)
    assert "✗ Gateway is not running" in after and "  ⚠ discord: Discord needs DISCORD_BOT_TOKEN\n" in after
