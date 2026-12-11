"""`hermes dashboard`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import SUPPRESS, A, Args, C, S


class Dashboard(Args):
    port: Annotated[int, A('--port', default=9119, type=int, help='Port (default 9119, 0 for auto-assign by OS)')]
    host: Annotated[str, A('--host', default='127.0.0.1', help='Host (default 127.0.0.1)')]
    insecure: Annotated[bool, A('--insecure', action='store_true', help='DEPRECATED / NO-OP. Formerly bypassed auth on a non-loopback bind. As of the June 2026 hardening it no longer disables authentication — a public bind always requires an auth provider (password or OAuth). Bind 127.0.0.1 + tunnel to keep it local.')]
    skip_build: Annotated[bool, A('--skip-build', action='store_true', help='Skip the web UI build step and serve the existing dist directly. Useful for non-interactive contexts (Windows Scheduled Tasks, CI) where pnpm may not be available. Pre-build with: pnpm --dir web run build')]
    isolated: Annotated[bool, A('--isolated', action='store_true', help='When launched from a named profile, run a dedicated server scoped to that profile instead of routing to the machine-level server. Default behavior is unified: profile launches attach to (or start) ONE machine-level server and preselect the profile.')]
    open_profile: Annotated[str, A('--open-profile', default='', help=SUPPRESS)]
    stop: Annotated[bool, A('--stop', action='store_true', help='Stop all running Hermes web server processes and exit')]
    status: Annotated[bool, A('--status', action='store_true', help='List running Hermes web server processes and exit')]
    no_open: Annotated[bool, A('--no-open', action='store_true', help="Don't open browser automatically")]
    external_supervisor: Annotated[bool, A('--external-supervisor', action='store_true', help=SUPPRESS)]
    tui: Annotated[bool, A('--tui', action='store_true', help=SUPPRESS)]
    dashboard_subcommand: Annotated[str | None, S(dest='dashboard_subcommand')]


class DashboardRegister(Args):
    name: Annotated[str | None, A('--name', help='Human-readable label for the dashboard (default: an auto-generated name)')]
    redirect_uri: Annotated[str | None, A('--redirect-uri', help='Optional public HTTPS OAuth redirect URI for the dashboard, e.g. https://hermes.example.com/auth/callback. Omit for localhost-only use.')]
    portal_url: Annotated[str | None, A('--portal-url', help='Override the Nous Portal base URL for registration (default: the portal you logged into). The access token must be valid at this portal. Also settable via HERMES_DASHBOARD_PORTAL_URL. Mainly for testing against a staging/preview portal.')]


class DashboardPassword(Args):
    username: Annotated[str | None, A('--username', help="Username to sign in with (default: the configured one, else 'admin')")]
    password_stdin: Annotated[bool, A('--password-stdin', action='store_true', help='Read the password from the first line of standard input (for scripts and UIs)')]


NODES = (
    C(('dashboard',),
      help='Start the web UI dashboard (deprecated)',
      description='Launch the Hermes Agent web dashboard for managing config, API keys, and sessions',
      epilog="`hermes dashboard` is deprecated: the gateway's Webapp (`hermes webapp`) and Hermes Desktop replace it. See what a move would do with `hermes gateway migrate --backends --apply --dry-run`.",
      arguments=Dashboard,
      handler='hermes.cli.commands.dashboard:main'),
    C(('dashboard', 'register'),
      help='Register a self-hosted dashboard with Nous Portal (writes the OAuth client ID to .env)',
      description='Register this install as a self-hosted dashboard with your Nous Portal account. Creates an OAuth client, writes HERMES_DASHBOARD_OAUTH_CLIENT_ID into ~/.hermes/.env, and prints how to engage the login gate. Requires being logged in (hermes setup).',
      arguments=DashboardRegister,
      handler='hermes.cli.commands.dashboard:main'),
    C(('dashboard', 'password'),
      help="Set or change the dashboard username and password (also the gateway Webapp's sign-in)",
      description="Set or change the username and password the dashboard sign-in asks for, on hermes dashboard / hermes serve and on the gateway's Webapp. Stores only a password hash (config.yaml, dashboard.basic_auth) and creates the signing secret when missing. Reads the password from a hidden prompt, or from standard input with --password-stdin; never from the command line. A running gateway or backend must be restarted to use it.",
      arguments=DashboardPassword,
      handler='hermes.cli.commands.dashboard:main'),
)
