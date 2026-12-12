"""Putting one profile's gateway together, and taking it apart: the runtime, the rpc server it
hosts, and a supervised task per configured platform. `process.host` runs one of these per served
profile inside the process; tests run it in theirs with a scripted engine and their own adapters.

The route table is the launch profile's (`Routing`): under one gateway for every profile, `main`
kept every profile's routes in the launch home's `state.db`, scoped by the launch home's
`sessions` path, so an upgraded install keeps every chat in its conversation.
"""

import asyncio
import contextlib
import dataclasses
import json
import logging
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.home import account_home
from hermes.core.i18n import Strings

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.adapter import Adapter, JobTrigger, Listener
    from hermes.gateway.api.openai import Api
    from hermes.gateway.bots import Peers
    from hermes.gateway.config import GatewaySettings
    from hermes.gateway.cron_host import Scheduler
    from hermes.gateway.inbound.media import Heard, Transcriber
    from hermes.gateway.process.runtime import Platform, Runtime
    from hermes.gateway.process.supervisor import PlatformState
    from hermes.rpc.host import App, Engine
    from hermes.store.db import Database

log = logging.getLogger("hermes.gateway.run")


@dataclass(slots=True)
class Running:
    runtime: Runtime
    scheduler: Scheduler
    api: Api | None = None
    tasks: list[asyncio.Task[Any]] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Routing:
    """Where routes live: the launch profile's `state.db` (None: this profile's own) and scope."""

    db: Database | None = None
    scope: str | None = None


type Skip = Callable[[str, Any], str | None]
"""(platform, settings) -> why this profile must not start that adapter, or None."""

type Report = Callable[[str, PlatformState], None]
"""(platform, its state and why) -> None, at every change: what `gateway_state.json` lists."""


async def start(home: Home, environ: Mapping[str, str], tree: Mapping[str, Any], user: Mapping[str, Any], *,
                port: int | None = None, engine: Engine | None = None, adapters: Mapping[str, Adapter] | None = None,
                report: Report = lambda _name, _state: None, routing: Routing | None = None,
                skip: Skip = lambda _name, _settings: None, listener: Listener | None = None,
                peers: Peers | None = None, launch: bool = True) -> Running:
    """Build and start. *port*: serve the rpc WebSocket there (None: not at all). *adapters*: use
    these instead of building the configured platforms' (a test's in-process adapters). *listener*:
    where this profile's HTTP-receiving adapters are served (`adapter.Listener`; None: own ports).
    *peers*: the other profiles this process serves, which cron's `bot-chat:<profile>` and
    `room:<id>@<profile>` reach (None: this profile alone)."""
    from hermes.gateway.api.openai import Api, ApiSettings
    from hermes.gateway.bots import LocalGroups, drive, lanes
    from hermes.gateway.cron_host import Scheduler
    from hermes.gateway.process.supervisor import LinkState, PlatformState

    scheduler = Scheduler(home, environ, tree)   # before the adapters: a webhook route may fire its jobs
    down: dict[str, str] = {}
    runtime = await _build(home, environ, tree, user, engine, adapters, routing or Routing(), listener, scheduler,
                           down, launch=launch)
    own = home.profile.name

    def peer(name: str) -> App | None:
        if name == own:
            return runtime.app
        return peers(name) if peers else None

    groups = LocalGroups(home, runtime.app.services.state, peer)
    runtime.app.services.groups = groups
    scheduler.lanes = lanes(home, peer, str(account_home(environ)))
    settings = ApiSettings.parse(tree, environ, profile=home.profile.name)
    running = Running(runtime, scheduler, Api(runtime, settings) if settings is not None else None)
    if port is not None:
        running.tasks.append(asyncio.create_task(_rpc(runtime, home, port, peer if home.profile.is_default else None),
                                                 name="rpc"))
    for name, why in down.items():   # configured, but its adapter could not be built
        report(name, PlatformState(LinkState.FATAL, why))
    labels = Strings.for_profile(home.path, tree, environ)
    for name, served in list(runtime.platforms.items()):
        why = skip(name, served.settings)
        if why is not None:
            del runtime.platforms[name]
            report(name, PlatformState(LinkState.FATAL, why))
            log.error("%s", why)
            continue
        report(name, PlatformState(LinkState.CONNECTING))
        running.tasks.append(asyncio.create_task(_platform(runtime, name, served, environ, labels, report), name=name))
    running.tasks.append(asyncio.create_task(drive(groups, str(account_home(environ))), name="groups"))
    running.tasks.append(asyncio.create_task(runtime.recover(), name="recover"))
    running.tasks.append(asyncio.create_task(scheduler.run(runtime), name="cron"))
    return running


