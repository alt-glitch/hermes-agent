"""Discord's REST API: one request with the bot's token, paced by the rate-limit headers.

Every call goes through `Rest.call`, which waits until the request's bucket is open (Discord
said `X-RateLimit-Remaining: 0`, or a 429 named a wait) and then sends it once through `_web`.
That wait is pacing, not a retry: a refused write is still reported as refused, and the
gateway's lane decides whether to try again. `refusal` turns an error answer into what it means:
a 429 carries Discord's `retry_after` (the JSON body's, else the `Retry-After` header), a 403 or
an unknown channel means the chat is gone for this bot.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from hermes.core.secret import Secret
from hermes.gateway.platforms._web import Files, Reply, Web
from hermes.gateway.types import SendResult, Wait

API = "https://discord.com/api/v10"
USER_AGENT = "DiscordBot (https://github.com/NousResearch/hermes-agent, 1.0) Hermes"
_MAJOR = re.compile(r"^/(channels|guilds|webhooks|interactions|applications)/(\d+)")
_GONE_CODES = frozenset({10003, 10004, 50001, 50007, 50083})   # unknown channel/guild, no access, DMs closed, archived


@dataclass(frozen=True, slots=True)
class Refusal:
    """An error answer as Discord states it: HTTP status, JSON error code and message."""

    status: int
    code: int
    message: str
    retry_after: Wait | None

    def __str__(self) -> str:
        code = f" ({self.code})" if self.code else ""
        return f"HTTP {self.status}{code}: {self.message}"

    @property
    def gone(self) -> bool:
        return self.status == 403 or self.code in _GONE_CODES

    def result(self) -> SendResult:
        return SendResult.refused(str(self), retry_after=self.retry_after if self.status == 429 else None,
                                  gone=self.gone)


def refusal(reply: Reply) -> Refusal:
    """What an error answer says. A 429's wait: the body's `retry_after` (seconds, a float), else the
    `Retry-After` header, else the bucket's `X-RateLimit-Reset-After`; never more than an hour."""
    body = reply.json()
    body = body if isinstance(body, dict) else {}
    wait = None
    if reply.status == 429:
        wait = (Wait.parse(body.get("retry_after")) or Wait.parse(reply.headers.get("retry-after"))
                or Wait.parse(reply.headers.get("x-ratelimit-reset-after")))
    code = body.get("code")
    message = body.get("message")
    return Refusal(reply.status, code if isinstance(code, int) and not isinstance(code, bool) else 0,
                   str(message) if message else reply.text[:300], wait)


def bucket(method: str, path: str) -> str:
    """The rate-limit bucket a request falls in: its route with the major id kept (Discord limits
    per channel, guild or webhook) and every other id folded; reactions share one bucket."""
    major = _MAJOR.match(path)
    head = major.group(0) if major else ""
    tail = re.sub(r"/\d+", "/:id", path[len(head):])
    if "/reactions/" in tail:
        tail = tail.split("/reactions/", 1)[0] + "/reactions"
    return f"{method} {head}{tail}"


class Rest:
    def __init__(self, token: Secret, base: str = API, *, proxy: str | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self.web = Web(base, headers={"Authorization": f"Bot {token.reveal()}", "User-Agent": USER_AGENT}, proxy=proxy,
                       timeout=30.0)
        self.cdn = Web(proxy=proxy, timeout=60.0)   # attachment URLs: never send the token there
        self._clock = clock
        self._sleep = sleep
        self._open_at: dict[str, float] = {}

    async def call(self, method: str, path: str, *, body: Any = None, files: Files | None = None,
                   headers: Mapping[str, str] | None = None, timeout: float | None = None) -> Reply:
        """Send one request when its bucket is open; the answer whatever its status. Raises
        `NotSent` (it never left) or `Lost` (it left and no answer came)."""
        key = bucket(method, path)
        wait = max(self._open_at.get(key, 0.0), self._open_at.get("global", 0.0)) - self._clock()
        if wait > 0:
            await self._sleep(wait)
        if files:
            form = {"payload_json": json.dumps(body)} if body is not None else {}
            reply = await self.web.request(method, path, form=form, files=files, headers=headers, timeout=timeout)
        else:
            reply = await self.web.request(method, path, json_body=body, headers=headers, timeout=timeout)
        self._learn(key, reply)
        return reply

    def _learn(self, key: str, reply: Reply) -> None:
        now = self._clock()
        if reply.headers.get("x-ratelimit-remaining") == "0":
            reset = Wait.parse(reply.headers.get("x-ratelimit-reset-after"), cap=60.0)
            if reset is not None:
                self._open_at[key] = now + reset.seconds
        if reply.status == 429:
            found = refusal(reply)
            if found.retry_after is not None:
                body = reply.json()
                scope = "global" if (isinstance(body, dict) and body.get("global") is True) or \
                    reply.headers.get("x-ratelimit-global") == "true" else key
                self._open_at[scope] = max(self._open_at.get(scope, 0.0), now + found.retry_after.seconds)
