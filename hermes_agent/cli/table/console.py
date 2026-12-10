"""`hermes console` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import C

NODES = (
    C(('console',),
      help='Open the safe Hermes command console',
      description='Open a curated Hermes command REPL. This is not a raw shell and does not expose the full Hermes CLI.'),
)
