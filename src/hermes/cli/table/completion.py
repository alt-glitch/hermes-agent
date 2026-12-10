"""`hermes completion` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes.cli.spec import A, C

NODES = (
    C(('completion',),
      handler='hermes.cli.commands.completion:main',
      help='Print shell completion script (bash, zsh, or fish)',
      arguments=(
        A('shell', nargs='?', default='bash', choices=['bash', 'zsh', 'fish'], help='Shell type (default: bash)'),
    )),
)
