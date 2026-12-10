"""`hermes status` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C

NODES = (
    C(('status',),
      help='Show status of all components',
      description='Display status of Hermes Agent components',
      arguments=(
        A('--full', '--all', action='store_true', help='Show every section (keys redacted) instead of the one-screen summary'),
        A('--deep', action='store_true', help='Run deep checks (implies --full; may take longer)'),
    )),
)