async def stop(running: Running) -> None:
    """Close the adapters, stop running turns (queued ones stay in the ledger for the next
    process), close the stores."""
    runtime = running.runtime
    await runtime.drain(5)         # admitted messages finish their handling; the rest stays in the ledger
    await runtime.bursts.close()   # what they held stays in the ledger for the next process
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
    if runtime.plugins is not None:
        await asyncio.to_thread(runtime.plugins.close)
    runtime.ledger.close()


async def _build(home: Home, environ: Mapping[str, str], tree: Mapping[str, Any], user: Mapping[str, Any],
                 engine: Engine | None, adapters: Mapping[str, Adapter] | None, routing: Routing,
                 listener: Listener | None = None, jobs: JobTrigger | None = None,
                 down: dict[str, str] | None = None, *, launch: bool = True) -> Runtime:
    """The runtime with the platforms ready to connect; *down* gets each configured platform whose
    adapter could not be built, with why."""
    from hermes.gateway import platforms
    from hermes.gateway.config import GatewaySettings, platform_settings, plugin_disabled
    from hermes.gateway.inbound.ledger import Ledger
    from hermes.gateway.inbound.routing import Router
    from hermes.gateway.keys import KeyPolicy
    from hermes.gateway.messaging import Messaging
    from hermes.gateway.process.runtime import Forward, Runtime
    from hermes.rpc.host import start
    from hermes.store.routes import Routes

    settings = GatewaySettings.parse(tree, environ)
    forward = Forward(asyncio.get_running_loop())
    app = await asyncio.to_thread(start, home, engine=engine, observer=forward, platform_of=_platform_of,
                                  recover=False)
    sessions = (home.path / "sessions").resolve()
    scope = routing.scope or str(sessions)
    router = Router(Routes(routing.db or app.services.state, sessions=app.services.state), scope, home.profile.name,
                    KeyPolicy(settings.group_sessions_per_user, settings.thread_sessions_per_user),
                    mirror=Path(scope) / "sessions.json" if settings.write_sessions_json else None)
    runtime = Runtime(home=home, settings=settings, ledger=Ledger.at_home(home.path), router=router, app=app,
                      tree=tree, transcribe=_transcriber(home, environ))
    forward.bind(runtime)
    specs = (*platforms.SPECS, *_plugin_platforms(home, environ, runtime))
    messaging = Messaging(home.path, specs, environ, user, launch=launch)
    app.services.messaging = messaging
    for spec in specs:
        configured = platform_settings(tree, user, environ, spec.name, spec.env, spec.env_prefix,
                                       home_env=spec.home_env, home_default=spec.home_default,
                                       requires=spec.requires)
        if configured is None:
            continue
        if messaging.relay.direct_blocked(spec.name):
            if down is not None:
                down[spec.name] = messaging.relay.direct_notice
            continue
        if (entry := plugin_disabled(tree, spec.name)) is not None:
            log.warning("%s stays off: plugins.disabled lists %s", spec.label, entry)
            continue
        configured = dataclasses.replace(configured, listener=listener, jobs=jobs)
        served = _adapter(home, spec, configured, adapters.get(spec.name) if adapters else None, settings, user)
        if isinstance(served, str):
            if down is not None:
                down[spec.name] = served
        else:
            runtime.platforms[spec.name] = served
    return runtime


def _plugin_platforms(home: Home, environ: Mapping[str, str], runtime: Runtime) -> tuple[Any, ...]:
    """The profile's enabled plugins' platforms (`hermes.plugins`); none, at the cost of one listdir, when the
    profile has no plugin folder. The plugins stay open for the runtime's life."""
    from hermes.gateway import platforms
    from hermes.plugins import Plugins, has_any

    if not has_any(home):
        return ()
    from hermes.plugins.bindings.gateway import platform_specs

    plugins = Plugins.open(home, environ)
    runtime.plugins = plugins
    specs, clashes = platform_specs(plugins, frozenset(platforms.BY_NAME))
    for clash in clashes:
        log.warning("%s", clash)
    return specs


def _transcriber(home: Home, environ: Mapping[str, str]) -> Transcriber:
    """Voice notes through the profile's `stt.*` settings as they are when the note arrives."""

    async def hear(path: Path) -> Heard:
        from hermes.gateway.inbound.media import Heard
        from hermes.tools.media.stt import HomeSpeech, transcribe

        heard = await asyncio.to_thread(lambda: transcribe(path, HomeSpeech.of(home, environ)))
        if heard.success:
            return Heard(text=heard.transcript, empty=not heard.transcript.strip())
        return Heard(empty=True) if heard.no_speech else Heard(error=heard.error or "transcription failed")

    return hear


