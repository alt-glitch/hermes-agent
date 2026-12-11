"""Where each watched conversation's cursor is kept between runs: `<home>/buzz/channel-cursors.json`,
the file `main` wrote, in its format (`{"identity", "relay", "channels": {id: {"chat_type",
"last_ts", "seen"}}}`), so a restart resumes where the last run stopped instead of skipping what
arrived while the gateway was down. Another identity's or relay's file is ignored (ids collide).
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
from collections import OrderedDict
from collections.abc import Mapping
from pathlib import Path

from hermes.gateway.platforms.buzz._inbound import KEEP, Channel

log = logging.getLogger("hermes.gateway.platforms.buzz")


def path_in(home: Path) -> Path:
    return home / "buzz" / "channel-cursors.json"


def load(path: Path, identity: str, relay: str) -> dict[str, Channel]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("identity") != identity or data.get("relay") != relay:
        return {}
    found: dict[str, Channel] = {}
    for channel_id, entry in (data.get("channels") or {}).items() if isinstance(data.get("channels"), dict) else ():
        if not isinstance(entry, dict):
            continue
        try:
            last = int(entry.get("last_ts") or 0)
        except (TypeError, ValueError):
            continue
        seen = entry.get("seen")
        ids = [str(i) for i in seen][-KEEP:] if isinstance(seen, list) else []
        found[str(channel_id)] = Channel(str(entry.get("chat_type") or "") or "group", last,
                                         OrderedDict((i, None) for i in ids))
    return found


def save(path: Path, identity: str, relay: str, channels: Mapping[str, Channel]) -> None:
    """Replace the file atomically; a failure is logged, never raised."""
    payload = {"identity": identity, "relay": relay, "channels": {
        channel_id: {"chat_type": c.chat_type or "group", "last_ts": c.last_ts, "seen": list(c.seen)}
        for channel_id, c in channels.items()}}
    temp: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".channel-cursors.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except OSError:
        log.debug("buzz: could not save the channel cursors", exc_info=True)
        if temp is not None:
            with contextlib.suppress(OSError):
                os.unlink(temp)
