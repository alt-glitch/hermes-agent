"""The gateway as a login service on macOS (a launchd agent) and Windows (a Scheduled Task), with
the same verbs as the systemd unit (`service.systemd`). Neither can run on this build machine; both are
written from `main`'s generators (`hermes_cli/gateway_launchd.py:372-470`,
`hermes_cli/gateway_windows.py:582-634`) and their files are checked as text.

launchd: `~/Library/LaunchAgents/ai.hermes.gateway[-<suffix>].plist`, `RunAtLoad`, `KeepAlive`
`{SuccessfulExit: false}` (a clean stop parks the job; a crash or exit 75 relaunches),
`ThrottleInterval` 30, `ExitTimeOut` 60, logs under `<home>/logs/`. launchd cannot be told "do not
restart on 78", so the service runs `python -m hermes.gateway --park-on-config-error`, which
exits 0 for a configuration that cannot run, as `main` maps it.

Windows: the task `Hermes_Gateway[-<suffix>]` starts at logon (30 s delay), restarts on failure every
minute, has no time limit, and runs the same command (exit 78 likewise reported as 0).
"""

import os
import subprocess
from collections.abc import Mapping
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.home import account_home
from hermes.gateway.service import DESCRIPTION, gateway_argv

if TYPE_CHECKING:
    from hermes.core.home import Home


def _suffix(home: Home, environ: Mapping[str, str]) -> str:
    """`main`'s per-profile suffix: none for the default root, the profile's name, else a hash."""
    from hermes.gateway.service.systemd import unit_name

    return unit_name(home, environ).removeprefix("hermes-gateway").removeprefix("-")


def command(home: Home) -> list[str]:
    profile = [] if home.profile.is_default else ["--profile", home.profile.name]
    return gateway_argv("--park-on-config-error", *profile)


# --- launchd ------------------------------------------------------------------------------------------


def launchd_label(home: Home, environ: Mapping[str, str]) -> str:
    suffix = _suffix(home, environ)
    return f"ai.hermes.gateway-{suffix}" if suffix else "ai.hermes.gateway"


def launchd_path(home: Home, environ: Mapping[str, str]) -> Path:
    agents = account_home(environ) / "Library" / "LaunchAgents"
    return agents / f"{launchd_label(home, environ)}.plist"


def plist(home: Home, environ: Mapping[str, str]) -> str:
    logs = home.path / "logs"
    arguments = "\n        ".join(f"<string>{escape(part)}</string>" for part in command(home))
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>{escape(launchd_label(home, environ))}</string>

    <key>ProgramArguments</key>
    <array>
        {arguments}
    </array>

    <key>WorkingDirectory</key>
    <string>{escape(str(home.path))}</string>

    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>{escape(environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"))}</string>

        <key>HERMES_HOME</key>
        <string>{escape(str(home.path))}</string>
        <key>HERMES_SUPERVISED_CHILD</key>
        <string>1</string>
    </dict>

    <key>LimitLoadToSessionType</key>
    <array>
        <string>Aqua</string>
        <string>Background</string>
    </array>

    <key>RunAtLoad</key>
    <true/>

    <key>KeepAlive</key>
    <dict>
        <key>SuccessfulExit</key>
        <false/>
    </dict>

    <key>ThrottleInterval</key>
    <integer>30</integer>

    <key>ExitTimeOut</key>
    <integer>60</integer>

    <key>StandardOutPath</key>
    <string>{escape(str(logs / "gateway.log"))}</string>

    <key>StandardErrorPath</key>
    <string>{escape(str(logs / "gateway.error.log"))}</string>
</dict>
</plist>
"""


def launchctl(environ: Mapping[str, str], *args: str,
              timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    return _tool(environ, "launchctl", *args, timeout=timeout)


def launchd_domain() -> str:
    return f"gui/{os.getuid()}" if hasattr(os, "getuid") else "gui/0"


def launchd_control(home: Home, environ: Mapping[str, str], verb: str) -> subprocess.CompletedProcess[str]:
    """`start` loads (bootstrap) and kicks, `stop` boots out, `restart` kicks with `-k`."""
    label, path = launchd_label(home, environ), str(launchd_path(home, environ))
    target = f"{launchd_domain()}/{label}"
    if verb == "stop":
        return launchctl(environ, "bootout", target)
    if verb == "start":
        launchctl(environ, "bootstrap", launchd_domain(), path)
        return launchctl(environ, "kickstart", target)
    return launchctl(environ, "kickstart", "-k", target)


# --- Windows -------------------------------------------------------------------------------------------


def task_name(home: Home, environ: Mapping[str, str]) -> str:
    suffix = _suffix(home, environ)
    return f"Hermes_Gateway-{suffix}" if suffix else "Hermes_Gateway"


def task_xml(home: Home, user: str | None = None) -> str:
    principal = f"\n      <UserId>{escape(user)}</UserId>" if user else ""
    program, *arguments = command(home)
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>{escape(DESCRIPTION)}</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <Delay>PT30S</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">{principal}
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>999</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(program)}</Command>
      <Arguments>{escape(subprocess.list2cmdline(arguments))}</Arguments>
      <WorkingDirectory>{escape(str(home.path))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def schtasks(environ: Mapping[str, str], *args: str,
              timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    return _tool(environ, "schtasks", *args, timeout=timeout)


def task_control(home: Home, environ: Mapping[str, str], verb: str) -> subprocess.CompletedProcess[str]:
    name = task_name(home, environ)
    if verb == "stop":
        return schtasks(environ, "/End", "/TN", name)
    if verb == "restart":
        schtasks(environ, "/End", "/TN", name)
    return schtasks(environ, "/Run", "/TN", name)


def task_path(home: Home) -> Path:
    """Where the task's definition is kept beside the home, so `installed` needs no schtasks query."""
    return home.path / "gateway" / "service-task.xml"


def _tool(environ: Mapping[str, str], name: str, *args: str,
          timeout: float | None) -> subprocess.CompletedProcess[str]:
    import shutil

    found = shutil.which(name, path=environ.get("PATH"))
    if found is None:
        return subprocess.CompletedProcess([name, *args], 127, "", f"{name} not found")
    return subprocess.run([found, *args], env=dict(environ), capture_output=True, text=True, check=False,
                          timeout=60 if timeout is None else timeout)
