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
from __future__ import annotations

import asyncio
import contextlib
import datetime
import json
import logging
import os
import secrets
import signal
import socket
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.fs import write_json
from hermes.core.proc import Lease, ProcessId, acquire

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway._runtime import Platform, Runtime

log = logging.getLogger("hermes.gateway.run")

EXIT_OK, EXIT_FAILED, EXIT_RESTART, EXIT_CONFIG = 0, 1, 75, 78
PLANNED_STOP = ".gateway-planned-stop.json"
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


@dataclass(slots=True)
class Process:
    """What the running process holds and how it will end."""

    home: Home
    lease: Lease
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    code: int = EXIT_OK
    reason: str = ""


def profile_environ(home: Home, environ: Mapping[str, str]) -> dict[str, str]:
    """The profile's `.env` over the process environment: what adapters and the agent read."""
    from hermes.core.config.env import EnvFile

    try:
        dotenv = EnvFile.parse((home.path / ".env").read_bytes()).resolve(environ)
    except OSError:
        dotenv = {}
    return {**environ, **dotenv}


def load_config(home: Home, environ: Mapping[str, str]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The effective config and the user's own tree; a file that does not parse runs on the
    defaults with a warning, as `main` does."""
    from hermes.core.config.store import ConfigStore, Unreadable

    store = ConfigStore(home.path)
    try:
        config = store.load(lookup=environ.get)
    except Unreadable as error:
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


def claim(home: Home, *, replace: bool, wait: float = 30.0) -> Lease | int:
    """Hold the profile's gateway lock, or the pid of the live gateway that holds it."""
    path = home.path / "gateway.lock"
    lease = acquire(path, timeout=10)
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
        lease = acquire(path, timeout=10)
        if isinstance(lease, Lease):
            return lease
    return holder.pid


def identity(home: Home) -> dict[str, Any]:
    """`main`'s process record, the head of `gateway.pid` and `gateway_state.json`."""
    me = ProcessId.current()
    return {"pid": me.pid, "kind": "hermes-gateway", "argv": list(sys.argv), "start_time": me.start_ticks,
            "hermes_home": str(home.path), "pidns": me.pidns}


def write_state(home: Home, state: str, platforms: Mapping[str, str], *, exit_reason: str | None = None,
                restart: bool = False, active: int = 0) -> None:
    """`gateway_state.json` in `main`'s shape: `hermes gateway status`, the desktop and the rpc
    server's `gateway.status` read it."""
    now = datetime.datetime.now(datetime.UTC).isoformat()
    write_json(home.path / "gateway_state.json", identity(home) | {
        "gateway_state": state, "exit_reason": exit_reason, "restart_requested": restart, "active_agents": active,
        "platforms": {name: {"state": status, "updated_at": now} for name, status in platforms.items()},
        "updated_at": now,
    })


def planned_stop(home: Home, pid: int) -> None:
    """Written by `hermes gateway stop` before its SIGTERM: this stop was asked for (exit 0)."""
    write_json(home.path / PLANNED_STOP, {"pid": pid, "at": time.time()})


def _was_planned(home: Home) -> bool:
    from hermes.core.fs import read_json

    marker = read_json(home.path / PLANNED_STOP)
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


async def serve(process: Process, environ: Mapping[str, str], tree: Mapping[str, Any], user: Mapping[str, Any],
                port: int) -> None:
    """Run until stopped; `process.code` says how it ended."""
    runtime = await _build(process.home, environ, tree, user)
    _signals(asyncio.get_running_loop(), process)
    states = {name: "connecting" for name in runtime.platforms}

    def report(name: str, state: str) -> None:
        states[name] = state
        write_state(process.home, "running", states)

    tasks: list[asyncio.Task[Any]] = [asyncio.create_task(_rpc(runtime, process.home, port), name="rpc")]
    tasks += [asyncio.create_task(_platform(runtime, name, served, environ, report), name=name)
              for name, served in runtime.platforms.items()]
    if not runtime.platforms:
        log.warning("No messaging platforms enabled.")
        log.info("Gateway will continue running for cron job execution.")
    else:
        log.info("Gateway running with %d platform(s)", len(runtime.platforms))
    write_state(process.home, "running", states)
    notify(environ, "READY=1\nSTATUS=Hermes Gateway running")
    log.info("Press Ctrl+C to stop")
    watchdog = _watchdog(environ, process)
    try:
        await process.stop.wait()
    finally:
        notify(environ, "STOPPING=1")
        if watchdog is not None:
            watchdog.cancel()
        await _shutdown(runtime, tasks)
        _final_state(process)


def _final_state(process: Process) -> None:
    """What the state file says after the stop. An unasked-for SIGTERM leaves `running`, as `main`
    does, so a container's boot script starts the gateway again; a restart leaves its marker for
    the next process's "restarted" notice."""
    home = process.home
    if process.code == EXIT_RESTART:
        write_json(home.path / ".restart_pending.json", {"requested_at": time.time(), "via_service": True,
                                                         "detached": False})
        write_state(home, "stopped", {}, exit_reason="Gateway restart requested", restart=True)
    elif process.code == EXIT_FAILED and process.reason == "signal":
        log.info("Gateway stopped by an unexpected signal — persisting gateway_state=running so container_boot "
                 "auto-starts on the next boot")
        write_state(home, "running", {})
    else:
        write_state(home, "stopped", {})


async def _build(home: Home, environ: Mapping[str, str], tree: Mapping[str, Any], user: Mapping[str, Any]
                 ) -> Runtime:
    from hermes.gateway import platforms
    from hermes.gateway._ledger import Ledger
    from hermes.gateway._routing import Router
    from hermes.gateway._runtime import Forward, Runtime
    from hermes.gateway.config import GatewaySettings, platform_settings
    from hermes.gateway.keys import KeyPolicy
    from hermes.rpc.host import start
    from hermes.store.routes import Routes

    settings = GatewaySettings.parse(tree, environ)
    forward = Forward(asyncio.get_running_loop())
    app = await asyncio.to_thread(start, home, observer=forward, platform_of=_platform_of)
    router = Router(Routes(app.services.state), str((home.path / "sessions").resolve()), home.profile.name,
                    KeyPolicy(settings.group_sessions_per_user, settings.thread_sessions_per_user))
    runtime = Runtime(home=home, settings=settings, ledger=Ledger.at_home(home.path), router=router, app=app)
    forward.bind(runtime)
    for spec in platforms.SPECS:
        configured = platform_settings(tree, user, environ, spec.name, spec.env, spec.env_prefix)
        if configured is None:
            continue
        served = _adapter(home, spec, configured)
        if served is not None:
            runtime.platforms[spec.name] = served
    return runtime


def _platform_of(source: str) -> str | None:
    """The platform a session from *source* runs as: itself, once the tool layer knows its default
    toolsets (`hermes.tools.registry.PLATFORM_TOOLSETS`); until then the server's own."""
    from hermes.tools.registry import PLATFORM_TOOLSETS

    return source if source in PLATFORM_TOOLSETS else None


def _adapter(home: Home, spec: Any, configured: Any) -> Platform | None:
    from hermes.gateway._access import Access
    from hermes.gateway._egress import Lane
    from hermes.gateway._runtime import Platform
    from hermes.gateway.adapter import Fatal

    try:
        adapter = spec.load()(configured, home)
    except Fatal as fatal:
        log.error("%s stays down: %s", spec.label, fatal)
        return None
    except Exception:
        log.exception("%s could not be set up", spec.label)
        return None
    access = Access.build(configured, spec.env_prefix, approved=lambda _user: False)
    return Platform(settings=configured, adapter=adapter, lane=Lane(adapter), access=access)


async def _platform(runtime: Runtime, name: str, served: Platform, environ: Mapping[str, str],
                    report: Callable[[str, str], None]) -> None:
    from hermes.gateway._supervise import lock_dir, supervise

    def connected(identity: Any) -> None:
        served.identity = identity
        report(name, "connected")

    async def sink(inbound: Any) -> None:
        await runtime.receive(name, inbound)

    failure = await supervise(name, served.adapter, sink, token=served.settings.token, locks=lock_dir(environ),
                              commands=(), connected=connected)
    if failure is not None:
        log.error("%s is not connected: %s", name, failure)
        report(name, "fatal")


async def _rpc(runtime: Runtime, home: Home, port: int) -> None:
    from hermes.rpc.host import record, serve_ws

    token = secrets.token_urlsafe(24)

    def ready(line: str) -> None:
        record(home, json.loads(line)["url"], token)

    try:
        await serve_ws(runtime.app, "127.0.0.1", port, token, ready)
    except OSError as error:
        log.error("the local app server could not listen on port %s: %s", port, error)


async def _shutdown(runtime: Runtime, tasks: list[asyncio.Task[Any]]) -> None:
    log.info("Stopping gateway...")
    for served in runtime.platforms.values():
        with contextlib.suppress(Exception):
            await asyncio.wait_for(served.adapter.close(), 5)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    for feed in runtime.feeds.values():
        if feed.task is not None:
            feed.task.cancel()
    await asyncio.to_thread(runtime.app.close)
    runtime.ledger.close()
    log.info("Gateway stopped")


def _signals(loop: asyncio.AbstractEventLoop, process: Process) -> None:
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
        pairs.append((signal.SIGUSR1, stop(EXIT_RESTART, "restart", "SIGUSR1")))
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


def run(home: Home, environ: Mapping[str, str], options: Options) -> int:
    """The whole process: claim, serve, exit code."""
    sys.stdout.write(BANNER + "\n")
    sys.stdout.flush()
    environ = profile_environ(home, environ)
    tree, user = load_config(home, environ)
    try:
        port = api_port(tree)
    except ConfigError as error:
        sys.stderr.write(f"{error}\n")
        return EXIT_CONFIG
    claimed = claim(home, replace=options.replace)
    if not isinstance(claimed, Lease):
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
        asyncio.run(serve(process, environ, tree, user, port))
    except Exception:
        log.exception("the gateway failed")
        process.code = EXIT_FAILED
    finally:
        with contextlib.suppress(OSError):
            Path(home.path / "gateway.pid").unlink()
        claimed.release()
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
