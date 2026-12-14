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
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.fs import write_json
from hermes.core.home import Home
from hermes.core.proc import ProcessId
from hermes.core.profiles.ownership import marker

if TYPE_CHECKING:
    from hermes.core.proc import ProcessId

SYSTEM_UNITS = Path("/etc/systemd/system")
STOP_WAIT = 60.0
RESTART_REQUEST = ".gateway-restart-request.json"   # who starts the next gateway after a restart
IDLE_WAIT = 240.0   # how long `gateway restart` waits for live work (under `hermes update`'s 300 s for the call)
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
    PENDING = "pending"              # restart: the gateway restarts once its live work finishes
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class GatewayStart:
    """What happened, and the lines to show the user (`main`'s words)."""

    outcome: StartOutcome
    lines: tuple[str, ...] = ()

    @property
    def running(self) -> bool:
        return self.outcome in (StartOutcome.RUNNING, StartOutcome.STARTED, StartOutcome.RESTARTED)


class ServiceState(StrEnum):
    ABSENT = "absent"
    ACTIVE = "active"
    STOPPED = "stopped"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class GatewayStatus:
    """A supervisor can confirm liveness without a PID. A lease can outlive a stopped service."""

    manager: str
    service: ServiceState
    leased: bool
    pid: int | None = None
    via_default: bool = False
    served: tuple[str, ...] = ()

    @property
    def running(self) -> bool:
        return self.leased or self.service is ServiceState.ACTIVE

    @property
    def description(self) -> str:
        if self.via_default:
            return "running (via the default-profile multiplexer)"
        if self.running:
            return "running"
        return "unknown" if self.service is ServiceState.UNKNOWN else "stopped"

    @property
    def manual(self) -> bool:
        return self.leased and not self.via_default and self.service is ServiceState.STOPPED


def observe(home: Home, environ: Mapping[str, str]) -> GatewayStatus:
    """For diagnostics only. Never use a supervisor report as a lease for process control."""
    from hermes.core.liveness import gateway
    from hermes.gateway.process import fleet

    # A service query may block. Read leases afterwards so a stopped process is not reported.
    manager, service = _service(home, environ)
    local = gateway(home.path)
    try:
        host = fleet.serving(home)
    except OSError:
        # An unreadable roster cannot establish which satellites are served.
        host = None
    if host is not None and home.profile.is_default:
        served = tuple(name for name in host.served if name != "default")
        return GatewayStatus(manager, service, True, host.pid, served=served)
    if host is not None and home.profile.name in host.served and (local is None or local.pid == host.pid):
        return GatewayStatus("via the default-profile multiplexer", ServiceState.ABSENT,
                             True, host.pid, via_default=True)
    return GatewayStatus(manager, service, local is not None, local.pid if local else None)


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


def _service(home: Home, environ: Mapping[str, str]) -> tuple[str, ServiceState]:
    """Inspect only the selected profile's service, using the launch environment."""
    from hermes.core.platform import is_container, is_termux
    from hermes.gateway.service import s6, systemd

    absent = ServiceState.ABSENT
    if is_termux(environ):
        return "Termux / manual process", absent
    manager = "manual process"
    try:
        if sys.platform.startswith("linux") and is_container():
            if not s6.managed(home):
                return "docker (foreground)", absent
            manager = "s6 (container supervisor)"
            active = s6.active(home)
            if active is None:
                return manager, absent
        elif sys.platform.startswith("linux") and systemd_available(environ):
            unit = systemd.unit_path(home, environ)
            user = unit.exists()
            system = not user and (SYSTEM_UNITS / unit.name).exists()
            manager = "systemd (system)" if system else "systemd (user)"
            if not system and not user:
                return manager, absent
            active = systemd.query(home, environ, system=system, timeout=5)
        elif sys.platform in {"darwin", "win32"}:
            if not systemd.installed(home, environ):
                return "launchd" if sys.platform == "darwin" else manager, absent
            manager = systemd.manager()
            active = systemd.query(home, environ, timeout=5)
        else:
            return manager, absent
        if active is None:
            return manager, ServiceState.UNKNOWN
    except (OSError, subprocess.SubprocessError, ValueError):
        return manager, ServiceState.UNKNOWN
    return manager, ServiceState.ACTIVE if active else ServiceState.STOPPED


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


