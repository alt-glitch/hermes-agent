"""The routes adapters mount on the gateway's one HTTP listener (`adapter.Listener`).

One gateway serves every profile, and one listener (the API server's) serves them all: the launch
profile's routes at the root, another profile's under `/p/<profile>/` (`main`'s shared ingress,
`gateway/platforms/shared_ingress.py`). A named profile's webhook adapter (SMS, LINE, Teams,
BlueBubbles, Graph, WhatsApp Cloud, generic webhooks) is mounted there instead of binding a port
of its own, so two profiles never fight over one; Google Chat's HTTP push endpoint is mounted for
every profile. A request reaches a profile's mounted handlers in mount order with the prefix taken
off; the first answer that is not 404 is the answer, and a profile without a handler for the path
gets a 404, never another profile's adapter.
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Callable

from hermes.gateway.listener.server import Handler, Request, Response, Stream, serve

log = logging.getLogger("hermes.gateway")


class Mounted:
    """One mounted handler; `close` takes it off the listener."""

    def __init__(self, release: Callable[[], None]) -> None:
        self._release = release

    def close(self) -> None:
        self._release()

    async def wait_closed(self) -> None:
        return None


class Ingress:
    """Every profile's mounted handlers, by profile name."""

    def __init__(self) -> None:
        self.mounts: dict[str, list[Handler]] = {}

    def mount(self, profile: str, handler: Handler) -> Mounted:
        self.mounts.setdefault(profile, []).append(handler)

        def release() -> None:
            handlers = self.mounts.get(profile, [])
            if handler in handlers:
                handlers.remove(handler)

        return Mounted(release)

    async def handle(self, profile: str, request: Request, path: str) -> Response | Stream | None:
        """The answer of *profile*'s handler for *path*, or None when none of them has it."""
        handlers = list(self.mounts.get(profile, ()))
        if not handlers:
            return None
        forwarded = dataclasses.replace(request, path=path)
        for handler in handlers:
            answer = await handler(forwarded)
            if answer.status != 404:
                return answer
        return None


@dataclasses.dataclass(frozen=True, slots=True)
class ProfileListener:
    """The `Listener` of one profile: *shared* (a profile other than the launch one) mounts what
    it serves on the one listener; otherwise `serve` binds the adapter's own port."""

    ingress: Ingress
    profile: str
    shared: bool

    async def serve(self, handler: Handler, host: str, port: int) -> Mounted | asyncio.Server:
        if self.shared:
            log.info("profile '%s': a webhook is served on the gateway's listener under /p/%s/ (the API "
                     "server's port: it needs API_SERVER_KEY in the default profile)", self.profile, self.profile)
            return self.ingress.mount(self.profile, handler)
        return await serve(handler, host, port)

    def route(self, handler: Handler) -> Mounted:
        return self.ingress.mount(self.profile, handler)
