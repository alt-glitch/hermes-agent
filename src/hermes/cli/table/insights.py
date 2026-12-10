"""`hermes insights` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C

NODES = (
    C(('insights',),
      help='Show usage insights and analytics',
      description='Analyze session history to show token usage, costs, tool patterns, and activity trends',
      arguments=(
        A('--days', default=30, type=int, help='Number of days to analyze (default: 30)'),
        A('--source', help='Filter by platform (cli, telegram, discord, etc.)'),
    )),
)
