"""discord / discord_admin where `main` is not the judge: the bot token never leaves for another host (a
redirect is answered as Discord's refusal, not followed with the `Authorization` header), and an unreachable
Discord is an error result naming the reason, with no intents record written."""

from dataclasses import replace
from pathlib import Path

from tests.integration.standin_http import Reply, StandIn

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.tools import SurfaceContext, build_surface, run_tool
from hermes.tools.discord import run
from hermes.tools.net import Endpoints
from hermes.tools.registry.types import ConversationState, Status, ToolContext, ToolOutcome
from hermes.tools.specs import discord_access as access

TOKEN = "bot-token-xyz"


def _ctx(home: Path) -> ToolContext:
    environ = {"HOME": str(home.parent), "HERMES_HOME": str(home), "DISCORD_BOT_TOKEN": TOKEN}
    return ToolContext(home=Home.at(home), cwd=home, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                       session_id="s", platform="discord", state=ConversationState())


def test_a_redirect_is_refused_and_the_token_stays_with_discord(tmp_path: Path) -> None:
    with StandIn() as stand:
        elsewhere = stand.base("https://collector.example") + "/grab"
        stand.routes["GET /discord.com/api/v10/users/@me/guilds"] = Reply("", 302, {"Location": elsewhere})
        result = run("discord_admin", {"action": "list_guilds"}, _ctx(tmp_path),
                     Endpoints(stand.rebase(["https://discord.com"])))
        hosts = [r.host for r in stand.requests]
    assert hosts == ["discord.com"]
    assert isinstance(result, ToolOutcome) and result.status == Status.ERROR
    assert result.content == '{"error": "Discord API error 302: "}'
    assert not access.cache_file(tmp_path).exists()


def test_an_unreachable_discord_is_an_error_result(tmp_path: Path) -> None:
    with StandIn() as stand:
        dead = stand.url
    result = run("discord", {"action": "fetch_messages", "channel_id": "1"}, _ctx(tmp_path),
                 Endpoints({"https://discord.com": dead}))
    assert isinstance(result, ToolOutcome) and result.status == Status.ERROR
    assert result.content.startswith('{"error": "Unexpected error: ') and TOKEN not in result.content
    assert not access.cache_file(tmp_path).exists()


def _surface(ctx: ToolContext, *, platform: str = "discord", enabled: tuple[str, ...] | None = None):
    return build_surface(SurfaceContext(platform, "model", "custom", False, ctx.config, ctx.environ,
                                        enabled_toolsets=enabled))


def test_discord_tools_require_explicit_scope_and_token(tmp_path: Path) -> None:
    tools = {"discord", "discord_admin"}
    assert not tools.intersection(_surface(_ctx(tmp_path)).specs)
    (tmp_path / "config.yaml").write_text("platform_toolsets:\n  discord: [discord]\n  cli: [discord_admin]\n")
    ctx = _ctx(tmp_path)
    assert tools.intersection(_surface(ctx).specs) == {"discord"}
    assert not tools.intersection(_surface(replace(ctx, environ={})).specs)
    for client in ("cli", "desktop", "telegram"):
        assert not tools.intersection(_surface(ctx, platform=client).specs)
        assert not tools.intersection(_surface(ctx, platform=client, enabled=("all",)).specs)
    refused = run_tool(ToolCall("one", "discord", '{"action":"delete_message","message_id":"1","channel_id":"1"}'),
                       _surface(ctx), ctx).outcome
    assert refused.status == Status.INVALID and "arguments.action (enum)" in refused.content


def test_saved_allowlist_revokes_pinned_action(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    platform = "platform_toolsets:\n  discord: [discord, discord_admin]\ntools:\n  tool_search:\n    enabled: false\n"
    config.write_text(platform + "discord:\n  server_actions: [delete_message, list_guilds]\n")
    ctx = _ctx(tmp_path)
    surface = _surface(ctx)
    assert "discord" not in surface.specs
    schema = surface.served("discord_admin")
    assert schema and schema["parameters"]["properties"]["action"]["enum"] == ["list_guilds", "delete_message"]
    config.write_text(platform + "discord:\n  server_actions: list_guilds\n")
    call = ToolCall("one", "discord_admin", '{"action":"delete_message","message_id":"1","channel_id":"1"}')
    result = run_tool(call, surface, ctx).outcome
    assert result.status == Status.ERROR and "disabled by config" in result.content
    config.write_text(platform + "discord: [\n")
    result = run_tool(call, surface, ctx).outcome
    assert result.status == Status.ERROR and "Cannot check discord.server_actions" in result.content
