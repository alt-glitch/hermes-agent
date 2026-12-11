"""Which Discord messages are for the bot, and where they are answered: `main`'s gates as data.

`Policy.read` parses the platform block (`discord:` in config.yaml, its `extra`) and the
profile's environment once, with `main`'s precedence: the environment variable wins over the
block, except `free_response_channels`, where a non-empty block value wins (the block carries the
config defaults, which `main`'s adapter never saw, so an empty default must not hide the
variable). Lists are CSV, a YAML list or a JSON list in a string. `Policy.route` decides one
message from what it saw (`Seen`): drop it,
answer it where it was written, or open a thread for it (Discord's auto-thread).

Access (who may talk to the agent) is the gateway's decision, not made here.
"""
from __future__ import annotations

import enum
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from hermes.core.scalars import parse_bool, parse_float, parse_int

MiB = 1024 * 1024


class Route(enum.Enum):
    DROP = "drop"
    HERE = "here"
    THREAD = "thread"


@dataclass(frozen=True, slots=True)
class Seen:
    """One message as the gates see it. `keys` are the channel's id, name and `#name`, and its
    parent's for a thread; `joined` marks a thread the bot has written in."""

    dm: bool
    keys: frozenset[str]
    thread: bool
    joined: bool
    bot: bool
    mentioned: bool         # the bot is among the mentions (a reply ping counts) or named inline
    inline: bool            # a literal `<@id>` token of the bot in the text
    others: bool            # someone other than the bot is mentioned
    other_bots: bool        # another bot is mentioned
    reply: bool             # a reply (Discord message type 19)


@dataclass(frozen=True, slots=True)
class Mentions:
    """Who the bot's messages may ping (`discord.allow_mentions`)."""

    everyone: bool = False
    roles: bool = False
    users: bool = True
    replied_user: bool = True

    def payload(self) -> dict[str, Any]:
        parse = [name for name, on in (("everyone", self.everyone), ("roles", self.roles),
                                         ("users", self.users)) if on]
        return {"parse": parse, "replied_user": self.replied_user}


