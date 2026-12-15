"""Rapid messages from one sender become one turn, as `main` merged them.

Two windows hold a chat's text before it is sent to the session, and every arrival that joins the
burst moves the deadline (a debounce), joined with a newline (`main`'s `append_text`):

- the adapter's `Settle` (Telegram: a client splits a long paste into several messages, so a
  burst waits 0.18 s, 0.24 s or 1.5 s after the last part, 2 s after a part near the split size;
  photos sent one by one become one turn: 0.8 s after the last picture, `main`'s photo bursts);
- while a turn runs in `queue` mode, `main`'s busy debounce: 0.35 s after the last message, at most
  1.0 s after the first (`display.busy_text_debounce_seconds`, `busy_text_hard_cap_seconds`).

A message joins only a burst of the same sender with no other reply context (one merged turn has
room for one quoted message); anything else sends the held burst first, so order is kept. Every
message of a burst is already in the durable ledger, with its text, before its sink returns; a
burst the process dies holding is sent at the next start (`Ledger.unsent`).
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from hermes.gateway.types import Inbound, ReplyTarget, Settle


@dataclass(frozen=True, slots=True)
class Busy:
    """The busy debounce: *idle* after the last message, never past *cap* after the first."""

    idle: float = 0.35
    cap: float = 1.0


@dataclass(slots=True)
class Burst:
    session: str
    sender: str | None
    head: Inbound
    target: ReplyTarget
    request: str
    text: str
    settle: Settle | None
    busy: Busy | None
    first: float
    last: float
    last_len: int
    attachments: list[str] = field(default_factory=list)
    absorbed: list[str] = field(default_factory=list)
    timer: asyncio.TimerHandle | None = None
    waits: bool = False   # a part may not cut into the running turn: the burst is queued behind it
    last_picture: float | None = None   # when the last part carrying a picture arrived

    def deadline(self) -> float:
        due = self.first
        if self.settle is not None:
            due = max(due, self.last + self.settle.wait(len(self.text), self.last_len))
            if self.last_picture is not None:
                due = max(due, self.last_picture + self.settle.media)
        if self.busy is not None:
            due = max(due, min(self.last + self.busy.idle, self.first + self.busy.cap))
        return due

    def takes(self, inbound: Inbound) -> bool:
        if sender_of(inbound) != self.sender or self.sender is None:
            return False
        return not (self.head.reply_text and inbound.reply_text and self.head.reply_text != inbound.reply_text)


def sender_of(inbound: Inbound) -> str | None:
    return inbound.sender.id_alt or inbound.sender.id


type Flush = Callable[[Burst], Awaitable[None]]


class Bursts:
    """The held bursts, one per session at most; *flush* sends one (in the session's order)."""

    def __init__(self, flush: Flush, clock: Callable[[], float] = time.monotonic) -> None:
        self._flush = flush
        self._clock = clock
        self._held: dict[str, Burst] = {}

    def holding(self, session: str) -> bool:
        return session in self._held

    @property
    def held(self) -> bool:
        return bool(self._held)

    async def hold(self, session: str, inbound: Inbound, target: ReplyTarget, request: str, text: str, *,
                   settle: Settle | None, busy: Busy | None, attachments: tuple[str, ...] = (),
                   waits: bool = False) -> None:
        now = self._clock()
        burst = self._held.get(session)
        if burst is not None and burst.takes(inbound):
            burst.text = f"{burst.text}\n{text}" if burst.text else text
            burst.attachments += attachments
            burst.absorbed.append(request)
            burst.last, burst.last_len = now, len(text)
            burst.last_picture = now if attachments else burst.last_picture
            burst.settle, burst.busy = burst.settle or settle, burst.busy or busy
            burst.waits = burst.waits or waits
            self._arm(burst)
            return
        if burst is not None:
            await self.release(session)
        burst = Burst(session, sender_of(inbound), inbound, target, request, text, settle, busy, now, now, len(text),
                      list(attachments), waits=waits, last_picture=now if attachments else None)
        self._held[session] = burst
        self._arm(burst)

    async def release(self, session: str) -> None:
        """Send the session's held burst now (a command, another sender, a stop is next)."""
        burst = self._held.pop(session, None)
        if burst is None:
            return
        if burst.timer is not None:
            burst.timer.cancel()
        await self._flush(burst)

    def _arm(self, burst: Burst) -> None:
        if burst.timer is not None:
            burst.timer.cancel()
        loop = asyncio.get_running_loop()
        delay = max(0.0, burst.deadline() - self._clock())
        burst.timer = loop.call_later(delay, lambda: loop.create_task(self._due(burst)))

    async def _due(self, burst: Burst) -> None:
        if self._held.get(burst.session) is burst:
            await self.release(burst.session)

    async def close(self) -> None:
        for session in list(self._held):
            burst = self._held.pop(session)
            if burst.timer is not None:
                burst.timer.cancel()
