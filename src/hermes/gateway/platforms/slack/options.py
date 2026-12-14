"""The Slack block of a profile's config, read once into a frozen value.

Each option is read the way `main` read it, from the platform block (`slack:` or
`platforms.slack[.extra]`, already merged into `PlatformSettings.extra`) and from the profile's
environment. For most options the `SLACK_*` variable wins over the file (`main`'s
`extra_or_secret`); `require_mention`, `mention_patterns` and `api_human_users` read the file
first. An unknown `allow_bots` value means `none`; a malformed mention pattern is skipped.
"""

import json
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from hermes.core.scalars import parse_bool

if TYPE_CHECKING:
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.slack")

type AllowBots = Literal["none", "mentions", "all"]


@dataclass(frozen=True, slots=True)
class Triggers:
    """Which reactions start a turn (`main`'s `reaction_triggers` opt-in): none unless *on*; with no *names*, any
    emoji on the bot's own messages; else those emoji names on any message."""

    on: bool = False
    names: frozenset[str] = frozenset()

    def route(self, name: str) -> bool:
        return self.on and (not self.names or name.strip(":") in self.names)


@dataclass(frozen=True, slots=True)
class Options:
    require_mention: bool = True
    strict_mention: bool = False
    thread_require_mention: bool = False
    ignore_other_user_mentions: bool = False
    disable_dms: bool = False
    free_channels: frozenset[str] = frozenset()
    allowed_channels: frozenset[str] = frozenset()
    mention_channels: frozenset[str] = frozenset()
    ignored_channels: frozenset[str] = frozenset()
    mention_patterns: tuple[re.Pattern[str], ...] = ()
    allow_bots: AllowBots = "none"
    api_human_users: frozenset[str] = frozenset()
    reply_in_thread: bool = True
    dm_threads: bool = True
    reply_broadcast: bool = False
    unfurl: Mapping[str, bool] | None = None
    markdown_blocks: bool = False
    reactions: bool = True
    status_text: str | None = None
    reaction_triggers: Triggers = Triggers()
    reaction_target: tuple[str, str] = ("", "")
    """Where a reaction's turn goes instead of the reacted-to thread: (channel, thread), thread optional."""

    def free(self, channel: str) -> bool:
        """A channel whose messages need no mention."""
        return channel not in self.mention_channels and (channel in self.free_channels or not self.require_mention)

    @classmethod
    def parse(cls, settings: PlatformSettings) -> Options:
        extra = settings.extra

        def env_first(key: str, env: str, *, blank_is_unset: bool = True) -> Any:
            value = settings.env(env)
            if value is not None and value.strip():
                return value
            raw = extra.get(key)
            return None if raw is None or (blank_is_unset and isinstance(raw, str) and not raw.strip()) else raw

        def flag(key: str, env: str) -> bool:
            raw = env_first(key, env, blank_is_unset=False)
            return str(raw).strip().lower() in ("true", "1", "yes", "on") if isinstance(raw, str) else bool(raw)

        def channels(key: str, env: str) -> frozenset[str]:
            raw = env_first(key, env, blank_is_unset=False)
            parts = raw if isinstance(raw, list) else str(raw).split(",") if raw is not None else []
            return frozenset(str(part).strip() for part in parts if str(part).strip())

        def extra_flag(key: str, default: bool) -> bool:
            raw = extra.get(key)
            return default if raw is None else str(raw).strip().lower() in ("1", "true", "yes", "on")

        mention = extra.get("require_mention")
        bots = str(env_first("allow_bots", "SLACK_ALLOW_BOTS") or "none").strip().lower()
        if bots not in ("none", "mentions", "all"):
            log.warning("slack: unknown allow_bots=%r; treating it as 'none'", bots)
            bots = "none"
        humans = extra.get("api_human_users")
        if humans is None:
            humans = settings.env("SLACK_API_HUMAN_USERS", "") or ""
        return cls(
            require_mention=parse_bool(settings.env("SLACK_REQUIRE_MENTION", "true") if mention is None else mention,
                                       default=True) is not False,
            strict_mention=flag("strict_mention", "SLACK_STRICT_MENTION"),
            thread_require_mention=flag("thread_require_mention", "SLACK_THREAD_REQUIRE_MENTION"),
            ignore_other_user_mentions=flag("ignore_other_user_mentions", "SLACK_IGNORE_OTHER_USER_MENTIONS"),
            disable_dms=flag("disable_dms", "SLACK_DISABLE_DMS"),
            free_channels=channels("free_response_channels", "SLACK_FREE_RESPONSE_CHANNELS"),
            allowed_channels=channels("allowed_channels", "SLACK_ALLOWED_CHANNELS"),
            mention_channels=channels("require_mention_channels", "SLACK_REQUIRE_MENTION_CHANNELS"),
            ignored_channels=channels("ignored_channels", "SLACK_IGNORED_CHANNELS"),
            mention_patterns=_patterns(extra.get("mention_patterns"), settings.env("SLACK_MENTION_PATTERNS")),
            allow_bots=bots,  # type: ignore[arg-type]
            api_human_users=frozenset(str(p).strip() for p in (humans if isinstance(humans, list | tuple | set)
                                                               else str(humans).split(",")) if str(p).strip()),
            reply_in_thread=parse_bool(extra.get("reply_in_thread"), default=True) is not False,
            dm_threads=extra_flag("dm_top_level_threads_as_sessions", True),
            reply_broadcast=parse_bool(extra.get("reply_broadcast"), default=False) is True,
            unfurl=_unfurl(extra),
            markdown_blocks=extra_flag("markdown_blocks", False),
            reactions=str(env_first("reactions", "SLACK_REACTIONS") or "true").lower() not in ("false", "0", "no"),
            status_text=settings.typing_text,
            reaction_triggers=_triggers(extra.get("reaction_triggers"), settings.env("SLACK_REACTION_TRIGGERS")),
            reaction_target=_target(extra.get("reaction_trigger_target"),
                                    settings.env("SLACK_REACTION_TRIGGER_TARGET", "")),
        )


