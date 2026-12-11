"""What decides which Discord actions a session sees: the bot's privileged intents, remembered on disk per
token, and the `discord.server_actions` allowlist. Read by the render (no network) and by the handler, which
alone asks Discord and writes the record.

The record is `<home>/cache/discord_capabilities.json`, `{token_key: {"caps": {...}, "ts": epoch}}`, the file
`main` writes, so a profile carried over keeps its answer. A record older than a day, or none, reads as the
permissive default: every action shown, a call-time 403 explains what is missing.
"""

import hashlib
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from hermes.core import fs
from hermes.core.json import JsonValue, as_object

logger = logging.getLogger(__name__)

TOKEN_VARIABLE: Final = "DISCORD_BOT_TOKEN"
MEMBERS_GATED: Final = frozenset({"member_info", "search_members"})   # need the GUILD_MEMBERS intent
CONTENT_SHAPED: Final = ("fetch_messages", "list_pins")              # blank `content` without MESSAGE_CONTENT
TTL_SECONDS: Final = 24 * 3600
# GET /applications/@me `flags`: each intent has a full bit and a *_LIMITED bit (bots in < 100 guilds).
_MEMBERS_FLAGS: Final = (1 << 14) | (1 << 15)
_CONTENT_FLAGS: Final = (1 << 18) | (1 << 19)


@dataclass(frozen=True, slots=True)
class Capabilities:
    members: bool              # GUILD_MEMBERS: member search and lookup work
    message_content: bool      # MESSAGE_CONTENT: messages carry their text
    detected: bool             # False: nobody has asked Discord yet (or it did not answer)

    @classmethod
    def from_flags(cls, flags: int) -> Capabilities:
        return cls(bool(flags & _MEMBERS_FLAGS), bool(flags & _CONTENT_FLAGS), True)

    def visible(self, actions: Sequence[str], allowed: tuple[str, ...] | None) -> list[str]:
        """*actions* (in schema order) this bot may be offered under the allowlist."""
        return [a for a in actions
                if (self.members or a not in MEMBERS_GATED) and (allowed is None or a in allowed)]


PERMISSIVE: Final = Capabilities(members=True, message_content=True, detected=False)


def token(environ: Mapping[str, str]) -> str:
    return (environ.get(TOKEN_VARIABLE) or "").strip()


def cache_file(home: Path) -> Path:
    return home / "cache" / "discord_capabilities.json"


def token_key(bot_token: str) -> str:
    """A key that names the token without revealing it."""
    return hashlib.sha256(bot_token.encode("utf-8")).hexdigest()[:16]


def _records(home: Path) -> dict[str, JsonValue]:
    value = fs.read_json(cache_file(home))
    return value if isinstance(value, dict) else {}


def cached(home: Path, bot_token: str, now: float) -> Capabilities | None:
    """The fresh record for *bot_token*, or None (missing, stale, or not a record)."""
    entry = as_object(_records(home).get(token_key(bot_token)))
    if entry is None:
        return None
    stamp = entry.get("ts", 0)
    if not isinstance(stamp, int | float | str):
        return None
    try:
        stale = now - float(stamp) > TTL_SECONDS
    except ValueError:
        return None
    caps = as_object(entry.get("caps"))
    if stale or caps is None or "has_members_intent" not in caps:
        return None
    # Read as `main` reads its record: truthiness, except that only an explicit false hides content.
    return Capabilities(bool(caps["has_members_intent"]), caps.get("has_message_content") is not False,
                        bool(caps.get("detected")))


def remember(home: Path, bot_token: str, caps: Capabilities, now: float) -> None:
    """Record a detected answer beside the other tokens' records. A write that fails leaves the old file."""
    records = _records(home)
    records[token_key(bot_token)] = {"caps": {"has_members_intent": caps.members,
                                              "has_message_content": caps.message_content,
                                              "detected": caps.detected}, "ts": now}
    path = cache_file(home)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fs.atomic_write(path, json.dumps(records))
    except OSError:
        logger.debug("discord capability record not written", exc_info=True)


def allowlist(raw: JsonValue, known: Sequence[str]) -> tuple[str, ...] | None:
    """`discord.server_actions` (a comma string or a list) as action names; None when unrestricted. Unknown
    names are dropped with a warning; a list naming nothing known allows nothing."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        items: list[JsonValue] = list(raw.split(","))
    elif isinstance(raw, list):
        items = raw
    else:
        logger.warning("discord.server_actions: unexpected type %s; ignoring.", type(raw).__name__)
        return None
    names = [str(item).strip() for item in items if str(item).strip()]
    unknown = [n for n in names if n not in known]
    if unknown:
        logger.warning("discord.server_actions: unknown action(s) ignored: %s. Known: %s", ", ".join(unknown),
                       ", ".join(known))
    return tuple(n for n in names if n in known)

