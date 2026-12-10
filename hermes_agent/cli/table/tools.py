"""`hermes tools` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('tools',),
      help='Configure which tools are enabled per platform',
      description="Enable, disable, or list tools for CLI, Telegram, Discord, etc.\n\nBuilt-in toolsets use plain names (e.g. web, memory).\nMCP tools use server:tool notation (e.g. github:create_issue).\n\nRun 'hermes tools' with no subcommand for the interactive configuration UI.",
      arguments=(
        A('--summary', action='store_true', help='Print a summary of enabled tools per platform and exit'),
        S(dest='tools_action'),
    )),
    C(('tools', 'list'),
      help='Show all tools and their enabled/disabled status',
      arguments=(
        A('--platform', default='cli', help='Platform to show (default: cli)'),
    )),
    C(('tools', 'disable'),
      help='Disable toolsets or MCP tools',
      arguments=(
        A('names', nargs='+', help='Toolset name (e.g. web) or MCP tool in server:tool form', metavar='NAME'),
        A('--platform', default='cli', help='Platform to apply to (default: cli)'),
    )),
    C(('tools', 'enable'),
      help='Enable toolsets or MCP tools',
      arguments=(
        A('names', nargs='+', help='Toolset name or MCP tool in server:tool form', metavar='NAME'),
        A('--platform', default='cli', help='Platform to apply to (default: cli)'),
    )),
    C(('tools', 'post-setup'),
      help="Run a provider's post-setup install hook (npm/pip/binary)",
      description='Run the install/bootstrap hook a tool backend declares — the\nsame step `hermes tools` runs after you pick a provider that\nneeds extra dependencies (browser Chromium, Lightpanda, cua-driver,\nKittenTTS/Piper, ddgs, xAI, Codex). Stable,\nnon-interactive target the dashboard spawns to drive backend\nsetup. Keys: chromium, lightpanda, cua_driver, kittentts,\npiper, ddgs, xai_grok, openai_codex.',
      arguments=(
        A('post_setup_key', help='Post-setup hook key (e.g. chromium, cua_driver, kittentts)', metavar='KEY'),
    )),
)