def _triggers(configured: Any, env: str | None) -> Triggers:
    """`main`'s `_slack_reaction_triggers`: the file's value, else the variable; a boolean, a list, or text
    ("all"/"true"/"*", "false"/"off", or names split on commas and spaces, colons stripped)."""
    raw = configured if configured is not None else (env or None)
    if raw is None:
        return Triggers()
    if isinstance(raw, bool):
        return Triggers(on=raw)
    if isinstance(raw, list | tuple | set):
        return Triggers(True, frozenset(name for part in raw if (name := str(part).strip().strip(":"))))
    text = str(raw).strip()
    if not text or text.lower() in ("false", "0", "no", "off"):
        return Triggers()
    if text.lower() in ("true", "1", "yes", "on", "all", "*"):
        return Triggers(on=True)
    return Triggers(True, frozenset(name for part in re.split(r"[,\s]+", text) if (name := part.strip().strip(":"))))


def _target(configured: Any, env: str | None) -> tuple[str, str]:
    """`main`'s `_slack_reaction_trigger_target`: `C123` or `C123:<thread ts>`, the file's value first."""
    raw = configured if configured is not None else env
    channel, _, thread = str(raw or "").strip().partition(":")
    return channel.strip(), thread.strip()


def _patterns(configured: Any, env: str | None) -> tuple[re.Pattern[str], ...]:
    patterns = configured
    if patterns is None and env and env.strip():
        try:
            patterns = json.loads(env)
        except ValueError:
            patterns = [p.strip() for p in env.replace("\n", ",").split(",") if p.strip()]
    if isinstance(patterns, str):
        patterns = [patterns]
    compiled: list[re.Pattern[str]] = []
    for pattern in patterns if isinstance(patterns, list) else ():
        if isinstance(pattern, str) and pattern.strip():
            try:
                compiled.append(re.compile(pattern, re.IGNORECASE))
            except re.error as error:
                log.warning("slack: invalid mention pattern %r: %s", pattern, error)
    return tuple(compiled)


def _unfurl(extra: Mapping[str, Any]) -> Mapping[str, bool] | None:
    """Only the link-preview keys the user set (an unset key keeps Slack's default; junk is dropped)."""
    found: dict[str, bool] = {}
    for key in ("unfurl_links", "unfurl_media"):
        value = extra.get(key)
        if isinstance(value, bool):
            found[key] = value
        elif isinstance(value, str) and value.strip().lower() in ("1", "0", "true", "false", "yes", "no", "on", "off"):
            found[key] = value.strip().lower() in ("1", "true", "yes", "on")
    return found or None
