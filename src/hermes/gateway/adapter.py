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
from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol

from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    Identity,
    Inbound,
    MediaRef,
    Outbound,
    ReplyTarget,
    SendResult,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway._http import Handler
    from hermes.gateway.config import PlatformSettings


type Sink = Callable[[Inbound], Awaitable[None]]
"""Where an adapter hands each inbound; returns once it is durably admitted (or dropped)."""


class Fatal(Exception):
    """A failure retrying cannot fix: the adapter stays down until the config changes."""


@dataclass(frozen=True, slots=True)
class Command:
    """A slash command as a platform's command menu shows it."""

    name: str
    description: str


class Adapter(Protocol):
    """One connection to one platform account (one bot)."""

    @property
    def caps(self) -> AdapterCaps: ...

    async def connect(self) -> Identity:
        """Check the credentials and learn who we are. Raises `Fatal` or a transient error."""
        ...

    async def listen(self, sink: Sink) -> None:
        """Receive until `close` (return) or the connection is lost (raise)."""
        ...

    def render(self, text: str) -> str:
        """Model Markdown as the platform's markup (pure; the gateway measures parts with it)."""
        ...

    async def send(self, out: Outbound) -> SendResult:
        """Write one new message."""
        ...

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        """Show *text* as the streaming draft *draft* of a reply not yet sent (only when
        `caps.drafts`; a chat that cannot show drafts answers REFUSED and the gateway edits a sent
        message instead). The final text is then sent with `send`."""
        ...

    async def edit(self, message_id: str, out: Outbound) -> SendResult:
        """Replace the text of a message this adapter sent (only when `caps.edit`)."""
        ...

    async def delete(self, chat: ChatRef, message_id: str) -> bool:
        """Remove a message this adapter sent (only when `caps.delete`)."""
        ...

    async def typing(self, chat: ChatRef) -> None:
        """Show "typing..." once (the gateway repeats it every `caps.typing_every` seconds)."""
        ...

    async def react(self, chat: ChatRef, message_id: str, emoji: str | None) -> None:
        """Set (or with None clear) the bot's reaction on a message (only when `caps.reactions`)."""
        ...

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        """Download an inbound file, refusing more than *limit* bytes (`ValueError`)."""
        ...

    async def resolve(self, out: Outbound) -> SendResult:
        """Settle an UNKNOWN write by its key: OK with the message it made, or REFUSED when it
        never landed (only when `caps.resolves`)."""
        ...

    async def register(self, commands: Sequence[Command]) -> None:
        """Publish the command menu, where the platform has one."""
        ...

    async def close(self) -> None:
        """Stop listening and release the connection. Idempotent."""
        ...


class Bound(Protocol):
    """A handler being served: on its own port or mounted on the gateway's listener."""

    def close(self) -> None: ...

    async def wait_closed(self) -> None: ...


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


type Factory = Callable[["PlatformSettings", "Home"], Adapter]


@dataclass(frozen=True, slots=True)
class PlatformSpec:
    """A platform the gateway can serve, as data.

    `factory` is `"module:function"`, imported only when the platform is configured. `env` names
    the variables whose presence configures it (`TELEGRAM_BOT_TOKEN`); `extra` is the `pm` extra
    that installs its SDK, named in the error when the import fails. `env_prefix` is the prefix of
    the generic variables (`<PREFIX>_ALLOWED_USERS`, `<PREFIX>_HOME_CHANNEL`, ...); `home_env`
    names the home-channel variable where it is not `<PREFIX>_HOME_CHANNEL` (`MATRIX_HOME_ROOM`).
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
