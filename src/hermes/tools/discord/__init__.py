"""discord and discord_admin: a Discord server read and managed through the REST API with the bot's token.

- `rest`: `Rest` (one request to Discord's API, the token sent to discord.com only), `ApiError`, `Malformed`.
- `actions`: the fifteen actions, their 403 guidance, and `run(tool, args, ctx, endpoints)`.

Which actions a session is offered is `hermes.tools.specs.discord` (light).
"""

from collections.abc import Mapping

from hermes.core.json import JsonValue
from hermes.tools.discord.actions import run
from hermes.tools.net import DIRECT
from hermes.tools.registry.types import ToolContext, ToolOutcome

__all__ = ["discord", "discord_admin", "run"]


def discord(args: Mapping[str, JsonValue], ctx: ToolContext) -> str | ToolOutcome:
    return run("discord", args, ctx, DIRECT)


def discord_admin(args: Mapping[str, JsonValue], ctx: ToolContext) -> str | ToolOutcome:
    return run("discord_admin", args, ctx, DIRECT)
