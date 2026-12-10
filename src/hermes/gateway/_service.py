"""The gateway as a systemd user service (Linux): the unit `main` installs, and the verbs on it.

Unit name: `hermes-gateway.service` for the default profile of the default root (`~/.hermes`),
`hermes-gateway-<profile>.service` for `<root>/profiles/<profile>`, else
`hermes-gateway-<sha256(home path)[:8]>.service`; it lives in `$XDG_CONFIG_HOME/systemd/user/`.
The unit restarts on any exit (`Restart=always`), restarts on 75 (`RestartForceExitStatus`), parks on
78 (`RestartPreventExitStatus`); its `ExecStop` marks the stop as planned, so a `systemctl stop`
exits 0. `systemctl` is found on the profile's PATH, so a test can stand one in.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.core.home import Home

DESCRIPTION = "Hermes Agent Gateway - Messaging Platform Integration"


def unit_name(home: Home, environ: Mapping[str, str]) -> str:
    from hermes.core.home import platform_default

    if home.profile.is_default and Path(home.path) == platform_default(environ):
        return "hermes-gateway"
    if not home.profile.is_default and Path(home.path) == Path(home.root) / "profiles" / home.profile.name:
        return f"hermes-gateway-{home.profile.name}"
    return f"hermes-gateway-{hashlib.sha256(str(home.path).encode()).hexdigest()[:8]}"


def unit_path(home: Home, environ: Mapping[str, str]) -> Path:
    config = environ.get("XDG_CONFIG_HOME") or str(Path(environ.get("HOME") or Path.home()) / ".config")
    return Path(config) / "systemd" / "user" / f"{unit_name(home, environ)}.service"


def _quoted(argv: Sequence[str]) -> str:
    return " ".join('"' + arg.replace("%", "%%").replace("$", "$$").replace('"', '\\"') + '"' for arg in argv)


def hermes_argv(environ: Mapping[str, str]) -> list[str]:
    """How the unit starts this Hermes: the `hermes` beside this interpreter, else the module."""
    beside = Path(sys.executable).parent / "hermes"
    return [str(beside)] if beside.exists() else [sys.executable, "-m", "hermes.cli.entry"]


def unit_text(home: Home, environ: Mapping[str, str], *, watchdog: int = 0) -> str:
    profile = [] if home.profile.is_default else ["--profile", home.profile.name]
    start = _quoted([*hermes_argv(environ), *profile, "gateway", "run"])
    stop = _quoted([sys.executable, "-m", "hermes.gateway", "--planned-stop"])
    kind = (f"Type=notify\nNotifyAccess=main\nWatchdogSec={watchdog}s" if watchdog > 0 else "Type=simple")
    return (
        "[Unit]\n"
        f"Description={DESCRIPTION}\n"
        "After=network-online.target\nWants=network-online.target\nStartLimitIntervalSec=0\n\n"
        "[Service]\n"
        f"{kind}\n"
        f"ExecStart={start}\n"
        f"WorkingDirectory={home.path}\n"
        f'Environment="PATH={environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")}"\n'
        f'Environment="HERMES_HOME={home.path}"\n'
        'Environment="HERMES_SUPERVISED_CHILD=1"\n'
        "Restart=always\nRestartSec=5\nRestartForceExitStatus=75\nSuccessExitStatus=75\n"
        "RestartPreventExitStatus=78\nKillMode=mixed\nKillSignal=SIGTERM\n"
        "ExecReload=/bin/kill -USR1 $MAINPID\n"
        f"ExecStop=-{stop}\n"
        "TimeoutStopSec=70\nStandardOutput=journal\nStandardError=journal\n\n"
        "[Install]\nWantedBy=default.target\n"
    )


def systemctl(environ: Mapping[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    tool = shutil.which("systemctl", path=environ.get("PATH"))
    if tool is None:
        return subprocess.CompletedProcess(["systemctl", *args], 127, "", "systemctl not found")
    return subprocess.run([tool, "--user", *args], env=dict(environ), capture_output=True, text=True,
                          check=False)


def installed(home: Home, environ: Mapping[str, str]) -> bool:
    return sys.platform.startswith("linux") and unit_path(home, environ).exists()


def active(home: Home, environ: Mapping[str, str]) -> bool:
    return systemctl(environ, "is-active", "--quiet", unit_name(home, environ)).returncode == 0


def install(home: Home, environ: Mapping[str, str], *, force: bool, start_now: bool | None,
            start_on_login: bool | None, if_missing: bool, watchdog: int = 0) -> int:
    if not sys.platform.startswith("linux"):
        print("✗ Service install is only built for Linux (systemd) in this build")
        return 1
    path, name = unit_path(home, environ), unit_name(home, environ)
    if path.exists() and if_missing:
        return 0
    text = unit_text(home, environ, watchdog=watchdog)
    if path.exists() and not force and path.read_text() == text:
        print(f"Service already installed at: {path}")
    else:
        print(f"Installing user systemd service to: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    systemctl(environ, "daemon-reload")
    if start_on_login is not False:
        systemctl(environ, "enable", name)
    print("✓ User service installed and enabled!" if start_on_login is not False else "✓ User service installed!")
    print("\nNext steps:")
    print("  hermes gateway start              # Start the service")
    print("  hermes gateway status             # Check status")
    print(f"  journalctl --user -u {name} -f  # View logs")
    if start_now is not False:
        started = systemctl(environ, "start", name)
        if started.returncode != 0:
            print(f"✗ Could not start {name}: {started.stderr.strip()}")
            return 1
    return 0


def uninstall(home: Home, environ: Mapping[str, str], *, keep_running: bool) -> int:
    path, name = unit_path(home, environ), unit_name(home, environ)
    if not path.exists():   # `main` says so too, after asking systemd to forget it
        systemctl(environ, "disable", name)
        systemctl(environ, "daemon-reload")
        print("✓ User service uninstalled")
        return 0
    systemctl(environ, "disable", name)
    if keep_running:
        print(f"✓ {name} will no longer start at login")
        return 0
    systemctl(environ, "stop", name)
    path.unlink()
    systemctl(environ, "daemon-reload")
    print(f"✓ Removed {path}")
    print("✓ User service uninstalled")
    return 0

