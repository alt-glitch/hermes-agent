"""The kanban dispatcher, hosted by the gateway as `main` hosts it (`gateway/kanban_watchers.py`).

The loop is `hermes.services.kanban.host.serve` on a thread of its own, as cron's scheduler is (`cron_host.host`). It is
root-wide: every served profile's gateway starts it, the first takes the root's `kanban/.dispatcher.lock` and the
others return at once, so one gateway dispatches. `kanban.dispatch_in_gateway: false` (or the environment's
`HERMES_KANBAN_DISPATCH_IN_GATEWAY=0|false|no|off`) leaves dispatch to `hermes kanban daemon --force`.
Written by the services lead (an interface added for the gateway lead: `plans/gateway.md`).
"""

import asyncio
import logging
import threading
from collections.abc import Mapping
from typing import TYPE_CHECKING

from hermes.core.json import JsonValue

if TYPE_CHECKING:
    from hermes.gateway.process.runtime import Runtime

log = logging.getLogger("hermes.gateway.kanban")
FIRST_TICK_DELAY = 5.0  # `main`: adapters are wired before the first worker starts
_OFF = frozenset({"0", "false", "no", "off"})


def enabled(environ: Mapping[str, str], tree: Mapping[str, JsonValue]) -> bool:
    if (environ.get("HERMES_KANBAN_DISPATCH_IN_GATEWAY") or "").strip().lower() in _OFF:
        return False
    kanban = tree.get("kanban")
    return not (isinstance(kanban, dict) and kanban.get("dispatch_in_gateway") is False)


async def host(runtime: Runtime, environ: Mapping[str, str], tree: Mapping[str, JsonValue]) -> None:
    """Dispatch the root's boards until cancelled (or not at all when off or another dispatcher holds it)."""
    if not enabled(environ, tree):
        log.info("kanban dispatcher: disabled via kanban.dispatch_in_gateway")
        return
    from hermes.services.kanban.host import serve

    await asyncio.sleep(FIRST_TICK_DELAY)
    stop, wake = threading.Event(), threading.Event()
    worker = threading.Thread(
        target=serve, args=(runtime.home, environ, stop, wake), name=f"kanban-{runtime.home.profile.name}", daemon=True
    )
    worker.start()
    try:
        while worker.is_alive():
            await asyncio.sleep(1.0)
    finally:
        stop.set()
        wake.set()


__all__ = ["enabled", "host"]
