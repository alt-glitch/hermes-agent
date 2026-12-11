"""The launchd agent and the Windows Scheduled Task the gateway installs on macOS and Windows,
checked as files (neither manager runs here): the plist parses and carries `main`'s keys (a clean
stop parks, a crash or 75 relaunches, 30 s throttle, logs under the home); the task XML parses and
starts the gateway at logon, restarting on failure. Both run the gateway with
`--park-on-config-error`, which turns exit 78 into 0 for managers that cannot be told not to
restart a configuration error; that mapping runs for real here.
"""
from __future__ import annotations

import os
import plistlib
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from hermes.core.home import Home
from hermes.gateway.service import launchd_and_tasks as other


def test_launchd_plist_is_mains_shape(tmp_path: Path) -> None:
    home = Home.at(tmp_path / "home")
    environ = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}
    parsed = plistlib.loads(other.plist(home, environ).encode())
    assert parsed["Label"].startswith("ai.hermes.gateway")
    assert parsed["ProgramArguments"][1:4] == ["-m", "hermes.gateway", "--park-on-config-error"]
    assert parsed["KeepAlive"] == {"SuccessfulExit": False} and parsed["RunAtLoad"] is True
    assert parsed["ThrottleInterval"] == 30 and parsed["ExitTimeOut"] == 60
    assert parsed["EnvironmentVariables"]["HERMES_HOME"] == str(home.path)
    assert parsed["StandardErrorPath"] == str(home.path / "logs" / "gateway.error.log")
    assert other.launchd_path(home, environ).parent == tmp_path / "Library" / "LaunchAgents"


def test_windows_task_is_mains_shape(tmp_path: Path) -> None:
    home = Home.at(tmp_path / "home")
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    root = ET.fromstring(other.task_xml(home, "HOST\\me").replace('encoding="UTF-16"', 'encoding="UTF-8"'))
    assert root.find("t:Triggers/t:LogonTrigger/t:Delay", ns).text == "PT30S"  # type: ignore[union-attr]
    assert root.find("t:Settings/t:RestartOnFailure/t:Interval", ns).text == "PT1M"  # type: ignore[union-attr]
    assert root.find("t:Settings/t:ExecutionTimeLimit", ns).text == "PT0S"  # type: ignore[union-attr]
    assert "--park-on-config-error" in root.find("t:Actions/t:Exec/t:Arguments", ns).text  # type: ignore[union-attr]
    assert other.task_name(home, {}).startswith("Hermes_Gateway")


def test_a_configuration_error_parks_instead_of_crash_looping(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("gateway:\n  api_port: notaport\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {
        "HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}
    plain = subprocess.run([sys.executable, "-m", "hermes.gateway"], env=env, capture_output=True, timeout=60)
    parked = subprocess.run([sys.executable, "-m", "hermes.gateway", "--park-on-config-error"], env=env,
                            capture_output=True, timeout=60)
    assert (plain.returncode, parked.returncode) == (78, 0)