def restart_running(home: Home, environ: Mapping[str, str], *, wait: float = STOP_WAIT, interrupt: bool = False,
                    idle_wait: float = IDLE_WAIT) -> GatewayStart:
    """Restart the gateway serving *home* (this tree's or one `main` started) on the code installed now;
    nothing when none runs. This tree's gateway, outside a service manager, restarts when idle (`main`'s
    update pause): it finishes its live work first, while this waits up to *idle_wait* seconds to start
    the replacement; *interrupt* (`--interrupt`, `hermes update --force`) stops it at once."""
    from hermes.gateway import commands
    from hermes.gateway.service import systemd

    root = _target(home, environ)
    if isinstance(root, GatewayStart):
        return root
    paused = resume_paused(root, environ)
    if paused.outcome is not StartOutcome.NOT_RUNNING:
        return paused
    theirs = legacy_holder(root)
    ours = commands.running(root) if theirs is None else None
    if ours is None and theirs is None:
        return GatewayStart(StartOutcome.NOT_RUNNING)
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
    if ours is not None and not interrupt and hasattr(signal, "SIGUSR1"):   # Windows: no SIGUSR1, stop as before
        if (waited := _when_idle(root, ours.pid, idle_wait, commands.running)) is not None:
            return waited
    elif not ((pid := ours.pid if ours is not None else theirs) is not None
              and _stop(root, pid, legacy=ours is None, wait=wait)):
        return GatewayStart(StartOutcome.FAILED, ("✗ The running gateway did not stop; run: hermes gateway restart",))
    from hermes.rpc import ensure_server

    if refusal := _recheck(home, environ, root):
        return refusal
    started = ensure_server(root)
    if started.get("state") != "ready":
        return GatewayStart(StartOutcome.FAILED, (f"✗ The gateway did not start again: {started.get('detail')}",
                                     "  Run: hermes gateway run"))
    return GatewayStart(StartOutcome.RESTARTED, ("✓ Gateway restarted on the new version",))


def resume_paused(root: Home, environ: Mapping[str, str]) -> GatewayStart:
    """Resume gateways stopped by an update without retiring a failed attempt."""
    from hermes.gateway.paused import recover
    from hermes.gateway.service import systemd
    from hermes.rpc import ensure_server

    lines: list[str] = []

    def start(home: Home, managed: bool) -> bool:
        if managed:
            result = start_if_installed(home, environ)
            if result.outcome is StartOutcome.STARTED and not systemd.active(home, environ):
                lines.append(f"✗ Could not confirm gateway service startup for profile '{home.profile.name}'.")
                return False
            lines.extend(result.lines)
            return result.running
        ready = ensure_server(home)
        running = ready.get("state") == "ready"
        lines.append("✓ Gateway started on the new version" if running else
                     f"✗ The gateway did not start: {ready.get('detail')}")
        return running

    try:
        success = recover(root, start)
        if success is None:
            return GatewayStart(StartOutcome.NOT_RUNNING)
    except (OSError, ValueError, RecursionError, OverflowError) as error:
        lines.append(f"✗ Could not finish gateway recovery: {error}")
        success = False
    return GatewayStart(StartOutcome.RESTARTED if success else StartOutcome.FAILED, tuple(lines))


def legacy_holder(home: Home) -> int | None:
    """The pid of a gateway `main` runs for *home* (`main` holds `gateway.lock` itself and names
    itself in `gateway.pid`): the kernel's one answer, `hermes.core.liveness.gateway`."""
    from hermes.core.liveness import gateway

    found = gateway(home.path)
    return found.pid if found is not None and found.by_main else None


def request_restart(home: Home, pid: int, *, relaunch: bool, wait: float = 0.0) -> None:
    """Written before the SIGUSR1 of a restart when idle: whether the gateway starts its own successor
    (False: this command does, on its own code, as an update needs; `serve.relaunches` reads it). The
    command names itself and how long it waits, so a command that died or gave up leaves the relaunch
    to the gateway."""
    write_json(home.path / RESTART_REQUEST, {"pid": pid, "relaunch": relaunch, "waiter": ProcessId.current().to_json(),
                                             "until": time.time() + wait}, follow_symlinks=False)


def _when_idle(root: Home, pid: int, wait: float, running: Callable[[Home], object]) -> GatewayStart | None:
    """Ask the gateway to restart once idle, this command starting its successor (so the new code runs);
    None once it has gone (*running* says no gateway holds *root*). Still busy at the deadline: it starts
    its own successor when it gets there."""
    request_restart(root, pid, relaunch=False, wait=wait)
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.kill(pid, signal.SIGUSR1)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if running(root) is None:
            return None
        time.sleep(0.1)
    request_restart(root, pid, relaunch=True)
    if running(root) is None:   # it left between the last look and the hand-over
        return None
    return GatewayStart(StartOutcome.PENDING, (
        "⏳ The gateway restarts on the new version once its live work finishes (it was not interrupted).",
        "  To restart it now and interrupt that work: hermes gateway restart --interrupt"))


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

    return sys.platform in ("darwin", "win32") or (
        sys.platform.startswith("linux") and bool(shutil.which("systemctl", path=environ.get("PATH"))))
