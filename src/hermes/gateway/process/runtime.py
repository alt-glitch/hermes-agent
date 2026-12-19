"""The gateway's runtime for one profile: adapters in, the rpc registry in the middle, feeds out.

An inbound message, in order: the access decision; the durable ledger (a known message id ends
here, GD-04); a command, handled here, or text, sent to the session's live registry as a request
like any client's (queue, steer or interrupt while a turn runs, `hermes.rpc.live.sessions`). The reply
comes back through the session's `Feed`, which serves the turns whose request came from a chat.

Profile scope is a value: the runtime gets its `Home`, its settings and its secrets when built and
reads nothing ambient (GD-16).
"""

import asyncio
import contextlib
import logging
import os
import sqlite3
import time
from collections.abc import Callable, Coroutine, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from hermes.core.config import layers
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.estop import Estop, paused_reply
from hermes.core.ids import InvalidId
from hermes.gateway import platforms
from hermes.gateway import texts as texts
from hermes.gateway.adapter import Command
from hermes.gateway.config import GatewaySettings, PlatformSettings
from hermes.gateway.delivery import footer as footers
from hermes.gateway.delivery.display import Display
from hermes.gateway.delivery.feed import Feed, Resolved, Retarget, Say
from hermes.gateway.delivery.voice import ChatVoice
from hermes.gateway.delivery.writes import Lane, Reply
from hermes.gateway.hooks import Hooks
from hermes.gateway.inbound import answers
from hermes.gateway.inbound.access import Access, Verdict
from hermes.gateway.inbound.answers import Answered
from hermes.gateway.inbound.burst import Burst, Bursts
from hermes.gateway.inbound.chat_commands import Commands, is_command
from hermes.gateway.inbound.first_contact import FirstContacts
from hermes.gateway.inbound.ledger import Ledger
from hermes.gateway.inbound.media import Transcriber
from hermes.gateway.inbound.routing import Route, Router, live_session
from hermes.gateway.inbound.stickers import Describer
from hermes.gateway.keys import address
from hermes.gateway.process.supervisor import Link, LinkState
from hermes.gateway.process.updates import Updates
from hermes.gateway.relay_chat import RelayChat, Unserved
from hermes.gateway.slash_access import identities, policy
from hermes.gateway.types import (
    Buttons,
    ChatRef,
    Decision,
    Identity,
    Inbound,
    MediaKind,
    PlatformMessageId,
    ReplyTarget,
    Resolution,
    Sender,
)
from hermes.rpc import events as ev
from hermes.rpc.methods import NewSession, Receipt, Send
from hermes.rpc.types import (
    ApprovalAnswer,
    ApprovalDecision,
    ApprovalPrompt,
    AttachmentId,
    BusyMode,
    ClarifyAnswer,
    ClarifyPrompt,
    PromptId,
    RequestId,
    SessionId,
)
from hermes.slash import registry
from hermes.store.db import StoreError
from hermes.store.delegations import DelegationLedger

if TYPE_CHECKING:
    from hermes.agent import Session
    from hermes.core.home import Home
    from hermes.core.i18n import Strings
    from hermes.gateway.adapter import Adapter
    from hermes.plugins import Plugins
    from hermes.rpc.host import App
    from hermes.tools.media.stt import HomeSpeech

log = logging.getLogger("hermes.gateway")
# Set while a known bot's message is handled: the gateway's own words are not sent to it (`_process`).
_TO_BOT: ContextVar[bool] = ContextVar("gateway_message_from_bot", default=False)

ACK_EVERY = 30.0


def command_menu(platform: str, config: Mapping[str, object], labels: Strings) -> tuple[Command, ...]:
    """Canonical commands for menus. Slack uses this list to recognize typed names in threads
    and after `/hermes`, including aliases and old names that should return a rename notice."""
    commands = registry()
    rows = []
    for entry in commands.gateway(config):
        description = entry.describe(labels)
        for name in entry.names if platform == "slack" else (entry.name,):
            rows.append(Command(name, description))
    if platform == "slack":
        rows.extend(Command(old, f"Use /{new}") for old, new in commands.retired.items())
    return tuple(rows)


@dataclass(slots=True)
class Platform:
    """One served platform: its adapter, settings, access policy and write lane."""

    settings: PlatformSettings
    adapter: Adapter
    lane: Lane
    access: Access
    stranger: str = "pair"      # what an unknown DM gets: pair | decline | ignore
    identity: Identity | None = None
    owns_relay_chat: Callable[[RelayChat], bool] | None = None
    home_env: str | None = None
    label: str = ""
    display: Display = field(default_factory=Display)
    # how this platform's display settings read a config tree (`display.resolve` with its own rows), so a saved
    # change (chat `/verbose`) applies to the next message without a restart; None: `display` stays as built
    display_of: Callable[[Mapping[str, Any]], Display] | None = None
    lock: str = "token"          # what names the bot for the one-holder lock (`PlatformSpec.lock`)
    lock_env: str | None = None
    reactions: tuple[str, str, str] | None = None   # (working, done, failed), when this platform shows them
    thread_follows: bool = False   # an unaddressed reply in a thread with a conversation is addressed
    voice: ChatVoice | None = None
    link: Link = field(default_factory=Link)   # the connection as the supervisor knows it


@dataclass(slots=True)
class Pending:
    """What the first turn of a new conversation still owes its row (the peer columns)."""

    key: str
    chat: ChatRef
    sender: Sender
    message_id: PlatformMessageId


