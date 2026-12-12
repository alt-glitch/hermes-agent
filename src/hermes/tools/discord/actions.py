"""The fifteen Discord actions behind discord and discord_admin, and the one call path they share.

Each action reads its arguments as the model sent them (an id is checked to be a snowflake before it goes
into a URL path), makes one request, and answers with a compact JSON summary of Discord's reply in `main`'s
key order. Refusals are `{"error": ...}`: no token, an action this tool or the allowlist does not offer, a
missing argument, a bad id, Discord's own refusal (a 403 carries guidance on the permission that is
missing: per-guild permissions are never checked ahead), the network.

After an action Discord answered, a bot whose intents were never recorded (or a day ago) is asked once
(GET /applications/@me) and the answer kept for the next session's schema (`specs.discord_access`).
"""

import json
import logging
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.config.views import DiscordSection
from hermes.core.json import JsonObject, JsonValue
from hermes.core.units import seconds
from hermes.tools.discord.rest import USER_AGENT, ApiError, Malformed, Rest, need, obj, objects
from hermes.tools.net import Endpoints, Http
from hermes.tools.registry.dispatch import tool_error
from hermes.tools.registry.types import Status, ToolContext, ToolOutcome
from hermes.tools.specs import discord as spec
from hermes.tools.specs import discord_access as access

logger = logging.getLogger(__name__)

Args = Mapping[str, JsonValue]

# What a call reads when the model leaves an argument out (one table for both tools, as the schema is one).
DEFAULTS: Final[Mapping[str, JsonValue]] = {
    "guild_id": "", "channel_id": "", "user_id": "", "role_id": "", "message_id": "", "query": "", "name": "",
    "limit": 50, "before": "", "after": "", "auto_archive_duration": 1440}
_SNOWFLAKE: Final = re.compile(r"[0-9]{1,20}")   # ASCII digits only: `\d` admits other scripts' digits
_CHANNEL_TYPES: Final = {0: "text", 2: "voice", 4: "category", 5: "announcement", 10: "announcement_thread",
                         11: "public_thread", 12: "private_thread", 13: "stage", 15: "forum", 16: "media"}
_CATEGORY: Final = 4
_PUBLIC_THREAD: Final = 11
_DETECT_TIMEOUT: Final = seconds(5.0)


class Invalid(Exception):
    """An argument the call cannot use; the text is what the model reads."""


def snowflake(value: JsonValue, name: str) -> str:
    text = str(value)
    if not _SNOWFLAKE.fullmatch(text):
        raise Invalid(f"Invalid Discord {name}: {value!r} (expected 1-20 digit numeric string)")
    return text


def _limit(value: JsonValue, default: int) -> str:
    """Discord pages at most 100; a value that is not a number reads as the default."""
    if isinstance(value, int | float | str):
        try:
            return str(min(int(value), 100))
        except (ValueError, OverflowError):
            pass
    return str(min(default, 100))


def _listing(key: str, items: list[JsonObject]) -> str:
    return json.dumps({key: items, "count": len(items)})


def _position(item: JsonObject) -> float:
    value = item.get("position", 0)
    return value if isinstance(value, int | float) else 0


# --- reads ----------------------------------------------------------------------------------------------


def _member(m: JsonObject, *, full: bool) -> JsonObject:
    user = obj(m.get("user"))
    row: JsonObject = {
        "user_id": user.get("id"), "username": user.get("username"), "display_name": user.get("global_name"),
        "nickname": m.get("nick")}
    if full:
        row["avatar"] = user.get("avatar")
    row |= {"bot": user.get("bot", False), "roles": m.get("roles", [])}
    if full:
        row |= {"joined_at": m.get("joined_at"), "premium_since": m.get("premium_since")}
    return row


def _message(m: JsonObject) -> JsonObject:
    author = obj(m.get("author"))
    return {
        "id": need(m, "id"), "content": m.get("content", ""),
        "author": {"id": author.get("id"), "username": author.get("username"),
                   "display_name": author.get("global_name"), "bot": author.get("bot", False)},
        "timestamp": m.get("timestamp"), "edited_timestamp": m.get("edited_timestamp"),
        "attachments": [{"filename": a.get("filename"), "url": a.get("url"), "size": a.get("size")}
                        for a in objects(m.get("attachments", []))],
        "reactions": [{"emoji": obj(r.get("emoji")).get("name"), "count": r.get("count", 0)}
                      for r in objects(m.get("reactions"))],
        "pinned": m.get("pinned", False)}


