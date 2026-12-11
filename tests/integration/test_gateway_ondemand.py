"""Starting and restarting the gateway for other commands (`hermes.gateway.start_if_installed`,
`restart_running`, `hermes gateway restart --detach`), by `main`'s rules, with real processes and a
stand-in `systemctl`.

What a user observes: `hermes import` (or setup) starts an installed gateway service and never
installs one or starts a stray process (`main`'s `ensure_gateway_service(context="import")`); with
no service it says how to run one; a gateway already up is left alone. After an update, a running
gateway is restarted on the new code in the background, including one `main` started (found by
`main`'s own lock on `gateway.lock`), and a `hermes gateway run` never runs beside `main`'s.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hermes.core.home import Home
from hermes.gateway import StartOutcome, start_if_installed

HERMES = str(Path(sys.executable).parent / "hermes")
pytestmark = pytest.mark.platforms("linux")

FAKE_SYSTEMCTL = """#!/bin/sh
echo "$@" >> "{log}"
case "$*" in
  *is-active*) exit 3 ;;
esac
exit 0
"""

# `main`'s gateway as far as another process can see it: `flock` on `gateway.lock` itself and its
# pid in `gateway.pid` (`gateway/status.py`); it exits on SIGTERM.
FAKE_MAIN = """
import fcntl, json, os, signal, sys, time
home = sys.argv[1]
handle = open(os.path.join(home, "gateway.lock"), "a+")
fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
with open(os.path.join(home, "gateway.pid"), "w") as f:
    json.dump({"pid": os.getpid(), "kind": "hermes-gateway"}, f)
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
print("ready", flush=True)
while True:
    time.sleep(0.1)
"""


def _env(tmp_path: Path) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    tool = bin_dir / "systemctl"
    tool.write_text(FAKE_SYSTEMCTL.format(log=tmp_path / "systemctl.log"))
    tool.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    return env | {"HERMES_HOME": str(home), "XDG_CONFIG_HOME": str(tmp_path / "config"), "TZ": "UTC",
                  "PATH": f"{bin_dir}:{env.get('PATH', '')}", "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}


def _hermes(env: dict[str, str], *args: str, timeout: float = 90) -> subprocess.CompletedProcess[str]:
    return subprocess.run([HERMES, *args], env=env, capture_output=True, text=True, timeout=timeout)


def _pid(home: Path) -> int | None:
    try:
        return json.loads((home / "gateway.pid").read_text()).get("pid")
    except (OSError, ValueError):
        return None


def _until(check, timeout: float = 40) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "never happened"
        time.sleep(0.1)


def test_start_if_installed_starts_only_an_installed_service(tmp_path: Path) -> None:
    env = _env(tmp_path)
    home = Home.at(Path(env["HERMES_HOME"]))
    absent = start_if_installed(home, env)
    assert absent.outcome is StartOutcome.NOT_INSTALLED and not absent.running
    assert absent.lines[0] == "No service installed. Run: hermes gateway run"
    assert not (tmp_path / "systemctl.log").exists()   # nothing installed, nothing started
    assert _hermes(env, "gateway", "install", "--no-start-now").returncode == 0
    started = start_if_installed(home, env)
    assert started.outcome is StartOutcome.STARTED
    assert started.lines == ("Hermes is running in the background (routines and phone connections).",)
    assert (tmp_path / "systemctl.log").read_text().splitlines()[-1].startswith("--user start hermes-gateway-")


def test_a_gateway_main_started_is_never_run_beside_and_restart_replaces_it(tmp_path: Path) -> None:
    env = _env(tmp_path)
    home = Path(env["HERMES_HOME"])
    (home / "config.yaml").write_text("{}\n")
    older = subprocess.Popen([sys.executable, "-c", FAKE_MAIN, str(home)], stdout=subprocess.PIPE, text=True)
    try:
        assert older.stdout is not None and older.stdout.readline().strip() == "ready"
        assert start_if_installed(Home.at(home), env).outcome is StartOutcome.RUNNING
        beside = _hermes(env, "gateway", "run")
        assert beside.returncode == 1 and f"A gateway is already running (PID {older.pid})" in beside.stdout
        restarted = _hermes(env, "gateway", "restart", "--detach")
        assert restarted.returncode == 0, restarted.stdout + restarted.stderr
        assert restarted.stdout.strip() == "✓ Gateway restarted on the new version"
        assert older.wait(timeout=30) == 0
        _until(lambda: _pid(home) not in (None, older.pid))
        status = _hermes(env, "gateway", "status")
        assert f"✓ Gateway is running (PID: {_pid(home)})" in status.stdout, status.stdout
        again = _pid(home)
        assert _hermes(env, "gateway", "restart", "--detach").returncode == 0   # ours restarts the same way
        _until(lambda: _pid(home) not in (None, again))
    finally:
        if older.poll() is None:
            older.kill()
        pid = _pid(home)
        if pid:
            with __import__("contextlib").suppress(ProcessLookupError):
                os.kill(pid, signal.SIGTERM)
