"""This profile's cron jobs, run by its gateway (`main`'s gateway is what ticks cron).

The scheduler (`hermes.cron.host.serve`) runs on a thread of its own; the gateway is its courier:
it names each connected platform's home channel and writes a result to a chat through that
platform's lane, on the gateway's loop, reporting whether every part was shown.
"""
from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from hermes.cron.deliver import Sent, Target

if TYPE_CHECKING:
    from hermes.gateway.process.runtime import Runtime

SEND_TIMEOUT = 300.0


class Courier:
    def __init__(self, runtime: Runtime, loop: asyncio.AbstractEventLoop) -> None:
        self.runtime = runtime
        self.loop = loop

    def homes(self) -> Mapping[str, Target]:
        return asyncio.run_coroutine_threadsafe(self._homes(), self.loop).result(timeout=SEND_TIMEOUT)

    async def _homes(self) -> dict[str, Target]:
        out: dict[str, Target] = {}
        for name, served in self.runtime.platforms.items():
            home = served.settings.home_channel
            if home is not None:
                out[name] = Target(name, home.chat_id, home.thread_id)
        return out

    def send(self, target: Target, text: str) -> Sent:
        return asyncio.run_coroutine_threadsafe(self._send(target, text), self.loop).result(timeout=SEND_TIMEOUT)

    async def _send(self, target: Target, text: str) -> Sent:
        from hermes.gateway.delivery.writes import Reply
        from hermes.gateway.types import ChatRef, ChatType, ReplyTarget

        served = self.runtime.platforms.get(target.platform)
        if served is None:
            return Sent(False, f"{target.platform} is not connected to this gateway")
        chat = ChatRef(target.platform, target.chat_id, ChatType.DM, thread_id=target.thread_id)
        reply = Reply(served.lane, ReplyTarget(chat), key=f"cron:{time.monotonic_ns()}")
        shown = await reply.show(text, final=True)
        return Sent(shown, None if shown else "the platform did not confirm the message")


async def host(runtime: Runtime, environ: Mapping[str, str], tree: Mapping[str, Any]) -> None:
    """Serve the profile's jobs until cancelled."""
    from hermes.cron.host import serve

    stop, wake = threading.Event(), threading.Event()
    courier = Courier(runtime, asyncio.get_running_loop())
    worker = threading.Thread(target=serve, args=(runtime.home, environ, tree, courier, stop, wake),
                              name=f"cron-{runtime.home.profile.name}", daemon=True)
    worker.start()
    try:
        while worker.is_alive():
            await asyncio.sleep(1.0)
    finally:
        stop.set()
        wake.set()
