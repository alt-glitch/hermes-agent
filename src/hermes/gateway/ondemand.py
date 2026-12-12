"""Starting and restarting the gateway for other commands, by `main`'s rules.

`start_if_installed` is `main`'s `ensure_gateway_service(context="import")`
(`hermes_cli/gateway_setup_service.py`): what `hermes import`, setup and any command that needs cron jobs
or messaging running call. It never installs anything and never starts an unmanaged process: a
gateway that already serves the profile (its own, or the root's serving it) is enough; inside a
container the container's main process is the gateway; with no service manager or no installed
service it says how to run one; an installed service is started through its manager.

`restart_running` puts a running gateway on the code now installed (`hermes update`, and the crossing
from `main`, whose gateway keeps running `main`'s code until it restarts): through the service manager
when one runs it (its unit rewritten first when it no longer starts this install), else by stopping
the process and starting a detached one in its place. A gateway `main` started is found by `main`'s
own lock (`gateway.lock` held by `flock`), which this tree's gateway never holds. `main`'s updater
stops its gateways for the swap and leaves them stopped for "the next `hermes` command"
(`resume_paused`, which `restart_running` runs when nothing is running).
"""

import contextlib
import os
import signal
import time
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.home import Home
from hermes.core.profiles.ownership import marker

if TYPE_CHECKING:
    from hermes.core.proc import ProcessId

STOP_WAIT = 60.0
NO_SERVICE_NOTE = ("Hermes won't run in the background: open Hermes after you log in to use routines and phone "
                   "connections. Turn it on anytime: hermes gateway install")


class StartOutcome(StrEnum):
    RUNNING = "running"              # already up for this profile: nothing to do
    STARTED = "started"              # the installed service was started
    RESTARTED = "restarted"
    NOT_RUNNING = "not_running"      # restart: no gateway runs, nothing to restart
    NOT_INSTALLED = "not_installed"
    CONTAINER = "container"
    UNSUPPORTED = "unsupported"      # no service manager here
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class GatewayStart:
    """What happened, and the lines to show the user (`main`'s words)."""

    outcome: StartOutcome
    lines: tuple[str, ...] = ()

    @property
    def running(self) -> bool:
        return self.outcome in (StartOutcome.RUNNING, StartOutcome.STARTED, StartOutcome.RESTARTED)


@dataclass(frozen=True, slots=True)
class GatewayStatus:
    """An observation of the running process, independent of installation and autostart."""

    running: bool
    pid: int | None = None
    via_default: bool = False
    served: tuple[str, ...] = ()

    @property
    def description(self) -> str:
        if self.via_default:
            return "running (via the default-profile multiplexer)"
        return "running" if self.running else "stopped"


def observe(home: Home) -> GatewayStatus:
    """The lock proves liveness. A named profile served by the host can lack its own lock
    (older gateways), or publish a second lease held by the same process."""
    from hermes.core.liveness import gateway
    from hermes.gateway.process import fleet

    local = gateway(home.path)
    host = fleet.serving(home)
    if host is not None:
        if home.profile.is_default:
            served = tuple(name for name in host.served if isinstance(name, str) and name and name != "default")
            return GatewayStatus(True, host.pid, served=served)
        if home.profile.name in host.served and (local is None or local.pid == host.pid):
            return GatewayStatus(True, host.pid, via_default=True)
    return GatewayStatus(True, local.pid) if local is not None else GatewayStatus(False)


def wait_for_adoption(home: Home, environ: Mapping[str, str], owner: ProcessId, *, timeout: float = 5) -> bool | None:
    """After creation, wait for the host's next scan and served-set publication.
    None means there is no longer a host to wait for, or this profile runs on its own.
    """
    from hermes.core.fs import read_json
    from hermes.core.liveness import gateway

    target = _target(home, environ)
    if isinstance(target, GatewayStart) or target.path == home.path:
        return None
    deadline = time.monotonic() + timeout
    while True:
        if marker(home) or marker(target):
            return None
        host, peer = gateway(home.root), gateway(home.path)
        if not host or host.owner != owner or (peer and peer.owner != owner):
            return None
        if peer:
            state = read_json(home.root / "gateway_state.json")
            if (isinstance(state, dict) and state.get("pid") == owner.pid
                    and state.get("start_time") == owner.start_ticks
                    and isinstance(names := state.get("served_profiles"), list) and home.profile.name in names):
                return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)


def systemd_available(environ: Mapping[str, str]) -> bool:
    """WSL can ship systemctl without running systemd. Probe only the host's manager,
    never a gateway unit. Use the launch environment, before a profile's .env is applied."""
    import subprocess

    from hermes.core.platform import Search, is_wsl, which

    systemctl = which("systemctl", Search.for_child(environ))
    if systemctl is None:
        return False
    if not is_wsl():
        return True
    try:
        done = subprocess.run([systemctl, "is-system-running"], capture_output=True, text=True, timeout=5,
                              check=False, stdin=subprocess.DEVNULL, env=environ)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.stdout.strip().lower() in {"running", "degraded", "starting", "initializing"}