class Forward:
    """The rpc observer, made before the runtime it feeds exists: the registry recovers queued
    turns while it is built, and their events wait here, in order, until `bind`."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self.runtime: Runtime | None = None
        self.early: list[tuple[SessionId, ev.Event]] = []

    def __call__(self, key: SessionId | None, seq: int, event: ev.Event) -> None:
        """Called under the stream's lock on the emitting thread: hand over, never block."""
        if key is not None:
            self.loop.call_soon_threadsafe(self._push, key, event)

    def _push(self, session: SessionId, event: ev.Event) -> None:
        if self.runtime is None:
            self.early.append((session, event))
        else:
            self.runtime.feed(session).push(event)

    def bind(self, runtime: Runtime) -> None:
        self.runtime = runtime
        early, self.early = self.early, []
        for session, event in early:
            runtime.feed(session).push(event)
        live = runtime.app.services.live
        elsewhere = live.held

        def held(key: SessionId, request: RequestId, notice: str) -> None:   # on the finishing turn's thread
            self.loop.call_soon_threadsafe(self._held, key, request, notice, elsewhere)

        live.held = held

    def _held(self, key: SessionId, request: RequestId, notice: str,
              elsewhere: Callable[[SessionId, RequestId, str], None] | None) -> None:
        """A chat's queued message `hermes pause` held when its turn came: answered in that chat, after the
        answer it waited for (the feed's order), and never replayed; another client's is told as before."""
        runtime = self.runtime
        target = runtime.target_of(request) if runtime is not None else None
        if runtime is None or target is None:
            if elsewhere is not None:
                elsewhere(key, request, notice)
            return
        runtime.ledger.bind([request], key, None)
        runtime.feed(key).push(Say(target, notice))


QUOTE_CHARS = 60


def _quote(words: str | None) -> str:
    """A message's words as a short quote: one line, cut at `QUOTE_CHARS`."""
    line = " ".join((words or "").split())
    return line if len(line) <= QUOTE_CHARS else line[:QUOTE_CHARS - 1].rstrip() + "…"


