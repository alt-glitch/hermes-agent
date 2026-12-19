"""The adapter contract: what a platform adapter implements, and how the gateway builds one.

An adapter only translates. It turns platform events into `Inbound` values and hands each to the
sink, turns one `Outbound` into one platform write and reports its fate as a `SendResult`, and
declares what it can do as `AdapterCaps`. It holds no queue, no busy state, no dedupe cache and no
retry loop: the gateway owns chunking, retry-after, typing cadence, reconnect supervision, media
caching and the durable ledgers, once for every platform.

Rules an adapter keeps:

- `listen` awaits `sink(inbound)` before it acknowledges the event to the platform (advancing a
  poll offset, answering a webhook). The sink returns once the inbound is durably admitted, so a
  crash between the two only causes a redelivery, which the ledger drops.
- `send` makes at most one platform message and never retries by itself; a timeout after the
  request left is `Outcome.UNKNOWN`, not a guess. A 429 is `REFUSED` with `retry_after`.
- `edit` with unchanged text is a success (the platform's "not modified" is not an error), which
  is how the gateway settles an unknown edit: by repeating it.
- `connect` raises `Fatal` for what retrying cannot fix (a rejected token, a missing package) and
  any other exception for what it may (network). `listen` raising ends one connection; the
  supervisor reconnects with backoff.
- Nothing is read from the process environment or `~`: the factory gets the profile's `Home`,
  its settings and its secrets as values.

A platform is registered as a `PlatformSpec` (data). Its module is imported only when the
platform is configured, so a gateway with no platform imports no adapter.
"""

import enum
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from hermes_plugin.ids import UserId
from hermes_plugin.platform import Adapter, ChatRef, Command, Fatal, Sink

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings
    from hermes.gateway.directory import Listed
    from hermes.gateway.listener.server import Handler
    from hermes.gateway.send_rules import Chat, Unclaimed

__all__ = ["Adapter", "Command", "Factory", "Fatal", "HearsVoice", "JoinFailed", "JoinRefusal", "Joined",
           "ListsChannels", "ObservesReactions", "PlatformSpec", "ReactionObserver", "SendsAlone", "Sink",
           "VoiceChannels", "VoiceIdle", "VoiceInfo", "VoiceJoin"]


class Bound(Protocol):
    """A handler being served: on its own port or mounted on the gateway's listener."""

    def close(self) -> None: ...

    async def wait_closed(self) -> None: ...


class JobTrigger(Protocol):
    """The profile's scheduler, for an adapter that fires cron jobs (the webhook platform's `cron_job`
    routes): run job *ref* (id or unique name) now with *context* as that run's extra prompt."""

    def fire(self, ref: str, context: str) -> str | None:
        """None when the run is queued, else why not (unknown, ambiguous, paused)."""
        ...


class Listener(Protocol):
    """How an adapter that receives over HTTP is reached (`PlatformSettings.listener`, run 3).

    `serve` takes the place of binding `host:port`: it binds them for the launch profile, and for
    another profile served by the same gateway it mounts the handler on the gateway's one listener
    under `/p/<profile>/` instead (`main`'s shared ingress), so a second profile's SMS number needs
    no second port. `route` always mounts on that listener (under `/p/<profile>/` for a named
    profile): Google Chat's HTTP push endpoint. A mounted handler sees the path without the prefix
    and answers 404 for paths that are not its own."""

    async def serve(self, handler: Handler, host: str, port: int) -> Bound: ...

    def route(self, handler: Handler) -> Bound: ...


type ReactionObserver = Callable[[dict[str, Any]], Awaitable[None]]
"""Hears one emoji reaction as the profile's hooks read it (`reaction:added`/`reaction:removed`, `main`'s
context keys), whether or not the reaction starts a turn."""


@runtime_checkable
class ObservesReactions(Protocol):
    """An adapter whose platform reports reactions (Slack): the gateway hands it its hooks' observer."""

    def observe_reactions(self, observer: ReactionObserver) -> None: ...


@runtime_checkable
class SendsAlone(Protocol):
    """An adapter that can send without receiving (`hermes send`, `main`'s standalone senders): `open_to_send` makes
    it ready to `send` with no side effect on how the platform delivers to a running gateway (no webhook change, no
    polling, no command menu); `close` ends it. One without it sends only from the running gateway."""

    async def open_to_send(self) -> None: ...


