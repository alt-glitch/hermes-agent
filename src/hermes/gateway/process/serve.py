"""`hermes gateway run`: one profile's gateway process, from argv to its exit code.

The process holds `<home>/gateway.lock` (a kernel `Lease`; its record names the pid) for its whole
life, so one gateway serves a profile. It hosts the profile's rpc server (the desktop and the
terminal UI attach to it: `hermes gateway ensure` finds its endpoint) and the messaging adapters
the profile configures; an unconfigured platform imports nothing.

Exit codes (service units key on them; `main`'s): 0 after Ctrl+C or a clean stop; 1 after SIGTERM
(the service manager revives it) or a failure; 75 after SIGUSR1 or `/restart` (restart me;
`RestartForceExitStatus=75`); 78 for a configuration that cannot run (`RestartPreventExitStatus=78`).

systemd hears `READY=1` once the gateway serves, whenever `NOTIFY_SOCKET` is set (`main` sent it
only with the watchdog on), `WATCHDOG=1` at half of `WATCHDOG_USEC` when that is set, and
`STOPPING=1` when it stops.
"""

import asyncio
import contextlib
import datetime
import logging
import os
import signal
import socket
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes import secrets as secret_sources
from hermes.core import liveness, tls
from hermes.core.config.store import ConfigStore
from hermes.core.environ import AMBIENT_IDENTITY, SERVED_PROFILE
from hermes.core.fs import read_json, write_json
from hermes.core.proc import Lease, ProcessId, pid_alive
from hermes.core.profiles import ownership
from hermes.core.units import seconds
from hermes.gateway.ondemand import RESTART_REQUEST
from hermes.gateway.process.startup_watchdog import StartupWatchdog
from hermes.tools import sync_bundled_skills

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.listener.server import Served
    from hermes.gateway.process.supervisor import PlatformState

log = logging.getLogger("hermes.gateway.run")

EXIT_OK, EXIT_FAILED, EXIT_RESTART, EXIT_CONFIG = 0, 1, 75, 78
PLANNED_STOP = ".gateway-planned-stop.json"
IDLE_POLL = 0.1          # how often a restart's wait looks for idle (`main`'s `_POLL_S`)
STATUS_EVERY = 30.0      # how often it refreshes `gateway_state.json` while it waits
WARN_EVERY = 1800        # `agent.restart_after_turn_timeout`'s default
BANNER = (
    "┌─────────────────────────────────────────────────────────┐\n"
    "│           ☤ Hermes Gateway Starting...                 │\n"
    "├─────────────────────────────────────────────────────────┤\n"
    "│  Messaging platforms + cron scheduler                    │\n"
    "│  Press Ctrl+C to stop                                   │\n"
    "└─────────────────────────────────────────────────────────┘\n"
)


class ConfigError(Exception):
    """The configuration cannot run (exit 78)."""


@dataclass(frozen=True, slots=True)
class Options:
    replace: bool = False
    verbosity: int = 0
    quiet: bool = False
    force: bool = False     # a named profile's own gateway, beside the root's
    ensure: bool = False    # started for a client of this profile: start whichever gateway serves it
    upgrade: Upgrade | None = None
    """Brings a served profile's config.yaml to this build's schema before it is read (the command line passes
    `hermes.services.config_upgrade.on_start`; the gateway may not import services)."""


type Upgrade = Callable[[Home, Mapping[str, str]], None]
"""(profile home, its environment): upgrade that profile's config.yaml in place when a pass is due; never raises."""


@dataclass(slots=True)
class Process:
    """What the running process holds and how it will end."""

    home: Home
    lease: Lease
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    code: int = EXIT_OK
    reason: str = ""
    requester: dict[str, Any] | None = None    # the chat that asked for `/restart`
    waiting: asyncio.Task[None] | None = None   # a restart waiting for the gateway to go idle


def profile_environ(home: Home, environ: Mapping[str, str], *, served: bool = False) -> dict[str, str]:
    """The profile's `.env` over the process environment: what adapters and the agent read. *served*: a profile
    other than the launch one keeps none of the process's cloud identities (`AMBIENT_IDENTITY`) but those its own
    `.env` sets, and is marked so its model calls refuse an ambient credential chain (main's
    `_AMBIENT_CHAIN_REFUSAL`, 7f64cce96d): the launch identity is never sent to another profile's endpoint."""
    from hermes.core.config.env import EnvFile

    if ownership.marker(home):
        return dict(environ)
    try:
        dotenv = EnvFile.parse((home.path / ".env").read_bytes()).resolve(environ)
    except OSError:
        dotenv = {}
    if not served:
        return secret_sources.for_home(home.path, {**environ, **dotenv})
    shared = {name: value for name, value in environ.items() if name not in AMBIENT_IDENTITY}
    return secret_sources.for_home(home.path, {**shared, **dotenv, SERVED_PROFILE.name: home.profile.name})


