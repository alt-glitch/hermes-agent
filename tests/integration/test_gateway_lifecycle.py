"""The gateway process as a service manager sees it: the real `hermes gateway run`, a temp home.

Exit codes are what systemd/launchd/s6 key on (`main`'s, `_refs/tmp/gateway/spec/lifecycle_api.md`
section 1): Ctrl+C 0, an unasked SIGTERM 1, `hermes gateway stop` 0, SIGUSR1 75 (restart me), an
invalid `gateway.api_port` 78 (do not restart), a second gateway on the same home 1 with `main`'s
refusal, `--replace` takes over. `READY=1` reaches the notify socket whenever one is set.
"""

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytestmark = pytest.mark.platforms("posix")
HERMES = [sys.executable, "-m", "hermes.cli.entry"] if not (Path(sys.executable).parent / "hermes").exists() else [
    str(Path(sys.executable).parent / "hermes")]


def _env(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "NOTIFY_SOCKET", "WATCHDOG"))}
    return env | {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(home / "locks"), "NO_COLOR": "1"}


class Gateway:
    def __init__(self, home: Path, *args: str, env: dict[str, str] | None = None) -> None:
        self.home = home
        log = home / "logs" / "gateway.log"
        self.seen = log.read_text().count("Press Ctrl+C to stop") if log.exists() else 0
        self.proc = subprocess.Popen([*HERMES, "gateway", "run", *args], env=env or _env(home),
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def ready(self, timeout: float = 20) -> None:
        deadline = time.monotonic() + timeout
        log = self.home / "logs" / "gateway.log"
        while time.monotonic() < deadline:
            if log.exists() and log.read_text().count("Press Ctrl+C to stop") > self.seen:
                return
            assert self.proc.poll() is None, self.proc.communicate()
            time.sleep(0.05)
        raise AssertionError("the gateway never became ready")

    def finish(self, timeout: float = 20) -> tuple[int, str, str]:
        out, err = self.proc.communicate(timeout=timeout)
        return self.proc.returncode, out, err


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Path]:
    path = tmp_path / "home"
    path.mkdir()
    yield path


def _cli(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([*HERMES, "gateway", *args], env=_env(home), capture_output=True, text=True, timeout=90)


def test_ctrl_c_exits_0_and_marks_stopped(home: Path) -> None:
    gateway = Gateway(home)
    gateway.ready()
    gateway.proc.send_signal(signal.SIGINT)
    code, out, _err = gateway.finish()
    assert code == 0
    assert "☤ Hermes Gateway Starting..." in out
    assert json.loads((home / "gateway_state.json").read_text())["gateway_state"] == "stopped"
    assert not (home / "gateway.pid").exists()


def test_unasked_sigterm_exits_1_so_the_supervisor_revives_it(home: Path) -> None:
    gateway = Gateway(home)
    gateway.ready()
    gateway.proc.send_signal(signal.SIGTERM)
    code, _out, _err = gateway.finish()
    assert code == 1
    assert json.loads((home / "gateway_state.json").read_text())["gateway_state"] == "running"


def test_status_and_stop_through_the_cli(home: Path) -> None:
    assert "✗ Gateway is not running" in _cli(home, "status").stdout
    gateway = Gateway(home)
    gateway.ready()
    status = _cli(home, "status")
    assert f"✓ Gateway is running (PID: {gateway.proc.pid})" in status.stdout
    stopped = _cli(home, "stop")
    assert stopped.returncode == 0 and "✓ Stopped gateway for this profile" in stopped.stdout
    assert gateway.finish()[0] == 0
    assert _cli(home, "stop").stdout.strip() == "✗ No gateway running for this profile"


def test_sigusr1_exits_75_and_leaves_the_restart_marker(home: Path) -> None:
    gateway = Gateway(home)
    gateway.ready()
    gateway.proc.send_signal(signal.SIGUSR1)
    assert gateway.finish()[0] == 75
    state = json.loads((home / "gateway_state.json").read_text())
    assert state["restart_requested"] is True
    assert (home / ".restart_pending.json").exists()


def test_invalid_api_port_exits_78(home: Path) -> None:
    (home / "config.yaml").write_text("gateway:\n  api_port: notaport\n")
    code, _out, err = Gateway(home).finish()
    assert code == 78
    assert "gateway.api_port must be 0 or a port number (1-65535)" in err


def test_a_second_gateway_is_refused_and_replace_takes_over(home: Path) -> None:
    first = Gateway(home)
    first.ready()
    code, out, _err = Gateway(home).finish()
    assert code == 1
    assert f"✗ A gateway is already running (PID {first.proc.pid})" in out
    second = Gateway(home, "--replace")
    first_code = first.finish()[0]
    second.ready()
    assert first_code == 0  # a planned takeover
    assert f"PID: {second.proc.pid}" in _cli(home, "status").stdout
    second.proc.send_signal(signal.SIGINT)
    assert second.finish()[0] == 0


def test_ready_reaches_the_notify_socket(home: Path) -> None:
    # A pytest node's full directory name can already exceed sun_path.
    with tempfile.TemporaryDirectory() as directory, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        address = str(Path(directory) / "notify.sock")
        sock.bind(address)
        sock.settimeout(20)
        gateway = Gateway(home, env=_env(home) | {"NOTIFY_SOCKET": address})
        assert sock.recv(256) == b"READY=1\nSTATUS=Hermes Gateway running"
        gateway.proc.send_signal(signal.SIGINT)
        assert sock.recv(256) == b"STOPPING=1"
        assert gateway.finish()[0] == 0
