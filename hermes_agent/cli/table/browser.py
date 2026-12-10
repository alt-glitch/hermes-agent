"""`hermes browser` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import SUPPRESS, A, C, S

NODES = (
    C(('browser',),
      help='Real-profile browsing helpers (close a browser locking its profile)',
      description='Helpers for real-profile browsing (browser.use_real_profile). close-profile terminates the browser process tree holding your default profile so Hermes can copy it — DESTRUCTIVE (unsaved tabs in that browser are lost). The agent runs this only after you approve closing the browser.',
      arguments=(
        S(dest='browser_action'),
    )),
    C(('browser', 'close-profile'),
      help="Close the browser locking your real profile (asks nothing — run only with the user's explicit OK; loses unsaved tabs)",
      arguments=(
        A('--browser', help='Override detected default browser (chrome/edge/brave/brave-origin/chromium)'),
    )),
    C(('browser', 'export-signins'),
      help=SUPPRESS,
      arguments=(
        A('--json', action='store_true'),
    )),
)
