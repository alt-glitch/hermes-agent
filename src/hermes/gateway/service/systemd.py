"""The gateway as a login service: a systemd user unit on Linux (here), a launchd agent on macOS
and a Scheduled Task on Windows (`service.launchd_and_tasks`), behind one set of verbs (`installed`,
`active`, `control`, `install`, `uninstall`).

Unit name: `hermes-gateway.service` for the default profile of the default root (`~/.hermes`),
`hermes-gateway-<profile>.service` for `<root>/profiles/<profile>`, else
`hermes-gateway-<sha256(home path)[:8]>.service`; it lives in `$XDG_CONFIG_HOME/systemd/user/`.
The unit restarts on any exit (`Restart=always`), restarts on 75 (`RestartForceExitStatus`), parks on
78 (`RestartPreventExitStatus`); its `ExecStop` marks the stop as planned, so a `systemctl stop`
exits 0. `systemctl` is found on the profile's PATH, so a test can stand one in.
"""

import hashlib
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from hermes.core.home import account_home
from hermes.gateway.service import DESCRIPTION, gateway_argv

if TYPE_CHECKING:
    from hermes.core.home import Home


def unit_name(home: Home, environ: Mapping[str, str]) -> str:
    from hermes.core.home import platform_default

    if home.profile.is_default and Path(home.path) == platform_default(environ):
        return "hermes-gateway"
    if not home.profile.is_default and Path(home.path) == Path(home.root) / "profiles" / home.profile.name:
        return f"hermes-gateway-{home.profile.name}"
    return f"hermes-gateway-{hashlib.sha256(str(home.path).encode()).hexdigest()[:8]}"


def user_units(environ: Mapping[str, str]) -> Path:
    """`$XDG_CONFIG_HOME/systemd/user`, the account's `~/.config` by default (not a profile's HOME)."""
    return Path(environ.get("XDG_CONFIG_HOME") or str(account_home(environ) / ".config")) / "systemd" / "user"


def unit_path(home: Home, environ: Mapping[str, str]) -> Path:
    return user_units(environ) / f"{unit_name(home, environ)}.service"


def _quoted(argv: Sequence[str]) -> str:
    return " ".join('"' + arg.replace("%", "%%").replace("$", "$$").replace('"', '\\"') + '"' for arg in argv)


def hermes_argv(environ: Mapping[str, str]) -> list[str]:
    """How the unit starts this Hermes: the `hermes` beside this interpreter, else the module."""
    beside = Path(sys.executable).parent / "hermes"
    return [str(beside)] if beside.exists() else [sys.executable, "-m", "hermes.cli"]


def unit_text(home: Home, environ: Mapping[str, str], *, watchdog: int = 0) -> str:
    profile = [] if home.profile.is_default else ["--profile", home.profile.name]
    start = _quoted([*hermes_argv(environ), *profile, "gateway", "run"])
    stop = _quoted(gateway_argv("--planned-stop"))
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


