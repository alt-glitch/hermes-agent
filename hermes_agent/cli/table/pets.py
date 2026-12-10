"""`hermes pets` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('pets',),
      help='Browse, install, and select petdex animated pets',
      description='Petdex (https://github.com/crafter-station/petdex) is a public gallery of animated sprite pets for coding agents. Install one and Hermes shows it reacting to agent activity across the CLI, TUI, and desktop app.',
      arguments=(
        S(dest='pets_command'),
    )),
    C(('pets', 'list'),
      help='Browse the petdex gallery',
      arguments=(
        A('query', nargs='?', default='', help='Filter by slug/name substring'),
        A('--installed', action='store_true', help='Only show installed pets'),
        A('--limit', default=40, type=int, help='Max rows (0 = all)'),
    )),
    C(('pets', 'install'),
      help='Install a pet from the gallery',
      arguments=(
        A('slug', help='Pet slug (e.g. boba)'),
        A('--force', action='store_true', help='Re-download even if present'),
        A('--select', action='store_true', help='Make it the active pet'),
    )),
    C(('pets', 'select'),
      help='Set the active pet (writes display.pet.*)',
      arguments=(
        A('slug', nargs='?', default='', help='Pet slug (omit for picker)'),
    )),
    C(('pets', 'show'),
      help='Animate the active pet in the terminal',
      arguments=(
        A('slug', nargs='?', default='', help='Pet slug (default: active)'),
        A('--state', default='', help='Single state: idle/run/review/failed/wave/jump'),
        A('--cycle', action='store_true', help='Cycle through all states'),
        A('--once', action='store_true', help='Play once instead of looping'),
        A('--mode', help='Override render mode (kitty/iterm/sixel/unicode/auto)'),
        A('--scale', default=0, type=float, help='Override scale (0 = config)'),
    )),
    C(('pets', 'off'),
      help='Disable the pet display'),
    C(('pets', 'scale'),
      help='Resize the pet everywhere (display.pet.scale)',
      arguments=(
        A('factor', help='Scale factor, e.g. 0.5 (clamped 0.1–3.0)'),
    )),
    C(('pets', 'remove'),
      help='Delete an installed pet',
      arguments=(
        A('slug', help='Pet slug'),
    )),
    C(('pets', 'doctor'),
      help='Check pet setup + terminal graphics support'),
)
