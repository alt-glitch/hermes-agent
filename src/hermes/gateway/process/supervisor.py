"""Keeping one adapter connected: the one reconnect loop, the link state and the one bot-token lock.

`supervise` takes the token lock (`hermes.core.proc` `Lease`: a kernel lock on a file that is never
unlinked, so a dead holder frees it at once and two live processes can never both hold it, GD-13,
`formal/gateway_delivery/TokenLockNew.tla`), connects, publishes the command menu and listens.
A lost connection reconnects after a backoff (`Backoff`): it doubles from `first` to `ceiling`,
each wait spread by `jitter` so twenty platforms that fail together do not retry together, and it
starts again from `first` once a connection lasted `stable`. Every duration is on the loop's clock
(monotonic), so a jump of the wall clock neither stalls nor hurries a retry. `Fatal` (a rejected
token, a missing package, the token held by another live gateway) leaves the platform down and
says why.

The supervisor keeps the adapter's `Link`, what the rest of the gateway knows of the connection:
its `LinkState` and why, and a generation that grows with every connection. A write lane reads it
to tell a refusal caused by an outage (held until the link is back) from one the platform made.
The log gets one line when the state changes (connected, retrying and why, reconnected, down for
good), not one per retry (Home Assistant's update coordinator logs the same way).

The lock lives per OS user, shared by every profile and every Hermes home:
`$HERMES_GATEWAY_LOCK_DIR`, else `$XDG_STATE_HOME/hermes/gateway-locks`, else
`~/.local/state/hermes/gateway-locks`, named `<platform>-<sha256(token)[:16]>.lock` as `main` named it.

What names the bot is the platform's (`PlatformSpec.lock`): its token, taken before connecting; or,
where no credential names it (an IRC nick on a server, a Signal account behind a shared daemon, a
WhatsApp session directory), the `Identity.id` that `connect` found, taken before listening; or
nothing (a webhook listens on a port, which the OS already gives one holder).
"""

import asyncio
import enum
import hashlib
import logging
import random
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from hermes.core.home import account_home
from hermes.core.proc import Lease, acquire
from hermes.core.secret import MASK, Secret
from hermes.core.units import Seconds
from hermes.gateway.adapter import Adapter, Command, Fatal, Sink
from hermes.gateway.types import Identity

log = logging.getLogger("hermes.gateway.supervise")


@dataclass(frozen=True, slots=True)
class Backoff:
    """How long to wait before reconnecting, in seconds of the loop's clock."""

    first: float = 1.0
    ceiling: float = 60.0
    stable: float = 120.0    # a connection that lasted this long starts the next backoff from `first`
    jitter: float = 0.1      # each wait is spread by this fraction either way

    def spread(self, wait: float, draw: float) -> float:
        """*wait* moved by up to `jitter` of itself; *draw* in [0, 1)."""
        return wait * (1 + self.jitter * (2 * draw - 1))


BACKOFF = Backoff()


class LinkState(enum.StrEnum):
    """`gateway_state.json`'s platform states (`main`'s `platform_state`)."""

    CONNECTING = "connecting"
    CONNECTED = "connected"
    RETRYING = "retrying"
    PAUSED = "paused"
    FATAL = "fatal"


@dataclass(frozen=True, slots=True)
class PlatformState:
    """What `gateway_state.json` says of one platform: its state, and why while `retrying` (the
    last error) or `fatal` (why it stays down)."""

    state: LinkState
    why: str | None = None

    @property
    def down(self) -> bool:
        return self.state is LinkState.FATAL


class Link:
    """The supervisor and chat commands share this connection on the owning event loop."""

    def __init__(self, *, up: bool = False, shared: bool = False) -> None:
        self.state = LinkState.CONNECTED if up else LinkState.CONNECTING
        self.reason: str | None = None
        self.generation = 0
        self.shared = shared
        self.attempts = 0
        self.publish: Callable[[LinkState, str | None], None] | None = None
        self._changed = asyncio.Event()

    @property
    def up(self) -> bool:
        return self.state is LinkState.CONNECTED

    def lost(self, generation: int) -> bool:
        """The connection is down now, or dropped since *generation* (and maybe came back)."""
        return not self.up or self.generation != generation

    def change(self, state: LinkState, reason: str | None = None) -> None:
        if state == self.state and reason == self.reason:
            return
        if state is LinkState.CONNECTED and self.state is not LinkState.CONNECTED:
            self.generation += 1
        self.state, self.reason = state, reason
        self._changed.set()
        self._changed = asyncio.Event()
        if self.publish:
            self.publish(state, reason)

    def pause(self, reason: str) -> bool:
        if self.shared or self.state is not LinkState.RETRYING:
            return False
        self.change(LinkState.PAUSED, reason)
        return True

    def resume(self) -> bool:
        if self.state is not LinkState.PAUSED:
            return False
        self.attempts = 0
        self.change(LinkState.RETRYING)
        return True

    async def wait_retry(self, delay: float) -> None:
        """Pause cancels the deadline. Resume wakes this loop without spawning another connector."""
        if self.state is LinkState.RETRYING and self.attempts:
            try:
                async with asyncio.timeout(delay):
                    await self._changed.wait()
            except TimeoutError:
                pass
        while self.state is LinkState.PAUSED:
            await self._changed.wait()

    async def wait_up(self, timeout: Seconds) -> bool:
        """Until the link is up (True), down for good or *timeout* seconds pass (False)."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not self.up:
            remaining = deadline - loop.time()
            if self.state is LinkState.FATAL or remaining <= 0:
                return False
            try:
                await asyncio.wait_for(self._changed.wait(), remaining)
            except TimeoutError:
                return False
        return True


def lock_dir(environ: Mapping[str, str]) -> Path:
    if environ.get("HERMES_GATEWAY_LOCK_DIR"):
        return Path(environ["HERMES_GATEWAY_LOCK_DIR"])
    state = environ.get("XDG_STATE_HOME") or str(account_home(environ) / ".local" / "state")
    return Path(state) / "hermes" / "gateway-locks"


def take_token(directory: Path, platform: str, token: Secret, what: str = "bot token") -> Lease:
    """Hold the token's lock or raise `Fatal` naming the live holder. The lock's name is a hash of
    the token, so the token itself is never written."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{platform}-{hashlib.sha256(token.reveal().encode()).hexdigest()[:16]}.lock"
    lease = acquire(path, timeout=10)
    if isinstance(lease, Lease):
        return lease
    pid = lease.record.owner.pid if lease.record is not None else None
    raise Fatal(f"another gateway (pid {pid or 'unknown'}) is already serving this {platform} {what}; stop it "
                "or give this profile its own bot")


