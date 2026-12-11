"""Keeping one adapter connected: the one reconnect loop and the one bot-token lock.

`supervise` takes the token lock (`hermes.core.proc` `Lease`: a kernel lock on a file that is never
unlinked, so a dead holder frees it at once and two live processes can never both hold it, GD-13,
`formal/gateway_delivery/TokenLockNew.tla`), connects, publishes the command menu and listens.
A lost connection reconnects after a backoff that doubles from `FIRST_WAIT` to `MAX_WAIT` and
resets once a connection lasted `STABLE`. `Fatal` (a rejected token, a missing package, the token
held by another live gateway) leaves the platform down and says why in the log.

The lock lives per OS user, shared by every profile and every Hermes home:
`$HERMES_GATEWAY_LOCK_DIR`, else `$XDG_STATE_HOME/hermes/gateway-locks`, else
`~/.local/state/hermes/gateway-locks`, named `<platform>-<sha256(token)[:16]>.lock` as `main` named it.

What names the bot is the platform's (`PlatformSpec.lock`): its token, taken before connecting; or,
where no credential names it (an IRC nick on a server, a Signal account behind a shared daemon, a
WhatsApp session directory), the `Identity.id` that `connect` found, taken before listening; or
nothing (a webhook listens on a port, which the OS already gives one holder).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path

from hermes.core.proc import Lease, acquire
from hermes.gateway.adapter import Adapter, Command, Fatal, Sink
from hermes.gateway.types import Identity

log = logging.getLogger("hermes.gateway.supervise")

FIRST_WAIT = 1.0
MAX_WAIT = 60.0
STABLE = 120.0


def lock_dir(environ: Mapping[str, str]) -> Path:
    if environ.get("HERMES_GATEWAY_LOCK_DIR"):
        return Path(environ["HERMES_GATEWAY_LOCK_DIR"])
    state = environ.get("XDG_STATE_HOME") or str(Path(environ.get("HOME") or Path.home()) / ".local" / "state")
    return Path(state) / "hermes" / "gateway-locks"


def take_token(directory: Path, platform: str, token: str, what: str = "bot token") -> Lease:
    """Hold the token's lock or raise `Fatal` naming the live holder."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{platform}-{hashlib.sha256(token.encode()).hexdigest()[:16]}.lock"
    lease = acquire(path, timeout=10)
    if isinstance(lease, Lease):
        return lease
    pid = lease.record.owner.pid if lease.record is not None else None
    raise Fatal(f"another gateway (pid {pid or 'unknown'}) is already serving this {platform} {what}; stop it "
                "or give this profile its own bot")


async def supervise(name: str, adapter: Adapter, sink: Sink, *, token: str | None, locks: Path,
                    commands: Sequence[Command], connected: Callable[[Identity], None],
                    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                    lock: str = "token", retrying: Callable[[str], None] = lambda _why: None) -> str | None:
    """Run *adapter* until it is closed (returns None) or fails for good (returns why). *lock*:
    `token` (hold *token*'s lock before connecting), `identity` (hold the lock of the identity
    `connect` finds before listening) or `none`. *retrying* hears each failure that a reconnect follows."""
    lease: Lease | None = None
    wait = FIRST_WAIT
    try:
        if token and lock == "token":
            lease = await asyncio.to_thread(take_token, locks, name, token)
        while True:
            began = time.monotonic()
            try:
                identity = await adapter.connect()
                if lock == "identity" and lease is None:
                    lease = await asyncio.to_thread(take_token, locks, name, f"identity:{identity.id}", "bot")
                connected(identity)
                log.info("%s connected as %s", name, identity.name or identity.id)
                try:
                    await adapter.register(commands)
                except Exception:
                    log.warning("%s: could not publish the command menu", name, exc_info=True)
                await adapter.listen(sink)
                return None
            except Fatal:
                raise
            except asyncio.CancelledError:
                raise
            except Exception as error:
                if time.monotonic() - began > STABLE:
                    wait = FIRST_WAIT
                log.warning("%s disconnected (%s); reconnecting in %.0f s", name, error, wait)
                retrying(str(error) or type(error).__name__)
                await sleep(wait)
                wait = min(wait * 2, MAX_WAIT)
    except Fatal as fatal:
        log.error("%s stays down: %s", name, fatal)
        return str(fatal)
    finally:
        if lease is not None:
            lease.release()