def list_guilds(rest: Rest, a: Args) -> str:
    return _listing("guilds", [
        {"id": need(g, "id"), "name": need(g, "name"), "icon": g.get("icon"), "owner": g.get("owner", False),
         "permissions": g.get("permissions")}
        for g in objects(rest.call("GET", "/users/@me/guilds"))])


def server_info(rest: Rest, a: Args) -> str:
    guild = snowflake(a["guild_id"], "guild_id")
    g = obj(rest.call("GET", f"/guilds/{guild}", params={"with_counts": "true"}))
    return json.dumps({
        "id": need(g, "id"), "name": need(g, "name"), "description": g.get("description"), "icon": g.get("icon"),
        "owner_id": g.get("owner_id"), "member_count": g.get("approximate_member_count"),
        "online_count": g.get("approximate_presence_count"), "features": g.get("features", []),
        "premium_tier": g.get("premium_tier"), "premium_subscription_count": g.get("premium_subscription_count"),
        "verification_level": g.get("verification_level")})


def _type_name(value: JsonValue) -> str:
    return _CHANNEL_TYPES.get(value, f"unknown({value})") if isinstance(value, int) else f"unknown({value})"


def list_channels(rest: Rest, a: Args) -> str:
    """Grouped by category (uncategorized first), categories and channels each by position."""
    guild = snowflake(a["guild_id"], "guild_id")
    channels = objects(rest.call("GET", f"/guilds/{guild}/channels"))
    categories = sorted((c for c in channels if need(c, "type") == _CATEGORY), key=_position)
    groups: dict[str | None, list[JsonObject]] = {None: [], **{str(need(c, "id")): [] for c in categories}}
    for ch in channels:
        if ch["type"] == _CATEGORY:
            continue
        parent = ch.get("parent_id")
        key = parent if isinstance(parent, str) and parent in groups else None
        groups[key].append({"id": need(ch, "id"), "name": ch.get("name", ""), "type": _type_name(ch["type"]),
                            "position": ch.get("position", 0), "topic": ch.get("topic"),
                            "nsfw": ch.get("nsfw", False)})
    for group in groups.values():
        group.sort(key=_position)
    result: list[JsonObject] = [{"category": None, "channels": list(groups[None])}] if groups[None] else []
    result += [{"category": {"id": c["id"], "name": need(c, "name")}, "channels": list(groups[str(c["id"])])}
               for c in categories]
    return json.dumps({"channel_groups": result, "total_channels": sum(len(g) for g in groups.values())})


def channel_info(rest: Rest, a: Args) -> str:
    channel = snowflake(a["channel_id"], "channel_id")
    ch = obj(rest.call("GET", f"/channels/{channel}"))
    return json.dumps({
        "id": need(ch, "id"), "name": ch.get("name"), "type": _type_name(need(ch, "type")),
        "guild_id": ch.get("guild_id"), "topic": ch.get("topic"), "nsfw": ch.get("nsfw", False),
        "position": ch.get("position"), "parent_id": ch.get("parent_id"),
        "rate_limit_per_user": ch.get("rate_limit_per_user", 0), "last_message_id": ch.get("last_message_id")})


def _color(value: JsonValue) -> str | None:
    return f"#{value:06x}" if isinstance(value, int) and value else None


def list_roles(rest: Rest, a: Args) -> str:
    guild = snowflake(a["guild_id"], "guild_id")
    roles = sorted(objects(rest.call("GET", f"/guilds/{guild}/roles")), key=_position, reverse=True)
    return _listing("roles", [
        {"id": need(r, "id"), "name": need(r, "name"), "color": _color(r.get("color", 0)),
         "position": r.get("position", 0), "mentionable": r.get("mentionable", False),
         "managed": r.get("managed", False), "member_count": r.get("member_count"), "hoist": r.get("hoist", False)}
        for r in roles])


def member_info(rest: Rest, a: Args) -> str:
    guild, user = snowflake(a["guild_id"], "guild_id"), snowflake(a["user_id"], "user_id")
    return json.dumps(_member(obj(rest.call("GET", f"/guilds/{guild}/members/{user}")), full=True))


def search_members(rest: Rest, a: Args) -> str:
    """Members whose name starts with the query (needs the GUILD_MEMBERS intent)."""
    guild = snowflake(a["guild_id"], "guild_id")
    params = {"query": str(a["query"]), "limit": _limit(a["limit"], 20)}
    members = objects(rest.call("GET", f"/guilds/{guild}/members/search", params=params))
    return _listing("members", [_member(m, full=False) for m in members])


