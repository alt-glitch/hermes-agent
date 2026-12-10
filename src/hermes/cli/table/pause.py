"""`hermes pause` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C

NODES = (
    C(('pause',),
      help='Emergency stop: pause cron/kanban dispatch and new gateway turns',
      description='Engage the global emergency stop. Halts NEW work only — cron dispatch, kanban dispatch, and new gateway turns — until `hermes resume`. Interactive CLI, TUI and Desktop turns are gateway turns, so they are held too: each gets "Hermes is paused" with the reason. Turns already running finish; in-flight work is never killed.',
      arguments=(
        A('--reason', help='Optional reason stored in the sentinel and shown to users'),
    )),
)
