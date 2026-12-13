"""A shared location as the agent's input (`main`'s `_handle_location_message` and `telegram_live_location`).

A pin or a place (`venue`) becomes text: main's note, the place's title and address (inert: a places provider wrote
them, not the user), the coordinates and a map link. A live location is one message Telegram keeps editing every
few seconds; its first pin is input, and an edit is input again only once the user moved at least 75 m from the last
position that was, or 15 minutes passed (measured on Telegram's `edit_date`). An edit without `live_period` is the
share stopping and carries nothing; an edit of a share this process never saw start (it began before a restart,
its pin already had its turn) only becomes the reference point (main #151333).
"""

import math
from collections import OrderedDict
from typing import Final

from telegram import Location, Message, Venue

from hermes.gateway.references import inert

MIN_METERS: Final = 75.0
MIN_SECONDS: Final = 900.0
_TRACKED: Final = 256   # memory bound only: one entry per live message still being edited


def text(location: Location, venue: Venue | None) -> str:
    lat, lon = location.latitude, location.longitude
    lines = ["[The user shared a location pin.]"]
    if venue is not None:
        lines += [inert(f"Venue: {venue.title}")] if venue.title else []
        lines += [inert(f"Address: {venue.address}")] if venue.address else []
    lines += [f"latitude: {lat}", f"longitude: {lon}", f"Map: https://www.google.com/maps/search/?api=1&query={lat},{lon}",
              "Ask what they'd like to find nearby (restaurants, cafes, etc.) and any preferences."]
    return "\n".join(lines)


class LiveShares:
    """The live locations being shared: where each last counted as input, and when."""

    def __init__(self) -> None:
        self._shares: OrderedDict[tuple[int, int], tuple[float, float, float]] = OrderedDict()

    def redundant(self, message: Message, location: Location) -> bool:
        """Whether this pin or edit is no new input (the same place, too soon; a share stopping)."""
        key = (message.chat_id, message.message_id)
        live = location.live_period is not None
        if message.edit_date is not None and not live:
            self._shares.pop(key, None)
            return True
        if not live:
            return False
        now = (message.edit_date or message.date).timestamp()
        here = (now, location.latitude, location.longitude)
        previous = self._shares.get(key)
        redundant = message.edit_date is not None and (previous is None or (
            now - previous[0] < MIN_SECONDS and _meters(previous[1:], here[1:]) < MIN_METERS))
        if not redundant or previous is None:
            self._shares[key] = here
            self._shares.move_to_end(key)
            while len(self._shares) > _TRACKED:
                self._shares.popitem(last=False)
        return redundant


def _meters(a: tuple[float, float], b: tuple[float, float]) -> float:
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(min(1.0, h)))
