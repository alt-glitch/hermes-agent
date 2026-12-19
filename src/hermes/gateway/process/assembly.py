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
import functools
import json
import logging
import secrets
import sqlite3
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.agent.images import NOT_ANALYZED, side_description
from hermes.core.config import session_reset
from hermes.core.config.store import ConfigStore
from hermes.core.home import account_home
from hermes.core.i18n import Strings
from hermes.core.scalars import parse_bool
from hermes.core.secret import Secret
from hermes.gateway import directory, platforms
from hermes.gateway.adapter import Fatal, ListsChannels, ObservesReactions, VoiceChannels
from hermes.gateway.bots import GatewayDoor, LocalGroups, Waits, drive, lanes, watch
from hermes.gateway.bots.chain import Chains, settings_of
from hermes.gateway.bots.rooms import discussion_limits
from hermes.gateway.config import (
    GatewaySettings,
    PlatformSettings,
    _block,
    chat_cwd,
    platform_settings,
    plugin_disabled,
    stranger,
)
from hermes.gateway.cron_host import Scheduler
from hermes.gateway.delivery import display
from hermes.gateway.delivery.voice import ChatVoice, speech
from hermes.gateway.delivery.writes import Lane
from hermes.gateway.hooks import Hooks
from hermes.gateway.inbound import slash_host, stickers
from hermes.gateway.inbound.access import Access
from hermes.gateway.inbound.first_contact import FirstContacts
from hermes.gateway.inbound.ledger import Ledger
from hermes.gateway.inbound.media import Heard
from hermes.gateway.inbound.routing import Router
from hermes.gateway.keys import KeyPolicy
from hermes.gateway.messaging import Messaging
from hermes.gateway.pairing import PairingStore
from hermes.gateway.process.runtime import Forward, Platform, Runtime, command_menu
from hermes.gateway.process.supervisor import Link, LinkState, PlatformState, lock_dir, supervise
from hermes.gateway.process.updates import Updates
from hermes.gateway.relay_chat import RelayChat
from hermes.gateway.types import ChatRef, Identity, Inbound
from hermes.model import turn_request
from hermes.store.routes import Routes

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.adapter import Adapter, JobTrigger, Listener
    from hermes.gateway.api.openai import Api
    from hermes.gateway.bots import Peers
    from hermes.gateway.inbound.media import Transcriber
    from hermes.gateway.platforms.relay import Relay
    from hermes.gateway.relay_links import RelayLinks
    from hermes.rpc.host import App, Engine
    from hermes.rpc.types import SessionId
    from hermes.store.db import Database

log = logging.getLogger("hermes.gateway.run")


