"""`hermes uninstall` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import SUPPRESS, A, C

NODES = (
    C(('uninstall',),
      help='Uninstall Hermes Agent',
      description='Remove Hermes Agent from your system. Can keep configs/data for reinstall.',
      groups=(False, ),
      arguments=(
        A('--full', action='store_true', help='Full uninstall - remove everything including configs and data', mutex=1),
        A('--gui', action='store_true', help='Uninstall only the desktop Chat GUI, leaving the agent intact', mutex=1),
        A('--data', action='store_true', help="Remove only the active Hermes home's user data, leaving installed code intact — the one mode that works on Nix / bundled-app / Docker installs", mutex=1),
        A('--migrate-from-source', help='Bundle-safe cleanup of a managed source install at PATH (keeps all user data)', metavar='PATH', mutex=1),
        A('--keep-checkout', action='store_true', help='With --migrate-from-source: stop source gateway and remove shims/services, keep repo directory'),
        A('--force-stop', action='store_true', help='With --migrate-from-source: stop source gateway even while turns are active'),
        A('--json', action='store_true', help='Emit machine-readable JSON output (used with --migrate-from-source)'),
        A('--inspect-source-migration', action='store_true', help=SUPPRESS),
        A('--running-app-path', help=SUPPRESS),
        A('--bundle-version', help=SUPPRESS),
        A('--bundle-commit', help=SUPPRESS),
        A('--bundle-commit-date', type=int, help=SUPPRESS),
        A('--no-reregister-service', action='store_true', help=SUPPRESS),
        A('--gui-summary', action='store_true', help='Print a JSON summary of installed GUI/agent artifacts and exit (used by the desktop app to gate uninstall options)'),
        A('--yes', '-y', action='store_true', help='Skip confirmation prompts'),
        A('--dry-run', action='store_true', help='Print what uninstall would remove without changing anything'),
        A('--desktop-userdata', help=SUPPRESS),
    )),
)
