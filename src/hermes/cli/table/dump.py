"""`hermes dump` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C

NODES = (
    C(('dump',),
      help='Dump setup summary for support/debugging',
      description='Output a compact, plain-text summary of your Hermes setup that can be copy-pasted into Discord/GitHub for support context',
      arguments=(
        A('--show-keys', action='store_true', help='Show redacted API key prefixes (first/last 4 chars) instead of just set/not set'),
    )),
)
