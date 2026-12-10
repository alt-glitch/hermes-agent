"""`hermes journey` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import SUPPRESS, A, C, S

NODES = (
    C(('journey',),
      aliases=('learning', 'memory-graph'),
      help='Timeline of learned skills + memories over time',
      description='A terminal rendition of the desktop Star Map / Memory Graph: a timeline bar chart of learned skills and memories over time (oldest at top, newest at bottom) plus a playable constellation scrubber. Mirrors the TUI `/journey` overlay and the desktop panel.',
      arguments=(
        A('--reveal', default=1.0, type=float, help='Render the timeline built up to this point (0=oldest, 1=now).', metavar='0..1'),
        A('--play', action='store_true', help='Animate the build-up over time (Ctrl-C to stop).'),
        A('--fps', default=12, type=int, help='Animation frames per second for --play (default 12).'),
        A('--width', type=int, help='Override render width in columns.'),
        A('--height', type=int, help='Override render height in rows.'),
        A('--no-color', action='store_true', help='Disable color output.'),
        A('--force-color', action='store_true', help=SUPPRESS),
        A('--json', action='store_true', help='Print the raw graph payload as JSON and exit.'),
        S(dest='journey_action'),
    )),
    C(('journey', 'list'),
      help='List node ids (for delete/edit).',
      arguments=(
        A('--no-color', action='store_true'),
        A('--force-color', action='store_true', help=SUPPRESS),
    )),
    C(('journey', 'delete'),
      help='Delete a learned skill (archived) or memory by node id.',
      arguments=(
        A('node', help='Node id (skill name, or a memory id exactly as `journey list` prints it).'),
        A('-y', '--yes', action='store_true', help='Skip the confirmation prompt.'),
    )),
    C(('journey', 'edit'),
      help='Edit a learned skill or memory by node id in $EDITOR.',
      arguments=(
        A('node', help='Node id (skill name, or a memory id exactly as `journey list` prints it).'),
    )),
)
