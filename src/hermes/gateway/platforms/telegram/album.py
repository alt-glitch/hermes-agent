"""An album as one message (`main`'s `telegram_media_group.py`): Telegram sends each picture of an album as its own
message sharing a `media_group_id`; the gateway is to see one `Inbound` carrying every picture.

Items are held until `wait` seconds (`platforms.telegram.extra.media_group_wait_seconds`, 1.5 s, at most 10) after
the last one arrived, then given as one message: the first item's chat, sender, id and reply, every item's files in
order, and the captions merged as `main` merges them (`BasePlatformAdapter._merge_caption`: each caption once,
blank-line separated). The wait starts when an item arrives, before any file is downloaded (the gateway downloads
the album's files after), so a slow download never splits an album (main #74965, #150720).
"""

import asyncio
import dataclasses
import time
from typing import Final

from hermes.gateway.types import Inbound, MediaRef

WAIT_SECONDS: Final = 1.5
WAIT_CEILING: Final = 10.0


def merge_caption(existing: str, new: str) -> str:
    """*new* added below *existing* unless the same caption (stripped) is already one of its paragraphs."""
    if not existing:
        return new
    if new.strip() in [caption.strip() for caption in existing.split("\n\n")]:
        return existing
    return f"{existing}\n\n{new}".strip()


@dataclasses.dataclass(slots=True)
class Album:
    """The items of one album seen so far, and the update ids they came in (acknowledged once it is given)."""

    key: tuple[str, str]   # (chat id, media_group_id)
    head: Inbound
    text: str
    media: list[MediaRef]
    updates: list[int]
    last: float
    arrived: asyncio.Event = dataclasses.field(default_factory=asyncio.Event)   # set by each item after the first

    @classmethod
    def start(cls, key: tuple[str, str], inbound: Inbound, update: int) -> Album:
        return cls(key, inbound, inbound.text, list(inbound.media), [update], time.monotonic())

    def add(self, inbound: Inbound, update: int) -> None:
        if inbound.text:
            self.text = merge_caption(self.text, inbound.text)
        self.media.extend(inbound.media)
        self.updates.append(update)
        self.last = time.monotonic()
        self.arrived.set()

    def due(self, wait: float) -> float:
        """Seconds left until the album is given (0 when it is due)."""
        return max(0.0, self.last + wait - time.monotonic())

    def inbound(self) -> Inbound:
        return dataclasses.replace(self.head, text=self.text, media=tuple(self.media))


def wait_seconds(raw: object) -> float:
    """`media_group_wait_seconds` as `main` reads it: a number, at most `WAIT_CEILING`; else the default."""
    try:
        value = float(str(raw))
    except ValueError:
        return WAIT_SECONDS
    return min(value, WAIT_CEILING) if value >= 0 else WAIT_SECONDS
