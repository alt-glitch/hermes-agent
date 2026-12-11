"""`hermes status` against a real running gateway: the Gateway line follows the gateway's own lock
record (the process that published it, by pid and start time), and asking changes nothing in the
home while the gateway runs or after it stops."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

NEW = Path(sys.executable).parent / "hermes"
CUSTOM = "model:\n  provider: custom\n  default: m\n  base_url: http://127.0.0.1:9/v1\n"


def _env(home: Path, user: Path) -> dict[str, str]:
    keep = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHON"))}
    return {**keep, "HERMES_HOME": str(home), "HOME": str(user), "NO_COLOR": "1", "TERM": "dumb"}


def _status(env: dict[str, str]) -> str:
    done = subprocess.run([str(NEW), "status"], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    return next(line for line in done.stdout.splitlines() if line.startswith("  Gateway:"))


def _files(home: Path) -> dict[str, bytes]:
    """The gateway's lock and pid files (its `gateway_state.json` is the running gateway's own, rewritten as its
    cron scheduler and adapters change state: not something `status` may touch, and not stable to compare)."""
    return {str(p): p.read_bytes() for p in home.rglob("*")
            if p.is_file() and p.name.startswith("gateway") and p.name != "gateway_state.json"}


def test_the_gateway_line_follows_a_real_gateway(tmp_path: Path) -> None:
    home, user = tmp_path / "home", tmp_path / "user"
    home.mkdir()
    user.mkdir()
    (home / "config.yaml").write_text(CUSTOM)
    env = _env(home, user)
    assert _status(env) == "  Gateway:      ✗ stopped"
    gateway = subprocess.Popen([str(NEW), "gateway", "run"], env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        deadline = time.monotonic() + 30
        # Up, and done writing its own state file (it may record that after the lock status reads).
        while _status(env) != "  Gateway:      ✓ running" or not (home / "gateway_state.json").exists():
            assert gateway.poll() is None and time.monotonic() < deadline, "the gateway never came up"
            time.sleep(0.2)
        time.sleep(0.5)
        before = _files(home)
        assert _status(env) == "  Gateway:      ✓ running"
        assert _files(home) == before, "status touched the gateway's lock files"
    finally:
        os.killpg(gateway.pid, signal.SIGTERM)
        gateway.wait(30)
    before = _files(home)
    assert _status(env) == "  Gateway:      ✗ stopped"
    assert _files(home) == before