def _platform_of(source: str) -> str | None:
    """The platform a session from *source* runs as: itself, when the tool layer knows its default
    toolsets (`hermes.tools.toolsets.Table.knows`: every messaging platform `main` has); else the
    server's own."""
    from hermes.tools.toolsets import Table

    return source if Table.load().knows(source) else None


def _adapter(home: Home, spec: Any, configured: Any, given: Adapter | None, settings: GatewaySettings,
             user: Mapping[str, Any]) -> Platform | str:
    """The platform ready to connect, or why it stays down."""
    from hermes.gateway.adapter import Fatal
    from hermes.gateway.delivery import display
    from hermes.gateway.delivery.writes import Lane
    from hermes.gateway.inbound.access import Access
    from hermes.gateway.pairing import PairingStore
    from hermes.gateway.process.runtime import Platform
    from hermes.gateway.process.supervisor import Link

    try:
        adapter = given if given is not None else spec.load()(configured, home)
    except Fatal as fatal:
        log.error("%s stays down: %s", spec.label, fatal)
        return str(fatal)
    except Exception as error:
        log.exception("%s could not be set up", spec.label)
        return f"{spec.label} could not be set up: {type(error).__name__}: {error}"
    store = PairingStore(home.path)
    access = Access.build(configured, spec.env_prefix, approved=lambda user: store.is_approved(spec.name, user),
                          fold=spec.fold_ids, trusted=spec.trusted)
    link = Link()   # the supervisor writes it; the lane reads it to hold a write over an outage
    return Platform(settings=configured, adapter=adapter, lane=Lane(adapter, link=link), link=link, access=access,
                    stranger=_stranger_policy(settings, configured, spec, access), home_env=spec.home_env,
                    label=spec.label, lock=spec.lock, lock_env=spec.lock_env,
                    reactions=spec.reactions if _reactions_on(configured) else None,
                    thread_follows=spec.thread_follows,
                    display=display.resolve(user, spec.name, spec.tier, spec.display))


def _reactions_on(configured: Any) -> bool:
    """`<PREFIX>_REACTIONS` over `reactions` in the platform's block; unset leaves it to the adapter
    (its `caps.reactions` carries its own default, as `main`'s did per platform)."""
    from hermes.core.scalars import parse_bool

    raw = configured.env(f"{configured.name.upper()}_REACTIONS")
    return parse_bool(raw if raw is not None else configured.extra.get("reactions"), default=True)


def _stranger_policy(settings: GatewaySettings, configured: Any, spec: Any, access: Any) -> str:
    """`unauthorized_dm_behavior`: the platform's own value, else the platform's default (email
    ignores strangers unless its own block opts in, as `main`'s adapter did), else a global one that
    is not `pair`, else `ignore` where an allowlist silences pairing (Telegram), else `pair`."""
    from hermes.gateway.config import stranger

    own = stranger(configured.extra.get("unauthorized_dm_behavior"))
    if own:
        return own
    if spec.stranger:
        return spec.stranger
    if settings.stranger and settings.stranger != "pair":
        return settings.stranger
    return "ignore" if spec.allowlist_silences_pairing and access.any_list else "pair"


async def _platform(runtime: Runtime, name: str, served: Platform, environ: Mapping[str, str],
                    labels: Strings, report: Report) -> None:
    from hermes.gateway.process.runtime import command_menu
    from hermes.gateway.process.supervisor import PlatformState, lock_dir, supervise

    def connected(identity: Any) -> None:
        served.identity = identity

    async def sink(inbound: Any) -> None:
        await runtime.receive(name, inbound)

    token = served.settings.secret(served.lock_env) if served.lock_env else served.settings.token
    commands = command_menu(name, runtime.tree, labels)
    failure = await supervise(name, served.adapter, sink, token=token, locks=lock_dir(environ),
                              hidden=served.settings.credentials,
                              commands=commands, connected=connected, lock=served.lock, link=served.link,
                              changed=lambda state, why: report(name, PlatformState(state, why)))
    if failure is not None:
        log.error("%s is not connected: %s", name, failure)
        with contextlib.suppress(Exception):   # a bot refused after connecting (its identity is held) lets go
            await asyncio.wait_for(served.adapter.close(), 5)


async def _rpc(runtime: Runtime, home: Home, port: int, peers: Peers | None) -> None:
    from hermes.rpc.host import record, serve_ws

    token = secrets.token_urlsafe(24)
    await runtime.recovered.wait()   # a client's input must queue behind what the last process left

    def ready(line: str) -> None:
        record(home, json.loads(line)["url"], token)

    try:
        await serve_ws(runtime.app, "127.0.0.1", port, token, ready, peers=peers)
    except OSError as error:
        log.error("the local app server could not listen on port %s: %s", port, error)