@runtime_checkable
class ListsChannels(Protocol):
    """An adapter that can list the chats it may post to (`main`'s Discord server channels, Slack conversations,
    an adapter's `list_channels`): the channel directory lists them instead of only the chats seen. None: it
    cannot now (the chats seen are listed). Its own client's failures become None here; only OSError and
    ValueError are caught for it, and anything else ends the directory's refresh until the gateway restarts."""

    async def list_channels(self) -> Sequence[Listed] | None: ...


@dataclass(frozen=True, slots=True)
class Joined:
    """The bot is in the voice channel *name*."""

    name: str


class JoinRefusal(enum.StrEnum):
    """Why the bot did not join: the chat is not in a server, the person is in no voice channel there, the
    platform refused (the bot lacks Connect or Speak), or the voice packages are not installed."""

    GUILD_ONLY = "guild_only"
    NOT_IN_VOICE = "not_in_voice"
    PERMISSIONS = "permissions"
    DEPS_MISSING = "deps_missing"


@dataclass(frozen=True, slots=True)
class JoinFailed:
    """Joining failed for a reason the platform's library gave (shown to the person)."""

    error: str


type VoiceJoin = Joined | JoinRefusal | JoinFailed


@dataclass(frozen=True, slots=True)
class VoiceInfo:
    """The voice channel bound to a text chat: its name and who is in it (display names)."""

    name: str
    members: tuple[str, ...]
type VoiceIdle = Callable[[ChatRef], Awaitable[bool]]
"""Asked when nothing has played in the voice channel bound to a text chat for the inactivity timeout: True,
the bot leaves (the gateway has turned the chat's spoken replies off); False, it stays (they were off)."""


@runtime_checkable
class VoiceChannels(Protocol):
    """An adapter whose platform has voice channels (Discord): `/voice channel` puts the bot in the one the
    person is in, bound to the text chat they typed in, and the chat's spoken replies play there
    (`main`'s `join_voice_channel`, `play_tts`); `on_idle` is asked before it leaves on its own."""

    async def join_voice(self, chat: ChatRef, user: UserId | None) -> VoiceJoin: ...

    async def leave_voice(self, chat: ChatRef) -> bool:
        """Leave the voice channel of *chat*'s server (whichever text chat it is bound to); False when the bot
        is in none there."""
        ...

    def in_voice(self, chat: ChatRef) -> bool: ...

    def voice_info(self, chat: ChatRef) -> VoiceInfo | None: ...

    async def speak(self, chat: ChatRef, path: Path) -> bool:
        """Play the audio file *path* in the voice channel bound to *chat*; False when there is none or it
        could not be played (the reply's audio then goes as a file)."""
        ...

    def on_idle(self, listener: VoiceIdle) -> None: ...


@runtime_checkable
class HearsVoice(Protocol):
    """An adapter that also listens in the voice channels it joins: what a person says there becomes an
    inbound message of the bound text chat. None does yet: no released Discord library decrypts the voice
    Discord sends since it made DAVE end-to-end encryption mandatory (2026-03), so a joined bot only speaks.
    An adapter implementing this hands each utterance to *sink* as audio (`MediaKind.VOICE`)."""

    def hear_voice(self, sink: Sink) -> None: ...


type Factory = Callable[["PlatformSettings", "Home"], Adapter]


