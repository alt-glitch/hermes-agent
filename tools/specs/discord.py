"""Tool specs: discord, discord_admin. Schemas: ``discord.json``."""

from tools.spec import ToolSpec


def handle_discord(args, **kw):
    from tools.discord_tool import discord_core

    return discord_core(**{"action": "", **args})


def handle_discord_admin(args, **kw):
    from tools.discord_tool import discord_admin_handler

    return discord_admin_handler(**{"action": "", **args})


def _dynamic(schema_fn: str):
    """The schema follows the bot's privileged intents and the config action allowlist; with neither
    readable the tool is dropped."""
    def render(fn, ctx):
        try:
            from tools import discord_tool

            return getattr(discord_tool, schema_fn)()
        except Exception:
            return None
    return render


def specs(s):
    return (
        ToolSpec(
            name="discord",
            toolset="discord",
            schema=s["discord"],
            handler="tools.specs.discord:handle_discord",
            render=_dynamic("get_dynamic_schema_core"),
            available="tools.discord_tool:check_discord_tool_requirements",
            requires_env=("DISCORD_BOT_TOKEN",),
        ),
        ToolSpec(
            name="discord_admin",
            toolset="discord_admin",
            schema=s["discord_admin"],
            handler="tools.specs.discord:handle_discord_admin",
            render=_dynamic("get_dynamic_schema_admin"),
            available="tools.discord_tool:check_discord_tool_requirements",
            requires_env=("DISCORD_BOT_TOKEN",),
        ),
    )
