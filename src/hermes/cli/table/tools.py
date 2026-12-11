"""`hermes tools`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S


class ToolsList(Args):
    platform: Annotated[str, A('--platform', default='cli', help='Platform to show (default: cli)')]


class ToolsDisable(Args):
    names: Annotated[list[str], A('names', nargs='+', help='Toolset name (e.g. web) or MCP tool in server:tool form', metavar='NAME')]
    platform: Annotated[str, A('--platform', default='cli', help='Platform to apply to (default: cli)')]


class ToolsEnable(Args):
    names: Annotated[list[str], A('names', nargs='+', help='Toolset name or MCP tool in server:tool form', metavar='NAME')]
    platform: Annotated[str, A('--platform', default='cli', help='Platform to apply to (default: cli)')]


class Tools(Args):
    summary: Annotated[bool, A('--summary', action='store_true', help='Print a summary of enabled tools per platform and exit')]
    tools_action: Annotated[str | None, S(dest='tools_action')]


NODES = (
    C(('tools',),
      handler='hermes.cli.commands.tools:main',
      help='Configure which tools are enabled per platform',
      description="Enable, disable, or list tools for CLI, Telegram, Discord, etc.\n\nBuilt-in toolsets use plain names (e.g. web, memory).\nMCP tools use server:tool notation (e.g. github:create_issue).\n\nRun 'hermes tools' with no subcommand for the interactive configuration UI.",
      arguments=Tools),
    C(('tools', 'list'),
      handler='hermes.cli.commands.tools:list_toolsets',
      help='Show all tools and their enabled/disabled status',
      arguments=ToolsList,
    ),
    C(('tools', 'disable'),
      handler='hermes.cli.commands.tools:disable',
      help='Disable toolsets or MCP tools',
      arguments=ToolsDisable,
    ),
    C(('tools', 'enable'),
      handler='hermes.cli.commands.tools:enable',
      help='Enable toolsets or MCP tools',
      arguments=ToolsEnable,
    ),
    C(('tools', 'post-setup'),
      help="Run a provider's post-setup install hook (npm/pip/binary)",
      description='Run the install/bootstrap hook a tool backend declares — the\nsame step `hermes tools` runs after you pick a provider that\nneeds extra dependencies (browser Chromium, Lightpanda, cua-driver,\nKittenTTS/Piper, ddgs, xAI, Codex). Stable,\nnon-interactive target the dashboard spawns to drive backend\nsetup. Keys: chromium, lightpanda, cua_driver, kittentts,\npiper, ddgs, xai_grok, openai_codex.',
      arguments=(
        A('post_setup_key', help='Post-setup hook key (e.g. chromium, cua_driver, kittentts)', metavar='KEY'),
    )),
)
