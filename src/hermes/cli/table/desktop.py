"""`hermes desktop`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C


class Desktop(Args):
    source: Annotated[bool, A('--source', action='store_true', help='Launch via `electron .` against apps/desktop/dist instead of the packaged app')]
    build_only: Annotated[bool, A('--build-only', action='store_true', help="Build the desktop app but do not launch it (used by the installer's --update flow)")]
    fake_boot: Annotated[bool, A('--fake-boot', action='store_true', help='Enable deterministic desktop boot delays for validating startup UI')]
    ignore_existing: Annotated[bool, A('--ignore-existing', action='store_true', help='Skip the installed Hermes runtime (~/.hermes/hermes-agent) so no local backend starts and Desktop offers connect or install instead. --hermes-root and the bundled runtime still win; a runtime installed during this launch is used.')]
    hermes_root: Annotated[str | None, A('--hermes-root', help='Override the Hermes source root used by Desktop (sets HERMES_DESKTOP_HERMES_ROOT)')]
    cwd: Annotated[str | None, A('--cwd', help='Initial project directory for Desktop chat sessions (sets HERMES_DESKTOP_CWD)')]
    skip_build: Annotated[bool, A('--skip-build', action='store_true', help='Skip pnpm install/package and launch the existing unpacked app from apps/desktop/release')]
    local: Annotated[bool, A('--local', action='store_true', help='Show the local-models UI in the desktop app (models pane, quickstart, picker rows)')]
    force_build: Annotated[bool, A('--force-build', action='store_true', help='Force a full rebuild even if the content stamp matches')]
    setup_tcc_identity: Annotated[bool, A('--setup-tcc-identity', action='store_true', help='macOS only: create/import a self-signed code-signing certificate in the login keychain and point desktop.macos_signing_identity at it, then re-sign the packaged app. Makes macOS TCC grants (Full Disk Access, Accessibility, Files and Folders, microphone) survive rebuilds with a certificate-anchored identity. Idempotent — safe to re-run after updates.')]
    identity: Annotated[str, A('--identity', default='Hermes Local Signing', help='Certificate name to create/use for --setup-tcc-identity (default: Hermes Local Signing)')]
    install_apparmor_profile: Annotated[bool, A('--install-apparmor-profile', action='store_true', help="Linux only: install an AppArmor profile (sudo) that lets the packaged app use Chromium's user-namespace sandbox on hosts with kernel.apparmor_restrict_unprivileged_userns=1 (Ubuntu 23.10+), then exit. Survives rebuilds of the same checkout.")]
    close_preview: Annotated[bool, A('--close-preview', action='store_true', help='Close the preview pane and exit its fullscreen (out-of-band escape hatch when the pane captured all input)')]


NODES = (
    C(('desktop',),
      aliases=('gui',),
      help='Build and launch the native desktop app',
      description="Launch the Hermes Electron desktop app. By default this installs workspace Node dependencies, builds the current OS's unpacked Electron app, then launches that packaged artifact.",
      handler='hermes.cli.commands.desktop:main',
      arguments=Desktop),
)