def fetch_messages(rest: Rest, a: Args) -> str:
    """`before` / `after` are message ids, for paging back and forward."""
    channel = snowflake(a["channel_id"], "channel_id")
    params = {"limit": _limit(a["limit"], 50)}
    for name in ("before", "after"):
        if a[name]:
            params[name] = snowflake(a[name], name)
    messages = objects(rest.call("GET", f"/channels/{channel}/messages", params=params))
    return _listing("messages", [_message(m) for m in messages])


def list_pins(rest: Rest, a: Args) -> str:
    channel = snowflake(a["channel_id"], "channel_id")
    pins = objects(rest.call("GET", f"/channels/{channel}/pins"))
    return _listing("pinned_messages", [
        {"id": need(m, "id"), "content": str(m.get("content", ""))[:200],
         "author": obj(m.get("author")).get("username"), "timestamp": m.get("timestamp")}
        for m in pins])


def create_thread(rest: Rest, a: Args) -> str:
    """Started from `message_id` when given, else a standalone public thread."""
    channel = snowflake(a["channel_id"], "channel_id")
    anchor = snowflake(a["message_id"], "message_id") if a["message_id"] else None
    body: JsonObject = {"name": a["name"], "auto_archive_duration": a["auto_archive_duration"]}
    if anchor is None:
        body["type"] = _PUBLIC_THREAD
    path = f"/channels/{channel}/messages/{anchor}/threads" if anchor else f"/channels/{channel}/threads"
    thread = obj(rest.call("POST", path, body=body))
    return json.dumps({"success": True, "thread_id": need(thread, "id"), "name": thread.get("name")})


def _write(method: str, route: str, done: str) -> Callable[[Rest, Args], str]:
    """A write with no body: *route* and *done* name the arguments in braces; each id in the route is checked
    in the order the route names them."""
    fields = re.findall(r"\{(\w+)\}", route)

    def action(rest: Rest, a: Args) -> str:
        ids = {name: snowflake(a[name], name) for name in fields}
        rest.call(method, route.format(**ids))
        return json.dumps({"success": True, "message": done.format(**ids)})
    return action


# --- the table ------------------------------------------------------------------------------------------

_NO_MANAGE = "Bot lacks MANAGE_MESSAGES permission in this channel"
_NO_HISTORY = "Bot cannot view this channel (missing VIEW_CHANNEL or READ_MESSAGE_HISTORY)."
_HIERARCHY = "Either the bot lacks MANAGE_ROLES, or the target role sits higher than the bot's highest role."


@dataclass(frozen=True, slots=True)
class Action:
    run: Callable[[Rest, Args], str]
    required: tuple[str, ...]
    forbidden: str | None = None       # what a 403 most likely means for this action


ACTIONS: Final[Mapping[str, Action]] = {
    "list_guilds": Action(list_guilds, ()),
    "server_info": Action(server_info, ("guild_id",)),
    "list_channels": Action(list_channels, ("guild_id",)),
    "channel_info": Action(channel_info, ("channel_id",), "Bot cannot view this channel (missing VIEW_CHANNEL)."),
    "list_roles": Action(list_roles, ("guild_id",)),
    "member_info": Action(member_info, ("guild_id", "user_id"),
                          "Bot cannot see this guild member (missing Server Members intent or insufficient "
                          "permissions)."),
    "search_members": Action(search_members, ("guild_id", "query"),
                             "Likely missing the Server Members privileged intent — enable it in the Discord "
                             "Developer Portal under your bot's settings."),
    "fetch_messages": Action(fetch_messages, ("channel_id",), _NO_HISTORY),
    "list_pins": Action(list_pins, ("channel_id",), _NO_HISTORY),
    "pin_message": Action(_write("PUT", "/channels/{channel_id}/pins/{message_id}", "Message {message_id} pinned."),
                          ("channel_id", "message_id"),
                          f"{_NO_MANAGE}. Ask the server admin to grant the bot a role that has MANAGE_MESSAGES, or "
                          "a per-channel overwrite."),
    "unpin_message": Action(_write("DELETE", "/channels/{channel_id}/pins/{message_id}",
                                   "Message {message_id} unpinned."), ("channel_id", "message_id"), f"{_NO_MANAGE}."),
    "delete_message": Action(_write("DELETE", "/channels/{channel_id}/messages/{message_id}",
                                    "Message {message_id} deleted."), ("channel_id", "message_id"),
                             f"{_NO_MANAGE}, or cannot view the channel/message."),
    "create_thread": Action(create_thread, ("channel_id", "name"),
                            "Bot lacks CREATE_PUBLIC_THREADS in this channel, or cannot view it."),
    "add_role": Action(_write("PUT", "/guilds/{guild_id}/members/{user_id}/roles/{role_id}",
                              "Role {role_id} added to user {user_id}."), ("guild_id", "user_id", "role_id"),
                       f"{_HIERARCHY} Roles can only be assigned below the bot's own position in the role "
                       "hierarchy."),
    "remove_role": Action(_write("DELETE", "/guilds/{guild_id}/members/{user_id}/roles/{role_id}",
                                 "Role {role_id} removed from user {user_id}."), ("guild_id", "user_id", "role_id"),
                          _HIERARCHY),
}


