"""`hermes security`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C, S

NODES = (
    C(('security',),
      help='Supply-chain audit (OSV.dev) for venv, plugins, and MCP servers',
      description='On-demand vulnerability scan against OSV.dev. Covers the Hermes venv (installed PyPI dists), Python deps declared by plugins under ~/.hermes/plugins/, and pinned npx/uvx MCP servers in config.yaml. Does NOT scan globally-installed packages or editor/browser extensions.',
      arguments=(
        S(dest='security_command', metavar='<subcommand>'),
    )),
    C(('security', 'audit'),
      handler='hermes.cli.commands.security:audit',
      help='Run a one-shot supply-chain audit',
      description='Query OSV.dev for known vulnerabilities in installed components.',
      arguments=(
        A('--json', action='store_true', help='Emit machine-readable JSON instead of human-readable text'),
        A('--fail-on', default='critical', choices=['low', 'moderate', 'high', 'critical'], help='Exit non-zero when any finding meets this severity (default: critical)'),
        A('--skip-venv', action='store_true', help='Skip scanning the Hermes Python venv'),
        A('--skip-plugins', action='store_true', help='Skip scanning plugin requirements files'),
        A('--skip-mcp', action='store_true', help='Skip scanning pinned MCP servers in config.yaml'),
    )),
)
