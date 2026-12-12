"""`hermes computer-use`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C, S

NODES = (
    C(('computer-use',),
      handler='hermes.cli.commands.group_help:main',
      help='Manage the Computer Use (cua-driver) backend (macOS/Windows/Linux)',
      description="Install or check the cua-driver binary used by the\n`computer_use` toolset. Supported on macOS, Windows, and\nLinux.\n\nUse `hermes computer-use install` to prepare the pinned\ncua-driver package and host integration. This is equivalent to the\npost-setup hook that `hermes tools` runs when you first\nenable the Computer Use toolset, and is a stable target\nfor re-running the install if it didn't fire (e.g. when\ntoggling the toolset on a returning-user setup).\n\nUse `hermes computer-use doctor` to run cua-driver's\n`health_report` MCP tool and surface its check matrix\n(TCC, bundle identity, version, platform support, ...)\nin human-readable form.",
      arguments=(
        S(dest='computer_use_action'),
    )),
    C(('computer-use', 'install'),
      handler='hermes.cli.commands.computer_use:install',
      help='Install or repair the cua-driver binary (macOS/Windows/Linux)',
      arguments=(
        A('--upgrade', action='store_true', help="Reconcile cua-driver with Hermes' pinned PM package and repair host setup."),
    )),
    C(('computer-use', 'status'),
      handler='hermes.cli.commands.computer_use:status',
      help='Check the selected cua-driver and its runtime contract'),
    C(('computer-use', 'doctor'),
      handler='hermes.cli.commands.computer_use:doctor',
      help='Run cua-driver `health_report` and surface the check matrix',
      description="Drive cua-driver's stable `health_report` MCP tool and render\nits check matrix (TCC permissions, bundle identity, version,\nplatform support, screenshot probe, …) as human-readable\noutput. cua-driver owns the health model; this command stays\nthin so new checks added upstream surface here without code\nchanges. Exits 0 when overall=ok, 1 when degraded/failed, 2\nwhen the binary is missing or unreachable.",
      arguments=(
        A('--include', action='append', default=[], help='Run only the listed checks. Repeat for multiple (e.g. --include tcc_accessibility --include bundle_identity). Unknown names are reported by cua-driver.', metavar='CHECK'),
        A('--skip', action='append', default=[], help='Skip the listed checks. Repeat for multiple. Wins over --include.', metavar='CHECK'),
        A('--json', action='store_true', help='Emit the raw structured payload as JSON (same shape as `tools/call`).'),
    )),
    C(('computer-use', 'permissions'),
      handler='hermes.cli.commands.group_help:main',
      help='Check or grant macOS Accessibility + Screen Recording (macOS)',
      description="Computer Use drives the Mac through cua-driver, whose TCC grants\nattach to cua-driver's own identity (com.trycua.driver) — not the\nterminal or the Hermes app. `status` reports the driver's grant\nstate; `grant` launches CuaDriver via LaunchServices so the macOS\npermission dialog is attributed to the process that does the work.",
      arguments=(
        S(dest='computer_use_perms_action'),
    )),
    C(('computer-use', 'permissions', 'status'),
      handler='hermes.cli.commands.computer_use:permissions',
      help='Report Accessibility + Screen Recording grant state (read-only)',
      arguments=(
        A('--json', action='store_true', help='Emit the normalized permission payload as JSON.'),
    )),
    C(('computer-use', 'permissions', 'grant'),
      handler='hermes.cli.commands.computer_use:grant',
      help='Request the grants (opens the dialog attributed to CuaDriver)'),
    C(('computer-use', 'screen'),
      handler='hermes.cli.commands.group_help:main',
      help="Bot Desktop: the headless screen this profile's computer_use drives (Linux)",
      description="On a headless Linux gateway host Hermes gives each profile its own Xfce screen\n(TigerVNC Xvnc on a private Unix socket). The agent's computer_use and headed\nbrowser act on it; Hermes Desktop shows it live and lets a human take over for\nlogins, 2FA or CAPTCHAs, then hand control back.\n\n`install` adds the system packages (apt/dnf/pacman); `start`/`stop` manage this\nprofile's screen; `status` shows display, control holder and socket.",
      arguments=(
        S(dest='computer_use_screen_action'),
    )),
    C(('computer-use', 'screen', 'status'),
      help="Show whether this profile's screen is installed/running and who holds control",
      arguments=(
        A('--json', action='store_true', help='Emit the status payload as JSON.'),
    )),
    C(('computer-use', 'screen', 'start'),
      help="Start this profile's screen"),
    C(('computer-use', 'screen', 'stop'),
      help="Stop this profile's screen (hands control back to the agent first)",
      arguments=(
        A('--force', action='store_true', help='Stop even while a human holds control from Hermes Desktop'),
    )),
    C(('computer-use', 'screen', 'install'),
      help='Install TigerVNC + Xfce core via the host package manager',
      arguments=(
        A('-y', '--yes', action='store_true', help='Do not ask before running the package manager'),
    )),
)
