"""`hermes mcp` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('mcp',),
      help='Manage MCP server connections',
      description="Manage MCP server connections.\n\nUse 'hermes mcp add <name> <url>' or 'hermes mcp add <name> -- <cmd...>' to connect a server.",
      arguments=(
        S(dest='mcp_action'),
    )),
    C(('mcp', 'add'),
      help='Add an MCP server',
      arguments=(
        A('name', help='Server name (used as config key)'),
        A('target', nargs='*', default=[], help='Endpoint URL or `-- <cmd> [args...]`'),
        A('--url', help='HTTP/SSE endpoint URL'),
        A('--command', help='Stdio command (e.g. npx)', dest='mcp_command'),
        A('--args', nargs='...', default=[], help='Arguments for stdio command'),
        A('--auth', choices=['oauth', 'header'], help='Auth method'),
        A('--preset', help='Known MCP preset name'),
        A('--env', nargs='*', default=[], help='Environment variables for stdio servers (KEY=VALUE)'),
    )),
    C(('mcp', 'remove'),
      aliases=('rm',),
      help='Remove an MCP server',
      arguments=(
        A('name', help='Server name to remove'),
    )),
    C(('mcp', 'list'),
      aliases=('ls',),
      help='List configured MCP servers',
      arguments=(
        A('--json', action='store_true', help='Output machine-readable JSON', dest='as_json'),
    )),
    C(('mcp', 'get'),
      help='Show details for an MCP server',
      arguments=(
        A('name', help='Server name to inspect'),
        A('--json', action='store_true', help='Output machine-readable JSON', dest='as_json'),
        A('--probe', action='store_true', help='Connect live and list tools'),
    )),
    C(('mcp', 'test'),
      help='Probe an MCP server connection (alias for `get --probe`)',
      arguments=(
        A('name', help='Server name to test'),
    )),
    C(('mcp', 'configure'),
      aliases=('config',),
      help='Toggle tool selection',
      arguments=(
        A('name', help='Server name to configure'),
    )),
    C(('mcp', 'login'),
      aliases=('reauth',),
      help='Authenticate an OAuth MCP server',
      arguments=(
        A('name', nargs='?', help='Server name to authenticate (omit with --all)'),
        A('--all', action='store_true', help='Authenticate every OAuth server in config'),
        A('--flow', choices=['browser', 'device'], help='OAuth flow: browser PKCE or RFC 8628 device code'),
    )),
    C(('mcp', 'logout'),
      help='Clear stored OAuth tokens without removing config',
      arguments=(
        A('name', nargs='?', help='Server name to sign out (omit with --all)'),
        A('--all', action='store_true', help='Clear stored tokens for every server'),
    )),
    C(('mcp', 'enable'),
      help='Enable a configured or plugin MCP server',
      arguments=(
        A('name', help='Server name to enable'),
    )),
    C(('mcp', 'disable'),
      help='Disable a configured or plugin MCP server',
      arguments=(
        A('name', help='Server name to disable'),
    )),
)