def systemctl(environ: Mapping[str, str], *args: str, system: bool = False,
              timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    tool = shutil.which("systemctl", path=environ.get("PATH"))
    if tool is None:
        return subprocess.CompletedProcess(["systemctl", *args], 127, "", "systemctl not found")
    scope = "--system" if system else "--user"
    return subprocess.run([tool, scope, *args], env=dict(environ), capture_output=True, text=True,
                          check=False, timeout=timeout)


def manager() -> Literal["systemd", "launchd", "windows"]:
    return "launchd" if sys.platform == "darwin" else "windows" if sys.platform == "win32" else "systemd"


def installed(home: Home, environ: Mapping[str, str]) -> bool:
    from hermes.gateway.service import launchd_and_tasks as other

    match manager():
        case "launchd":
            return other.launchd_path(home, environ).exists()
        case "windows":
            return other.task_path(home).exists()
    return sys.platform.startswith("linux") and unit_path(home, environ).exists()


def active(home: Home, environ: Mapping[str, str]) -> bool:
    return query(home, environ) is True


def query(home: Home, environ: Mapping[str, str], *, system: bool = False,
          timeout: float | None = None) -> bool | None:
    """An unavailable manager gives no evidence that an installed unit is stopped."""
    from hermes.gateway.service import launchd_and_tasks as other

    match manager():
        case "launchd":
            label = f"{other.launchd_domain()}/{other.launchd_label(home, environ)}"
            shown = other.launchctl(environ, "print", label, timeout=timeout)
            if shown.returncode == 0:
                return "state = running" in shown.stdout
            # The service can be unloaded while its plist is still installed.
            return False if shown.returncode in {3, 113, 125} else None
        case "windows":
            shown = other.schtasks(environ, "/Query", "/TN", other.task_name(home, environ),
                                   "/FO", "LIST", timeout=timeout)
            return "Running" in shown.stdout if shown.returncode == 0 else None
    shown = systemctl(environ, "is-active", "--quiet", unit_name(home, environ), system=system, timeout=timeout)
    if shown.returncode == 0:
        return True
    return False if shown.returncode == 3 else None


def control(home: Home, environ: Mapping[str, str], verb: str) -> subprocess.CompletedProcess[str]:
    """`start`, `stop` or `restart` the installed service."""
    from hermes.gateway.service import launchd_and_tasks as other

    match manager():
        case "launchd":
            return other.launchd_control(home, environ, verb)
        case "windows":
            return other.task_control(home, environ, verb)
    return systemctl(environ, verb, unit_name(home, environ))


def install(home: Home, environ: Mapping[str, str], *, force: bool, start_now: bool | None,
            start_on_login: bool | None, if_missing: bool, watchdog: int = 0) -> int:
    if manager() != "systemd":
        return _install_other(home, environ, start_now=start_now, if_missing=if_missing)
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


def _install_other(home: Home, environ: Mapping[str, str], *, start_now: bool | None, if_missing: bool) -> int:
    from hermes.gateway.service import launchd_and_tasks as other

    launchd = manager() == "launchd"
    path = other.launchd_path(home, environ) if launchd else other.task_path(home)
    if path.exists() and if_missing:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    if launchd:
        path.write_text(other.plist(home, environ))
        print(f"Installing launchd agent to: {path}")
    else:
        path.write_text(other.task_xml(home), encoding="utf-16")
        created = other.schtasks(environ, "/Create", "/TN", other.task_name(home, environ), "/XML", str(path), "/F")
        if created.returncode != 0:
            path.unlink(missing_ok=True)
            print(f"✗ Could not create the Scheduled Task: {created.stderr.strip() or created.stdout.strip()}")
            return 1
        print(f"Installing Scheduled Task: {other.task_name(home, environ)}")
    print("✓ Service installed")
    if start_now is not False:
        started = control(home, environ, "start")
        if started.returncode != 0:
            print(f"✗ Could not start the service: {started.stderr.strip()}")
            return 1
        print("✓ Service started")
    return 0


def _uninstall_other(home: Home, environ: Mapping[str, str]) -> int:
    from hermes.gateway.service import launchd_and_tasks as other

    launchd = manager() == "launchd"
    path = other.launchd_path(home, environ) if launchd else other.task_path(home)
    control(home, environ, "stop")
    if not launchd:
        other.schtasks(environ, "/Delete", "/TN", other.task_name(home, environ), "/F")
    if path.exists():
        path.unlink()
        print(f"✓ Removed {path}")
    print("✓ Service uninstalled")
    return 0


def disable_login(home: Home, environ: Mapping[str, str]) -> None:
    """Start at login off, nothing stopped: the user unit disabled (kept on disk), the launchd agent's plist
    removed (no bootout), the Scheduled Task deleted (a running gateway keeps running)."""
    from hermes.gateway.service import launchd_and_tasks as other

    match manager():
        case "launchd":
            other.launchd_path(home, environ).unlink(missing_ok=True)
        case "windows":
            other.schtasks(environ, "/Delete", "/TN", other.task_name(home, environ), "/F")
            other.task_path(home).unlink(missing_ok=True)
        case _:
            if unit_path(home, environ).exists():
                systemctl(environ, "disable", unit_name(home, environ), timeout=30)


def uninstall(home: Home, environ: Mapping[str, str]) -> int:
    if manager() != "systemd":
        return _uninstall_other(home, environ)
    path, name = unit_path(home, environ), unit_name(home, environ)
    if not path.exists():   # `main` says so too, after asking systemd to forget it
        systemctl(environ, "disable", name)
        systemctl(environ, "daemon-reload")
        print("✓ User service uninstalled")
        return 0
    systemctl(environ, "disable", name)
    systemctl(environ, "stop", name)
    path.unlink()
    systemctl(environ, "daemon-reload")
    print(f"✓ Removed {path}")
    print("✓ User service uninstalled")
    return 0