def load_config(home: Home, environ: Mapping[str, str], *, quiet: bool = False
                ) -> tuple[dict[str, Any], dict[str, Any]]:
    """The effective config and the user's own tree; a file that does not parse runs on the
    defaults with a warning (on stderr unless *quiet*; always in the log), as `main` does."""
    from hermes.core.config.store import ConfigStore, Unreadable

    store = ConfigStore(home.path)
    try:
        config = store.load(lookup=environ.get)
    except Unreadable as error:
        log.warning("%s: %s", home.path / "config.yaml", error)
        if not quiet:
            sys.stderr.write(f"⚠️  hermes config: {error}\n")
        from hermes.core.config import layers

        return dict(layers.effective({}, lookup=environ.get)), {}
    return dict(config.data), dict(config.user)


def api_port(tree: Mapping[str, Any]) -> int:
    gateway = tree.get("gateway") if isinstance(tree.get("gateway"), dict) else {}
    raw = gateway.get("api_port", 0) if isinstance(gateway, dict) else 0
    try:
        port = int(raw)
    except (TypeError, ValueError):
        port = -1
    if isinstance(raw, bool) or not 0 <= port <= 65535:
        raise ConfigError("gateway.api_port must be 0 or a port number (1-65535)")
    return port


def claim(home: Home, *, replace: bool, wait: float = 30.0, expected: os.stat_result | None = None) -> Lease | int:
    """Hold the profile's gateway lock, or the pid of the live gateway that holds it."""
    from hermes.gateway.ondemand import legacy_holder

    older = legacy_holder(home)   # a gateway `main` started on this home (its own lock, not ours)
    if older is not None:
        if not replace:
            return older
        send_signal_pid(older, signal.SIGTERM)
        deadline = time.monotonic() + wait
        while legacy_holder(home) is not None and time.monotonic() < deadline:
            time.sleep(0.1)
        if legacy_holder(home) is not None:
            return older
    lease = liveness.claim_gateway(home, timeout=seconds(10), expected=expected)
    if lease is None:
        raise ConfigError("The profile is being moved or deleted.")
    if isinstance(lease, Lease):
        return lease
    holder = lease.record.owner if lease.record is not None else None
    if not replace or holder is None:
        return holder.pid if holder is not None else 0
    from hermes.core.proc import send_signal

    planned_stop(home, holder.pid)
    send_signal(holder, signal.SIGTERM)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(0.1)
        lease = liveness.claim_gateway(home, timeout=seconds(10), expected=expected)
        if lease is None:
            raise ConfigError("The profile is being moved or deleted.")
        if isinstance(lease, Lease):
            return lease
    return holder.pid


