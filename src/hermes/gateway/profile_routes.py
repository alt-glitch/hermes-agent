"""`gateway.profile_routes`: a chat one profile's bot receives, answered by another served profile.

A user with one Telegram bot and two profiles (`work`, `home`) points chats, threads, servers or
people at a profile: the bot that received the message keeps deciding who may talk (its own
allowlist and pairing store), and the turn runs in the routed profile, with its config, memory,
`state.db` and its own key namespace (`agent:work:...`), the reply going back through the bot that
received it when the routed profile has no bot of its own there (`main`'s `gateway/profile_routing.py`,
`gateway/session_identity.py`).

Matching is `main`'s: every discriminator a route names must hold (AND); the most specific route
wins (user 16, thread 8, chat 4, server 2); a chat route also matches a thread under that chat
(`ChatRef.parent_id`, Discord threads); a route applies only to messages its `bot_profile`'s bot
received (default: the default profile's bot, #104933); a route to a profile this gateway does not
serve drops the message rather than answer it in the wrong profile. Read from the launch profile's
`config.yaml` (where `main`'s multiplexed runner read it).
"""
from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from hermes.gateway.types import ChatRef, Sender

log = logging.getLogger("hermes.gateway.run")

_WHATSAPP = frozenset({"whatsapp", "whatsapp_cloud"})
_WHATSAPP_CHATS = ("@g.us", "@broadcast", "@newsletter")


@dataclass(frozen=True, slots=True)
class ProfileRoute:
    """One `profile_routes` entry, parsed. `bot_profile` None: the default profile's bot."""

    name: str
    platform: str
    profile: str
    guild_id: str | None = None
    chat_id: str | None = None
    thread_id: str | None = None
    user_id: str | None = None
    enabled: bool = True
    bot_profile: str | None = None

    @property
    def specificity(self) -> int:
        return (2 * bool(self.guild_id) + 4 * bool(self.chat_id) + 8 * bool(self.thread_id)
                + 16 * bool(self.user_id))

    def matches(self, chat: ChatRef, sender: Sender, receiving: str) -> bool:
        """Whether every discriminator this route names holds for a message *receiving*'s bot got."""
        if not self.enabled or self.platform != chat.platform or self.bot_profile != _bot(receiving):
            return False
        if self.user_id is not None and self.user_id != sender.id:
            return False
        if self.thread_id and self.thread_id != chat.thread_id:
            return False
        if self.chat_id and self.chat_id not in (chat.chat_id, chat.parent_id) and not (
                _same_whatsapp_person(chat.platform, self.chat_id, chat.chat_id)):
            return False
        return not (self.guild_id and self.guild_id != chat.scope_id)


@dataclass(frozen=True, slots=True)
class Routed:
    """Where a message goes: *profile* runs it; *route* is the entry that said so (None: no route
    matched, the receiving profile runs it)."""

    profile: str
    route: ProfileRoute | None = None


@dataclass(frozen=True, slots=True)
class Refused:
    """A route named a profile this gateway does not serve: the message is dropped, never answered
    in another profile."""

    route: ProfileRoute


def parse(raw: object) -> tuple[ProfileRoute, ...]:
    """The routes of `gateway.profile_routes`, most specific first; an entry that cannot route
    (no platform or profile, an invalid profile name, an empty `user_id`) is skipped with a warning."""
    from hermes.core.home import ProfileId

    if not isinstance(raw, list):
        return ()
    routes: list[ProfileRoute] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            continue
        name, platform, profile = str(entry.get("name") or ""), entry.get("platform"), entry.get("profile")
        if not platform or not profile:
            log.warning("Skipping profile route %s: missing platform or profile", name)
            continue
        try:
            profile = ProfileId.parse(profile).name
        except ValueError:
            log.warning("Skipping profile route %s: invalid profile name %r", name, profile)
            continue
        user = entry.get("user_id")
        if "user_id" in entry and (user is None or (isinstance(user, str) and not user.strip())):
            log.warning("Skipping profile route %s: user_id cannot be null or empty", name)
            continue
        enabled = entry.get("enabled", True)
        routes.append(ProfileRoute(
            name=name, platform=str(platform), profile=profile, guild_id=_id(entry.get("guild_id")),
            chat_id=_id(entry.get("chat_id")), thread_id=_id(entry.get("thread_id")), user_id=_id(user),
            enabled=enabled is not False and str(enabled).strip().lower() not in ("false", "no", "off", "0"),
            bot_profile=_bot(entry.get("bot_profile"))))
    routes.sort(key=lambda route: route.specificity, reverse=True)
    return tuple(routes)


def of_config(tree: Mapping[str, object]) -> tuple[ProfileRoute, ...]:
    gateway = tree.get("gateway")
    return parse(gateway.get("profile_routes")) if isinstance(gateway, Mapping) else ()


def match(routes: Iterable[ProfileRoute], chat: ChatRef, sender: Sender, receiving: str) -> ProfileRoute | None:
    """The most specific route for a message *receiving*'s bot got, or None."""
    return next((route for route in routes if route.matches(chat, sender, receiving)), None)


def decide(routes: Iterable[ProfileRoute], chat: ChatRef, sender: Sender, receiving: str,
           served: Iterable[str]) -> Routed | Refused:
    """Which served profile runs a message *receiving*'s bot got."""
    route = match(routes, chat, sender, receiving)
    if route is None:
        return Routed(receiving)
    if route.profile not in set(served):
        return Refused(route)
    return Routed(route.profile, route)


def _bot(value: object) -> str | None:
    """None for the default profile's bot, else the profile's name."""
    text = str(value or "").strip().lower()
    return None if not text or text == "default" else text


def _id(value: object) -> str | None:
    """A discriminator as text: YAML reads an unquoted numeric id as an int (`main` #86470); a float
    or a bool can never equal an inbound id, so it is kept as text with a warning."""
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    log.warning("Profile route discriminator %r (type %s) can never match an inbound id — quote it in "
                "config.yaml (e.g. chat_id: \"%s\").", value, type(value).__name__, value)
    return str(value)


def _same_whatsapp_person(platform: str, left: str, right: str | None) -> bool:
    """A WhatsApp number written with `+`, a device or a domain names the same person as the bare
    number the adapter keys by; groups, broadcasts and newsletters compare exactly."""
    from hermes.gateway.platforms.whatsapp._ids import bare

    if platform not in _WHATSAPP or not left or not right:
        return False
    if left.lower().endswith(_WHATSAPP_CHATS) or right.lower().endswith(_WHATSAPP_CHATS):
        return False
    return bool(bare(left)) and bare(left) == bare(right)