@dataclass(slots=True)
class Runtime:
    home: Home
    settings: GatewaySettings
    ledger: Ledger
    router: Router
    app: App
    labels: Strings
    platforms: dict[str, Platform] = field(default_factory=dict)
    feeds: dict[str, Feed] = field(default_factory=dict)
    targets: dict[str, ReplyTarget] = field(default_factory=dict)
    sources: dict[str, PlatformMessageId] = field(default_factory=dict)   # request -> the platform message
    chains: dict[tuple[str, str, str | None], asyncio.Task[None]] = field(default_factory=dict)   # per chat
    pending: dict[str, Pending] = field(default_factory=dict)
    acked: dict[str, float] = field(default_factory=dict)
    order: dict[str, asyncio.Lock] = field(default_factory=dict)
    transcribe: Transcriber | None = None
    describe: Describer | None = None   # the vision side model, for Telegram's stickers
    speaker: Callable[[], HomeSpeech] | None = None
    tree: Mapping[str, Any] = field(default_factory=dict)
    environ: Mapping[str, str] = field(default_factory=dict)   # the launch environment with the profile's .env
    restart: Callable[[ChatRef], None] | None = None
    recovered: asyncio.Event = field(default_factory=asyncio.Event)
    plugins: Plugins | None = None     # the profile's plugins, when it has any; closed with the runtime
    cwd: str | None = None             # where a new conversation runs (`config.chat_cwd`; None: the engine's)
    hooks: Hooks = field(default_factory=Hooks)   # the profile's `<home>/hooks` (`gateway.hooks`)
    first_contacts: FirstContacts | None = None   # who gets `main`'s first-contact note (the server asks it)
    updates: Updates | None = None     # the chat `/update` this profile runs and follows (`process.updates`)
    # `gateway.profile_routes` (set by `process.host`): which served runtime runs a message this one's bot got
    # (None: refused, dropped), and the bot another profile lends this one where it has none of its own.
    dispatch: Callable[[str, Inbound], Runtime | None] | None = None
    lend: Callable[[str], Platform | None] | None = None
    peer_runtime: Callable[[str], Runtime | None] | None = None
    # A restart found the gateway idle (`process.serve`): a message from now on stays in the ledger and
    # the next process sends it (`replay`), so no turn starts only to be stopped by the restart.
    closing: bool = False
    _config: tuple[tuple[int, int] | None, Mapping[str, Any] | None] = (None, None)   # config.yaml's stamp, tree
    bursts: Bursts = field(init=False)
    commands: Commands = field(init=False)

    def __post_init__(self) -> None:
        self.bursts = Bursts(self._flush)
        self.commands = Commands(self)

    def request_restart(self, chat: ChatRef) -> None:
        """`/restart`: the process restarts (exit 75) and tells *chat* when it is back."""
        if self.restart is not None:
            self.restart(chat)

    def feed(self, session: SessionId) -> Feed:
        feed = self.feeds.get(session)
        if feed is None:
            feed = self.feeds[session] = Feed(self, session, self.settings.streaming)
            feed.start()
        return feed

    def listen(self, session: SessionId, listener: Callable[[ev.Event], None]) -> Callable[[], None]:
        """Hear every event of *session*, in order, on the loop (the API server's requests)."""
        feed = self.feed(session)
        feed.listeners.append(listener)
        return lambda: feed.listeners.remove(listener) if listener in feed.listeners else None

    # --- what feeds ask ----------------------------------------------------------------------

    def target_of(self, request: str) -> ReplyTarget | None:
        target = self.targets.get(request)
        if target is not None:
            return target
        saved = self.ledger.target(request)
        if saved is None:
            return None
        served = self.for_chat(saved.chat)
        # An old unbound address cannot establish a connector grant, even if a
        # direct bot and a connector reuse a platform, account and chat id.
        if served is None or (served.owns_relay_chat is not None) != isinstance(saved.chat, RelayChat):
            return None
        return saved

    def source_of(self, request: str) -> PlatformMessageId | None:
        """The platform message *request* came from (where processing reactions go)."""
        return self.sources.get(request) or self.ledger.source(request)

    def served(self, platform: str) -> Platform | None:
        """The bot that writes to *platform*'s chats for this profile: its own, else the one a
        `profile_routes` entry lends it (the bot that received the routed chat, `main`'s
        `_routed_primary_adapter`)."""
        own = self.platforms.get(platform)
        if own is not None or self.lend is None:
            return own
        return self.lend(platform)

    def peer(self, name: str) -> Runtime | None:
        if self.peer_runtime is not None:
            return self.peer_runtime(name)
        return self if name == self.home.profile.name else None

    def for_chat(self, chat: ChatRef) -> Platform | None:
        """Never let a connector reply fall through to a profile's own platform credentials."""
        if not isinstance(chat, RelayChat):
            return self.served(chat.platform)
        owner = self.peer(chat.relay_owner)
        if owner is None or self.app.services.profile_owner.problem() or owner.app.services.profile_owner.problem():
            return None
        served = owner.platforms.get(chat.platform)
        if served is not None and served.owns_relay_chat is not None and served.owns_relay_chat(chat):
            return served
        return None

    def reactions(self, chat: ChatRef) -> tuple[str, str, str] | None:
        served = self.for_chat(chat)
        return served.reactions if served is not None and served.adapter.caps.reactions else None

    def lane(self, chat: ChatRef) -> Lane | None:
        served = self.for_chat(chat)
        return served.lane if served is not None else None

    def display(self, chat: ChatRef) -> Display:
        """The chat platform's display settings as config.yaml says them now: `main` reads them per message, so a
        chat's `/verbose` (saved to `display.platforms.<platform>.tool_progress`) takes effect on the next one."""
        served = self.for_chat(chat)
        if served is None:
            return Display()
        user = self._user_config()
        return served.display_of(user) if served.display_of is not None and user is not None else served.display

    def footer(self, chat: ChatRef) -> footers.Footer:
        """The chat platform's runtime footer settings as config.yaml says them now (a saved `/footer` applies to
        the next reply)."""
        return footers.settings(self._user_config(), chat.platform)

    @staticmethod
    def caption_chars(platform: str) -> int | None:
        """How long a picture's caption can be on *platform* (`main`'s `media_caption_limit`); None when its
        pictures take no caption the footer may ride."""
        spec = platforms.BY_NAME.get(platform)
        return spec.caption_chars if spec is not None else None

    def _user_config(self) -> Mapping[str, Any] | None:
        """The profile's own config tree, read again only when config.yaml changed (its mtime and size); None
        when it has never been read here and cannot be (the platforms keep the display they were built with)."""
        path = self.home.path / "config.yaml"
        try:
            info = path.stat()
            stamp: tuple[int, int] | None = (info.st_mtime_ns, info.st_size)
        except OSError:
            stamp = None
        seen, user = self._config
        if stamp == seen and (user is not None or stamp is None):
            return user
        try:
            user = ConfigStore(self.home.path).load(lookup=self.environ.get).user
        except (Unreadable, OSError) as error:
            log.warning("%s: %s (display settings unchanged)", path, error)
            return user
        self._config = (stamp, user)
        return user

    def typing_on(self, chat: ChatRef) -> bool:
        served = self.for_chat(chat)
        return served is not None and served.settings.typing

    def turn_started(self, session: SessionId, request: str) -> tuple[bool, Sender | None]:
        """A turn began: its input needs no resending, and a new conversation's row now exists, so
        stamp its peer columns."""
        origin = self.ledger.started(request)
        pending = self.pending.pop(session, None)
        if pending is not None:
            try:
                self.router.stamp(session, pending.key, pending.chat, pending.sender, pending.message_id)
            except (OSError, ValueError, sqlite3.Error, StoreError):
                log.exception("could not record the chat of session %s", session)
        return origin

    def requester(self, session: str, prompt: PromptId, sender: Sender | None) -> Sender | None:
        """A shared turn has no implicit approver when another author contributed to it."""
        added = self.app.services.live.prompt_contributors(live_session(session), prompt)
        if added is None:
            return None
        for request in added:
            if not identities(sender) & identities(self.ledger.contributor(session, request)):
                return None
        return sender

    # --- inbound ------------------------------------------------------------------------------

    async def receive(self, platform: str, inbound: Inbound) -> None:
        """The sink every adapter hands its messages to. Returns once the message is durably
        admitted (or dropped), before anything slow (media, speech-to-text, the reply): a platform
        that redelivers what it does not see acknowledged quickly (Slack: 3 s) sees it at once. The
        rest runs in the order the chat's messages were admitted (`_later`)."""
        served = self.platforms.get(platform)
        if served is None or served.identity is None:
            return
        if served.access.decide(inbound.chat, inbound.sender) is Verdict.DENY:
            log.warning("%s: unauthorized message from %s in %s dropped", platform, inbound.sender.id,
                        inbound.chat.chat_id)
            if inbound.chat.is_dm and not inbound.sender.is_bot and inbound.sender.id:
                self._later(inbound.chat, self._stranger(served, inbound))
            return
        runtime = self.dispatch(platform, inbound) if self.dispatch is not None else self
        if isinstance(inbound.chat, RelayChat) and (runtime is None or runtime.for_chat(inbound.chat) is not served):
            raise Unserved
        if runtime is not None:   # who may talk is the receiving bot's to say; where it runs, the route's
            await runtime.admit(platform, served, inbound)

    async def admit(self, platform: str, served: Platform, inbound: Inbound) -> None:
        """An authorized message, in the profile that runs it (*served*: the bot that received it)."""
        assert served.identity is not None
        if not inbound.addressed and not inbound.chat.is_dm and not (
                served.thread_follows and inbound.chat.thread_id and self.router.exists(inbound.chat, inbound.sender)):
            return   # a reply in a thread the agent already talks in counts as addressed (Slack, `main` A:4178)
        reply_to = inbound.message_id if served.settings.reply_to_mode != "off" else None
        target = ReplyTarget(inbound.chat, reply_to)
        text = inbound.text.strip()
        command = is_command(text, served.adapter.caps.command_prefix) and not served.access.trusted
        request = self.ledger.admit(platform, served.identity.id, inbound, target, keep=not command)
        if request is None:
            log.info("%s: message %s in %s was already admitted; dropped", platform, inbound.message_id,
                     inbound.chat.chat_id)
            return
        self.targets[request] = target
        self.sources[request] = inbound.message_id
        self._later(inbound.chat, self._process(served, inbound, target, request, text, command))

    def wake(self, served: Platform, inbound: Inbound) -> None:
        """Queue an authorized event in the subscribed chat. It cannot answer prompts or issue chat commands."""
        if served.identity is None:
            raise RuntimeError("subscription adapter is unavailable")
        target = ReplyTarget(inbound.chat)
        request = self.ledger.admit(inbound.chat.platform, served.identity.id, inbound, target, keep=True)
        if request is None:
            return
        self.targets[request] = target

        async def enqueue() -> None:
            route = self.router.route(inbound.chat, inbound.sender, None)
            await self.bursts.release(route.session)
            await self._send(route, inbound, target, [request], inbound.text, "queue", pausable=False)

        self._later(inbound.chat, enqueue())

    def _later(self, chat: ChatRef, work: Coroutine[Any, Any, None]) -> None:
        """Run *work* after everything already admitted from *chat*, on the loop."""
        key = (chat.platform, chat.chat_id, chat.thread_id)
        previous = self.chains.get(key)

        async def run() -> None:
            if previous is not None:
                await asyncio.gather(previous, return_exceptions=True)
            try:
                await work
            except Exception:
                log.exception("%s: handling a message from %s failed", chat.platform, chat.chat_id)

        task = asyncio.get_running_loop().create_task(run(), name=f"inbound-{chat.platform}")
        self.chains[key] = task
        task.add_done_callback(lambda done: self.chains.pop(key, None) if self.chains.get(key) is done else None)

    def work(self) -> list[str]:
        """What a restart when idle waits for here, by kind and id only (`main` names no user content):
        each conversation with a turn running or input queued, and messages still being handled."""
        units = [f"turn(session={key})" for key in self.app.services.live.working()]
        if self.chains or self.bursts.held:
            units.append(f"inbound(chats={len(self.chains)})")
        # A background delegation this process runs: a restart would cut its child off mid-run (`main`'s
        # `delegation_units`, proofs' formal/gateway_restart). Its result then wakes the parent as a turn of its own.
        pid = os.getpid()
        units += [f"delegation(id={row.delegation_id}, session={row.origin_session})"
                  for row in DelegationLedger(self.app.services.state).running() if row.owner_pid == pid]
        return units

    async def drain(self, timeout: float) -> None:
        """Let admitted messages finish their handling (a stop); what is left is in the ledger."""
        pending = list(self.chains.values())
        if pending:
            await asyncio.wait(pending, timeout=timeout)
        for task in pending:
            task.cancel()

    async def _accept_route(self, route: Route, requests: list[str], target: ReplyTarget) -> bool:
        """Refuse an unusable legacy route before live lookup. Keep its original record for repair."""
        try:
            live_session(route.session)
        except InvalidId:
            self.ledger.bind(requests, route.session, None)
            await self.say(None, target, texts.INVALID_SESSION)
            return False
        return True

    async def _process(self, served: Platform, inbound: Inbound, target: ReplyTarget, request: str, text: str,
                       command: bool) -> None:
        """Handle one admitted message. Nothing the gateway writes on its own reaches a known bot (`main`
        bot_peer_notices, #137027: a bot peer reads each message as a new turn, so a busy ack, a refusal or a
        pause notice sent to it starts a turn there whose reply starts one here); the model's reply is all it gets.
        A command it sends is answered, as `main`'s command handlers ask no such rule."""
        token = _TO_BOT.set(inbound.sender.is_bot and not command)
        try:
            await self._processing(served, inbound, target, request, text, command)
        finally:
            _TO_BOT.reset(token)

    async def _processing(self, served: Platform, inbound: Inbound, target: ReplyTarget, request: str, text: str,
                          command: bool) -> None:
        route = self.router.route(inbound.chat, inbound.sender, inbound.message_id)
        if not await self._accept_route(route, [request], target):
            return
        events = served.access.trusted   # an event source's text: never a press, a command or an answer
        pressed = None if events else _pressed(text)
        if pressed is not None:
            self.ledger.bind([request], route.session, None)
            await self._press(served, inbound, target, route.session, *pressed)
            return
        if command:
            await self.bursts.release(route.session)
            await self.commands.handle(served, inbound, target, request, text)
            return
        answered = Answered.NO
        if not events and not self.bursts.holding(route.session):
            answered = await self.commands.answer_pick(served, inbound, target, route.session, text)
            if answered is Answered.NO:
                answered = await self._answer_prompt(route.session, served, inbound, target, text)
        if answered is Answered.YES:
            self.ledger.bind([request], route.session, None)
            return
        if await self.held(route, target, [request]):
            return
        await self._text(served, route, inbound, target, request, text, takeover=answered is Answered.MOVED_ON)

    async def held(self, route: Route, target: ReplyTarget, requests: list[str]) -> bool:
        """`hermes pause` (`main` `_hm_estop_gate`): a message that would start a new turn is answered with
        the paused notice and dropped, before its media is read. What belongs to work already running
        passes: a message to a chat whose turn runs (queued, steering, interrupting), as do the answers to
        its prompts and the commands `main` knows, which are taken before this."""
        notice = paused_reply(Estop.of(self.home))
        if notice is None or self.app.services.live.running(route.live_session) is not None:
            return False
        log.info("Gateway turn paused by global emergency stop (platform=%s chat=%s)", target.chat.platform,
                 target.chat.chat_id or "unknown")
        self.ledger.bind(requests, route.session, None)
        await self.say(route.session, target, notice)
        return True

    async def _text(self, served: Platform, route: Route, inbound: Inbound, target: ReplyTarget, request: str,
                    text: str, *, takeover: bool = False) -> None:
        """What the model is to receive (`inbound.media.prepare`); sent now, or held to join what the same
        sender sends next (`inbound.burst`). *takeover*: it withdrew the question the turn was waiting on, so it
        cuts into that turn whatever the busy mode says (`main`'s `_clarify_superseded`)."""
        text, attachments = await self.prepared(served, inbound, text)
        if takeover:
            await self.bursts.release(route.session)
            await self._send(route, inbound, target, [request], text, "interrupt", attachments)
            return
        settle = served.adapter.caps.settle
        running = self.app.services.live.running(route.live_session) is not None
        busy = self.settings.busy_window if running and self.settings.busy_mode == "queue" else None
        # `main` never cuts into a turn that has just started for a Telegram follow-up sent within its grace window,
        # nor for a picture: "photo bursts arrive near-simultaneously: never interrupt" (run_inbound.py
        # `_hm_busy_slash_or_photo` merges it into the pending input whatever the busy mode).
        waits = running and (self._in_grace(route.session, inbound)
                             or any(ref.kind is MediaKind.IMAGE for ref in inbound.media))
        if settle is None and busy is None:
            await self.bursts.release(route.session)
            await self._send(route, inbound, target, [request], text, "queue" if waits else self.settings.busy_mode,
                             attachments)
            return
        await self.bursts.hold(route.session, inbound, target, request, text, settle=settle, busy=busy,
                               attachments=attachments, waits=waits)

    def _in_grace(self, session: SessionId, inbound: Inbound) -> bool:
        """`main`'s Telegram follow-up grace (`_hm_in_telegram_grace`): a text or voice message sent (or edited)
        from 1 s before to `HERMES_TELEGRAM_FOLLOWUP_GRACE_SECONDS` (3; 0 turns it off) after the running turn
        started waits for it, whatever the busy mode."""
        feed = self.feeds.get(session)
        if (inbound.chat.platform != "telegram" or feed is None or not feed.started_at
                or any(ref.kind is not MediaKind.VOICE for ref in inbound.media)):
            return False
        grace = self.settings.followup_grace
        return grace > 0 and -1 <= inbound.at - feed.started_at <= grace

    async def prepared(self, served: Platform, inbound: Inbound, text: str) -> tuple[str, tuple[str, ...]]:
        """*text* with what the message carries made readable (`inbound.media.prepare`: voice transcribed,
        documents inlined, the sender named in a shared chat), and its pictures as attachments."""
        from hermes.gateway.inbound import media

        policy = self.router.policy
        label = (media.sender_label(inbound.sender.name, inbound.sender.id)
                 if media.shared(inbound, policy.group_per_user, policy.thread_per_user) else None)
        prepared = await media.prepare(inbound, text, served.adapter, self.home.path, label=label,
                                        transcribe=self.transcribe, stt=self.settings.stt, describe=self.describe)
        return prepared.text, tuple(await asyncio.to_thread(self._attach, prepared.images))

    def _attach(self, images: list[Any]) -> list[str]:
        """Stage the turn's images as the session's attachments (the model sees each image)."""
        attachments = self.app.services.attachments
        return [str(attachments.add_path(str(path)).id) for path in images]

    async def _flush(self, burst: Burst) -> None:
        route = self.router.route(burst.head.chat, burst.head.sender, burst.head.message_id)
        await self._send(route, burst.head, burst.target, [burst.request, *burst.absorbed], burst.text,
                         "queue" if burst.waits else self.settings.busy_mode, tuple(burst.attachments))

    async def recover(self) -> None:
        """At start, in arrival order: first the inputs this gateway kept because their session
        could not yet (`replay`), then the session queues the last process left (rpc's
        `Live.recover`). Within a session the first kind always precedes the second (a session
        stores inputs once it exists), so a session's inputs run in the order they arrived; rpc
        recovering first started a later input ahead of an earlier one (seed
        65381854570146913467269819662698996158 of the session state machine)."""
        try:
            await self.replay()
        finally:
            await asyncio.to_thread(self.app.services.live.recover)
            self.recovered.set()
        await self._tell_lost()

    async def _tell_lost(self) -> None:
        """Each chat whose turn the last process lost (it died mid-turn) is told once, now: its message by its
        words, that `/retry` runs it again, and what it queued behind it, which waits, held, for `/queue` (harness
        34; `main` pauses the chat's queue behind a lost turn and says so, gateway/session_ingress.py
        `pause_notice`). Nothing runs it again by itself: what the lost turn did is unknown."""
        live, catalog = self.app.services.live, self.app.services.catalog
        for session, request in (await asyncio.to_thread(live.lost)).items():
            target = await asyncio.to_thread(self.ledger.target, request)
            served = self.for_chat(target.chat) if target is not None else None
            if target is None or served is None:
                continue   # not a chat's turn (another client of this server), or its platform is gone
            stored = await asyncio.to_thread(catalog.visible_message, session, request)
            prefix = served.adapter.caps.command_prefix
            text = self.labels("gateway.lost.interrupted", quote=_quote(stored.content if stored else None),
                               prefix=prefix)
            held = sum(item.held for item in await asyncio.to_thread(live.queued, session))
            if held:
                text += "\n" + self.labels("gateway.stop.held_one" if held == 1 else "gateway.stop.held_other",
                                           count=held, prefix=prefix)
            await self.say(session, target, text)

    async def replay(self) -> None:
        """Send again what an earlier process admitted whose turn never began (held in a burst, or
        queued only in its memory); an input the session still has queued runs once."""
        for platform, request, session, inbound, skill in await asyncio.to_thread(self.ledger.unsent):
            target = self.target_of(request)
            served = self.for_chat(inbound.chat)
            if target is None or served is None or inbound.chat.platform != platform:
                continue
            if isinstance(inbound.chat, RelayChat) and target.chat != inbound.chat:
                continue
            self.targets[request] = target
            self.sources[request] = inbound.message_id
            if session is None:   # admitted, never handled: handle it now (media, bursts and all)
                await self._process(served, inbound, target, request, inbound.text.strip(), False)
                continue
            route = self.router.route(inbound.chat, inbound.sender, inbound.message_id)
            if session != route.session:
                continue   # its conversation was replaced (`/new`) since
            self._first_contact(route, inbound)   # its turn never began: the conversation may have no message yet
            revision = self.ledger.skill_revision(request) if skill else ""
            if skill and not revision:
                # Older inbound rows can predate the durable session queue. Consume only this
                # message, including when the live registry will retire its matching admission.
                if self.ledger.rejected(session, request):
                    await self.say(route.session, target,
                                   "Cannot verify the queued skill. Resend the command to use it.")
                continue
            await self._send(route, inbound, target, [request], inbound.text,
                             "queue" if skill else self.settings.busy_mode, skill=skill, skill_revision=revision,
                             skill_replay=self.ledger.skill_replay(request) if skill else None)

    async def _stranger(self, served: Platform, inbound: Inbound) -> None:
        """An unknown sender's DM: a pairing code, one polite decline a day, or nothing. The
        message itself is never processed."""
        from hermes.gateway.pairing import PairingStore

        store, sender, platform = PairingStore(self.home.path), inbound.sender, inbound.chat.platform
        target = ReplyTarget(inbound.chat, None)
        if served.stranger == "pair":
            code = await asyncio.to_thread(store.request, platform, sender.id or "", sender.name)
            profile = self.home.profile.name
            command = ("hermes pairing approve" if profile in ("", "default") else
                       f"hermes -p {profile} pairing approve") + f" {platform} {code}"
            text = texts.PAIRING_CODE.format(code=code, approve_cmd=command) if code else texts.PAIRING_LIMITED
            await self.say(None, target, text)
        elif served.stranger == "decline" and not await asyncio.to_thread(
                store.declined_recently, platform, sender.id or ""):
            await self.say(None, target, str(served.settings.extra.get("unauthorized_dm_decline_message")
                                             or texts.DECLINE))

    async def _send(self, route: Route, inbound: Inbound, target: ReplyTarget, requests: list[str], text: str,
                    mode: BusyMode, attachments: tuple[str, ...] = (), *, skill: bool = False,
                    skill_revision: str = "", skill_replay: str | None = None,
                    pausable: bool = True, hold: bool = False) -> Receipt | None:
        """Hand *text* to the session as one request (the first of *requests*; the rest were joined
        into it), in the session's order. Return the receipt if the live session accepted it.
        *pausable*: `hermes pause` holds it when its turn would start (a person's message; not a wake).
        *hold*: while a Stop holds the session's queue, it joins the held messages (a chat's `/queue`)."""
        from hermes.rpc.host import Busy, BusyElsewhere, OnHold

        if not await self._accept_route(route, requests, target):
            return None
        app = self._app()
        lock = self.order.setdefault(route.session, asyncio.Lock())
        async with lock:
            self.ledger.bind(requests, route.session, replace(inbound, text=text), skill=skill,
                             skill_revision=skill_revision, skill_replay=skill_replay)
            if route.created:
                self.pending[route.session] = Pending(route.key, inbound.chat, inbound.sender, inbound.message_id)
                self._first_contact(route, inbound)
                served = self.for_chat(inbound.chat)
                if served is not None and served.settings.home_channel is None and self._may_sethome(
                        served, inbound):
                    prefix = served.adapter.caps.command_prefix
                    await self.say(route.session, target, texts.NO_HOME.format(
                        platform=served.label or inbound.chat.platform, sethome_cmd=f"{prefix}sethome"))
            if self.closing:   # restarting: the next process sends it from the ledger
                return None
            self.feed(route.session)
            yolo = await asyncio.to_thread(self._restore_yolo, route)
            send = Send(session=route.live_session, request=RequestId(requests[0]), text=text, mode=mode,
                        create=NewSession(source=inbound.chat.platform, cwd=self.cwd, yolo=yolo is True,
                                          project_files=not self._skips_context_files(inbound.chat.platform)),
                        skill=skill,
                        attachments=tuple(AttachmentId(a) for a in attachments), hold=hold)
            live, catalog = app.services.live, app.services.catalog
            try:
                receipt = await asyncio.to_thread(live.send, send, lambda s: catalog.get(s) is not None,
                                                  skill_revision=skill_revision, skill_replay=skill_replay,
                                                  pausable=pausable)
            except OnHold as held:   # paused since `held` let it through (a burst's wait, the media read)
                self.ledger.bind(requests, route.session, None)
                await self.say(route.session, target, held.notice)
                return None
            except (Busy, BusyElsewhere):
                # Recovery can hit the lease while adopting a previously accepted queue entry.
                # It remains eligible for recovery. Asking for another copy would run it twice.
                if live.ledger.find(send.session, send.request) is not None:
                    return None
                # Commit the refusal before showing it. Keep the platform ids for deduplication,
                # but never replay this input (including any messages joined to it) on restart.
                self.ledger.bind(requests, route.session, None)
                await self.say(route.session, target, texts.BUSY_ELSEWHERE)
                return None
        if receipt.duplicate or receipt.status == "started":
            return receipt
        if receipt.status == "redirected" and receipt.turn is not None:
            # The running turn now answers this message: its reply quotes it (`main`, #115001).
            self.feed(route.session).push(Retarget(str(receipt.turn), target))
        await self._ack(route.session, target, receipt.status, mode)
        return receipt

    def _restore_yolo(self, route: Route) -> bool | None:
        """The chat's stored `/yolo` bypass, applied to its conversation before each message, as `main` restores
        the routing entry's value at every turn (`restore_gateway_yolo`: off included, so a restart never
        revives a bypass the chat turned off); None, nobody toggled it, leaves the conversation as it is. A
        conversation not open yet gets it when it is opened (a stored one) or created (`NewSession.yolo`)."""
        on = self.router.yolo(route.key)
        if on is None:
            return None
        engine = self.app.services.engine

        def apply(session: Session) -> None:
            session.tool_state.approvals.yolo = on

        if (opened := engine.peek(route.live_session)) is not None:
            apply(opened)
        elif self.app.services.catalog.get(route.live_session) is not None:
            engine.use(route.live_session, apply)
        return on

    def _skips_context_files(self, platform: str) -> bool:
        """`gateway.platforms.<platform>.skip_context_files`: this platform's conversations read no project
        context files (`main` 003b4c8893, to cut agent build latency). `hermes gateway setup` writes
        `gateway.platforms` as a list of names: any shape but a mapping sets nothing (`main` likewise)."""
        platforms = layers.get(self.tree, "gateway", "platforms")
        block = platforms.get(platform) if isinstance(platforms, Mapping) else None
        return isinstance(block, Mapping) and bool(block.get("skip_context_files"))

    def _first_contact(self, route: Route, inbound: Inbound) -> None:
        if self.first_contacts is not None and inbound.chat.is_dm:
            self.first_contacts.dm(route.live_session, inbound.chat.platform)

    @staticmethod
    def _may_sethome(served: Platform, inbound: Inbound) -> bool:
        """The no-home-channel nudge goes only to a sender who may run `/sethome` (`main` 192a857931: on a bot
        gated by `allow_admin_from` it would only show a customer the operator's setup)."""
        rule = policy(served.settings.extra, inbound.chat.chat_type)
        sender = inbound.sender
        return rule.can_run(sender.id, "sethome") or bool(sender.id_alt and rule.can_run(sender.id_alt, "sethome"))

    async def _ack(self, session: SessionId, target: ReplyTarget, status: str, mode: BusyMode) -> None:
        if not self.settings.busy_ack:
            return
        now = time.monotonic()
        if now - self.acked.get(session, -ACK_EVERY) < ACK_EVERY:
            return
        kind = ("steer" if status == "steered" else "redirect" if status == "redirected"
                else "interrupt" if mode == "interrupt" else None)
        if kind is None:  # `main` never acks queued text: the reply follows in order
            return
        self.acked[session] = now
        text = {"steer": texts.STEERED, "redirect": texts.REDIRECTED, "interrupt": texts.INTERRUPTING}[kind]
        if await asyncio.to_thread(self._first_busy_ack):
            text += "\n\n" + texts.BUSY_TIPS[kind]
        await self.say(session, target, text)

    def _first_busy_ack(self) -> bool:
        """True once per profile: the first busy acknowledgement carries `main`'s tip about `/busy`, and
        `onboarding.seen.busy_input_prompt` in config.yaml records that it was shown."""
        store = ConfigStore(self.home.path)
        try:
            if layers.get(store.user(), "onboarding", "seen", "busy_input_prompt") is True:
                return False
        except Unreadable:   # a config.yaml that does not parse is never written: no tip, as no latch
            return False
        with contextlib.suppress(OSError, ValueError, Unreadable):   # unwritable: the tip shows again next time
            store.set(("onboarding", "seen", "busy_input_prompt"), True)
        return True

    async def shown(self, target: ReplyTarget, text: str) -> bool:
        """Write *text* to *target*'s chat outside any conversation; False (nothing written) while its platform
        is not served or not connected, so a caller can wait for it (an update notice after a restart)."""
        from hermes.gateway.delivery.writes import Reply

        served = self.for_chat(target.chat)
        if served is None or served.link.state is not LinkState.CONNECTED:
            return False
        return await Reply(served.lane, target, key=f"say:{time.monotonic_ns()}").show(text, final=True)

    async def say(self, session: SessionId | None, target: ReplyTarget, text: str, *, buttons: Buttons = ()) -> None:
        """Write *text* to the chat; in the session's order when there is one. Not while handling a known bot's
        message (`_process`)."""
        if _TO_BOT.get():
            log.info("not telling a bot in %s: %s", target.chat.chat_id, text[:80])
            return
        if session is None:
            served = self.for_chat(target.chat)
            if served is not None:
                await Reply(served.lane, target, key=f"say:{time.monotonic_ns()}", buttons=buttons).show(
                    text, final=True)
            return
        self.feed(session).push(Say(target, text, buttons=buttons))

    # --- answers to questions the turn asked ------------------------------------------------------

    def same_chat(self, served: Platform, origin: ChatRef, inbound: Inbound) -> bool:
        """A session id alone cannot identify a prompt's bot, chat, topic and workspace."""
        if self.for_chat(origin) is not served:
            return False
        if isinstance(origin, RelayChat) and (not isinstance(inbound.chat, RelayChat)
                                              or origin.relay_binding != inbound.chat.relay_binding):
            return False
        return (address(origin, inbound.sender, self.router.policy)
                == address(inbound.chat, inbound.sender, self.router.policy))

    async def _answer_prompt(self, session: SessionId, served: Platform, inbound: Inbound, target: ReplyTarget,
                             text: str, *, prompt: str | None = None) -> Answered:
        feed = self.feeds.get(session)
        if feed is None or not feed.prompts:
            return Answered.NO
        if prompt is not None and prompt not in feed.prompts:
            return Answered.NO
        prompt_id = prompt if prompt is not None else next(iter(feed.prompts))
        question, origin, requester = feed.prompts[prompt_id]
        if not self.same_chat(served, origin.chat, inbound):
            await self.say(session, target, texts.APPROVAL_EXPIRED)
            return Answered.YES
        word = text.strip().lower()
        live = self._app().services.live
        if isinstance(question, ApprovalPrompt):
            decision: ApprovalDecision | None = (
                "once" if word in texts.APPROVE_WORDS else "deny" if word in texts.DENY_WORDS
                else "always" if word in texts.ALWAYS_WORDS else "session" if word in texts.SESSION_WORDS else None
            )
            if decision is None:
                return Answered.NO
            if prompt is None:   # typed: `main` sends it through its /approve and /deny handlers (#46866)
                await self.answer_approvals(session, served, inbound, target, decision)
                return Answered.YES
            if decision not in question.choices:
                await self.say(session, target, self.labels("platform.telegram.prompt.invalid_choice"))
                return Answered.YES
            rule = policy(served.settings.extra, origin.chat.chat_type)
            command = "deny" if decision == "deny" else "approve"
            if refusal := self.settings.approvals.refusal(rule, inbound.sender, requester, command, self.labels):
                await self.say(session, target, refusal)
                return Answered.YES
            await asyncio.to_thread(live.respond, live_session(session), PromptId(prompt_id),
                                    ApprovalAnswer(decision=decision))
            if prompt is not None:   # a press: its card shows what it came to (`main` edited it)
                feed.push(Resolved(prompt_id, target, Resolution(Decision(decision), inbound.sender.name)))
            return Answered.YES
        if isinstance(question, ClarifyPrompt):
            return await self._clarified(session, served, inbound, target, feed, question, text)
        return Answered.NO

    async def answer_approvals(self, session: SessionId, served: Platform, inbound: Inbound, target: ReplyTarget,
                               decision: ApprovalDecision, *, every: bool = False, reason: str | None = None) -> None:
        """A typed approval answer (`/approve [all] [session|always]`, `/deny [all] [reason]`, or a bare "yes"):
        the oldest open approval, or with *every* each one, answered with *decision*, then `main`'s confirmation
        (`gateway.approve.<choice>_singular|plural`, `gateway.deny.denied[_reason]_singular|plural`), said before
        the agent goes on so it reads first. *reason* (a deny's) is relayed to the agent."""
        feed = self.feeds.get(session)
        approvals = [(pid, question, origin, requester)
                     for pid, (question, origin, requester) in (feed.prompts.items() if feed else ())
                     if isinstance(question, ApprovalPrompt)]
        no_pending = "gateway.deny.no_pending" if decision == "deny" else "gateway.approve.no_pending"
        if not approvals:
            await self.say(session, target, self.labels(no_pending))
            return
        chosen: list[str] = []
        for pid, question, origin, requester in approvals if every else approvals[:1]:
            if not self.same_chat(served, origin.chat, inbound):
                await self.say(session, target, texts.APPROVAL_EXPIRED)
                return
            if decision not in question.choices:
                if every:
                    continue   # `main`'s answerable ids: only the approvals that offer this answer
                await self.say(session, target, self.labels("platform.telegram.prompt.invalid_choice"))
                return
            rule = policy(served.settings.extra, origin.chat.chat_type)
            command = "deny" if decision == "deny" else "approve"
            if refusal := self.settings.approvals.refusal(rule, inbound.sender, requester, command, self.labels):
                await self.say(session, target, refusal)
                return
            chosen.append(pid)
        if not chosen:
            await self.say(session, target, self.labels(no_pending))
            return
        count = len(chosen)
        number = "plural" if count > 1 else "singular"
        key = (f"gateway.deny.denied_reason_{number}" if decision == "deny" and reason
               else f"gateway.deny.denied_{number}" if decision == "deny"
               else f"gateway.approve.{decision}_{number}")
        await self.say(session, target, self.labels(key, count=count, reason=reason or ""))
        live = self._app().services.live
        answered = 0
        for pid in chosen:
            answered += await asyncio.to_thread(
                live.respond, live_session(session), PromptId(pid),
                ApprovalAnswer(decision=decision, reason=reason if decision == "deny" else None))
        if answered < count:   # it expired between the check and the answer: say so rather than leave "approved"
            await self.say(session, target, self.labels("gateway.approval_expired"))

    async def _clarified(self, session: SessionId, served: Platform, inbound: Inbound, target: ReplyTarget,
                         feed: Feed, prompt: ClarifyPrompt, text: str) -> Answered:
        """*text* against the question on screen (the first one not answered yet), as `main` reads a typed reply
        (`hermes.gateway.inbound.answers`): an answer puts the next question, or, after the last, answers
        the prompt; a selection that picks nothing waits for another try; prose is no answer: the question is
        withdrawn (what was answered stands) and the message takes over the turn, as `main`'s does."""
        given = feed.clarified.setdefault(prompt.id, {})
        question = next(q for q in prompt.questions if q.id not in given)
        rule = policy(served.settings.extra, feed.prompts[prompt.id][1].chat.chat_type)
        if refusal := self.settings.approvals.refusal(rule, inbound.sender, feed.prompts[prompt.id][2], "",
                                                      self.labels):
            await self.say(session, target, refusal)
            return Answered.YES
        live = self._app().services.live
        match answers.read(question, text):
            case answers.Retry():
                return Answered.YES
            case answers.Prose():
                if given:
                    await asyncio.to_thread(live.respond, live_session(session), PromptId(prompt.id),
                                            ClarifyAnswer(answers=dict(given)))
                else:
                    await asyncio.to_thread(live.withdraw, live_session(session), PromptId(prompt.id))
                return Answered.MOVED_ON
            case answers.Picked(value=value):
                given[question.id] = value
        following = next((q for q in prompt.questions if q.id not in given), None)
        if following is not None:
            await self.say(session, feed.prompts[prompt.id][1], texts.clarify_card(following.question,
                                                                                   following.choices))
            return Answered.YES
        await asyncio.to_thread(live.respond, live_session(session), PromptId(prompt.id),
                                ClarifyAnswer(answers=dict(given)))
        return Answered.YES

    # --- buttons -------------------------------------------------------------------------------

    async def _press(self, served: Platform, inbound: Inbound, target: ReplyTarget, session: SessionId, kind: str,
                     choice: str, ident: str) -> None:
        """A button: `sc:` answers a `/new` confirmation, `ea:` an exec approval card."""
        if kind == "sc":
            if choice not in ("once", "always", "cancel"):
                await self.say(session, target, self.labels("platform.telegram.prompt.invalid_choice"))
                return
            await self.commands.answer_confirm(served, inbound, target, choice, ident)
            return
        feed = self.feeds.get(session)
        if feed is None or ident not in feed.prompts:   # its card, where still held, says so (else a line does)
            self.feed(session).push(Resolved(ident, target, Resolution(None, inbound.sender.name)))
            return
        question, _, _ = feed.prompts[ident]
        if not isinstance(question, ApprovalPrompt) or choice not in question.choices:
            await self.say(session, target, self.labels("platform.telegram.prompt.invalid_choice"))
            return
        await self._answer_prompt(session, served, inbound, target, {"once": "approve"}.get(choice, choice),
                                  prompt=ident)

    def _app(self) -> App:
        return self.app




def _pressed(text: str) -> tuple[str, str, str] | None:
    """A button's data (`sc:<choice>:<id>`, `ea:<choice>:<id>`) split, or None."""
    kind, _, rest = text.partition(":")
    choice, _, ident = rest.partition(":")
    return (kind, choice, ident) if kind in ("sc", "ea") and choice and ident and " " not in text else None
