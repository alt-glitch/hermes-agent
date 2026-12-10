"""Putting one profile's gateway together, and taking it apart: the runtime, the rpc server it
hosts, and a supervised task per configured platform. `_serve` runs this inside the process;
tests run it in theirs with a scripted engine and their own adapters.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway._runtime import Platform, Runtime
    from hermes.gateway.adapter import Adapter
    from hermes.rpc.host import Engine

log = logging.getLogger("hermes.gateway.run")


@dataclass(slots=True)
class Running:
    runtime: Runtime
    tasks: list[asyncio.Task[Any]] = field(default_factory=list)
    servers: list[asyncio.Server] = field(default_factory=list)


async def start(home: Home, environ: Mapping[str, str], tree: Mapping[str, Any], user: Mapping[str, Any], *,
                port: int | None = None, engine: Engine | None = None, adapters: Mapping[str, Adapter] | None = None,
                report: Callable[[str, str], None] = lambda _name, _state: None) -> Running:
    """Build and start. *port*: serve the rpc WebSocket there (None: not at all). *adapters*: use
    these instead of building the configured platforms' (a test's in-process adapters)."""
    runtime = await _build(home, environ, tree, user, engine, adapters)
    running = Running(runtime)
    if port is not None:
        running.tasks.append(asyncio.create_task(_rpc(runtime, home, port), name="rpc"))
    for name, served in runtime.platforms.items():
        report(name, "connecting")
        running.tasks.append(asyncio.create_task(_platform(runtime, name, served, environ, report), name=name))
    await _api(running, tree, environ, report)
    running.tasks.append(asyncio.create_task(runtime.replay(), name="replay"))
    return running


async def _api(running: Running, tree: Mapping[str, Any], environ: Mapping[str, str],
               report: Callable[[str, str], None]) -> None:
    """The OpenAI-compatible API, when the profile has a usable `API_SERVER_KEY`."""
    from hermes.gateway._api import Api, ApiSettings

    settings = ApiSettings.parse(tree, environ)
    if settings is None:
        return
    from hermes.gateway import _http

    try:
        server = await _http.serve(Api(running.runtime, settings).handle, settings.host, settings.port)
    except OSError as error:
        log.error("[Api_Server] Port %s already in use (%s). Set platforms.api_server.port in config.yaml to a "
                  "different value.", settings.port, error)
        report("api_server", "fatal")
        return
    running.servers.append(server)
    port = server.sockets[0].getsockname()[1]
    log.info("[Api_Server] API server listening on http://%s:%s (model: %s)", settings.host, port, settings.model)
    report("api_server", "connected")


async def stop(running: Running) -> None:
    """Close the adapters, stop running turns (queued ones stay in the ledger for the next
    process), close the stores."""
    runtime = running.runtime
    await runtime.bursts.close()   # what they held stays in the ledger for the next process
    for server in running.servers:
        server.close()
    for served in runtime.platforms.values():
        with contextlib.suppress(Exception):
            await asyncio.wait_for(served.adapter.close(), 5)
    for task in running.tasks:
        task.cancel()
    await asyncio.gather(*running.tasks, return_exceptions=True)
    await asyncio.to_thread(runtime.app.close)
    for feed in runtime.feeds.values():
        if feed.task is not None:
            feed.task.cancel()
    await asyncio.gather(*(f.task for f in runtime.feeds.values() if f.task is not None), return_exceptions=True)
    runtime.ledger.close()


async def _build(home: Home, environ: Mapping[str, str], tree: Mapping[str, Any], user: Mapping[str, Any],
                 engine: Engine | None, adapters: Mapping[str, Adapter] | None) -> Runtime:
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
    app = await asyncio.to_thread(start, home, engine=engine, observer=forward, platform_of=_platform_of)
    sessions = (home.path / "sessions").resolve()
    router = Router(Routes(app.services.state), str(sessions), home.profile.name,
                    KeyPolicy(settings.group_sessions_per_user, settings.thread_sessions_per_user),
                    mirror=sessions / "sessions.json" if settings.write_sessions_json else None)
    runtime = Runtime(home=home, settings=settings, ledger=Ledger.at_home(home.path), router=router, app=app)
    forward.bind(runtime)
    for spec in platforms.SPECS:
        configured = platform_settings(tree, user, environ, spec.name, spec.env, spec.env_prefix)
        if configured is None:
            continue
        served = _adapter(home, spec, configured, adapters.get(spec.name) if adapters else None, tree, user)
        if served is not None:
            runtime.platforms[spec.name] = served
    return runtime


def _platform_of(source: str) -> str | None:
    """The platform a session from *source* runs as: itself, once the tool layer knows its default
    toolsets (`hermes.tools.registry.PLATFORM_TOOLSETS`); until then the server's own."""
    from hermes.tools.registry import PLATFORM_TOOLSETS

    return source if source in PLATFORM_TOOLSETS else None


def _adapter(home: Home, spec: Any, configured: Any, given: Adapter | None, tree: Mapping[str, Any],
             user: Mapping[str, Any]) -> Platform | None:
    from hermes.gateway import _display
    from hermes.gateway._access import Access
    from hermes.gateway._egress import Lane
    from hermes.gateway._runtime import Platform
    from hermes.gateway.adapter import Fatal
    from hermes.gateway.pairing import PairingStore

    try:
        adapter = given if given is not None else spec.load()(configured, home)
    except Fatal as fatal:
        log.error("%s stays down: %s", spec.label, fatal)
        return None
    except Exception:
        log.exception("%s could not be set up", spec.label)
        return None
    store = PairingStore(home.path)
    access = Access.build(configured, spec.env_prefix, approved=lambda user: store.is_approved(spec.name, user))
    return Platform(settings=configured, adapter=adapter, lane=Lane(adapter), access=access,
                    stranger=_stranger_policy(tree, configured, spec, access),
                    display=_display.resolve(user, spec.name, spec.tier, spec.display))


def _stranger_policy(tree: Mapping[str, Any], configured: Any, spec: Any, access: Any) -> str:
    """`unauthorized_dm_behavior`: the platform's own value, else a global one that is not `pair`,
    else `ignore` where an allowlist silences pairing (Telegram), else `pair`."""
    def valid(value: Any) -> str | None:
        text = str(value or "").strip().lower()
        return text if text in ("pair", "decline", "ignore") else None

    own = valid(configured.extra.get("unauthorized_dm_behavior"))
    if own:
        return own
    overall = valid(tree.get("unauthorized_dm_behavior"))
    if overall and overall != "pair":
        return overall
    return "ignore" if spec.allowlist_silences_pairing and access.any_list else "pair"


async def _platform(runtime: Runtime, name: str, served: Platform, environ: Mapping[str, str],
                    report: Callable[[str, str], None]) -> None:
    from hermes.gateway._runtime import COMMANDS
    from hermes.gateway._supervise import lock_dir, supervise

    def connected(identity: Any) -> None:
        served.identity = identity
        report(name, "connected")

    async def sink(inbound: Any) -> None:
        await runtime.receive(name, inbound)

    failure = await supervise(name, served.adapter, sink, token=served.settings.token, locks=lock_dir(environ),
                              commands=COMMANDS, connected=connected)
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