@dataclass(frozen=True, slots=True)
class Policy:
    require_mention: bool = True
    thread_require_mention: bool = False
    free: frozenset[str] = frozenset()
    allowed: frozenset[str] = frozenset()
    ignored: frozenset[str] = frozenset()
    no_thread: frozenset[str] = frozenset()
    auto_thread: bool = True
    free_auto_thread: bool = False
    ignore_no_mention: bool = True
    allow_bots: str = "none"
    bots_inline: bool = True
    reactions: bool = True
    mentions: Mentions = Mentions()
    max_attachment: int = 32 * MiB
    slash_commands: bool = True
    sync: str = "safe"
    batch: float = 0.6
    batch_split: float = 2.0
    members_intent: bool = False

    @classmethod
    def read(cls, extra: Mapping[str, Any], env: Mapping[str, str]) -> Policy:
        def first(key: str, name: str) -> Any:
            value = env.get(name)
            return value if value not in (None, "") else extra.get(key)

        def flag(key: str, name: str, default: bool) -> bool:
            return parse_bool(first(key, name), default=default)

        free = extra.get("free_response_channels")
        inline = extra.get("bots_require_inline_mention")
        users = id_set(first("allow_from", "DISCORD_ALLOWED_USERS"))
        sync = str(env.get("DISCORD_COMMAND_SYNC_POLICY") or "safe").strip().lower()
        return cls(
            require_mention=flag("require_mention", "DISCORD_REQUIRE_MENTION", True),
            thread_require_mention=flag("thread_require_mention", "DISCORD_THREAD_REQUIRE_MENTION", False),
            free=id_set(free if free not in (None, "") else env.get("DISCORD_FREE_RESPONSE_CHANNELS")),
            allowed=id_set(first("allowed_channels", "DISCORD_ALLOWED_CHANNELS")),
            ignored=id_set(first("ignored_channels", "DISCORD_IGNORED_CHANNELS")),
            no_thread=id_set(first("no_thread_channels", "DISCORD_NO_THREAD_CHANNELS")),
            auto_thread=flag("auto_thread", "DISCORD_AUTO_THREAD", True),
            free_auto_thread=flag("free_response_auto_thread", "DISCORD_FREE_RESPONSE_AUTO_THREAD", False),
            ignore_no_mention=parse_bool(env.get("DISCORD_IGNORE_NO_MENTION"), default=True),
            allow_bots=str(first("allow_bots", "DISCORD_ALLOW_BOTS") or "none").strip().lower() or "none",
            bots_inline=(parse_bool(inline, default=False) if isinstance(inline, str)
                         else flag("bots_require_inline_mention", "DISCORD_BOTS_REQUIRE_INLINE_MENTION", True)),
            reactions=flag("reactions", "DISCORD_REACTIONS", True),
            mentions=_mentions(extra.get("allow_mentions"), env),
            max_attachment=_bytes(first("max_attachment_bytes", "DISCORD_MAX_ATTACHMENT_BYTES")),
            slash_commands=parse_bool(extra.get("slash_commands"), default=True),
            sync=sync if sync in ("safe", "bulk", "off") else "safe",
            batch=parse_float(env.get("HERMES_DISCORD_TEXT_BATCH_DELAY_SECONDS"), 0.6, lo=0.0, hi=60.0),
            batch_split=parse_float(env.get("HERMES_DISCORD_TEXT_BATCH_SPLIT_DELAY_SECONDS"), 2.0, lo=0.0, hi=60.0),
            members_intent=any(u != "*" and not u.isdigit() for u in users)
            or bool(id_set(first("allowed_roles", "DISCORD_ALLOWED_ROLES"))),
        )

    def route(self, seen: Seen) -> Route:
        """`main`'s admission and channel gates, in its order (bots, mentions of others, allowed
        and ignored channels, the mention requirement, then whether to open a thread)."""
        if seen.bot and not self._bot_admitted(seen):
            return Route.DROP
        if seen.dm:
            return Route.HERE
        in_thread = seen.thread and seen.joined and not self.thread_require_mention
        free = "*" in self.free or bool(seen.keys & self.free)
        if seen.others and not seen.mentioned and (seen.other_bots or (
                self.ignore_no_mention and not in_thread and not free)):
            return Route.DROP
        if self.allowed and "*" not in self.allowed and not seen.keys & self.allowed:
            return Route.DROP
        if "*" in self.ignored or seen.keys & self.ignored:
            return Route.DROP
        if self.require_mention and not free and not in_thread and not seen.mentioned:
            return Route.DROP
        if seen.thread or seen.reply or not self.auto_thread:
            return Route.HERE
        if seen.keys & self.no_thread or (free and not self.free_auto_thread):
            return Route.HERE
        return Route.THREAD

    def _bot_admitted(self, seen: Seen) -> bool:
        if self.allow_bots == "none":
            return False
        if self.allow_bots == "mentions" and not seen.mentioned:
            return False
        return seen.inline or not self.bots_inline


def id_set(value: object) -> frozenset[str]:
    """A list as users write it: CSV, a YAML list, or a JSON list in a string."""
    if value is None or value is False:
        return frozenset()
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
            if isinstance(parsed, list):
                return id_set(parsed)
        return frozenset(part.strip() for part in text.split(",") if part.strip())
    if isinstance(value, Iterable):
        return frozenset(str(item).strip() for item in value if str(item).strip())
    return frozenset({str(value).strip()})


def _mentions(block: Any, env: Mapping[str, str]) -> Mentions:
    configured = block if isinstance(block, Mapping) else {}

    def allowed(key: str, default: bool) -> bool:
        value = env.get(f"DISCORD_ALLOW_MENTION_{key.upper()}")
        return parse_bool(value if value not in (None, "") else configured.get(key), default=default)

    return Mentions(allowed("everyone", False), allowed("roles", False), allowed("users", True),
                    allowed("replied_user", True))


def _bytes(value: object) -> int:
    if value in (None, ""):
        return 32 * MiB
    return max(0, parse_int(value, 32 * MiB))