def _forbidden(name: str, body: str) -> str:
    hint = ACTIONS[name].forbidden
    base = f"Discord API 403 (forbidden) on '{name}'."
    return f"{base} {hint} (Raw: {body})" if hint else f"{base} (Raw: {body})"


def _failed(message: str, **extra: JsonValue) -> ToolOutcome:
    return ToolOutcome(tool_error(message, **extra), Status.ERROR)


def run(tool: str, args: Args, ctx: ToolContext, endpoints: Endpoints) -> str | ToolOutcome:
    """One call of *tool* (`discord` or `discord_admin`)."""
    if ctx.platform != "discord":
        return _failed("Discord actions require a Discord session.")
    bot_token = access.token(ctx.environ)
    if not bot_token:
        return _failed(f"{access.TOKEN_VARIABLE} not configured.")
    offered = spec.actions(tool)
    name = args.get("action", "")
    if not isinstance(name, str) or name not in offered:
        return _failed(f"Unknown action: {name}", available_actions=list(offered))
    # The conversation keeps its pinned schema and any managed restrictions. A later revocation on
    # disk still takes effect immediately, even when the model remembers an older list of actions.
    try:
        current = ConfigStore(ctx.home.path).load(lookup=ctx.environ.get)
    except Unreadable:
        return _failed("Cannot check discord.server_actions. Fix config.yaml and try again.")
    known = spec.known_actions()
    for config in (ctx.config, current) if current is not ctx.config else (current,):
        allowed = access.allowlist(config.view(DiscordSection).server_actions, known)
        if allowed is not None and name not in allowed:
            return _failed(f"Action '{name}' is disabled by config (discord.server_actions). "
                           f"Allowed: {', '.join(allowed) if allowed else '<none>'}")
    action = ACTIONS[name]
    values = {key: args.get(key, default) for key, default in DEFAULTS.items()}
    if missing := [key for key in action.required if not values[key]]:
        return _failed(f"Missing required parameters for '{name}': {', '.join(missing)}")
    rest = Rest(Http(ctx.environ, cancel=ctx.cancel, user_agent=USER_AGENT), bot_token, endpoints)
    try:
        result = action.run(rest, values)
    except (Invalid, ValueError) as error:          # ValueError: an answer that is not JSON
        logger.warning("Invalid parameter in %s action '%s': %s", tool, name, error)
        return _failed(str(error))
    except ApiError as error:
        logger.warning("Discord API error in %s action '%s': %s", tool, name, error)
        return _failed(_forbidden(name, error.body) if error.status == 403 else str(error))
    except (OSError, Malformed) as error:
        logger.warning("Unexpected error in %s action '%s': %s", tool, name, error)
        return _failed(f"Unexpected error: {error}")
    _record_capabilities(rest, ctx)
    return result


def _record_capabilities(rest: Rest, ctx: ToolContext) -> None:
    """Ask for the bot's intents when no fresh answer is kept. A failure keeps the permissive default."""
    now = time.time()
    if access.cached(ctx.home.path, rest.token, now) is not None:
        return
    try:
        flags = obj(rest.call("GET", "/applications/@me", timeout=_DETECT_TIMEOUT)).get("flags", 0)
    except (ApiError, ValueError, OSError) as error:
        logger.info("Discord capability detection failed (%s); exposing all actions.", error)
        return
    caps = access.Capabilities.from_flags(flags if isinstance(flags, int) else 0)
    access.remember(ctx.home.path, rest.token, caps, now)
