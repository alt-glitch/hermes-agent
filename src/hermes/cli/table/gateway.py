"""`hermes gateway`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import SUPPRESS, A, Args, C, S


class Gateway(Args):
    gateway_command: Annotated[str | None, S(dest='gateway_command')]
    accept_hooks: Annotated[bool | None, A('--accept-hooks', action='store_true', default=SUPPRESS, help='Auto-approve unseen shell hooks without a TTY prompt (equivalent to HERMES_ACCEPT_HOOKS=1 / hooks_auto_accept: true).')]


class GatewayRun(Args):
    verbose: Annotated[int, A('-v', '--verbose', action='count', default=0, help='Increase stderr log verbosity (-v=INFO, -vv=DEBUG)')]
    quiet: Annotated[bool, A('-q', '--quiet', action='store_true', help='Suppress all stderr log output')]
    replace: Annotated[bool, A('--replace', action='store_true', help='Replace any existing gateway instance (useful for systemd)')]
    force: Annotated[bool, A('--force', action='store_true', help='Start a foreground gateway even when a systemd/launchd/s6 service already supervises this profile. Without --force, the command refuses because a second dispatcher escapes the service and can corrupt shared gateway state.')]
    no_supervise: Annotated[bool, A('--no-supervise', action='store_true', help="Inside the s6-overlay Docker image, normally `gateway run` is automatically redirected to the supervised s6 service (so the gateway gets auto-restart on crash, plus a supervised dashboard if HERMES_DASHBOARD is set). Pass --no-supervise to opt out and get the historical pre-s6 foreground behavior: the gateway is the container's main process and the container exits with the gateway's exit code. No effect outside an s6 container.")]
    external_supervisor: Annotated[bool, A('--external-supervisor', action='store_true', help='Declare that an external process manager owns this foreground gateway. In-chat restarts and updates exit back to that manager instead of spawning a detached replacement. Use this when a launchd/systemd wrapper strips its native environment markers.')]
    idle_exit: Annotated[bool, A('--idle-exit', action='store_true', help=SUPPRESS)]
    sessions_only: Annotated[bool, A('--sessions-only', action='store_true', help=SUPPRESS)]
    accept_hooks: Annotated[bool | None, A('--accept-hooks', action='store_true', default=SUPPRESS, help='Auto-approve unseen shell hooks without a TTY prompt (equivalent to HERMES_ACCEPT_HOOKS=1 / hooks_auto_accept: true).')]


class GatewayEnsure(Args):
    json: Annotated[bool, A('--json', action='store_true', help='Emit one credential-free JSON result (default)')]
    timeout: Annotated[str, A('--timeout', default='60', help='Total startup deadline in seconds (default: 60)')]


class GatewayAttach(Args):
    json: Annotated[bool, A('--json', action='store_true', help='Emit one JSON result (default)')]
    start: Annotated[bool, A('--start', action='store_true', help='Start the gateway when none serves this profile', mutex=1)]
    recover: Annotated[bool, A('--recover', action='store_true', help="Discover first; start (or replace an older Hermes's) gateway only when it is not ready", mutex=1)]
    timeout: Annotated[str, A('--timeout', default='60', help='Start deadline in seconds for --start/--recover (default: 60)')]


class GatewayStart(Args):
    system: Annotated[bool, A('--system', action='store_true', help='Target the Linux system-level gateway service')]
    all: Annotated[bool, A('--all', action='store_true', help='Kill ALL stale gateway processes across all profiles before starting')]
    force: Annotated[bool, A('--force', action='store_true', help='Start a separate gateway for this profile even when the default multiplexer already serves it (not recommended: two pollers on one bot token, port conflicts)')]
    platform: Annotated[str | None, A('--platform', help=SUPPRESS)]


class GatewayStop(Args):
    system: Annotated[bool, A('--system', action='store_true', help='Target the Linux system-level gateway service')]
    all: Annotated[bool, A('--all', action='store_true', help='Stop ALL gateway processes across all profiles')]
    interrupt: Annotated[bool, A('-y', '--yes', '--interrupt', action='store_true', help='stop without asking even while sessions are live (turns, cron jobs, background delegations): they are interrupted. Without it the command names the live work and asks y/N (refuses when there is no terminal). --interrupt is the same flag', dest='interrupt')]


class GatewayRestart(Args):
    system: Annotated[bool, A('--system', action='store_true', help='Target the Linux system-level gateway service')]
    all: Annotated[bool, A('--all', action='store_true', help='Kill ALL gateway processes across all profiles before restarting')]
    force: Annotated[bool, A('--force', action='store_true', help='Start a separate gateway for this profile even when the default multiplexer already serves it (not recommended: two pollers on one bot token, port conflicts)')]
    interrupt: Annotated[bool, A('-y', '--yes', '--interrupt', action='store_true', help='restart without asking even while sessions are live (turns, cron jobs, background delegations): they are interrupted. Without it the command names the live work and asks y/N (refuses when there is no terminal). --interrupt is the same flag', dest='interrupt')]
    detach: Annotated[bool, A('--detach', action='store_true', help='Without an installed service, start the replacement in the background (as `gateway ensure` does) instead of in this terminal; used by apps that run the restart as a short-lived client')]
    platform: Annotated[str | None, A('--platform', help=SUPPRESS)]


class GatewayStatus(Args):
    deep: Annotated[bool, A('--deep', action='store_true', help='Deep status check')]
    full: Annotated[bool, A('-l', '--full', action='store_true', help='Show full, untruncated service/log output where supported')]
    system: Annotated[bool, A('--system', action='store_true', help='Target the Linux system-level gateway service')]
    platform: Annotated[str | None, A('--platform', help=SUPPRESS)]


class GatewayInstall(Args):
    force: Annotated[bool, A('--force', action='store_true', help='Force reinstall, and install even when the default multiplexer already serves this profile')]
    system: Annotated[bool, A('--system', action='store_true', help='Install as a Linux system-level service (starts at boot)')]
    run_as_user: Annotated[str | None, A('--run-as-user', help='User account the Linux system service should run as')]
    start_now: Annotated[bool | None, A('--start-now', action='store_true', default=None, help='Start the gateway service immediately after installing'), A('--no-start-now', action='store_false', help='Do not start the gateway service after installing', dest='start_now')]
    start_on_login: Annotated[bool | None, A('--start-on-login', action='store_true', default=None, help='Enable the service to start automatically on login/boot'), A('--no-start-on-login', action='store_false', help='Do not enable the service to start on login/boot', dest='start_on_login')]
    if_missing: Annotated[bool, A('--if-missing', action='store_true', help='Do nothing when a gateway service is already installed')]
    force_unit_path: Annotated[bool, A('--force-unit-path', action='store_true', help='Repoint a service definition that pins another HERMES_HOME at this one')]
    elevated_handoff: Annotated[bool, A('--elevated-handoff', action='store_true', help=SUPPRESS)]
    decline: Annotated[bool, A('--decline', action='store_true', help='Record that you do not want the gateway service; installs nothing')]


class GatewayUninstall(Args):
    system: Annotated[bool, A('--system', action='store_true', help='Target the Linux system-level gateway service')]
    decline: Annotated[bool, A('--decline', action='store_true', help='After uninstalling, record that you do not want the gateway service')]
    keep_running: Annotated[bool, A('--keep-running', action='store_true', help='Only turn off start at login; leave a running gateway running')]


NODES = (
    C(('gateway',),
      handler='hermes.gateway.commands:run',
      help='Messaging gateway management',
      description='Manage the messaging gateway (Telegram, Discord, WhatsApp, Weixin, and more)',
      arguments=Gateway),
    C(('gateway', 'run'),
      handler='hermes.gateway.commands:run',
      config_free=True,
      help='Run gateway in foreground (recommended for WSL and Docker)',
      arguments=GatewayRun),
    C(('gateway', 'ensure'),
      handler='hermes.rpc.commands:gateway_ensure',
      help='Ensure a local runtime without installing or replacing a service',
      epilog='Exit codes: 0 ready; 2 invalid invocation; 3 incompatible; 4 authorization/profile mismatch; 5 deadline; 6 draining/update-paused; 7 inaccessible/conflicting supervisor. Pending startup is not readiness.',
      arguments=GatewayEnsure),
    C(('gateway', 'attach'),
      handler='hermes.rpc.commands:gateway_attach',
      help="Attach a local client: the gateway's WebSocket URL and a single-use session ticket",
      description='Print the WebSocket URL of the gateway serving this profile and one single-use session ticket for it, for a local client that dials /api/ws itself. The ticket is a credential: it is printed for the calling process only, never logged, and expires 30 seconds after it is minted.',
      epilog='Exit codes: 0 attached; 2 invalid invocation; otherwise the exit code `hermes gateway ensure` gives the same verdict.',
      groups=(False, ),
      arguments=GatewayAttach),
    C(('gateway', 'service-status'),
      help='Report the login gateway service as one JSON line (read-only)',
      description='Print whether this host can run the gateway as a login service, whether it is installed, and the saved install choice. Never starts or installs anything.',
      arguments=(
        A('--json', action='store_true', help='Emit one JSON result (default)'),
    )),
    C(('gateway', 'tickets'),
      help='Mint single-use HTTP and WebSocket tickets for a client that reaches the gateway over SSH',
      description='For a client that forwards the gateway\'s loopback port (for example over SSH) and calls its HTTP API. --probe prints what this host can mint and touches no gateway. --serve prints a hello line with the running gateway\'s endpoint, then answers each stdin line {"id": ..., "purpose": "native-http"} with one stdout line holding a single-use ticket, until stdin closes. A line may add "profile": "<name>" for another profile the same gateway serves. Purpose "interactive" is the WebSocket\'s ticket for every profile that gateway serves. It never starts a gateway: use `hermes gateway attach --start` for that. Tickets are credentials: they are printed for the calling process only and never logged.',
      epilog='Exit codes: 0 probe printed, or --serve ended at stdin EOF; 2 invalid invocation; otherwise (--serve with no gateway to use) the exit code `hermes gateway ensure` gives the same verdict.',
      groups=(True, ),
      arguments=(
        A('--json', action='store_true', help='Emit JSON lines (default)'),
        A('--probe', action='store_true', help='Print the protocol version and the ticket purposes; start nothing', mutex=1),
        A('--serve', action='store_true', help='Answer ticket requests on stdin until it closes', mutex=1),
    )),
    C(('gateway', 'start'),
      handler='hermes.gateway.commands:start',
      help='Start the installed systemd/launchd background service',
      arguments=GatewayStart),
    C(('gateway', 'stop'),
      handler='hermes.gateway.commands:stop',
      help='Stop gateway service',
      arguments=GatewayStop),
    C(('gateway', 'restart'),
      handler='hermes.gateway.commands:restart',
      help='Restart gateway service',
      arguments=GatewayRestart),
    C(('gateway', 'status'),
      handler='hermes.gateway.commands:status',
      config_free=True,
      help='Show gateway status',
      arguments=GatewayStatus),
    C(('gateway', 'install'),
      handler='hermes.gateway.commands:install',
      help='Install gateway as a systemd/launchd background service',
      arguments=GatewayInstall),
    C(('gateway', 'uninstall'),
      handler='hermes.gateway.commands:uninstall',
      help='Uninstall gateway service',
      arguments=GatewayUninstall),
    C(('gateway', 'list'),
      handler='hermes.gateway.commands:gateways',
      help='List all profiles and their gateway status'),
    C(('gateway', 'setup'),
      help='Configure messaging platforms'),
    C(('gateway', 'migrate-legacy'),
      help='Remove legacy hermes.service units from pre-rename installs',
      description='Stop, disable, and remove legacy Hermes gateway unit files (e.g. hermes.service) left over from older installs. Profile units (hermes-gateway-<profile>.service) and unrelated third-party services are never touched.',
      arguments=(
        A('--dry-run', action='store_true', help='List what would be removed without doing it'),
        A('-y', '--yes', action='store_true', help='Skip the confirmation prompt'),
    )),
    C(('gateway', 'migrate'),
      help='Converge every per-profile gateway onto the ONE host gateway',
      description="Converge this host onto the one-gateway-per-host model: stop and uninstall each secondary profile's gateway and its supervisor unit (systemd, launchd, Windows Scheduled Task), then restart the default profile's gateway so it serves every profile. Runs a preflight first (duplicate bot tokens, port-binding platforms without a /p/<profile>/ ingress) and changes nothing when blocked. Safe to re-run: a half-migrated host converges on the next run. Per-profile gateways are not a supported topology any more, so there is no rollback command.",
      arguments=(
        A('--multiplex', action='store_true', help='Converge onto the one host gateway (default)'),
        A('--dry-run', action='store_true', help='Print the plan and blockers without changing anything'),
        A('-y', '--yes', action='store_true', help='Apply without confirmation'),
        A('--backends', action='store_true', help='Report serve/dashboard background services and their ownership; changes no service (normal Hermes startup bookkeeping still runs)'),
        A('--json', action='store_true', help="With --backends: machine-readable output (the report, the plan, a run's result, --status)"),
        A('--apply', action='store_true', help="With --backends: move this home from the old dashboard/serve backend to the gateway's Webapp on the same address (with --dry-run: print the plan and blockers only)"),
        A('--restore', action='store_true', help='With --backends: undo a finished backend migration from its manifest'),
        A('--status', action='store_true', help='With --backends: state of the last or ongoing backend migration'),
        A('--address', help='With --backends --apply: the old backend on this address (several found: the others still block)', metavar='HOST:PORT'),
        A('--keep-webapp-address', action='store_true', help='With --backends --apply: retire the old backend but keep the Webapp on its current address'),
        A('--force-interrupt', action='store_true', help='With --backends --apply: proceed although a turn is running on the old backend (it is interrupted) or a gateway of this home runs outside its service (it is stopped)'),
        A('--expect', help='With --backends --apply: change nothing (exit 8) unless the backend found now is the one whose expect_token the --dry-run --json plan printed', metavar='TOKEN'),
        A('--detach', action='store_true', help='With --backends --apply or --restore: run outside this process group / systemd cgroup and return at once (follow it with --status)'),
        A('--detached-run', action='store_true', help=SUPPRESS),
        A('--detached-ack', help=SUPPRESS),
    )),
    C(('gateway', 'enroll'),
      help='Enroll this gateway with a relay connector (writes relay auth creds to .env)',
      description="Redeem a single-use enrollment token with a relay connector. Authenticates as your Nous Portal account (the connector derives the authoritative tenant from it), mints this gateway's per-gateway secret and per-tenant delivery key, and writes GATEWAY_RELAY_ID / GATEWAY_RELAY_SECRET / GATEWAY_RELAY_DELIVERY_KEY into ~/.hermes/.env. Requires being logged in (hermes setup). Not available in managed installs.",
      arguments=(
        A('--token', help='The single-use enrollment token from the connector (delivered with your gateway config). Also settable via GATEWAY_RELAY_ENROLL_TOKEN.'),
        A('--connector-url', help='The connector base/relay URL, e.g. wss://connector.example.com/relay or https://connector.example.com. Also settable via GATEWAY_RELAY_URL / gateway.relay_url in config.yaml.'),
        A('--gateway-id', help='A stable id for this gateway instance (kill-switch granularity). Defaults to gw-<hostname>.'),
        A('--wake-url', help="Phase 5 §5.2 wake URL: a reachable URL the connector pokes (payload-free GET) to wake this gateway when buffered work arrives while it's idle/suspended, so it reconnects and drains. Persisted as GATEWAY_RELAY_WAKE_URL in ~/.hermes/.env and forwarded at provision. Optional — without it the gateway still drains whenever it next reconnects on its own."),
    )),
)
