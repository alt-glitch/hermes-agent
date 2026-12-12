"""discord (the participation trio: fetch_messages, search_members, create_thread) and discord_admin (server
management), both over Discord's REST API with the bot's token.

Offered when `DISCORD_BOT_TOKEN` is set. The schema lists only the actions this bot may use: the members
intent (`discord_access`) and the `discord.server_actions` allowlist filter the action enum and its lines in
the description; a bot known to lack the message-content intent gets a note on the affected actions. A
schema with no action left drops the tool.
"""

import copy
import time
from collections.abc import Mapping
from pathlib import Path

from hermes.core.config.views import DiscordSection
from hermes.core.json import JsonObject, as_object, as_str, as_strings
from hermes.tools.registry.types import SurfaceContext, ToolSpec
from hermes.tools.specs import RenderContext, availability, fragments
from hermes.tools.specs import discord_access as access
from hermes.tools.specs.families import family_schemas

_M = "hermes.tools.specs.discord"
TOOLS = ("discord", "discord_admin")


def _enum(fn: Mapping[str, object]) -> tuple[str, ...]:
    params = as_object(fn.get("parameters")) or {}
    action = as_object((as_object(params.get("properties")) or {}).get("action")) or {}
    return as_strings(action.get("enum")) or ()


def actions(tool: str) -> tuple[str, ...]:
    """*tool*'s actions in schema order (the static schema is their one list)."""
    return _enum(family_schemas("discord")[tool])


def known_actions() -> tuple[str, ...]:
    return tuple(a for tool in TOOLS for a in actions(tool))


def available(ctx: SurfaceContext) -> bool:
    return ctx.platform == "discord" and bool(availability.env(ctx, access.TOKEN_VARIABLE))


def render(fn: JsonObject, rctx: RenderContext) -> JsonObject | None:
    ctx = rctx.surface
    bot_token = availability.env(ctx, access.TOKEN_VARIABLE)
    caps = access.cached(Path(availability.home_path(ctx)), bot_token, time.time()) or access.PERMISSIVE
    allowed = access.allowlist(ctx.config.view(DiscordSection).server_actions, known_actions())
    offered = _enum(fn)
    shown = caps.visible(offered, allowed)
    if not shown:
        return None
    hidden = tuple(f"  {name}(" for name in offered if name not in shown)
    description = "\n".join(line for line in (as_str(fn.get("description")) or "").split("\n")
                            if not line.startswith(hidden))
    blank = [name for name in access.CONTENT_SHAPED if name in shown]
    if blank and caps.detected and not caps.message_content:
        description += fragments()["discord"]["message_content_note"].replace("{names}", " and ".join(blank))
    rendered = copy.deepcopy(fn)
    params = as_object(rendered["parameters"]) or {}
    action = as_object((as_object(params.get("properties")) or {}).get("action")) or {}
    action["enum"] = list(shown)
    return {**rendered, "description": description}


def specs(s: Mapping[str, JsonObject]) -> tuple[ToolSpec, ...]:
    return tuple(ToolSpec(name, name, s[name], handler=f"hermes.tools.discord:{name}", available=f"{_M}:available",
                          render=f"{_M}:render") for name in TOOLS)
