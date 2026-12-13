"""discord / discord_admin where `main` is not the judge: the bot token never leaves for another host (a
redirect is answered as Discord's refusal, not followed with the `Authorization` header), and an unreachable
Discord is an error result naming the reason, with no intents record written."""

from pathlib import Path

from tests.integration.standin_http import Reply, StandIn

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.discord import run
from hermes.tools.net import Endpoints
from hermes.tools.registry.types import ConversationState, Failed, ToolContext, ToolOutcome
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
    assert isinstance(result, ToolOutcome) and isinstance(result.end, Failed)
    assert result.content == '{"error": "Discord API error 302: "}'
    assert not access.cache_file(tmp_path).exists()


def test_an_unreachable_discord_is_an_error_result(tmp_path: Path) -> None:
    with StandIn() as stand:
        dead = stand.url
    result = run("discord", {"action": "fetch_messages", "channel_id": "1"}, _ctx(tmp_path),
                 Endpoints({"https://discord.com": dead}))
    assert isinstance(result, ToolOutcome) and isinstance(result.end, Failed)
    assert result.content.startswith('{"error": "Unexpected error: ') and TOKEN not in result.content
    assert not access.cache_file(tmp_path).exists()
