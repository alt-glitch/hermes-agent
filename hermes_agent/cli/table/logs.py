"""`hermes logs` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C

NODES = (
    C(('logs',),
      help='View and filter Hermes log files',
      formatter='raw_description',
      description='View, tail, and filter agent.log / errors.log / gateway.log / gui.log / desktop.log / update.log / desktop-update-handoff.log',
      epilog='Examples:\n    hermes logs                    Show last 50 lines of agent.log\n    hermes logs -f                 Follow agent.log in real time\n    hermes logs errors             Show last 50 lines of errors.log\n    hermes logs gateway -n 100     Show last 100 lines of gateway.log\n    hermes logs gui -f             Follow gui.log in real time\n    hermes logs desktop -f         Follow desktop.log (Electron app boot/backend)\n    hermes logs update             Show last 50 lines of update.log (hermes update mirror)\n    hermes logs handoff            Show last 50 lines of desktop-update-handoff.log\n    hermes logs --level WARNING    Only show WARNING and above\n    hermes logs --session abc123   Filter by session ID\n    hermes logs --component tools  Only show tool-related lines\n    hermes logs --since 1h         Lines from the last hour\n    hermes logs --since 30m -f     Follow, starting from 30 min ago\n    hermes logs list               List available log files with sizes\n',
      arguments=(
        A('log_name', nargs='?', default='agent', help="Log to view: agent (default), errors, gateway, gui, desktop, update, handoff, or 'list' to show available files"),
        A('-n', '--lines', default=50, type=int, help='Number of lines to show (default: 50)'),
        A('-f', '--follow', action='store_true', help='Follow the log in real time (like tail -f)'),
        A('--level', help='Minimum log level to show (DEBUG, INFO, WARNING, ERROR)', metavar='LEVEL'),
        A('--session', help='Filter lines containing this session ID substring', metavar='ID'),
        A('--since', help='Show lines since TIME ago (e.g. 1h, 30m, 2d)', metavar='TIME'),
        A('--component', help='Filter by component: gateway, agent, tools, cli, cron, gui', metavar='NAME'),
    )),
)