@dataclass(slots=True)
class Running:
    runtime: Runtime
    scheduler: Scheduler
    api: Api | None = None
    tasks: list[asyncio.Task[None]] = field(default_factory=list)
    relay: Relay | None = None

    async def go_idle(self) -> None:
        if self.relay is not None and not self.runtime.app.services.profile_owner.problem():
            await self.relay.go_idle()

    def start_task(self, name: str, work: Coroutine[object, object, None]) -> None:
        """Keep every profile task alive until stop cancels and joins the whole set."""
        self.tasks.append(asyncio.create_task(work, name=name))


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
                peers: Peers | None = None, launch: bool = True, multiplex: bool = False,
                inherited: Mapping[str, str] | None = None) -> Running:
    """Build and start. *port*: serve the rpc WebSocket there (None: not at all). *adapters*: use
    these instead of building the configured platforms' (a test's in-process adapters). *listener*:
    where this profile's HTTP-receiving adapters are served (`adapter.Listener`; None: own ports).
    *peers*: the other profiles this process serves, which cron's `bot-chat:<profile>` and
    `room:<id>@<profile>` reach (None: this profile alone). *inherited*: process environment
    before applying this profile's .env overrides."""
    from hermes.gateway.api.openai import Api, ApiSettings
    from hermes.model.runtimes import left_out_notice

    if note := left_out_notice(tree):
        log.warning("%s", note)
    if (retired := session_reset.retired_policy(tree)) and not session_reset.plugin_enabled(tree):
        log.warning("Profile %s: %s", home.profile.name, session_reset.notice(*retired))   # main run_startup

    scheduler = Scheduler(home, environ, tree)   # before the adapters: a webhook route may fire its jobs
    down: dict[str, str] = {}
    loop, delivered = asyncio.get_running_loop(), asyncio.Event()
    built: list[App] = []

    chains = Chains(settings_of(home.path, environ))

    def door(key: SessionId) -> GatewayDoor:
        """A conversation's door into its teammates' Bot Chats; it exists once this profile's app does."""
        return GatewayDoor(built[0], key, peer, account_home(environ), deliveries, chains)

    def deliveries() -> None:   # a request went out: its wait starts now, not at the next poll
        loop.call_soon_threadsafe(delivered.set)

    runtime = await _build(home, environ, tree, user, engine, adapters, routing or Routing(), listener, scheduler,
                           down, launch=launch, inherited=inherited, bot_door=door)
    built.append(runtime.app)
    own = home.profile.name

    def peer(name: str) -> App | None:
        if name == own:
            return runtime.app
        return peers(name) if peers else None

    groups = LocalGroups(home, runtime.app.services.state, peer, environ, discussion_limits(tree))
    runtime.app.services.groups = groups
    runtime.app.services.bots = Waits(runtime.app, peer, account_home(environ))
    scheduler.lanes = lanes(home, peer, account_home(environ))
    settings = ApiSettings.parse(tree, environ, profile=home.profile.name)
    api = Api(runtime, settings) if settings is not None else None
    runtime.app.services.room_link = api.room_members if api is not None else None   # a room reaches members here
    running = Running(runtime, scheduler, api)
    if port is not None:
        running.start_task("rpc", _rpc(runtime, home, port, peer if home.profile.is_default else None))
    for name, why in down.items():   # configured, but its adapter could not be built
        report(name, PlatformState(LinkState.FATAL, why))
    labels = runtime.labels
    directory_due = asyncio.Event()
    running.start_task("directory", _directory(runtime, directory_due))
    for name, served in list(runtime.platforms.items()):
        why = skip(name, served.settings)
        if why is not None:
            del runtime.platforms[name]
            report(name, PlatformState(LinkState.FATAL, why))
            log.error("%s", why)
            continue
        report(name, PlatformState(LinkState.CONNECTING))
        running.start_task(name, _platform(runtime, name, served, environ, labels, report, directory_due))
    messaging = runtime.app.services.messaging
    if isinstance(messaging, Messaging) and messaging.relay.identities:
        _team(running, messaging.relay, environ, labels, report, multiplex=multiplex)
    running.start_task("groups", drive(groups, str(account_home(environ))))
    running.start_task("bot-deliveries", watch(runtime.app, peer, account_home(environ), delivered))
    running.start_task("recover", runtime.recover())
    runtime.updates = Updates(home.path, runtime.shown, runtime.labels)
    running.start_task("updates", runtime.updates.run())
    running.start_task("cron", scheduler.run(runtime))
    return running


async def stop(running: Running) -> None:
    """Close the adapters, stop running turns (queued ones stay in the ledger for the next
    process), close the stores."""
    try:
        await running.go_idle()
    finally:
        await _close(running)


