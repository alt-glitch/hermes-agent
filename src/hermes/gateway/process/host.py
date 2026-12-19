"""One gateway process for every profile of a Hermes root, as `main` serves them.

`main` runs exactly one gateway per root, launched from the default profile, and it serves the
default plus every live profile under `<root>/profiles/`, platform or not
(`notes`: `_refs/tmp/gateway/spec/multiplex.md`). Each served profile is a `Scope`: its own home,
secrets (`.env` over the process environment), config, `state.db`, rpc server, adapters, ledger
and pairing store, built with that home as a value, never read from ambient state (GD-16). What
they share: the process, its lock and state file in the launch home, the route table in the
launch home's `state.db` (where `main` kept it), and one API listener, the launch profile's, with
each profile's routes under `/p/<profile>/`.

Left out: a profile whose own config says `gateway.standalone: true` (it may run its own gateway)
and one parked by `hermes -p <name> gateway stop` (a `gateway.parked` file in its home). A profile
whose home another live gateway holds is not served and is listed in `parked_profiles`. The set
follows the root while the process runs: new, deleted, parked and unparked profiles every
`MARKERS` seconds, a changed `config.yaml` or `.env` of a named profile every `RESCAN` seconds
(that profile alone is rebuilt). The launch profile is never rebuilt in place (`main` leaves it out
of this re-scan too); its changed config is read again by a restart. Not built: `main`'s per-adapter
platform reconcile, which applies a served profile's platform changes live, the launch profile's
included (gateway/run_platform_reconcile.py). Two profiles configuring one bot token: the first served keeps it and the other's
adapter is refused with `main`'s message, as `main` does once it multiplexes.
"""

import asyncio
import contextlib
import hashlib
import logging
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.profiles import ownership
from hermes.core.units import seconds
from hermes.gateway.inbound.profile_routes import ProfileRoute
from hermes.gateway.listener import plugin_routes
from hermes.gateway.listener.platform_routes import Ingress, ProfileListener
from hermes.gateway.relay_chat import RelayChat

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.core.proc import Lease
    from hermes.gateway.listener.server import Request, Response, Stream
    from hermes.gateway.process.assembly import Running
    from hermes.gateway.process.runtime import Platform, Runtime
    from hermes.gateway.process.serve import Upgrade
    from hermes.gateway.process.supervisor import PlatformState
    from hermes.gateway.types import Inbound
    from hermes.rpc.host import App

log = logging.getLogger("hermes.gateway.run")

MARKERS = 1.0
RESCAN = 30.0
PARKED = "gateway.parked"
RESTART = "gateway.restart"
SINGLE = "only one profile exists (nothing to multiplex)"
_UNKNOWN = {"error": "Unknown or unconfigured profile", "code": "profile_unknown"}


@dataclass(slots=True)
class Scope:
    name: str
    home: Home
    running: Running
    lease: Lease | None                 # None: the launch profile, whose lock the process holds
    signature: tuple[object, ...]
    restart_seen: float
    states: dict[str, PlatformState] = field(default_factory=dict)


# What a served profile writes into its own config.yaml while it serves (`main`'s one-time hints, latched under
# `onboarding.seen`): a change there is no reason to rebuild the profile, which would stop its running turns
# (`main`'s reconcile skips such writes too, gateway/run_platform_reconcile.py).
_RUNTIME_KEYS = frozenset({"onboarding"})


def signature(home: Home) -> tuple[object, ...]:
    """What the re-scan compares: `config.yaml` as its settings read (without `_RUNTIME_KEYS`), then `.env`'s
    stat. A config.yaml that does not parse is compared by its bytes."""
    try:
        settings = {key: value for key, value in ConfigStore(home.path).user().items() if key not in _RUNTIME_KEYS}
        config: object = hashlib.sha256(repr(sorted(settings.items(), key=lambda item: item[0])).encode()).hexdigest()
    except Unreadable:
        try:
            config = hashlib.sha256((home.path / "config.yaml").read_bytes()).hexdigest()
        except OSError:
            config = None
    try:
        stat = (home.path / ".env").stat()
        env: tuple[int, int] = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        env = (0, -1)
    return (config, *env)


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def standalone(tree: Mapping[str, Any]) -> bool:
    from hermes.core.scalars import parse_bool

    gateway = tree.get("gateway")
    return isinstance(gateway, Mapping) and parse_bool(gateway.get("standalone"), default=False)


