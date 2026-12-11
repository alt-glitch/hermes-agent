"""`hermes logs`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C


class Logs(Args):
    log_name: Annotated[str, A('log_name', nargs='?', default='agent', help="Log to view: agent (default), errors, gateway, gui, desktop, update, handoff, or 'list' to show available files")]
    lines: Annotated[int, A('-n', '--lines', default=50, type=int, help='Number of lines to show (default: 50)')]
    follow: Annotated[bool, A('-f', '--follow', action='store_true', help='Follow the log in real time (like tail -f)')]
    level: Annotated[str | None, A('--level', help='Minimum log level to show (DEBUG, INFO, WARNING, ERROR)', metavar='LEVEL')]
    session: Annotated[str | None, A('--session', help='Filter lines containing this session ID substring', metavar='ID')]
    since: Annotated[str | None, A('--since', help='Show lines since TIME ago (e.g. 1h, 30m, 2d)', metavar='TIME')]
    component: Annotated[str | None, A('--component', help='Filter by component: gateway, agent, tools, cli, cron, gui', metavar='NAME')]


NODES = (
    C(('logs',),
      config_free=True,
      handler='hermes.cli.commands.logs:main',
      help='View and filter Hermes log files',
      formatter='raw_description',
      description='View, tail, and filter agent.log / errors.log / gateway.log / gui.log / desktop.log / update.log / desktop-update-handoff.log',
      epilog='Examples:\n    hermes logs                    Show last 50 lines of agent.log\n    hermes logs -f                 Follow agent.log in real time\n    hermes logs errors             Show last 50 lines of errors.log\n    hermes logs gateway -n 100     Show last 100 lines of gateway.log\n    hermes logs gui -f             Follow gui.log in real time\n    hermes logs desktop -f         Follow desktop.log (Electron app boot/backend)\n    hermes logs update             Show last 50 lines of update.log (hermes update mirror)\n    hermes logs handoff            Show last 50 lines of desktop-update-handoff.log\n    hermes logs --level WARNING    Only show WARNING and above\n    hermes logs --session abc123   Filter by session ID\n    hermes logs --component tools  Only show tool-related lines\n    hermes logs --since 1h         Lines from the last hour\n    hermes logs --since 30m -f     Follow, starting from 30 min ago\n    hermes logs list               List available log files with sizes\n',
      arguments=Logs,
    ),
)
