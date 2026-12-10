"""`hermes login` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C

NODES = (
    C(('login',),
      description='Deprecated. Use `hermes auth` to manage credentials, `hermes model` to select a provider, or `hermes setup` for full setup.',
      arguments=(
        A('--provider', help='(deprecated) Provider name; ignored — see `hermes model`'),
        A('--portal-url', help='Portal base URL (default: production portal)'),
        A('--inference-url', help='Inference API base URL (default: production inference API)'),
        A('--client-id', help='OAuth client id to use (default: hermes-cli)'),
        A('--scope', help='OAuth scope to request'),
        A('--no-browser', action='store_true', help='Do not attempt to open the browser automatically'),
        A('--timeout', default=15.0, type=float, help='HTTP request timeout in seconds (default: 15)'),
        A('--ca-bundle', help='Path to CA bundle PEM file for TLS verification'),
        A('--insecure', action='store_true', help='Disable TLS verification (testing only)'),
    )),
)