async def _close(running: Running) -> None:
    runtime = running.runtime
    await runtime.drain(5)         # admitted messages finish their handling; the rest stays in the ledger
    await runtime.bursts.close()   # what they held stays in the ledger for the next process
    adapters = {id(served.adapter): served.adapter for served in runtime.platforms.values()}
    for adapter in adapters.values():
        with contextlib.suppress(Exception):
            await asyncio.wait_for(adapter.close(), 5)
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
                 down: dict[str, str] | None = None, *, launch: bool = True,
                 inherited: Mapping[str, str] | None = None,
                 bot_door: Callable[[SessionId], GatewayDoor] | None = None) -> Runtime:
    """The runtime with the platforms ready to connect; *down* gets each configured platform whose
    adapter could not be built, with why."""
    from hermes.rpc.host import start

    settings = GatewaySettings.parse(tree, environ)
    forward = Forward(asyncio.get_running_loop())
    first_contacts = FirstContacts(home)
    app = await asyncio.to_thread(start, home, engine=engine, observer=forward, platform_of=_platform_of,
                                  recover=False, environ=environ, bot_door=bot_door, first_contact=first_contacts.note,
                                  hold_behind_lost=True)
    first_contacts.bind(app.services.state)
    sessions = (home.path / "sessions").resolve()
    scope = routing.scope or str(sessions)
    router = Router(Routes(routing.db or app.services.state, sessions=app.services.state), scope, home.profile.name,
                    KeyPolicy(settings.group_sessions_per_user, settings.thread_sessions_per_user),
                    mirror=Path(scope) / "sessions.json" if settings.write_sessions_json else None)
    runtime = Runtime(home=home, settings=settings, ledger=Ledger.at_home(home.path), router=router, app=app,
                      labels=Strings.for_profile(home.path, tree, environ),
                      tree=tree, environ=environ, transcribe=_transcriber(home, environ),
                      describe=_describer(home, environ),
                      speaker=partial(speech, home, environ), hooks=await Hooks.load(home.path),
                      cwd=chat_cwd(tree, environ), first_contacts=first_contacts)
    forward.bind(runtime)
    specs = (*platforms.SPECS, *_plugin_platforms(home, environ, runtime))
    messaging = Messaging(home.path, specs, environ, user, launch=launch, inherited=inherited,
                          owner=app.services.profile_owner)
    app.services.messaging = messaging
    voice = ChatVoice.of(home, environ, tree)
    for spec in specs:
        configured = platform_settings(tree, user, environ, spec.name, spec.env, spec.env_prefix,
                                       home_env=spec.home_env, home_default=spec.home_default,
                                       requires=spec.requires, switched_on=spec.switched_on, home=spec.home)
        if configured is None:
            continue
        if messaging.relay.direct_blocked(spec.name):
            if down is not None and spec.name not in messaging.relay.identities:
                down[spec.name] = messaging.relay.direct_notice
            continue
        if (entry := plugin_disabled(tree, spec.name)) is not None:
            log.warning("%s stays off: plugins.disabled lists %s", spec.label, entry)
            continue
        configured = dataclasses.replace(configured, listener=listener, jobs=jobs)
        if spec.name == "msgraph_webhook" and _teams_pipeline(home, user):
            log.warning("%s", platforms.TEAMS_PIPELINE_NOTICE)
            configured = dataclasses.replace(configured, drop_inbound=platforms.TEAMS_PIPELINE_NOTICE)
        served = _adapter(home, spec, configured, adapters.get(spec.name) if adapters else None, settings, user)
        if isinstance(served, str):
            if down is not None:
                down[spec.name] = served
        else:
            served.voice = voice
            if isinstance(served.adapter, VoiceChannels):
                served.adapter.on_idle(partial(_voice_idle, voice))
            if isinstance(served.adapter, ObservesReactions):
                served.adapter.observe_reactions(partial(_reacted, runtime.hooks))
            runtime.platforms[spec.name] = served
    named = {spec.name for spec in specs}
    for slot in platforms.LEFT_OUT:   # main's plugin platforms this version does not ship
        if slot.name not in named and platform_settings(tree, user, environ, slot.name, slot.env,
                                                        slot.env_prefix) is not None:
            log.warning("%s", slot.notice())
            if down is not None:
                down[slot.name] = slot.notice()
    return runtime


async def _voice_idle(voice: ChatVoice, chat: ChatRef) -> bool:
    """Nothing has played in the voice channel bound to *chat* for a while (`main`'s `_voice_timeout_handler`):
    with its spoken replies off the bot stays; otherwise they go off and the bot leaves
    (`_handle_voice_timeout_cleanup`)."""
    if await asyncio.to_thread(voice.mode, chat, explicit=True) == "off":
        return False
    await asyncio.to_thread(voice.set, chat, "off")
    return True


async def _reacted(hooks: Hooks, context: dict[str, Any]) -> None:
    """A reaction the adapter heard, to the profile's hooks (`main`'s `_handle_reaction_event`)."""
    await hooks.emit(str(context.get("event_name") or "reaction:added"), context)


def _teams_pipeline(home: Home, user: Mapping[str, Any]) -> bool:
    """Whether the profile enabled `main`'s Teams meeting pipeline plugin (installed in its plugins folder and
    listed in `plugins.enabled`, not in `plugins.disabled`): its Graph notifications were the pipeline's."""
    section = user.get("plugins")
    if not isinstance(section, Mapping):
        return False
    enabled, disabled = section.get("enabled"), section.get("disabled")
    return (isinstance(enabled, list) and platforms.TEAMS_PIPELINE in enabled
            and not (isinstance(disabled, list) and platforms.TEAMS_PIPELINE in disabled)
            and (home.path / "plugins" / platforms.TEAMS_PIPELINE).is_dir())


