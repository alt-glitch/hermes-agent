"""`hermes memory` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('memory',),
      help='Configure external memory provider',
      description='Set up and manage external memory provider plugins.\n\nCatalog providers (e.g. honcho, hindsight, supermemory,\nmem0, openviking, holographic): hermes plugins install <name>.\n\nOnly one external provider can be active at a time.\nBuilt-in memory (MEMORY.md/USER.md) is always active.',
      arguments=(
        S(dest='memory_command'),
    )),
    C(('memory', 'setup'),
      help='Interactive provider selection and configuration',
      arguments=(
        A('provider', nargs='?', help='Provider to configure directly (e.g. honcho), skipping the picker'),
    )),
    C(('memory', 'status'),
      help='Show current memory provider config'),
    C(('memory', 'off'),
      help='Disable external provider (built-in only)'),
    C(('memory', 'reset'),
      help='Erase all built-in memory (MEMORY.md and USER.md)',
      arguments=(
        A('--yes', '-y', action='store_true', help='Skip confirmation prompt'),
        A('--target', default='all', choices=['all', 'memory', 'user'], help="Which store to reset: 'all' (default), 'memory', or 'user'"),
    )),
)