def service_manager(home: Home, environ: Mapping[str, str]) -> tuple[str, bool]:
    """Host service manager and whether it has a unit for this profile."""
    import sys
    from pathlib import Path

    from hermes.core.platform import is_container, is_termux
    from hermes.gateway.service import systemd

    if is_termux(environ):
        return "Termux / manual process", False
    if sys.platform.startswith("linux"):
        if is_container():
            return "docker (foreground)", False
        if systemd_available(environ):
            unit = systemd.unit_path(home, environ)
            if unit.exists():
                return "systemd (user)", True
            if (Path("/etc/systemd/system") / unit.name).exists():
                return "systemd (system)", True
            return "systemd (user)", False
    elif sys.platform == "darwin":
        return "launchd", systemd.installed(home, environ)
    elif sys.platform == "win32" and systemd.installed(home, environ):
        return "windows", True
    return "manual process", False


def start_if_installed(home: Home, environ: Mapping[str, str]) -> GatewayStart:
    """Start the gateway that serves *home* if a login service for it is installed (never install,
    never start an unmanaged process)."""
    from hermes.core.platform import is_container
    from hermes.gateway import commands
    from hermes.gateway.service import systemd

    root = _target(home, environ)
    if isinstance(root, GatewayStart):
        return root
    if commands.running(root) is not None or commands._hosted(home) is not None:
        return GatewayStart(StartOutcome.RUNNING)
    if is_container():
        return GatewayStart(StartOutcome.CONTAINER, (
            "Run hermes gateway run as the container main process; use a Docker restart policy for persistence.",))
    if not _supported(environ):
        return GatewayStart(StartOutcome.UNSUPPORTED, ("No supported service manager found. Run: hermes gateway run",))
    if not systemd.installed(root, environ):
        return GatewayStart(StartOutcome.NOT_INSTALLED,
                            ("No service installed. Run: hermes gateway run", NO_SERVICE_NOTE))
    if refusal := _recheck(home, environ, root):
        return refusal
    done = systemd.control(root, environ, "start")
    if done.returncode != 0:
        why = done.stderr.strip() or done.returncode
        return GatewayStart(StartOutcome.FAILED, (f"Gateway service setup failed: {why}",
                                                  "You can retry manually: hermes gateway install"))
    return GatewayStart(StartOutcome.STARTED,
                        ("Hermes is running in the background (routines and phone connections).",))


def restart_running(home: Home, environ: Mapping[str, str], *, wait: float = STOP_WAIT) -> GatewayStart:
    """Restart the gateway serving *home* (this tree's or one `main` started) on the code installed now;
    nothing when none runs."""
    from hermes.gateway import commands
    from hermes.gateway.service import systemd

    root = _target(home, environ)
    if isinstance(root, GatewayStart):
        return root
    theirs = legacy_holder(root)
    ours = commands.running(root) if theirs is None else None
    if ours is None and theirs is None:   # `main`'s update may have stopped it for the swap
        return resume_paused(root, environ)
    managed = systemd.installed(root, environ) and systemd.active(root, environ)
    if refusal := _recheck(home, environ, root):
        return refusal
    if managed:
        if systemd.manager() == "systemd" and systemd.unit_path(root, environ).read_text(encoding="utf-8") != \
                systemd.unit_text(root, environ):
            systemd.install(root, environ, force=True, start_now=False, start_on_login=None, if_missing=False)
            if refusal := _recheck(home, environ, root):
                return refusal
        done = systemd.control(root, environ, "restart")
        if done.returncode != 0:
            return GatewayStart(StartOutcome.FAILED, (f"✗ Could not restart the gateway service: {done.stderr.strip()}",
                                         "  Run: hermes gateway restart"))
        return GatewayStart(StartOutcome.RESTARTED, ("✓ Gateway restarted on the new version",))
    pid = ours.pid if ours is not None else theirs
    stopped = pid is not None and _stop(root, pid, legacy=ours is None, wait=wait)
    if not stopped:
        return GatewayStart(StartOutcome.FAILED, ("✗ The running gateway did not stop; run: hermes gateway restart",))
    from hermes.rpc import ensure_server

    if refusal := _recheck(home, environ, root):
        return refusal
    started = ensure_server(root)
    if started.get("state") != "ready":
        return GatewayStart(StartOutcome.FAILED, (f"✗ The gateway did not start again: {started.get('detail')}",
                                     "  Run: hermes gateway run"))
    return GatewayStart(StartOutcome.RESTARTED, ("✓ Gateway restarted on the new version",))


PAUSE_RECORDS = ".hermes-update-paused-gateways.*.json"