class Host:
    """The served profiles of one process; *multiplex* False serves the launch profile alone."""

    def __init__(self, launch: Home, environ: Mapping[str, str], *, multiplex: bool, port: int,
                 publish: Callable[[Host], None], reason: str | None = None,
                 restart: Callable[[str, Any], None] | None = None, upgrade: Upgrade | None = None) -> None:
        self.launch = launch
        self.environ = environ
        self.multiplex = multiplex
        self.port = port
        self.publish = publish
        self.scopes: dict[str, Scope] = {}
        self.parked: dict[str, str] = {}
        self.claimed: dict[tuple[str, str], str] = {}
        self.reason = reason              # why this process serves one profile only (None: it serves all)
        self.restart = restart
        self.upgrade = upgrade            # a served (not launch) profile's config.yaml brought up to date first
        self.mounts = Ingress()           # what adapters mounted on the one listener, by profile
        self.routes: tuple[ProfileRoute, ...] = ()   # the launch profile's `gateway.profile_routes`
        self._watch: asyncio.Task[None] | None = None
        self._notices: asyncio.Task[None] | None = None

    # --- the served set ------------------------------------------------------------------------

    def wanted(self) -> list[str]:
        """The profiles this process should serve now: the launch profile first."""
        from hermes.core import liveness

        if ownership.marker(self.launch):
            return []
        if not self.multiplex:
            return [self.launch.profile.name]
        store = self.launch.store
        names = [self.launch.profile.name]
        for profile in store.profiles():
            home = store.home(profile)
            if (profile.is_default or ownership.marker(home) or (home.path / PARKED).exists()
                    or liveness.changing(home) or self._standalone(home)):
                continue
            names.append(profile.name)
        return names

    def _standalone(self, home: Home) -> bool:
        from hermes.gateway.process.serve import load_config, profile_environ

        tree, _user = load_config(home, profile_environ(home, self.environ), quiet=True)
        return standalone(tree)

    def served(self) -> list[str]:
        launch = self.launch.profile.name
        rest = sorted(n for n in self.scopes if n != launch)
        return [launch, *rest] if launch in self.scopes else rest

    async def start(self) -> None:
        from hermes.core.fs import read_json

        marker = self.launch.path / ".restart_pending.json"
        pending = read_json(marker)
        with contextlib.suppress(OSError):
            marker.unlink()
        await self._serve(self.launch.profile.name, launch=True)
        await self.reconcile(force=True)
        self._watch = asyncio.create_task(self._watcher(), name="profiles")
        if isinstance(pending, dict) and time.time() - float(pending.get("requested_at", 0) or 0) < 1800:
            self._notices = asyncio.create_task(self._back_online(pending), name="restart-notices")

    async def _back_online(self, pending: Mapping[str, Any]) -> None:
        """After a restart: "restarted" to the chat that asked, "online" to each home channel that
        wants restart notices (`main`'s `gateway_restart_notification`, default on)."""
        from hermes.gateway import texts as texts
        from hermes.gateway.types import ChatRef, ChatType, ReplyTarget, ids

        requester = pending.get("requester") if isinstance(pending.get("requester"), Mapping) else None
        for name, scope in list(self.scopes.items()):
            runtime = scope.running.runtime
            for platform, served in runtime.platforms.items():
                for _ in range(300):   # until the adapter has connected (30 s)
                    if served.identity is not None:
                        break
                    await asyncio.sleep(0.1)
                if served.identity is None:
                    continue
                asked = None
                if requester and requester.get("profile") == name and requester.get("platform") == platform:
                    thread = requester.get("thread_id")   # the restart request's file, parsed here
                    asked = ChatRef(platform, ids.chat_id(str(requester["chat_id"])),
                                    ChatType(requester.get("chat_type", "dm")),
                                    thread_id=ids.thread_id(str(thread)) if thread is not None else None)
                    await runtime.say(None, ReplyTarget(asked), texts.RESTARTED)
                home = served.settings.home_channel
                if home is not None and served.settings.restart_notice and (asked is None or
                                                                           asked.chat_id != home.chat_id):
                    await runtime.say(None, ReplyTarget(ChatRef(platform, home.chat_id, ChatType.DM,
                                                                thread_id=home.thread_id)), texts.ONLINE)

    async def notify_stopping(self, *, restart: bool, homes: bool) -> None:
        """Each chat whose turn is running hears that it will be interrupted (and, unless the stop
        was asked for from a chat, each home channel too)."""
        from hermes.gateway import texts as texts
        from hermes.gateway.types import ChatRef, ChatType, ReplyTarget

        text = texts.RESTARTING_NOTICE if restart else texts.SHUTTING_DOWN
        for scope in self.scopes.values():
            if ownership.marker(scope.home):
                continue
            runtime = scope.running.runtime
            told: set[tuple[str, str]] = set()
            for feed in list(runtime.feeds.values()):
                for served in list(feed.turns.values()):
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(runtime.say(None, served.target, text), 5)
                    told.add((served.target.chat.platform, served.target.chat.chat_id))
            if not told or not homes:
                continue
            for platform, served_platform in runtime.platforms.items():
                home = served_platform.settings.home_channel
                if home is None or not served_platform.settings.restart_notice or (platform, home.chat_id) in told:
                    continue
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(runtime.say(None, ReplyTarget(ChatRef(platform, home.chat_id, ChatType.DM,
                                                                                 thread_id=home.thread_id)), text), 5)

    async def reconcile(self, *, force: bool = False) -> None:
        """Bring the served set in line with the root: serve new profiles, drop gone and parked
        ones, rebuild a profile whose config changed (*force*: check every signature now)."""
        wanted = self.wanted()
        if not wanted:
            # The launch profile owns the listener and shared store. Let the process
            # drain all scopes in dependency order and release its outer lease.
            self.publish(self)
            return
        for name in list(self.scopes):
            if name not in wanted:
                await self._unserve(name, why="unserved")
        for name in wanted:
            scope = self.scopes.get(name)
            if scope is None:
                if name not in self.parked or force:
                    await self._serve(name)
            elif name == self.launch.profile.name:
                # It holds the process's lock, the listener and the route table: never rebuilt in place (`main`
                # leaves the active profile out of its profile re-scan). A restart of the process reloads it.
                continue
            elif _mtime(scope.home.path / RESTART) > scope.restart_seen:
                await self._unserve(name, why="restarting")
                await self._serve(name)
            elif force and signature(scope.home) != scope.signature:
                await self._unserve(name, why="re-scanning")
                await self._serve(name)
                log.info("[MULTIPLEX] Re-scanned profile '%s' after config/.env change", name)
        if self.multiplex:
            self.reason = None if len(self.scopes) > 1 else SINGLE
            if len(self.scopes) > 1:
                self._persist_flag()
        self.publish(self)

    async def _watcher(self) -> None:
        last = time.monotonic()
        while True:
            await asyncio.sleep(MARKERS)
            due = time.monotonic() - last >= RESCAN
            if due:
                last = time.monotonic()
            try:
                await self.reconcile(force=due)
            except Exception:
                log.exception("re-scanning the served profiles failed")

    async def _serve(self, name: str, *, launch: bool = False) -> None:
        from hermes.core.home import ProfileId
        from hermes.core.liveness import claim_gateway
        from hermes.core.proc import Lease
        from hermes.gateway.process.assembly import Routing, start
        from hermes.gateway.process.serve import load_config, profile_environ

        home = self.launch if launch else self.launch.store.home(ProfileId.parse(name))
        if ownership.marker(home):
            return
        lease: Lease | None = None
        if not launch:
            held = claim_gateway(home, timeout=seconds(5))
            if held is None:
                return
            if not isinstance(held, Lease):
                pid = held.record.owner.pid if held.record is not None else "?"
                self.parked[name] = f"Gateway runtime already owns profile {home.path} (PID {pid})"
                log.warning("[MULTIPLEX] Profile '%s' still runs its own gateway; stop it before the host can serve "
                            "this profile", name)
                return
            lease = held
            if ownership.marker(home):
                lease.release()
                return
        environ = profile_environ(home, self.environ, served=not launch)
        if not launch and self.upgrade is not None:   # the launch profile's was upgraded by the command line
            await asyncio.to_thread(self.upgrade, home, environ)
        tree, user = load_config(home, environ, quiet=not launch)
        states: dict[str, PlatformState] = {}
        sign, restart_seen = signature(home), _mtime(home.path / RESTART)
        launch_scope = self.scopes.get(self.launch.profile.name)
        routing = Routing() if launch_scope is None else Routing(
            launch_scope.running.runtime.app.services.state, str((self.launch.path / "sessions").resolve()))

        def report(platform: str, state: PlatformState) -> None:
            states[platform] = state
            if name in self.scopes:
                self.publish(self)

        try:
            from hermes.core.home import bind

            with bind(home):   # its tasks (and turn threads, `carry`) log into this profile's own logs/
                running = await start(home, environ, tree, user, port=self.port if launch else 0, report=report,
                                      routing=routing, skip=self._duplicate(name),
                                      listener=ProfileListener(self.mounts, name, shared=not launch),
                                      peers=self._peer, launch=launch, multiplex=self.multiplex, inherited=self.environ)
                from hermes.gateway.process.maintenance import serve as serve_maintenance

                running.start_task("maintenance", serve_maintenance(running.runtime, environ))
                from hermes.gateway.process.kanban import notify

                owner = name == self.launch.profile.name
                running.start_task("kanban-notify", notify(running.runtime, environ, legacy=owner))
                if owner:
                    from hermes.kanban.runner import serve as serve_kanban
                    from hermes.plugins.providers import ask

                    running.start_task("kanban", serve_kanban(home, environ, ask=ask))
            if self.restart is not None:
                hook = self.restart
                running.runtime.restart = lambda chat: hook(name, chat)
            if launch:
                from hermes.gateway.inbound import profile_routes

                self.routes = profile_routes.of_config(tree)
            if self.multiplex:
                running.runtime.dispatch = self._dispatcher(name)
                running.runtime.lend = self._lender(name)
                running.runtime.peer_runtime = self._runtime
        except Exception:
            if lease is not None:
                lease.release()
            if launch:
                raise
            self.parked[name] = "its session store could not be opened"
            log.exception("[MULTIPLEX] Profile '%s' could not be served", name)
            return
        self.parked.pop(name, None)
        self.scopes[name] = Scope(name, home, running, lease, sign, restart_seen, states)
        if not launch:
            log.info("[MULTIPLEX] Now serving profile '%s' (%d adapter(s))", name, len(running.runtime.platforms))

    def _active(self, name: str) -> Scope | None:
        """A marker can arrive between scans. Stop admitting work before the next reconciliation."""
        scope = self.scopes.get(name)
        if scope is None or ownership.marker(self.launch):
            return None
        if name != self.launch.profile.name and ownership.marker(scope.home):
            return None
        return scope

    def _runtime(self, name: str) -> Runtime | None:
        scope = self._active(name)
        return scope.running.runtime if scope is not None else None

    def _peer(self, name: str) -> App | None:
        """A served profile's rpc app (cron's `bot-chat:<profile>`, `room:<id>@<profile>` reach it)."""
        scope = self._active(name)
        return scope.running.runtime.app if scope is not None else None

    def _dispatcher(self, name: str) -> Callable[[str, Inbound], Runtime | None]:
        """Which served runtime runs a message *name*'s bot received (`gateway.profile_routes`)."""
        from hermes.gateway.inbound.profile_routes import Refused, decide

        def dispatch(_platform: str, inbound: Inbound) -> Runtime | None:
            own = self._active(name)
            if own is None:
                return None
            decided = decide(self.routes, inbound.chat, inbound.sender, name, self.scopes)
            if isinstance(decided, Refused):
                log.warning("Rejecting profile route %r: target profile %r is not served", decided.route.name,
                            decided.route.profile)
                return None
            chat = inbound.chat
            if isinstance(chat, RelayChat) and chat.relay_profile and decided.route is None:
                return self._runtime(chat.relay_profile)
            return self._runtime(decided.profile)
        return dispatch

    def _lender(self, name: str) -> Callable[[str], Platform | None]:
        """The bot a route lends profile *name* on a platform where it has none of its own: the
        receiving bot of the first route that sends that platform's chats to *name*."""
        def lend(platform: str) -> Platform | None:
            for route in self.routes:
                if route.enabled and route.profile == name and route.platform == platform:
                    owner = self._active(route.bot_profile or self.launch.profile.name)
                    served = owner.running.runtime.platforms.get(platform) if owner is not None else None
                    if served is not None:
                        return served
            return None
        return lend

    def _duplicate(self, name: str) -> Callable[[str, Any], str | None]:
        def skip(platform: str, settings: Any) -> str | None:
            from hermes.gateway.platforms import BY_NAME

            spec = BY_NAME.get(platform)
            if spec is not None and spec.lock != "token":   # named by its identity: the token lock settles it
                return None
            token = settings.secret(spec.lock_env) if spec is not None and spec.lock_env else settings.token
            if not token:
                return None
            key = (platform, hashlib.sha256(token.reveal().encode()).hexdigest())
            owner = self.claimed.setdefault(key, name)
            if owner == name:
                return None
            return (f"Profile '{owner}' and '{name}' both configure {platform} with the same credential — refusing "
                    f"to start the duplicate (one credential cannot be consumed twice). Give each profile its own "
                    f"{platform} credential.")
        return skip

    async def _unserve(self, name: str, *, why: str) -> None:
        from hermes.gateway.process.assembly import stop

        scope = self.scopes.pop(name, None)
        if scope is None:
            return
        await stop(scope.running)
        await asyncio.to_thread(scope.running.runtime.app.services.live.join, 5)
        self.claimed = {key: owner for key, owner in self.claimed.items() if owner != name}
        if scope.lease is not None:
            scope.lease.release()
        log.info("[MULTIPLEX] Profile '%s' %s", name, why)

    def _persist_flag(self) -> None:
        """`main` writes `gateway.multiplex_profiles: true` into the default profile's config once it
        serves several profiles; later boots read it as the explicit choice."""
        from hermes.core.config.store import ConfigStore

        if ownership.marker(self.launch):
            return
        store = ConfigStore(self.launch.path)
        with contextlib.suppress(Exception):
            if store.user().get("gateway", {}).get("multiplex_profiles") is not True:
                store.set(("gateway", "multiplex_profiles"), True)

    async def stop(self) -> None:
        if self._notices is not None:
            self._notices.cancel()
        if self._watch is not None:
            self._watch.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._watch
        launch = self.scopes.get(self.launch.profile.name)
        try:
            if launch is not None:
                await launch.running.go_idle()
        finally:
            for name in [n for n in self.scopes if n != self.launch.profile.name]:
                await self._unserve(name, why="stopped")
            await self._unserve(self.launch.profile.name, why="stopped")

    # --- what the process reports and serves -----------------------------------------------------

    def platform_states(self) -> dict[str, PlatformState]:
        """Every served platform's state, a named profile's as `<profile>:<platform>`."""
        launch = self.launch.profile.name
        states: dict[str, PlatformState] = {}
        for name, scope in self.scopes.items():
            for platform, state in scope.states.items():
                states[platform if name == launch else f"{name}:{platform}"] = state
        return states

    def cron_states(self) -> dict[str, str]:
        """Each served profile's scheduler: `running`, `stopped`, or `failed: <why>`."""
        states: dict[str, str] = {}
        for name in self.served():
            scheduler = self.scopes[name].running.scheduler
            states[name] = (f"failed: {scheduler.error}" if scheduler.error else scheduler.state.value)
        return states

    def runtimes(self) -> list[Any]:
        return [scope.running.runtime for scope in self.scopes.values()]

    def work(self) -> list[str]:
        """What a restart when idle waits for, in every served profile (another profile's named so)."""
        launch = self.launch.profile.name
        return [unit if name == launch else f"{name}:{unit}"
                for name, scope in self.scopes.items()
                for unit in (*scope.running.runtime.work(), *scope.running.scheduler.work())]

    def close_cron(self) -> None:
        """Before the restart's verdict: no served profile claims a cron run any more, and every run
        claimed before is in `work` (blocks while a pass claims: call it off the loop)."""
        for scope in list(self.scopes.values()):
            scope.running.scheduler.close()

    def close_admission(self) -> None:
        """The restart's idle verdict: what arrives from now on waits for the next process."""
        for runtime in self.runtimes():
            runtime.closing = True

    async def api(self, request: Request) -> Response | Stream:
        """The one listener: `/p/<profile>/...` is that profile's, the rest the launch's. What a
        profile's adapters mounted (`listener.platform_routes`) answers first; then the API routes."""
        from hermes.gateway.api.openai import _AUTH_FAILED, _json

        name, path = self.launch.profile.name, request.path
        if request.path.startswith("/p/"):
            name = request.path.split("/", 3)[2]
            path = "/" + request.path.split("/", 3)[3] if request.path.count("/") >= 3 else "/"
        if path.startswith(plugin_routes.PREFIX):
            prefixed = name if request.path.startswith("/p/") else None
            settings = self.api_settings()
            shared = (settings.key if settings is not None else "", plugin_routes.session_token(self.environ))
            return await plugin_routes.answer(request, path, prefixed, self.launch.profile.name, shared,
                                              self._plugin_target)
        if self._active(name) is None:
            return _json(404, _UNKNOWN)
        mounted = await self.mounts.handle(name, request, path)
        if mounted is not None:
            return mounted
        if path.startswith("/api/platforms/") and path.endswith("/events") and request.method == "POST":
            # An adapter's push endpoint (`main` api_server.py:1458): not the API key's; a platform that
            # is not connected (nothing mounted) is unavailable, a malformed name is refused.
            platform = path.removeprefix("/api/platforms/").removesuffix("/events").strip().lower().replace("-", "_")
            bad = not re.fullmatch(r"[a-z0-9_]+", platform)
            message, status, code = (("Invalid platform name", 400, "invalid_platform") if bad else
                                     ("Platform adapter is not connected", 503, "platform_unavailable"))
            return _json(status, {"error": {"message": message, "type": "invalid_request_error", "param": None,
                                            "code": code}})
        scope = self.scopes.get(name)
        api = scope.running.api if scope is not None else None
        if api is None:
            if request.path.rstrip("/").endswith("/health"):
                return _json(200, {"status": "ok", "platform": "hermes-agent"})
            return _json(401, _AUTH_FAILED)
        return await api.handle(request)

    def _plugin_target(self, name: str) -> plugin_routes.Target | None:
        """A served profile's plugin routes (`[[http]]`) and its own API key, for `/api/plugins/...`."""
        scope = self._active(name)
        if scope is None:
            return None
        api = scope.running.api
        return plugin_routes.Target(api.settings.key if api is not None else "", scope.running.runtime.plugins)

    def http_plugins(self) -> list[str]:
        """`<plugin>` (the launch profile's) or `<profile>/<plugin>` of each enabled plugin with `[[http]]` rows."""
        launch, owners = self.launch.profile.name, []
        for name in self.served():
            plugins = self.scopes[name].running.runtime.plugins
            if plugins is not None:
                owners += [entry.id if name == launch else f"{name}/{entry.id}" for entry in plugins.enabled
                           if entry.manifest is not None and entry.manifest.http]
        return owners

    def api_settings(self) -> Any:
        """Where the one listener binds: the launch profile's API settings, else the first served
        profile's that has a key (None: no profile has the API on)."""
        apis = [scope.running.api for scope in (self.scopes.get(n) for n in self.served()) if scope is not None]
        return next((api.settings for api in apis if api is not None), None)

    def ingress(self, port: int) -> list[tuple[str, str]]:
        """(profile, URL) of each other profile's API routes on the shared listener."""
        settings = self.api_settings()
        host = settings.host if settings is not None else "127.0.0.1"
        return [(name, f"http://{host}:{port}/p/{name}/v1") for name in self.served()
                if name != self.launch.profile.name and self.scopes[name].running.api is not None]