@dataclass(frozen=True, slots=True)
class PlatformSpec:
    """A platform the gateway can serve, as data.

    `factory` is `"module:function"`, imported only when the platform is configured. `env` names
    the variables whose presence switches it on when config.yaml has no `enabled` for it
    (`TELEGRAM_BOT_TOKEN`); `extra` is the `pm` extra that installs its SDK, named in the error
    when the import fails. `env_prefix` is the prefix of the generic variables
    (`<PREFIX>_ALLOWED_USERS`, `<PREFIX>_HOME_CHANNEL`, ...); `home_env` names the
    home-channel variable where it is not `<PREFIX>_HOME_CHANNEL` (`MATRIX_HOME_ROOM`).
    `tier` and `display` are `main`'s display tier (`high`: edits, personal use; `medium`: edits,
    customer-facing; `low`: no edits; `minimal`: batch delivery) and the display settings it
    overrides (`{"tool_progress": "off"}`), the platform's defaults under the user's config.

    Run 3 additions, all optional: `home_default` names the variable whose value is the home when
    none is set (IRC's `IRC_CHANNEL`); `stranger` is the platform's default `unauthorized_dm_behavior`
    (email ignores unknown senders); `fold_ids` compares allowlist and pairing ids ASCII-lowercased
    (email addresses, IRC nicks); `trusted` marks a platform whose adapter authenticates every inbound
    itself (signed webhooks, Graph, A2A peers), so the allowlist does not apply; `lock` says what names
    the bot for the one-holder lock: `token` (the token, or `lock_env`'s value), `identity` (the
    `Identity.id` that `connect` found: no credential names the bot) or `none` (nothing to exclude);
    `reactions` are the processing reactions `main` showed (👀, then ✅ or ❌).
    """

    name: str
    label: str
    factory: str
    env_prefix: str
    env: tuple[str, ...] = ()
    extra: str | None = None
    tier: str = "high"
    display: Mapping[str, Any] = field(default_factory=dict)
    home_env: str | None = None
    allowlist_silences_pairing: bool = False
    """With an allowlist set, an unknown DM is ignored instead of answered with a pairing code."""
    home_default: str | None = None
    stranger: Literal["pair", "decline", "ignore"] | None = None
    fold_ids: bool = False
    trusted: bool = False
    lock: Literal["token", "identity", "none"] = "token"
    lock_env: str | None = None
    thread_follows: bool = False
    """An unaddressed reply in a thread that already has a conversation counts as addressed
    (Slack: `main` answered follow-ups in a thread it was talking in without a mention)."""
    reactions: tuple[str, str, str] | None = None
    """(working, done, failed): the reactions the gateway sets on the message a turn answers, where
    the adapter shows reactions (`caps.reactions`) and `<PREFIX>_REACTIONS`/`reactions` is not off.
    An empty working emoji sets none at the start."""
    requires: tuple[str, ...] = ()
    """Variables that must all be set for the credentials to switch the platform on (`main`'s
    `EnvCred`: email's address, password and both hosts); empty: any of `env` does."""

    setup_env: tuple[str, ...] = ()
    """Additional variables outside a plugin platform's prefix, granted only by the host."""
    switched_on: Callable[[], bool] | None = field(default=None, compare=False, repr=False)
    """A plugin platform's own answer to whether it is on when config.yaml has no `enabled` for it and none of
    `env` is set (a pairing the plugin keeps: `main`'s `env_enablement_fn`)."""
    home: str | None = None
    """The home channel when neither `home_env`, config.yaml nor `home_default` sets one (`main`'s mobile push
    seeds `device`)."""

    # What a one-off send needs (`hermes.gateway.outbound`, `hermes.gateway.send_rules`)
    targets: Callable[[str], Chat | Unclaimed | None] | None = field(default=None, compare=False, repr=False)
    """The platform's own target syntax (`main`'s `target_ref_syntax_fn`); None: the generic id shapes only."""
    phone_targets: bool = False
    """An E.164 number (`+15551234567`) is a chat (`main`'s `_PHONE_PLATFORMS`)."""
    caption_chars: int | None = None
    """How many characters a file's caption holds, when fewer than a message (Telegram's 1024)."""
    quiet: Callable[[Mapping[str, object], Mapping[str, str]], bool] | None = field(default=None, compare=False,
                                                                                 repr=False)
    """Whether a one-off send goes without a notification, from (config tree, environment) (`main`'s Telegram
    `important` push mode); None: it rings."""

    def load(self) -> Factory:
        """Import the adapter module. A missing SDK becomes `Fatal` naming the extra to install."""
        import importlib

        module_name, _, attribute = self.factory.partition(":")
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError as error:
            if self.extra is None or (error.name or "").startswith("hermes"):
                raise
            hint = f"hermes pm install --extra {self.extra}"
            raise Fatal(f"{self.label} needs the '{self.extra}' extra: {hint}") from error
        return getattr(module, attribute)
