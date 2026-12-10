"""`hermes serve` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import SUPPRESS, A, C

NODES = (
    C(('serve',),
      help='Start the Hermes backend server (headless; powers the desktop app and remote backends)',
      description='Run the Hermes backend server — the JSON-RPC/WebSocket gateway the desktop app and remote clients connect to. Headless: it never opens a browser UI.',
      epilog='`hermes serve` is deprecated as a way to host chats: the gateway is the supported backend for Hermes Desktop, the Webapp and the mobile apps.',
      arguments=(
        A('--port', default=9119, type=int, help='Port (default 9119, 0 for auto-assign by OS)'),
        A('--host', default='127.0.0.1', help='Host (default 127.0.0.1)'),
        A('--insecure', action='store_true', help='DEPRECATED / NO-OP. Formerly bypassed auth on a non-loopback bind. As of the June 2026 hardening it no longer disables authentication — a public bind always requires an auth provider (password or OAuth). Bind 127.0.0.1 + tunnel to keep it local.'),
        A('--skip-build', action='store_true', help='Skip the web UI build step and serve the existing dist directly. Useful for non-interactive contexts (Windows Scheduled Tasks, CI) where pnpm may not be available. Pre-build with: pnpm --dir web run build'),
        A('--isolated', action='store_true', help='When launched from a named profile, run a dedicated server scoped to that profile instead of routing to the machine-level server. Default behavior is unified: profile launches attach to (or start) ONE machine-level server and preselect the profile.'),
        A('--open-profile', default='', help=SUPPRESS),
        A('--stop', action='store_true', help='Stop all running Hermes web server processes and exit'),
        A('--status', action='store_true', help='List running Hermes web server processes and exit'),
        A('--no-open', action='store_true', default=True, help=SUPPRESS),
        A('--ssh-session-token-file', help='Read a one-shot Desktop SSH session token from PATH', metavar='PATH'),
        A('--ssh-owner-nonce', help='Identify a Desktop-owned SSH backend process', metavar='NONCE'),
    ),
      defaults={'no_open': True, 'headless_backend': True, 'command': 'serve'}),
)
