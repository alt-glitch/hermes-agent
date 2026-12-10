"""`hermes egress` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('egress',),
      help='Manage the iron-proxy egress credential-injection firewall',
      description='Manage iron-proxy, the optional TLS-intercepting egress firewall that swaps proxy tokens for real API credentials before outbound requests leave a sandbox.  Disabled by default.  See: https://hermes-agent.nousresearch.com/docs/user-guide/egress/iron-proxy',
      arguments=(
        S(dest='egress_command'),
    )),
    C(('egress', 'install'),
      help='Install the PM-pinned iron-proxy binary',
      arguments=(
        A('--force', action='store_true', help='Verify and repair the managed copy'),
    )),
    C(('egress', 'setup'),
      help='Interactive wizard: install + CA + mint tokens + write config',
      arguments=(
        A('--tunnel-port', type=int, help='Override the tunnel port (default 9090)'),
        A('--from-bitwarden', action='store_true', help='Treat secrets as managed by Bitwarden — discover provider keys from secrets.bitwarden config instead of the current env.  Fails loudly if BW is unreachable rather than silently falling back.'),
        A('--no-bitwarden', action='store_true', help='Explicitly switch credential_source back to env on re-setup (only meaningful when the previous setup used --from-bitwarden).'),
        A('--rotate-tokens', action='store_true', help='Mint fresh proxy tokens for every provider (default is to preserve tokens for providers that already had one — avoids 401-ing already-running sandboxes on re-setup).'),
        A('--restart', action='store_true', default=None, help='If a daemon is already running, restart it automatically after writing the new config/tokens (non-interactive default on a tty is to ask).'),
        A('--no-restart', action='store_false', help="Do not restart a running daemon after setup; you'll need to run `hermes egress restart` yourself for changes to take effect.", dest='restart'),
    )),
    C(('egress', 'start'),
      help='Start the managed iron-proxy'),
    C(('egress', 'stop'),
      help='Stop the managed iron-proxy'),
    C(('egress', 'restart'),
      help='Restart the managed iron-proxy (stop if running, then start)'),
    C(('egress', 'reload'),
      help="Hot-reload the running daemon's ruleset from proxy.yaml (management API — no restart, no dropped connections)"),
    C(('egress', 'status'),
      help='Show proxy state and mappings',
      arguments=(
        A('--show-tokens', action='store_true', help='Print the proxy tokens (default: redacted prefix only). Beware: tokens may persist in your shell history.'),
    )),
    C(('egress', 'disable'),
      help='Turn off the proxy integration'),
    C(('egress', 'config'),
      help='Print the generated proxy.yaml path'),
)
