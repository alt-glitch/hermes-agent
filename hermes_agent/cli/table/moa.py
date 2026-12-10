"""`hermes moa` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('moa',),
      help='Configure Mixture of Agents provider/model slots',
      description='Configure the provider/model set used by /moa <prompt>.',
      arguments=(
        S(dest='moa_command'),
    )),
    C(('moa', 'list'),
      aliases=('ls',),
      help='Show current MoA model slots'),
    C(('moa', 'configure'),
      aliases=('config',),
      help='Interactively pick MoA models',
      arguments=(
        A('name', nargs='?', help='Preset name to create or update'),
    )),
    C(('moa', 'delete'),
      aliases=('rm',),
      help='Delete a MoA preset',
      arguments=(
        A('name', help='Preset name to delete'),
    )),
)