def resume_paused(root: Home, environ: Mapping[str, str]) -> GatewayStart:
    """Start again the gateways `main`'s `hermes update` stopped for the swap and left stopped ("The
    next `hermes` command restarts them", `hermes_cli/update_pause_record.py`): this tree's gateway for
    each paused home (through its service when `main` stopped a unit), then the record is retired the
    way `main` retires it (its id on `<record>.retired` first, then the file goes)."""
    import json

    from hermes.core.fs import atomic_write
    from hermes.core.home import Home as HomeValue

    homes: list[Home] = []
    units = False
    records = sorted(root.path.glob(PAUSE_RECORDS))
    for record in records:
        token = _token(record)
        if token is None:
            continue
        units = units or bool(token.get("posix_units"))
        for entry in token.get("unmapped") or []:
            path = entry.get("home") if isinstance(entry, dict) else None
            if isinstance(path, str) and path and all(h.path != _resolved(path) for h in homes):
                homes.append(HomeValue.at(_resolved(path)))
    if not records:
        return GatewayStart(StartOutcome.NOT_RUNNING)
    lines: list[str] = []
    if units:
        started = start_if_installed(root, environ)
        lines += started.lines
    for home in homes or ([] if units else [root]):
        from hermes.rpc import ensure_server

        ready = ensure_server(home)
        lines.append("✓ Gateway started on the new version" if ready.get("state") == "ready" else
                     f"✗ The gateway did not start: {ready.get('detail')}")
    for record in records:
        token = _token(record, resumable=False) or {}
        absorbed = token.get("absorbed")
        ids = {str(i) for i in [*(absorbed if isinstance(absorbed, list) else []), token.get("pause_id")] if i}
        retired = record.with_suffix(".retired")
        with contextlib.suppress(OSError, ValueError, AttributeError):
            known = set(json.loads(retired.read_text(encoding="utf-8")).get("ids") or []) if retired.exists() else set()
            atomic_write(retired, json.dumps({"schema": 1, "ids": sorted(known | ids)}))
            record.unlink()
    failed = any(line.startswith("✗") for line in lines)
    return GatewayStart(StartOutcome.FAILED if failed else StartOutcome.RESTARTED, tuple(lines))


def _token(record: Path, *, resumable: bool = True) -> dict[str, Any] | None:
    """The record's token (with *resumable*: only one that still asks for a resume)."""
    import json

    try:
        body = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    token = body.get("token") if isinstance(body, dict) else None
    if not isinstance(token, dict):
        return None
    return token if not resumable or token.get("resume_needed") is not False else None


def _resolved(path: str) -> Path:
    return Path(path).expanduser().resolve()


def legacy_holder(home: Home) -> int | None:
    """The pid of a gateway `main` runs for *home* (`main` holds `gateway.lock` itself and names
    itself in `gateway.pid`): the kernel's one answer, `hermes.core.liveness.gateway`."""
    from hermes.core.liveness import gateway

    found = gateway(home.path)
    return found.pid if found is not None and found.by_main else None


def _stop(root: Home, pid: int, *, legacy: bool, wait: float) -> bool:
    """SIGTERM the gateway (a planned stop: it exits 0) and wait until it lets go of its lock."""
    from hermes.gateway import commands
    from hermes.gateway.process.serve import planned_stop

    if not legacy:
        planned_stop(root, pid)
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if commands.running(root) is None and legacy_holder(root) is None:
            return True
        time.sleep(0.1)
    return False


def _target(home: Home, environ: Mapping[str, str]) -> Home | GatewayStart:
    """Select the service that owns this profile, under the same rule as gateway run."""
    from hermes.gateway.process import fleet
    from hermes.gateway.process.host import standalone
    from hermes.gateway.process.serve import load_config, profile_environ

    if owner := marker(home):
        return GatewayStart(StartOutcome.FAILED, (owner.message(),))
    if home.profile.is_default:
        return home
    tree, _ = load_config(home, profile_environ(home, environ), quiet=True)
    if standalone(tree):
        hosted = fleet.serving(home)
        if hosted is not None and home.profile.name in hosted.served:
            return GatewayStart(StartOutcome.FAILED, (fleet.standalone_pending(home),))
        return home
    host = fleet.root_home(home)
    if owner := marker(host):
        return GatewayStart(StartOutcome.FAILED, (owner.message(),))
    return host


def _recheck(home: Home, environ: Mapping[str, str], expected: Home) -> GatewayStart | None:
    """A service manager check or the old gateway draining can take seconds."""
    target = _target(home, environ)
    if isinstance(target, GatewayStart):
        return target
    if target.path != expected.path:
        return GatewayStart(StartOutcome.FAILED, ("The profile's gateway settings changed. Try again.",))
    return None


def _supported(environ: Mapping[str, str]) -> bool:
    import shutil
    import sys

    return sys.platform in ("darwin", "win32") or (
        sys.platform.startswith("linux") and bool(shutil.which("systemctl", path=environ.get("PATH"))))
