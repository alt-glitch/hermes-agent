"""Writes to a chat: one lane per adapter (retry-after, dead chats), one write log per reply.

`Lane.write` is the only place a platform write is retried: a refusal that names a wait is tried
again after it, while the wait is short enough to hold a reply for (`INLINE_WAIT`); a refusal that
names none is tried again after `RETRY_GAPS` (a 5xx, a reset: `main` #91653); a refusal while the
platform's connection is down, or that dropped during the write (the supervisor's `Link`), waits
for the reconnect, up to `HOLD`, and does not count as an attempt, so a reply ready during an
outage is shown when the platform is back (`main`'s delivery ledger redelivered it after the
reconnect); a chat the platform says is gone is skipped until `DEAD_FOR` passes or a write to it
succeeds (`main` never retried a chat it marked dead, so a user who unblocked the bot heard nothing
until a restart). Every duration is on the monotonic clock. `Lane.turn` holds a chat for one
reply, so replies reach a chat in the order they were ready, whichever conversation wrote them.

`Reply` is what one assistant message occupies in one chat (GD-06, GD-07,
`formal/gateway_delivery/OutboundWriteNew.tla`). It keeps a write log, one `Part` per platform
message, each with the text the chat is known to show and its outcome. `show(text)` cuts the text
to the platform's budget and reconciles part by part: an OK part with the same text is left alone,
an OK part with other text is edited, a missing part is sent. An edit whose fate is unknown is
repeated (an edit is idempotent); a send whose fate is unknown is settled by `Adapter.resolve` where
the platform can, and otherwise sent again marked as a possible duplicate instead of silently
resent or left out: a final part whose send's fate is unknown is settled before the reply goes on,
once the platform is reachable again. A failed part stops the reply there, so a retry resumes from
it and never re-sends the head.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field

from hermes.core.text import split_message
from hermes.core.units import seconds
from hermes.gateway.adapter import Adapter
from hermes.gateway.process.supervisor import Link
from hermes.gateway.types import (
    AdapterCaps,
    Buttons,
    ChatRef,
    MediaKind,
    Origin,
    OutApproval,
    Outbound,
    Outcome,
    OutFile,
    PlatformMessageId,
    ReplyTarget,
    SendResult,
)

log = logging.getLogger("hermes.gateway.egress")

INLINE_WAIT = 60.0
ATTEMPTS = 3
RETRY_GAPS = (1.0, 4.0)   # before the second and the third attempt of a refusal that names no wait
HOLD = seconds(86400.0)           # how long a write waits for its platform to reconnect (`main`'s ledger kept a day)
DEAD_FOR = 3600.0
POSSIBLE_DUPLICATE = "(possible duplicate) "


class Lane:
    """One adapter's writes."""

    def __init__(self, adapter: Adapter, *, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 clock: Callable[[], float] = time.monotonic, link: Link | None = None) -> None:
        self.adapter = adapter
        self.link = link if link is not None else Link(up=True)
        self._sleep = sleep
        self._clock = clock
        self._dead: dict[tuple[str, str], float] = {}
        self._turns: dict[tuple[str, str | None], _Turn] = {}

    @property
    def caps(self) -> AdapterCaps:
        """The adapter's caps as they are now (a relay's are negotiated when it connects, after the lane exists)."""
        return self.adapter.caps

    def measure(self, text: str) -> int:
        """The length the platform counts for *text* once the adapter has rendered it."""
        return self.caps.length.measure(self.adapter.render(text))

    def cut(self, text: str, *, indicators: bool = True) -> list[str]:
        """*text* in parts that each fit one message after rendering, numbered ` (i/n)` when there
        are several. Rendering can only grow a part (escapes), so a part that overflows is cut
        again on its own with a proportionally smaller budget."""
        parts = self.pieces(text)[: self.caps.max_parts]
        if indicators and len(parts) > 1:
            parts = [f"{part} ({i}/{len(parts)})" for i, part in enumerate(parts, 1)]
        return parts

    def pieces(self, text: str) -> list[str]:
        """*text* cut to fit, before the `max_parts` cap and the indicators."""
        limit = self.caps.max_len
        if self.caps.length.measure(text) <= limit and self.measure(text) <= limit:
            return [text]
        count = self.caps.max_parts
        suffix = self.measure(f" ({count}/{count})") if count > 1 else 0
        room = max(1, limit - suffix)
        return self._fit(text, room, room)

    def _fit(self, text: str, budget: int, room: int) -> list[str]:
        measure = self.caps.length.measure
        out: list[str] = []
        for part in split_message(text, budget, len_fn=measure, indicators=False):
            size = self.measure(part)
            if size <= room or len(part) == 1:
                out.append(part)
            else:
                # A wrapper may expand the part again after cutting. Always shrink the
                # budget, including on small platforms, until a single character remains.
                smaller = max(1, min(measure(part) * room // size, budget * 3 // 4))
                out.extend(self._fit(part, smaller, room))
        return out

    @contextlib.asynccontextmanager
    async def turn(self, chat: ChatRef) -> AsyncGenerator[None]:
        """Hold *chat* (a thread is its own) for one reply: replies are shown one after the other
        in the order they asked, so an answer never overtakes an earlier one still on the wire,
        even when another conversation of the same chat wrote it (a `/new` in between)."""
        key = (chat.chat_id, chat.thread_id)
        turn = self._turns.setdefault(key, _Turn())
        turn.users += 1
        try:
            async with turn.lock:
                yield
        finally:
            turn.users -= 1
            if not turn.users:
                del self._turns[key]

    def dead(self, chat: ChatRef) -> bool:
        until = self._dead.get((chat.platform, chat.chat_id))
        return until is not None and self._clock() < until

    async def write(self, operation: Callable[[], Awaitable[SendResult]], chat: ChatRef, *,
                    patient: bool = True) -> SendResult:
        """Run one write; retry it after a short platform wait. *patient* False gives up at the
        first wait (a streaming preview: the next one carries the newer text anyway)."""
        if self.dead(chat):
            return SendResult.refused("the chat was gone at the last write", gone=True)
        attempt = 0
        while True:
            generation = self.link.generation
            try:
                result = await operation()
            except Exception as error:  # an adapter bug must not end the reply loop
                log.exception("%s write failed", chat.platform)
                result = SendResult.refused(f"{type(error).__name__}: {error}")
            if result.outcome is Outcome.OK:
                self._dead.pop((chat.platform, chat.chat_id), None)
                return result
            if result.gone:
                self._dead[(chat.platform, chat.chat_id)] = self._clock() + DEAD_FOR
                return result
            if result.outcome is not Outcome.REFUSED or not patient:
                return result
            if self.link.lost(generation):   # the outage refused it, not the platform
                if not await self.link.wait_up(HOLD):
                    return result
                continue
            wait = result.retry_after
            attempt += 1
            if attempt >= ATTEMPTS or (wait is not None and wait.seconds > INLINE_WAIT):
                return result
            await self._sleep(wait.seconds if wait is not None else RETRY_GAPS[attempt - 1])

    async def attach(self, target: ReplyTarget, path: str, kind: MediaKind, caption: str | None = None, *,
                     key: str = "", origin: Origin | None = None) -> SendResult | None:
        """One file as this platform sends its *kind* (a document where it has no such kind); None when it
        takes neither (nothing is written). *origin*: a scheduled job's file (`Outbound.origin`)."""
        kind = kind if kind in self.caps.files else MediaKind.DOCUMENT
        if kind not in self.caps.files:
            return None
        out = Outbound(target, key=key or f"file:{path}", native=OutFile(path, kind, caption), origin=origin)
        return await self.write(lambda: self.adapter.send(out), target.chat)


@dataclass(slots=True)
class _Turn:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    users: int = 0


@dataclass(slots=True)
class Part:
    text: str
    outcome: Outcome
    message_id: PlatformMessageId | None


@dataclass(slots=True)
class Reply:
    lane: Lane
    target: ReplyTarget
    key: str
    parts: list[Part] = field(default_factory=list)
    uncertain: bool = False        # a send of this reply may have landed unseen: later parts are marked
    failed: bool = False
    silent: bool = False           # no notification (progress lines, as `main`'s "important" mode)
    buttons: Buttons = ()          # under the last part
    approval: OutApproval | None = None   # the card's parts, for an adapter that draws it (one part only)
    wanted: int = 0
    origin: Origin | None = None   # a scheduled job's delivery (`Outbound.origin`)
    error: str | None = None       # what the platform said when it did not take the last part sent

    async def show(self, text: str, *, final: bool) -> bool:
        """Make the chat show *text* as this reply. True when every part is known to be shown."""
        caps = self.lane.caps
        if not final and not caps.edit:
            return False
        wanted = self.lane.cut(text, indicators=final)
        self.wanted = len(wanted)
        async with self.lane.turn(self.target.chat):
            for index, want in enumerate(wanted):
                if not await self._settle(index, want, final=final):
                    if final:
                        self.failed = True
                    return False
            if final and len(self.parts) > len(wanted):
                await self._drop_extra(len(wanted))
        return True

    async def _settle(self, index: int, want: str, *, final: bool) -> bool:
        """Make part *index* show *want*. A final part whose send's fate is unknown is asked about
        again once the platform is reachable: resolved where it can be, else sent again marked.
        Only a try during which the connection held counts against `ATTEMPTS`."""
        link, tries = self.lane.link, 0
        while True:
            generation = link.generation
            if await self._part(index, want, final=final, resolve=tries < ATTEMPTS - 1):
                return True
            if not final or index >= len(self.parts) or self.parts[index].outcome is not Outcome.UNKNOWN:
                return False
            if not link.lost(generation):
                tries += 1
                if tries >= ATTEMPTS:
                    return False
            if not await link.wait_up(HOLD):
                return False

    async def _part(self, index: int, want: str, *, final: bool, resolve: bool = True) -> bool:
        caps = self.lane.caps
        if index >= len(self.parts):
            return await self._send(index, want, replace=False)
        part = self.parts[index]
        if part.outcome is Outcome.UNKNOWN and caps.resolves and resolve:
            out = self._out(part.text, index)
            settled = await self.lane.write(lambda: self.lane.adapter.resolve(out), self.target.chat, patient=False)
            if settled.outcome is Outcome.UNKNOWN:
                return False
            part.outcome, part.message_id = settled.outcome, settled.message_id
        if part.outcome is Outcome.OK and part.text == want:
            return True
        if part.outcome is Outcome.OK and part.message_id is not None and caps.edit:
            return await self._edit(part, part.message_id, want, final=final)
        if part.outcome is Outcome.UNKNOWN:
            self.uncertain = True
        if not final:
            return False
        return await self._send(index, want, replace=True)

    async def _edit(self, part: Part, message_id: PlatformMessageId, want: str, *, final: bool) -> bool:
        chat = self.target.chat
        for _ in range(2):  # an unknown edit is settled by repeating it
            result = await self.lane.write(lambda: self.lane.adapter.edit(message_id, self._out(want, 0)), chat,
                                           patient=final)
            if result.outcome is Outcome.OK:
                part.text = want
                return True
            if result.outcome is Outcome.REFUSED:
                return False
        return False

    async def _send(self, index: int, want: str, *, replace: bool) -> bool:
        text = POSSIBLE_DUPLICATE + want if self.uncertain and replace else want
        result = await self.lane.write(lambda: self.lane.adapter.send(self._out(text, index)), self.target.chat)
        part = Part(want, result.outcome, result.message_id)
        if result.outcome is not Outcome.OK:
            self.error = result.error
        if replace:
            self.parts[index] = part
        else:
            self.parts.append(part)
        if result.outcome is Outcome.UNKNOWN:
            self.uncertain = True
        return result.outcome is Outcome.OK

    async def retract(self) -> None:
        """Delete every part the chat shows (where the platform can)."""
        await self._drop_extra(0)

    async def _drop_extra(self, keep: int) -> None:
        extra, self.parts = self.parts[keep:], self.parts[:keep]
        for part in extra:
            if part.outcome is Outcome.OK and part.message_id and self.lane.caps.delete:
                with contextlib.suppress(Exception):
                    await self.lane.adapter.delete(self.target.chat, part.message_id)

    def _out(self, text: str, index: int) -> Outbound:
        reply_to = self.target.reply_to if index == 0 else None
        last = index == self.wanted - 1
        return Outbound(target=ReplyTarget(self.target.chat, reply_to), text=text, key=f"{self.key}:{index}",
                        silent=self.silent, buttons=self.buttons if last else (),
                        native=self.approval if self.wanted == 1 else None, origin=self.origin)