def _plugin_platforms(home: Home, environ: Mapping[str, str], runtime: Runtime) -> tuple[Any, ...]:
    """The profile's enabled plugins' platforms (`hermes.plugins`); none, at the cost of one listdir, when the
    profile has no plugin folder. The plugins stay open for the runtime's life."""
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


def _describer(home: Home, environ: Mapping[str, str]) -> stickers.Describer:
    """A picture described by the profile's vision side model, with its settings as they are when it arrives
    (`main`'s stickers through `vision_analyze`); None when it cannot be."""

    def look(path: Path, prompt: str) -> str | None:
        config = ConfigStore(home.path).load(lookup=environ.get)
        seen = side_description(config, environ, home, turn_request(config.data), path, prompt)
        return None if seen == NOT_ANALYZED else seen

    async def describe(path: Path, prompt: str) -> str | None:
        return await asyncio.to_thread(look, path, prompt)

    return describe


def _transcriber(home: Home, environ: Mapping[str, str]) -> Transcriber:
    """Voice notes through the profile's `stt.*` settings as they are when the note arrives."""

    async def hear(path: Path) -> Heard:
        from hermes.tools.media.stt import transcribe

        heard = await asyncio.to_thread(lambda: transcribe(path, speech(home, environ)))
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
                    display=display.resolve(user, spec.name, spec.tier, spec.display, configured.secrets),
                    display_of=functools.partial(_display_of, spec.name, spec.tier, spec.display, configured.secrets))


def _display_of(platform: str, tier: str, overrides: Mapping[str, Any], environ: Mapping[str, str],
                user: Mapping[str, Any]) -> display.Display:
    return display.resolve(user, platform, tier, overrides, environ)


def _reactions_on(configured: Any) -> bool:
    """`<PREFIX>_REACTIONS` over `reactions` in the platform's block; unset leaves it to the adapter
    (its `caps.reactions` carries its own default, as `main`'s did per platform)."""
    raw = configured.env(f"{configured.name.upper()}_REACTIONS")
    return parse_bool(raw if raw is not None else configured.extra.get("reactions"), default=True)


def _stranger_policy(settings: GatewaySettings, configured: Any, spec: Any, access: Any) -> str:
    """`unauthorized_dm_behavior`: the platform's own value, else the platform's default (email
    ignores strangers unless its own block opts in, as `main`'s adapter did), else a global one that
    is not `pair`, else `ignore` where an allowlist silences pairing (Telegram), else `pair`."""
    own = stranger(configured.extra.get("unauthorized_dm_behavior"))
    if own:
        return own
    if spec.stranger:
        return spec.stranger
    if settings.stranger and settings.stranger != "pair":
        return settings.stranger
    return "ignore" if spec.allowlist_silences_pairing and access.any_list else "pair"


