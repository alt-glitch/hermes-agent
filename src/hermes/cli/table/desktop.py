"""`hermes desktop` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C

NODES = (
    C(('desktop',),
      aliases=('gui',),
      help='Build and launch the native desktop app',
      description="Launch the Hermes Electron desktop app. By default this installs workspace Node dependencies, builds the current OS's unpacked Electron app, then launches that packaged artifact.",
      arguments=(
        A('--source', action='store_true', help='Launch via `electron .` against apps/desktop/dist instead of the packaged app'),
        A('--build-only', action='store_true', help="Build the desktop app but do not launch it (used by the installer's --update flow)"),
        A('--fake-boot', action='store_true', help='Enable deterministic desktop boot delays for validating startup UI'),
        A('--ignore-existing', action='store_true', help='Skip the installed Hermes runtime (~/.hermes/hermes-agent) so no local backend starts and Desktop offers connect or install instead. --hermes-root and the bundled runtime still win; a runtime installed during this launch is used.'),
        A('--hermes-root', help='Override the Hermes source root used by Desktop (sets HERMES_DESKTOP_HERMES_ROOT)'),
        A('--cwd', help='Initial project directory for Desktop chat sessions (sets HERMES_DESKTOP_CWD)'),
        A('--skip-build', action='store_true', help='Skip pnpm install/package and launch the existing unpacked app from apps/desktop/release'),
        A('--local', action='store_true', help='Show the local-models UI in the desktop app (models pane, quickstart, picker rows)'),
        A('--force-build', action='store_true', help='Force a full rebuild even if the content stamp matches'),
        A('--setup-tcc-identity', action='store_true', help='macOS only: create/import a self-signed code-signing certificate in the login keychain and point desktop.macos_signing_identity at it, then re-sign the packaged app. Makes macOS TCC grants (Full Disk Access, Accessibility, Files and Folders, microphone) survive rebuilds with a certificate-anchored identity. Idempotent — safe to re-run after updates.'),
        A('--identity', default='Hermes Local Signing', help='Certificate name to create/use for --setup-tcc-identity (default: Hermes Local Signing)'),
        A('--install-apparmor-profile', action='store_true', help="Linux only: install an AppArmor profile (sudo) that lets the packaged app use Chromium's user-namespace sandbox on hosts with kernel.apparmor_restrict_unprivileged_userns=1 (Ubuntu 23.10+), then exit. Survives rebuilds of the same checkout."),
        A('--close-preview', action='store_true', help='Close the preview pane and exit its fullscreen (out-of-band escape hatch when the pane captured all input)'),
    )),
)
