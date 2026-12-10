"""`hermes prompt-size` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C

NODES = (
    C(('prompt-size',),
      help='Show a byte breakdown of the system prompt + tool schemas',
      description='Report the fixed prompt budget for a fresh session: system prompt total, skills index, memory, user profile, and tool-schema JSON. Runs offline (no API call).',
      arguments=(
        A('--platform', default='cli', help='Platform to simulate (cli, telegram, discord, ...). Default: cli'),
        A('--json', action='store_true', help='Emit the breakdown as JSON'),
    )),
)
