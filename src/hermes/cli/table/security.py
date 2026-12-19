"""`hermes security`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S, handlers


class Security(Args):
    security_command: Annotated[str | None, S(dest='security_command', metavar='<subcommand>')]


class Audit(Args):
    json: Annotated[bool, A('--json', action='store_true', help='Emit machine-readable JSON instead of human-readable text')]
    fail_on: Annotated[str, A('--fail-on', default='critical', choices=['low', 'moderate', 'high', 'critical'], help='Exit non-zero when any finding meets this severity (default: critical)')]
    skip_venv: Annotated[bool, A('--skip-venv', action='store_true', help='Skip scanning the Hermes Python venv')]
    skip_plugins: Annotated[bool, A('--skip-plugins', action='store_true', help='Skip scanning plugin requirements files')]
    skip_mcp: Annotated[bool, A('--skip-mcp', action='store_true', help='Skip scanning pinned MCP servers in config.yaml')]


_security = handlers('hermes.cli.commands.security')

NODES = (
    C(('security',), handler=_security('bare'),
      help='Supply-chain audit (OSV.dev) for venv, plugins, and MCP servers',
      description='On-demand vulnerability scan against OSV.dev. Covers the Hermes venv (installed PyPI dists), Python deps declared by plugins under ~/.hermes/plugins/, and pinned npx/uvx MCP servers in config.yaml. Does NOT scan globally-installed packages or editor/browser extensions.',
      arguments=Security),
    C(('security', 'audit'), handler=_security('audit'),
      help='Run a one-shot supply-chain audit',
      description='Query OSV.dev for known vulnerabilities in installed components.',
      arguments=Audit),
)