def _team(running: Running, links: RelayLinks, environ: Mapping[str, str], labels: Strings, report: Report, *,
          multiplex: bool) -> None:
    """One supervised socket, with a distinct bot, ledger namespace and write lane per platform."""
    from hermes.gateway.platforms.relay import Relay

    runtime, link = running.runtime, Link(shared=True)

    def interrupt(profile: str, platform: str, key: str, chat: str) -> None:
        served = runtime.platforms.get(platform)
        if served is None or served.adapter is not relay or served.identity is None:
            return
        destination = runtime.peer(profile)
        if destination is None:
            return
        session = destination.router.current(key)
        if session is None:
            return
        services = destination.app.services
        running = services.live.running_request(session)
        if running is None:
            return
        turn, request = running
        target = destination.target_of(request)
        if (target and isinstance(target.chat, RelayChat) and destination.for_chat(target.chat) is served
                and destination.ledger.received(request, session, platform, served.identity.id, chat)
                and not services.profile_owner.problem()):
            services.live.interrupt(session, turn)

    relay = Relay(links, runtime.home.profile.name, interrupt=interrupt, multiplex=multiplex)
    running.relay = relay
    for name in links.identities:
        spec = platforms.BY_NAME[name]
        block = _block(runtime.tree, name) or {}
        extra = block.get("extra")
        if isinstance(extra, Mapping):
            block.update(extra)
        settings = PlatformSettings(name, secrets=environ, extra=block)
        # Only the authenticated connector can deliver events on this socket. Its grant
        # authorizes the sender unless a local allowlist narrows that access further.
        access = Access.build(settings, spec.env_prefix, approved=lambda _: False, fold=spec.fold_ids)
        access = dataclasses.replace(access, gateway_allow_all=not access.any_list)
        runtime.platforms[name] = Platform(
            settings, relay, Lane(relay, link=link), access, stranger="ignore", label=spec.label, link=link,
            owns_relay_chat=relay.owns, display=display.resolve(runtime.tree, name, spec.tier, spec.display),
            reactions=spec.reactions)   # main's relay acks wherever the connector lists `react` (caps.reactions)
        report(name, PlatformState(LinkState.CONNECTING))

    def connected(_identity: Identity) -> None:
        for name, bot in links.identities.items():
            runtime.platforms[name].identity = Identity(bot)

    def changed(state: LinkState, reason: str | None) -> None:
        links.transport_state = state.value
        for name in links.identities:
            report(name, PlatformState(state, reason))

    async def sink(event: Inbound) -> None:
        await runtime.receive(event.chat.platform, event)

    async def run() -> None:
        await supervise("relay", relay, sink, token=Secret(links.identity), locks=lock_dir(environ),
                        commands=command_menu("slack", runtime.tree, labels), connected=connected, link=link,
                        changed=changed)

    running.start_task("relay", run())


async def _platform(runtime: Runtime, name: str, served: Platform, environ: Mapping[str, str],
                    labels: Strings, report: Report, directory_due: asyncio.Event) -> None:
    def connected(identity: Any) -> None:
        served.identity = identity
        directory_due.set()

    async def sink(inbound: Any) -> None:
        await runtime.receive(name, inbound)

    token = served.settings.secret(served.lock_env) if served.lock_env else served.settings.token
    commands = command_menu(name, runtime.tree, labels)
    try:   # what a chat's first `/reload skills` compares with (`main` scans as it publishes the menu)
        await asyncio.to_thread(slash_host.offer_skills, runtime, name)
    except (OSError, ValueError) as error:
        log.warning("%s: the skill commands could not be listed: %s", name, error)
    failure = await supervise(name, served.adapter, sink, token=token, locks=lock_dir(environ),
                              hidden=served.settings.credentials,
                              commands=commands, connected=connected, lock=served.lock, link=served.link,
                              changed=lambda state, why: report(name, PlatformState(state, why)))
    if failure is not None:
        log.error("%s is not connected: %s", name, failure)
        with contextlib.suppress(Exception):   # a bot refused after connecting (its identity is held) lets go
            await asyncio.wait_for(served.adapter.close(), 5)


async def _directory(runtime: Runtime, due: asyncio.Event) -> None:
    """`main`'s channel directory (`hermes.gateway.directory`): rebuilt when a platform connects and every five
    minutes, from the chats each connected platform's conversations were with (`Routes.chats`), the person's
    aliases laid over them. A platform that is not connected now is left out, so a retired one's chats are not
    offered as targets (`build_channel_directory`)."""
    while True:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(due.wait(), directory.REFRESH_EVERY)
        due.clear()
        built: dict[str, list[directory.Listed]] = {}
        try:
            for name, served in list(runtime.platforms.items()):
                if served.identity is None or name in directory.NOT_TARGETS:
                    continue
                listed = await _channels(name, served.adapter)
                built[name] = (list(listed) if listed is not None
                               else directory.from_chats(await asyncio.to_thread(runtime.router.routes.chats, name)))
        except sqlite3.Error as error:   # a busy database: the next pass tries again (`main` warns and goes on)
            log.warning("Channel directory: failed to read the sessions: %s", error)
            continue
        await asyncio.to_thread(directory.write, runtime.home.path, built)


async def _channels(name: str, adapter: Adapter) -> Sequence[directory.Listed] | None:
    """The chats *adapter* says it may post to, when it can list them; a failure is logged and the chats seen are
    listed instead (`main` warns and goes on)."""
    if not isinstance(adapter, ListsChannels):
        return None
    try:
        return await adapter.list_channels()
    except (OSError, ValueError) as error:   # the contract: an adapter answers None when it cannot list
        log.warning("Channel directory: failed to build %s: %s", name, error)
        return None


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
