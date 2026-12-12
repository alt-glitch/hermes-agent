"""The hourly profile sweep. The service rechecks the activity clock and curator pause under lock."""

import asyncio
import logging
import sys
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING

from hermes.core.config import retention
from hermes.core.config.store import Unreadable
from hermes.gateway.delivery.writes import Reply
from hermes.gateway.types import ChatRef, ChatType, ReplyTarget
from hermes.store import prune_advisor

if TYPE_CHECKING:
    from hermes.gateway.process.runtime import Runtime

log = logging.getLogger(__name__)


async def ask(runtime: Runtime, environ: Mapping[str, str]) -> None:
    """A profile gets one reminder per week, only after a confirmed delivery."""
    targets = [(platform, served, served.settings.home_channel) for platform, served in runtime.platforms.items()
               if served.identity is not None and served.settings.home_channel is not None]
    if not targets:
        return
    owner = runtime.app.services.profile_owner
    if owner.problem():
        return
    offer = await asyncio.to_thread(prune_advisor.offer, owner.path, environ)
    if not offer or offer.owner != owner:
        return
    advice = await asyncio.to_thread(offer.refresh) if offer.stale else offer.cached
    if not advice:
        return
    delivered = False
    for platform, served, channel in targets:
        current = await asyncio.to_thread(prune_advisor.offer, owner.path, environ)
        if not current or current.owner != owner or current.days != offer.days:
            return
        if runtime.platforms.get(platform) is not served or served.identity is None:
            continue
        target = ReplyTarget(ChatRef(platform, channel.chat_id, ChatType.DM, thread_id=channel.thread_id))
        prefix = served.adapter.caps.command_prefix
        text = "⚠ " + "\n".join(advice.lines()).replace("/autoprune", prefix + "autoprune")
        reply = Reply(served.lane, target, key=f"prune:{time.monotonic_ns()}")
        try:
            if await asyncio.wait_for(reply.show(text, final=True), 60):
                delivered = True
        except OSError:
            log.warning("Could not deliver the low-disk reminder for %s", platform)
    if delivered:
        await asyncio.to_thread(retention.later, owner, environ, offered_days=offer.days)


async def tick(runtime: Runtime, environ: Mapping[str, str]) -> None:
    """A profile may have only a history database and still need daily maintenance."""
    owner = runtime.app.services.profile_owner
    if owner.problem():
        return
    if not any((owner.path / path).is_file() for path in ("state.db", "pastes/pending.json", "skills/.usage.json")):
        return
    # The subprocess may start after a rename. Bind it to the same profile directory.
    if owner.identity is None:
        return
    command = [sys.executable, "-I", "-m", "hermes.services.maintenance", "tick", *map(str, owner.identity)]
    process = await asyncio.create_subprocess_exec(
        *command,
        env={**environ, "HERMES_HOME": str(owner.path)},
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    if await process.wait():
        log.warning("The maintenance sweep failed for profile %s", runtime.home.profile.name)


async def serve(runtime: Runtime, environ: Mapping[str, str]) -> None:
    await asyncio.sleep(60)
    while True:
        try:
            await tick(runtime, environ)
        except OSError:
            log.exception("Could not start profile maintenance")
        try:
            await ask(runtime, environ)
        except (OSError, Unreadable, ValueError):
            log.warning("Could not save a low-disk reminder for profile %s", runtime.home.profile.name)
        await asyncio.sleep(3600)
