"""`hermes egress`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S, handlers


class Egress(Args):
    egress_command: Annotated[str | None, S(dest='egress_command')]


class Install(Args):
    force: Annotated[bool, A('--force', action='store_true', help='Verify and repair the managed copy')]


class Setup(Args):
    tunnel_port: Annotated[int | None, A('--tunnel-port', type=int, help='Override the tunnel port (default 9090)')]
    from_bitwarden: Annotated[bool, A('--from-bitwarden', action='store_true', help='Treat secrets as managed by Bitwarden — discover provider keys from secrets.bitwarden config instead of the current env.  Fails loudly if BW is unreachable rather than silently falling back.')]
    no_bitwarden: Annotated[bool, A('--no-bitwarden', action='store_true', help='Explicitly switch credential_source back to env on re-setup (only meaningful when the previous setup used --from-bitwarden).')]
    rotate_tokens: Annotated[bool, A('--rotate-tokens', action='store_true', help='Mint fresh proxy tokens for every provider (default is to preserve tokens for providers that already had one — avoids 401-ing already-running sandboxes on re-setup).')]
    restart: Annotated[bool | None,
                       A('--restart', action='store_true', default=None, help='If a daemon is already running, restart it automatically after writing the new config/tokens (non-interactive default on a tty is to ask).'),
                       A('--no-restart', action='store_false', help="Do not restart a running daemon after setup; you'll need to run `hermes egress restart` yourself for changes to take effect.", dest='restart')]


class StatusArgs(Args):
    show_tokens: Annotated[bool, A('--show-tokens', action='store_true', help='Print the proxy tokens (default: redacted prefix only). Beware: tokens may persist in your shell history.')]


_egress = handlers('hermes.cli.commands.egress')

NODES = (
    C(('egress',),
      handler='hermes.cli.commands.group_help:main',
      help='Manage the iron-proxy egress credential-injection firewall',
      description='Manage iron-proxy, the optional TLS-intercepting egress firewall that swaps proxy tokens for real API credentials before outbound requests leave a sandbox.  Disabled by default.  See: https://hermes-agent.nousresearch.com/docs/user-guide/egress/iron-proxy',
      arguments=Egress),
    C(('egress', 'install'), handler=_egress('install'),
      help='Install the PM-pinned iron-proxy binary',
      arguments=Install),
    C(('egress', 'setup'), handler=_egress('setup'),
      help='Interactive wizard: install + CA + mint tokens + write config',
      arguments=Setup),
    C(('egress', 'start'), handler=_egress('start'),
      help='Start the managed iron-proxy'),
    C(('egress', 'stop'), handler=_egress('stop'),
      help='Stop the managed iron-proxy'),
    C(('egress', 'restart'), handler=_egress('restart'),
      help='Restart the managed iron-proxy (stop if running, then start)'),
    C(('egress', 'reload'), handler=_egress('reload'),
      help="Hot-reload the running daemon's ruleset from proxy.yaml (management API — no restart, no dropped connections)"),
    C(('egress', 'status'), handler=_egress('status'),
      help='Show proxy state and mappings',
      arguments=StatusArgs),
    C(('egress', 'disable'), handler=_egress('disable'),
      help='Turn off the proxy integration'),
    C(('egress', 'config'), handler=_egress('config'),
      help='Print the generated proxy.yaml path'),
)