def send_signal_pid(pid: int, signum: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.kill(pid, signum)


def identity(home: Home) -> dict[str, Any]:
    """`main`'s process record, the head of `gateway.pid` and `gateway_state.json`."""
    me = ProcessId.current()
    return {"pid": me.pid, "kind": "hermes-gateway", "argv": list(sys.argv), "start_time": me.start_ticks,
            "hermes_home": str(home.path), "pidns": me.pidns}


def write_state(home: Home, state: str, platforms: Mapping[str, PlatformState], *, exit_reason: str | None = None,
                restart: bool = False, active: int = 0, served: list[str] | None = None,
                parked: Mapping[str, str] | None = None, reason: str | None = None,
                cron: Mapping[str, str] | None = None) -> None:
    """`gateway_state.json` in `main`'s shape: `hermes gateway status`, the desktop and the rpc
    server's `gateway.status` read it. `served_profiles` names every profile this process serves
    (empty when it serves its launch profile alone; `multiplex_standalone_reason` says why); `cron`
    each served profile's scheduler state (`running`, `stopped`, `failed: <why>`)."""
    now = datetime.datetime.now(datetime.UTC).isoformat()
    write_json(home.path / "gateway_state.json", identity(home) | {
        "gateway_state": state, "exit_reason": exit_reason, "restart_requested": restart, "active_agents": active,
        "platforms": {name: {"state": entry.state.value, "error_message": entry.why, "updated_at": now}
                      for name, entry in platforms.items()},
        "updated_at": now, "multiplex_standalone_reason": reason, "parked_profiles": dict(parked or {}),
        "served_profiles": list(served or []), "cron": dict(cron or {}),
    })


def planned_stop(home: Home, pid: int) -> None:
    """Written by `hermes gateway stop` before its SIGTERM: this stop was asked for (exit 0)."""
    write_json(home.path / PLANNED_STOP, {"pid": pid, "at": time.time()}, follow_symlinks=False)


def _was_planned(home: Home) -> bool:
    marker = None
    with contextlib.suppress(OSError):
        marker = read_json(home.path / PLANNED_STOP, follow_symlinks=False)
    with contextlib.suppress(OSError):
        (home.path / PLANNED_STOP).unlink()
    return (isinstance(marker, dict) and marker.get("pid") == os.getpid()
            and time.time() - float(marker.get("at", 0)) < 60)


def notify(environ: Mapping[str, str], message: str) -> None:
    """One datagram to systemd's notify socket, when there is one."""
    address = environ.get("NOTIFY_SOCKET")
    if not address or not hasattr(socket, "AF_UNIX"):
        return
    target = "\0" + address[1:] if address.startswith("@") else address
    with contextlib.suppress(OSError), socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.sendto(message.encode(), target)


async def serve(process: Process, environ: Mapping[str, str], port: int, *, multiplex: bool,
                reason: str | None, upgrade: Upgrade | None = None, startup: StartupWatchdog | None = None) -> None:
    """Run until stopped; `process.code` says how it ended."""
    if startup is not None:
        startup.disarm()   # the event loop runs: start-up is past what the watchdog guards
    from hermes.gateway.process.host import Host

    def publish(host: Host) -> None:
        if claimed := ownership.marker(process.home):
            if not process.stop.is_set():
                log.warning("%s", claimed.message())
                process.code, process.reason = EXIT_CONFIG, "profile_runs_elsewhere"
                process.stop.set()
            return
        served = host.served()
        waiting = process.waiting is not None and not process.stop.is_set()
        write_state(process.home, "draining" if waiting else "running", host.platform_states(), reason=host.reason,
                    parked=host.parked, served=served if len(served) > 1 else [], cron=host.cron_states(),
                    restart=waiting, active=len(host.work()) if waiting else 0)

    def when_idle() -> None:
        """SIGUSR1, `/restart`, `hermes gateway restart`: `main`'s restart when idle."""
        if process.stop.is_set() or process.waiting is not None:
            return
        process.waiting = asyncio.get_running_loop().create_task(
            _when_idle(process, host, _warn_every(process.home, environ), lambda: publish(host)),
            name="restart-when-idle")

    def restart(profile: str, chat: Any) -> None:
        if process.stop.is_set() or process.waiting is not None:
            return
        log.info("Restart requested from %s chat %s", chat.platform, chat.chat_id)
        process.requester = {"profile": profile, "platform": chat.platform, "chat_id": chat.chat_id,
                             "chat_type": chat.chat_type.value, "thread_id": chat.thread_id}
        when_idle()

    await asyncio.to_thread(_sync_skills, process.home, environ)
    host = Host(process.home, environ, multiplex=multiplex, port=port, publish=publish, reason=reason,
                restart=restart, upgrade=upgrade)
    await host.start()
    for runtime in host.runtimes():   # each served profile's own hooks hear its own platforms
        await runtime.hooks.emit("gateway:startup", {"platforms": list(runtime.platforms)})
    listener = await _listen(host)
    _signals(asyncio.get_running_loop(), process, when_idle)
    platforms = sum(len(runtime.platforms) for runtime in host.runtimes())
    if not platforms:
        log.warning("No messaging platforms enabled.")
        log.info("Gateway will continue running for cron job execution.")
    else:
        log.info("Gateway running with %d platform(s)", platforms)
    publish(host)
    notify(environ, "READY=1\nSTATUS=Hermes Gateway running")
    log.info("Press Ctrl+C to stop")
    watchdog = _watchdog(environ, process)
    try:
        await process.stop.wait()
    finally:
        notify(environ, "STOPPING=1")
        if watchdog is not None:
            watchdog.cancel()
        log.info("Stopping gateway...")
        if listener is not None:
            listener.close()
        await host.notify_stopping(restart=process.code == EXIT_RESTART, homes=process.requester is None)
        down = {name: entry for name, entry in host.platform_states().items() if entry.down}
        await host.stop()
        log.info("Gateway stopped")
        _final_state(process, down)


async def _when_idle(process: Process, host: Any, warn_every: float, publish: Callable[[], None]) -> None:
    """`main`'s restart when idle (`gateway/restart_when_idle.py`, 579565e0e1): the gateway keeps serving
    (new turns, notices) and restarts at the first moment no work is in flight. Live work is never stopped
    on a timer: each time `agent.restart_after_turn_timeout` passes, a warning names what still runs and the
    wait goes on. Admission closes in the tick that sees idle (3fed600eba). A stop meanwhile (SIGTERM,
    Ctrl+C) ends the wait with that stop's code."""
    loop = asyncio.get_running_loop()
    started = loop.time()
    units = host.work()
    if units:
        log.info("Restart requested; waiting for idle while serving normally (warn after %.0fs): %s", warn_every,
                 "; ".join(units))
    while True:
        units = await _wait_for(units, process, host, started, warn_every, publish)
        if units is None:
            return
        # Cron claims stop first, then the work is read again: a run claimed while the last read was
        # taken is waited for, not cut (formal/gateway_restart).
        await asyncio.to_thread(host.close_cron)
        units = host.work()
        if not units:
            break
    host.close_admission()
    log.info("Restart wait complete after %.1fs: gateway idle; restarting", loop.time() - started)
    process.code, process.reason = EXIT_RESTART, "restart"
    process.stop.set()


async def _wait_for(units: list[str], process: Process, host: Any, started: float, warn_every: float,
                    publish: Callable[[], None]) -> list[str] | None:
    """Serve until *units* (re-read each poll) is empty; then []. None when a stop ended the wait."""
    loop = asyncio.get_running_loop()
    next_warn, next_status = started + warn_every, loop.time()
    while units:
        now = loop.time()
        if now >= next_warn:
            log.warning("Restart still waiting after %.0fs; live work is NOT interrupted (only a forced restart "
                        "stops it). Waiting on: %s", now - started, "; ".join(units))
            next_warn = now + max(warn_every, STATUS_EVERY)
        if now >= next_status:
            publish()
            next_status = now + STATUS_EVERY
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(process.stop.wait(), IDLE_POLL)
            return None
        units = host.work()
    return units


def _warn_every(home: Home, environ: Mapping[str, str]) -> float:
    """`agent.restart_after_turn_timeout` (seconds), `main`'s default when unset or unreadable."""
    try:
        agent = ConfigStore(home.path).load(lookup=environ.get).get("agent")
        value = float(agent.get("restart_after_turn_timeout", WARN_EVERY)) if isinstance(agent, Mapping) else WARN_EVERY
    except (OSError, ValueError, TypeError):
        return WARN_EVERY
    return value if value > 0 else WARN_EVERY


def relaunches(process: Process, environ: Mapping[str, str]) -> bool:
    """Whether a gateway leaving to restart starts the next one itself. `hermes gateway restart` says so in
    its request (`request_restart`: it starts the successor on its own code unless it gave up waiting);
    otherwise a chat's `/restart` does when no service manager restarts this process on exit 75 (systemd,
    launchd, s6, an external supervisor), as `main`'s detached helper did; a bare SIGUSR1 leaves it to the
    supervisor (`main`: `request_restart(detached=False, via_service=True)`)."""
    path = process.home.path / RESTART_REQUEST
    marker = None
    with contextlib.suppress(OSError):
        marker = read_json(path, follow_symlinks=False)
    with contextlib.suppress(OSError):
        path.unlink()
    if isinstance(marker, dict) and marker.get("pid") == os.getpid():
        try:
            waiting = pid_alive(ProcessId.parse(marker.get("waiter"))) and time.time() < float(marker["until"])
        except (TypeError, ValueError, KeyError):
            waiting = False
        return marker.get("relaunch") is True or not waiting   # a command that died or gave up hands it back
    supervised = environ.get("INVOCATION_ID") or environ.get("HERMES_SUPERVISED_CHILD") or \
        environ.get("HERMES_S6_SUPERVISED_CHILD") or \
        environ.get("HERMES_GATEWAY_EXTERNAL_SUPERVISOR", "").strip().lower() in ("1", "true", "yes", "on")
    return process.requester is not None and not supervised


def _sync_skills(home: Home, environ: Mapping[str, str]) -> None:
    """The bundled skills into the launch home at start, as `main`'s gateway syncs them before serving
    (`run_bootstrap._start_gateway_configure_logging`), so `/v1/skills` and a first chat see them."""
    try:
        sync_bundled_skills(home, config=ConfigStore(home.path).load(lookup=environ.get), environ=environ)
    except OSError as error:   # best effort, as main's: the gateway serves without them
        log.warning("Bundled skills were not synced: %s", error)


async def _listen(host: Any) -> Served | None:
    """The one OpenAI-compatible API listener, when a served profile has a usable key."""
    settings = host.api_settings()
    if settings is None:
        for owner in host.http_plugins():
            log.warning("Plugin %s has HTTP routes (such as the mobile app's pairing) that nothing serves: set "
                        "API_SERVER_KEY in the default profile's .env to start the gateway's listener", owner)
        return None
    from hermes.gateway.listener import server as _http

    try:
        server = await _http.serve(host.api, settings.host, settings.port)
    except OSError as error:
        log.error("[Api_Server] Port %s already in use (%s). Set platforms.api_server.port in config.yaml to a "
                  "different value.", settings.port, error)
        return None
    bound = server.port
    log.info("[Api_Server] API server listening on http://%s:%s (model: %s)", settings.host, bound, settings.model)
    return server


def _final_state(process: Process, down: Mapping[str, PlatformState]) -> None:
    """What the state file says after the stop. An unasked-for SIGTERM leaves `running`, as `main`
    does, so a container's boot script starts the gateway again; a restart leaves its marker for
    the next process's "restarted" notice. The platforms that stayed down stay listed with why, so
    `hermes gateway status` still says so afterwards (`main` keeps its platform entries)."""
    home = process.home
    if process.code == EXIT_RESTART:
        marker: dict[str, Any] = {"requested_at": time.time(), "via_service": True, "detached": False}
        if process.requester is not None:
            marker["requester"] = process.requester
        write_json(home.path / ".restart_pending.json", marker)
        write_state(home, "stopped", down, exit_reason="Gateway restart requested", restart=True)
    elif process.code == EXIT_FAILED and process.reason == "signal":
        log.info("Gateway stopped by an unexpected signal — persisting gateway_state=running so container_boot "
                 "auto-starts on the next boot")
        write_state(home, "running", down)
    else:
        write_state(home, "stopped", down)


def _signals(loop: asyncio.AbstractEventLoop, process: Process, restart: Callable[[], None]) -> None:
    def stop(code: int, reason: str, name: str) -> Callable[[], None]:
        def handler() -> None:
            if process.stop.is_set():
                return
            log.info("Received %s — initiating shutdown", name)
            process.code, process.reason = code, reason
            process.stop.set()
        return handler

    def terminate() -> None:
        if not process.stop.is_set() and _was_planned(process.home):
            log.info("Received SIGTERM as a planned gateway stop — exiting cleanly")
            process.code, process.reason = EXIT_OK, "planned"
            process.stop.set()
        stop(EXIT_FAILED, "signal", "SIGTERM")()

    pairs = [(signal.SIGINT, stop(EXIT_OK, "interrupted", "SIGINT")), (signal.SIGTERM, terminate)]
    if hasattr(signal, "SIGUSR1"):
        def usr1() -> None:
            log.info("Received SIGUSR1 — restarting once the gateway is idle")
            restart()

        pairs.append((signal.SIGUSR1, usr1))
    for sig, handler in pairs:
        try:
            loop.add_signal_handler(sig, handler)
        except (NotImplementedError, RuntimeError):  # Windows: only SIGINT, through the default handler
            signal.signal(sig, _threadsafe(loop, handler))


def _threadsafe(loop: asyncio.AbstractEventLoop, handler: Callable[[], None]) -> Callable[..., None]:
    def on_signal(*_args: object) -> None:
        loop.call_soon_threadsafe(handler)

    return on_signal


def _watchdog(environ: Mapping[str, str], process: Process) -> asyncio.Task[None] | None:
    try:
        every = int(environ.get("WATCHDOG_USEC", "0")) / 2_000_000
    except ValueError:
        return None
    if every <= 0 or not environ.get("NOTIFY_SOCKET"):
        return None

    async def beat() -> None:
        while not process.stop.is_set():
            notify(environ, "WATCHDOG=1")
            await asyncio.sleep(every)

    return asyncio.create_task(beat(), name="watchdog")


def run(home: Home, environ: Mapping[str, str], options: Options, *, startup: StartupWatchdog | None = None) -> int:
    """The whole process: claim, serve, exit code. *startup* (the start-up watchdog) is disarmed once the event
    loop runs."""
    from hermes.gateway.process import fleet
    from hermes.gateway.process import host as _host

    if owner := ownership.marker(home):
        print(owner.message(), file=sys.stderr)
        return EXIT_CONFIG
    tls.install()  # before any adapter library builds its own default context
    # A named standalone profile can be moved between reading its credentials
    # and acquiring its gateway lease. Never apply them to a replacement home.
    try:
        identity_before = None if home.profile.is_default else home.path.stat()
    except FileNotFoundError:
        sys.stderr.write("The profile disappeared while its gateway was starting.\n")
        return EXIT_CONFIG
    own = profile_environ(home, environ)
    tree, _user = load_config(home, own, quiet=True)
    reason: str | None = None
    if not home.profile.is_default:   # a named profile: the root's gateway serves it (`process.fleet`)
        if _host.standalone(tree):
            reason = fleet.STANDALONE_REASON
        elif options.force:
            reason = fleet.forced_reason(home.profile.name)
        elif options.ensure:
            if fleet.parked(home):
                sys.stderr.write(f"Profile {home.profile.name!r} is parked. Start it before attaching.\n")
                return EXIT_CONFIG
            return run(fleet.root_home(home), environ, options, startup=startup)
        else:
            host = fleet.serving(home)
            if host is not None and home.profile.name in host.served:
                sys.stdout.write(fleet.attach_text(home.profile.name, host))
                return EXIT_RESTART if environ.get("INVOCATION_ID") else EXIT_OK
            sys.stdout.write(fleet.refusal(home, host, "run"))
            return EXIT_CONFIG
    sys.stdout.write(BANNER + "\n")
    sys.stdout.flush()
    tree, _user = load_config(home, own)
    try:
        port = api_port(tree)
        claimed = claim(home, replace=options.replace, expected=identity_before)
    except ConfigError as error:
        sys.stderr.write(f"{error}\n")
        return EXIT_CONFIG
    if not isinstance(claimed, Lease):
        if options.ensure:
            # A new profile is picked up on the host's next reconciliation. Signal a
            # successful handoff only to our starter, and only for a verified owner.
            running = liveness.gateway(home.path)
            if running and running.owner and running.pid == claimed:
                return EXIT_OK
        sys.stdout.write(
            f"✗ A gateway is already running (PID {claimed}), so your bots are most likely online already.\n"
            "  Check with `hermes gateway status`.\n"
            "  To restart it: `hermes gateway restart`. To stop it: `hermes gateway stop`.\n"
            "  To replace it from here: `hermes gateway run --replace`.\n")
        return EXIT_FAILED
    _logging(home, options)
    process = Process(home=home, lease=claimed)
    write_json(home.path / "gateway.pid", identity(home))
    with contextlib.suppress(OSError), (home.path / "gateway-starts.log").open("a") as starts:
        starts.write(f"{time.time()}\n")
    try:
        asyncio.run(serve(process, environ, port, multiplex=reason is None, reason=reason,
                          upgrade=options.upgrade, startup=startup))
    except Exception:
        log.exception("the gateway failed")
        process.code = EXIT_FAILED
    finally:
        with contextlib.suppress(OSError):
            Path(home.path / "gateway.pid").unlink()
        claimed.release()
    if process.code == EXIT_RESTART and relaunches(process, environ):
        from hermes.rpc.host import spawn

        log.info("Starting the next gateway in the background (no service manager restarts this one)")
        spawn(home)
    if process.code == EXIT_FAILED and process.reason == "signal":
        log.info("Exiting with code 1 (signal-initiated shutdown without restart request) so the service manager "
                 "can revive the gateway.")
    return process.code


def _logging(home: Home, options: Options) -> None:
    from hermes.core import log as core_log

    level = logging.DEBUG if options.verbosity >= 2 else logging.INFO if options.verbosity == 1 else logging.WARNING
    core_log.setup(home, core_log.log_files("gateway"), logging.Formatter(core_log.FORMAT))
    if options.quiet:
        return
    handler = _Console(core_log.safe_stderr())
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(core_log.FORMAT))
    logging.getLogger().addHandler(handler)


class _Console(logging.StreamHandler):  # type: ignore[type-arg]
    """stderr at the chosen level, with the logger names `main` printed (`gateway.run`)."""

    def emit(self, record: logging.LogRecord) -> None:
        from hermes.core import log as core_log

        shown = core_log.display_record(record)
        if not hasattr(shown, "session_tag"):
            shown.session_tag = ""
        super().emit(shown)
