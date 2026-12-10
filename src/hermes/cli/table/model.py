"""`hermes model` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C

NODES = (
    C(('model',),
      help='Select default model and provider',
      description='Interactively select your inference provider and default model',
      arguments=(
        A('--refresh', action='store_true', help="Wipe the model picker disk cache and re-fetch every provider's live /v1/models list."),
        A('--portal-url', help='Portal base URL for Nous login (default: production portal)'),
        A('--inference-url', help='Inference API base URL for Nous login (default: production inference API)'),
        A('--client-id', help='OAuth client id to use for Nous login (default: hermes-cli)'),
        A('--scope', help='OAuth scope to request for Nous login'),
        A('--no-browser', action='store_true', help='Do not attempt to open the browser automatically during Nous login'),
        A('--timeout', default=15.0, type=float, help='HTTP request timeout in seconds for Nous login (default: 15)'),
        A('--ca-bundle', help='Path to CA bundle PEM file for Nous TLS verification'),
        A('--insecure', action='store_true', help='Disable TLS verification for Nous login (testing only)'),
    )),
)
