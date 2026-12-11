"""`hermes gateway install|start|stop|restart|uninstall|list` against a stand-in `systemctl` (a
script first on PATH that records its arguments), through the real `hermes` command.

What a service manager depends on: the unit's restart policy (`Restart=always`, 75 restarts, 78
parks), the `ExecStart` that runs this profile's gateway and an `ExecStop` that makes `systemctl
stop` a planned stop; `start` with no unit says to install one (exit 1); `stop` goes through
systemd while the unit is active (a bare SIGTERM would be revived by `Restart=always`).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

HERMES = str(Path(sys.executable).parent / "hermes")
pytestmark = pytest.mark.platforms("linux")

FAKE = """#!/bin/sh
echo "$@" >> "{log}"
case "$*" in
  *is-active*) exit {active} ;;
esac
exit 0
"""


def _env(tmp_path: Path, active: bool = False) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    tool = bin_dir / "systemctl"
    tool.write_text(FAKE.format(log=tmp_path / "systemctl.log", active=0 if active else 3))
    tool.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    return env | {"HERMES_HOME": str(home), "XDG_CONFIG_HOME": str(tmp_path / "config"),
                  "PATH": f"{bin_dir}:{env.get('PATH', '')}", "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}


def _hermes(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([HERMES, "gateway", *args], env=env, capture_output=True, text=True, timeout=60)


def test_install_writes_the_unit_and_enables_it(tmp_path: Path) -> None:
    env = _env(tmp_path)
    assert _hermes(env, "start").stdout == "✗ Gateway service is not installed\n  Run: hermes gateway install\n"
    done = _hermes(env, "install", "--no-start-now")
    assert done.returncode == 0
    units = list((tmp_path / "config" / "systemd" / "user").glob("hermes-gateway-*.service"))
    assert len(units) == 1
    text = units[0].read_text()
    for line in ("Restart=always", "RestartForceExitStatus=75", "SuccessExitStatus=75", "RestartPreventExitStatus=78",
                 "KillMode=mixed", "ExecReload=/bin/kill -USR1 $MAINPID", "WantedBy=default.target",
                 f'Environment="HERMES_HOME={tmp_path / "home"}"'):
        assert line in text
    assert '"gateway" "run"' in text and '"--planned-stop"' in text
    assert f"Installing user systemd service to: {units[0]}" in done.stdout
    assert "✓ User service installed and enabled!" in done.stdout
    calls = (tmp_path / "systemctl.log").read_text().splitlines()
    assert calls == ["--user daemon-reload", f"--user enable {units[0].stem}"]
    assert _hermes(env, "start").returncode == 0
    assert (tmp_path / "systemctl.log").read_text().splitlines()[-1] == f"--user start {units[0].stem}"
    assert _hermes(env, "uninstall").returncode == 0
    assert not units[0].exists()


def test_stop_goes_through_systemd_while_the_unit_runs(tmp_path: Path) -> None:
    env = _env(tmp_path, active=True)
    _hermes(env, "install", "--no-start-now")
    stopped = _hermes(env, "stop")
    assert stopped.returncode == 0 and stopped.stdout == "✓ Stopped gateway for this profile\n"
    assert (tmp_path / "systemctl.log").read_text().splitlines()[-1].startswith("--user stop hermes-gateway-")


def test_list_names_each_profile(tmp_path: Path) -> None:
    listed = _hermes(_env(tmp_path), "list")
    assert listed.stdout.startswith("Gateways:\n  ✗ default (current)")
    assert "— not running" in listed.stdout
