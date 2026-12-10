"""`hermes webapp` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('webapp',),
      help='Open the Hermes Desktop workspace in a browser',
      description='Open the Hermes Desktop workspace in a browser. The gateway serves it when webapp.enabled is true in config.yaml; this command turns that on when it is off, builds the bundle when needed, starts the gateway (restarting it once when it runs from before the change) and opens a one-use sign-in link.',
      groups=(False, ),
      arguments=(
        A('--host', help='Address the gateway serves the Webapp on, saved as webapp.host (default 127.0.0.1; an address beyond this machine needs sign-in)'),
        A('--port', type=int, help='Port the gateway serves the Webapp on, saved as webapp.port (default 9120)'),
        A('--no-open', action='store_true', help='Print the one-use link instead of opening a browser'),
        A('--force-build', action='store_true', help='Rebuild the Webapp bundle even when its build receipt is current'),
        A('--skip-build', action='store_true', help='Use the existing Webapp bundle as is'),
        A('--build-only', action='store_true', help='Build the Webapp bundle and stop', mutex=1),
        A('--status', action='store_true', help='Show whether the gateway is serving the Webapp', mutex=1),
        A('--sign-out', action='store_true', help='Sign out every Webapp tab (each needs a new link from hermes webapp)', mutex=1),
        S(),
    )),
    C(('webapp', 'register'),
      help='Register the gateway Webapp with Nous Portal for OAuth sign-in',
      description='Register a Nous Portal OAuth client for the gateway-served Webapp and save its registration under the gateway home (webapp/sign-in-registration.json). Never overwrites HERMES_DASHBOARD_OAUTH_CLIENT_ID in .env. Requires being logged into Nous Portal (hermes setup or hermes auth add nous).',
      groups=(False, ),
      arguments=(
        A('--lan', action='store_true', help='Register for LAN/Tailscale access (http://<ip>:<port>/auth/callback), set webapp.enabled: true and webapp.host (0.0.0.0 or existing specific IP), and clear webapp.public_url', mutex=1),
        A('--public-url', help='Register <URL>/auth/callback and save webapp.enabled: true and webapp.public_url in config.yaml', metavar='URL', mutex=1),
        A('--redirect-uri', help='Register an explicit OAuth callback URI (http(s)://.../auth/callback)', metavar='URI', mutex=1),
        A('--name', help='Human-readable label for the Webapp client (default: auto-generated webapp_<adj>_<noun>)'),
        A('--portal-url', help='Override the Nous Portal base URL (default: the portal you logged into or HERMES_DASHBOARD_PORTAL_URL)', metavar='URL'),
    )),
    C(('webapp', 'password'),
      help='Set or change the Webapp username and password',
      description='Set or change the username and password for the gateway Webapp sign-in gate. Stores only an scrypt password hash (config.yaml, dashboard.basic_auth) and creates a signing secret when missing. Reads the password from a hidden prompt, or from standard input with --password-stdin; never from the command line. Restart the gateway to apply changes.',
      arguments=(
        A('--username', help="Username to sign in with (default: the configured one, else 'admin')"),
        A('--password-stdin', action='store_true', help='Read the password from the first line of standard input (for scripts and UIs)'),
    )),
)