async def _claim(directory: Path, name: str, token: Secret, what: str = "bot token") -> Lease:
    """The thread cannot be cancelled. Settle its bounded acquisition before the profile stops."""
    pending = asyncio.get_running_loop().run_in_executor(None, take_token, directory, name, token, what)
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        # A second stop must not orphan the lease either. Wait without forwarding cancellation
        # or replacing the original cancellation with a late "bot already in use".
        while not pending.done():
            with suppress(asyncio.CancelledError):
                await asyncio.wait({pending})
        if not pending.cancelled() and pending.exception() is None:
            pending.result().release()
        raise


def why(error: BaseException, hidden: Sequence[Secret] = ()) -> str:
    """One line naming what failed (an exception's text alone can be empty), *hidden* masked."""
    text = masked(str(error), hidden).strip()
    return text.splitlines()[0] if text else type(error).__name__


def masked(text: str, hidden: Sequence[Secret]) -> str:
    """*text* with each credential in *hidden* replaced by a mask, longest first: a server that
    quotes a request back (Telegram's token is in its path) cannot put a credential in the log, the
    state file or a status. Values under 4 characters are left: masking them would garble text."""
    for value in sorted({secret.reveal() for secret in hidden}, key=len, reverse=True):
        if len(value) >= 4:
            text = text.replace(value, MASK)
    return text


async def supervise(name: str, adapter: Adapter, sink: Sink, *, token: Secret | None, locks: Path,
                    hidden: Sequence[Secret] = (),
                    commands: Sequence[Command], connected: Callable[[Identity], None],
                    sleep: Callable[[float], Awaitable[None]] | None = None,
                    lock: str = "token", link: Link | None = None, backoff: Backoff = BACKOFF,
                    draw: Callable[[], float] = random.random,
                    changed: Callable[[LinkState, str | None], None] = lambda _state, _reason: None) -> str | None:
    """Run *adapter* until it is closed (returns None) or fails for good (returns why). *lock*:
    `token` (hold *token*'s lock before connecting), `identity` (hold the lock of the identity
    `connect` finds before listening) or `none`. *link* is kept current; *changed* hears each
    change of its state. *hidden* are the platform's credentials, masked in every reason reported."""
    link = link if link is not None else Link()
    lease: Lease | None = None

    link.publish = changed
    link.attempts = 0
    link.change(LinkState.CONNECTING)
    loop = asyncio.get_running_loop()
    # `failures` counts the attempts of one outage; a connection that drops before `stable` (an
    # adapter whose connect asks the server nothing, ntfy) does not end the outage, so the log has
    # one warning when it begins and one line when the platform is back, not one per attempt
    wait, failures, began, told_back = backoff.first, 0, loop.time(), False
    try:
        if token and lock == "token":
            lease = await _claim(locks, name, token)
        while True:
            up_at: float | None = None
            try:
                identity = await adapter.connect()
                if lock == "identity" and lease is None:
                    lease = await _claim(locks, name, Secret(f"identity:{identity.id}"), "bot")
                connected(identity)
                up_at = loop.time()
                link.change(LinkState.CONNECTED)   # the state first: a reader that saw the log line finds it
                if not failures:
                    log.info("%s connected as %s", name, identity.name or identity.id)
                elif not told_back:
                    log.info("%s reconnected as %s after %d failed attempt(s), %.0f s down", name,
                             identity.name or identity.id, failures, up_at - began)
                    told_back = True
                try:
                    await adapter.register(commands)
                except Exception:
                    log.warning("%s: could not publish the command menu", name, exc_info=True)
                await adapter.listen(sink)
                return None
            except (Fatal, asyncio.CancelledError):
                raise
            except Exception as error:
                if up_at is not None and loop.time() - up_at >= backoff.stable:
                    wait, failures, told_back = backoff.first, 0, False   # it held: this is a new outage
                pause = backoff.spread(wait, draw())
                reason = why(error, hidden)
                link.attempts = failures + 1
                link.change(LinkState.RETRYING, reason)   # publish before the log, as for connected and fatal
                if failures == 0:
                    began = loop.time()
                    log.warning("%s disconnected (%s); reconnecting in %.0f s", name, reason, pause)
                else:
                    log.debug("%s: attempt %d failed (%s); next in %.1f s", name, failures + 1, reason, pause)
                await (sleep or link.wait_retry)(pause)
                failures = link.attempts
                wait = min(wait * 2, backoff.ceiling) if failures else backoff.first
                link.change(LinkState.CONNECTING)
    except Fatal as fatal:
        reason = masked(str(fatal), hidden)
        link.change(LinkState.FATAL, reason)   # the state first: a reader that saw the log line finds it
        log.error("%s stays down: %s", name, reason)
        return reason
    finally:
        link.publish = None
        if lease is not None:
            lease.release()
