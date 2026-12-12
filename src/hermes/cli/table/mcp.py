"""`hermes mcp`: its command paths, in the order its help lists them."""

from typing import Annotated, Literal

from hermes.cli.spec import A, Args, C, S


class Add(Args):
    name: Annotated[str, A('name', help='Server name (used as config key)')]
    target: Annotated[list[str], A('target', nargs='*', default=[], help='Endpoint URL or `-- <cmd> [args...]`')]
    url: Annotated[str | None, A('--url', help='HTTP/SSE endpoint URL')]
    mcp_command: Annotated[str | None, A('--command', help='Stdio command (e.g. npx)', dest='mcp_command')]
    args: Annotated[list[str], A('--args', nargs='...', default=[], help='Arguments for stdio command')]
    auth: Annotated[Literal['oauth', 'header'] | None, A('--auth', choices=['oauth', 'header'], help='Auth method')]
    preset: Annotated[str | None, A('--preset', help='Known MCP preset name')]
    env: Annotated[list[str], A('--env', nargs='*', default=[], help='Environment variables for stdio servers (KEY=VALUE)')]


class Remove(Args):
    name: Annotated[str, A('name', help='Server name to remove')]


class List(Args):
    as_json: Annotated[bool, A('--json', action='store_true', help='Output machine-readable JSON', dest='as_json')]


class Get(Args):
    name: Annotated[str, A('name', help='Server name to inspect')]
    as_json: Annotated[bool, A('--json', action='store_true', help='Output machine-readable JSON', dest='as_json')]
    probe: Annotated[bool, A('--probe', action='store_true', help='Connect live and list tools')]


class Test(Args):
    name: Annotated[str, A('name', help='Server name to test')]


class Configure(Args):
    name: Annotated[str, A('name', help='Server name to configure')]


class Login(Args):
    name: Annotated[str | None, A('name', nargs='?', help='Server name to authenticate (omit with --all)')]
    all: Annotated[bool, A('--all', action='store_true', help='Authenticate every OAuth server in config')]
    flow: Annotated[Literal['browser', 'device'] | None, A('--flow', choices=['browser', 'device'], help='OAuth flow: browser PKCE or RFC 8628 device code')]


class Logout(Args):
    name: Annotated[str | None, A('name', nargs='?', help='Server name to sign out (omit with --all)')]
    all: Annotated[bool, A('--all', action='store_true', help='Clear stored tokens for every server')]


class Enable(Args):
    name: Annotated[str, A('name', help='Server name to enable')]


class Disable(Args):
    name: Annotated[str, A('name', help='Server name to disable')]


NODES = (
    C(('mcp',),
      help='Manage MCP server connections',
      description="Manage MCP server connections.\n\nUse 'hermes mcp add <name> <url>' or 'hermes mcp add <name> -- <cmd...>' to connect a server.",
      handler='hermes.cli.commands.mcp.menu:main',
      arguments=(
        S(dest='mcp_action'),
    )),
    C(('mcp', 'add'),
      help='Add an MCP server',
      handler='hermes.cli.commands.mcp.install:add',
      arguments=Add),
    C(('mcp', 'remove'),
      aliases=('rm',),
      help='Remove an MCP server',
      handler='hermes.cli.commands.mcp.detail:remove',
      arguments=Remove),
    C(('mcp', 'list'),
      aliases=('ls',),
      help='List configured MCP servers',
      handler='hermes.cli.commands.mcp:list_servers',
      arguments=List),
    C(('mcp', 'get'),
      help='Show details for an MCP server',
      handler='hermes.cli.commands.mcp.detail:get',
      arguments=Get),
    C(('mcp', 'test'),
      help='Probe an MCP server connection (alias for `get --probe`)',
      handler='hermes.cli.commands.mcp.detail:test',
      arguments=Test),
    C(('mcp', 'configure'),
      aliases=('config',),
      help='Toggle tool selection',
      handler='hermes.cli.commands.mcp.selection:configure',
      arguments=Configure),
    C(('mcp', 'login'),
      aliases=('reauth',),
      help='Authenticate an OAuth MCP server',
      handler='hermes.cli.commands.mcp.auth:login',
      arguments=Login),
    C(('mcp', 'logout'),
      help='Clear stored OAuth tokens without removing config',
      handler='hermes.cli.commands.mcp.detail:logout',
      arguments=Logout),
    C(('mcp', 'enable'),
      help='Enable a configured or plugin MCP server',
      handler='hermes.cli.commands.mcp.detail:enable',
      arguments=Enable),
    C(('mcp', 'disable'),
      help='Disable a configured or plugin MCP server',
      handler='hermes.cli.commands.mcp.detail:disable',
      arguments=Disable),
)
