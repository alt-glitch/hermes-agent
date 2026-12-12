"""Prepare a desktop app under the checkout lock and hand it the explicit launch request."""

import os
import shlex
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from hermes.cli.commands.config.read import install_root
from hermes.cli.commands.desktop.build import Workspace, electron, packaged
from hermes.cli.context import Context, NotBuilt
from hermes.cli.table.desktop import Desktop
from hermes.core.config.store import Config, ConfigStore, Unreadable
from hermes.core.config.views import DesktopSection
from hermes.core.fs import LockTimeout

__all__ = ["build", "main"]


def _password_store(env: Mapping[str, str], configured: str) -> str | None:
    if configured in ("gnome-libsecret", "kwallet", "kwallet5", "kwallet6", "basic"):
        return configured
    kde = env.get("KDE_SESSION_VERSION", "").strip()
    if kde or env.get("KDE_FULL_SESSION"):
        return "kwallet" + (kde if kde in ("5", "6") else "")
    return "gnome-libsecret" if env.get("GNOME_KEYRING_CONTROL") else None


def _launch_options(ctx: Context[Desktop]) -> tuple[dict[str, str], list[str]]:
    env = dict(ctx.environ)
    args = ctx.args
    if args.fake_boot:
        env["HERMES_DESKTOP_BOOT_FAKE"] = "1"
    if args.ignore_existing:
        env["HERMES_DESKTOP_IGNORE_EXISTING"] = "1"
    if args.hermes_root:
        env["HERMES_DESKTOP_HERMES_ROOT"] = str(Path(args.hermes_root).expanduser().resolve())
    env["HERMES_DESKTOP_CWD"] = str(Path(args.cwd).expanduser().resolve() if args.cwd else Path.cwd())
    try:
        config = ConfigStore(ctx.home.path).load(lookup=env.get) if not ctx.ignores_user_config else Config({})
    except Unreadable:
        config = Config({})
    desktop = config.view(DesktopSection)
    gpu = desktop.disable_gpu.lower()
    if gpu in ("true", "1", "yes", "on"):
        env.setdefault("HERMES_DESKTOP_DISABLE_GPU", "1")
    elif gpu in ("false", "0", "no", "off"):
        env.setdefault("HERMES_DESKTOP_DISABLE_GPU", "0")
    if not desktop.renderer_accessibility:
        env.setdefault("HERMES_DESKTOP_RENDERER_ACCESSIBILITY", "0")
    if desktop.ozone_platform_hint in ("wayland", "x11"):
        env.setdefault("ELECTRON_OZONE_PLATFORM_HINT", desktop.ozone_platform_hint)
    if sys.platform == "linux":
        if backend := _password_store(env, desktop.password_store):
            env.setdefault("HERMES_DESKTOP_PASSWORD_STORE", backend)
    flags: list[str] = []
    if not args.source:
        # Older profiles store shell-quoted flags in one string rather than an argument list.
        raw = config.get("desktop.electron_flags")
        flags = (shlex.split(raw, posix=os.name != "nt") if isinstance(raw, str) else
                 [str(f) for f in desktop.electron_flags if str(f).strip()])
    if args.local:
        flags.append("--local")
    if args.close_preview:
        flags.append("--close-preview")
    if ctx.invocation.profile:
        # The desktop persists this choice. The CLI's sticky profile is independent.
        flags.extend(["--profile", ctx.invocation.profile])
    return env, flags


def _existing(workspace: Workspace, source: bool) -> Path | None:
    if not source:
        exe = packaged(workspace.release)
        if exe:
            print(f"→ Skipping desktop package build (--skip-build); using {exe}")
            return exe
        print(f"✗ --skip-build was passed but no packaged desktop app was found at: {workspace.release}")
        print("  Pre-build first:  hermes desktop --build-only")
        print("  Or drop --skip-build to package automatically.")
        return None
    dist = workspace.app / "dist"
    if not (dist / "renderer/index.html").is_file() or not (dist / "main.js").is_file():
        print(f"✗ --skip-build --source was passed but no desktop dist found at: {dist}")
        print("  Pre-build first:  hermes desktop --build-only --source")
    elif exe := electron(workspace.app):
        print(f"→ Skipping desktop source build (--skip-build --source); using dist at {dist}")
        return exe
    else:
        print("✗ --skip-build --source requires existing desktop workspace dependencies.")
        print(f"  Install first:  cd {workspace.root} && pnpm install --frozen-lockfile")
        print("  Prepare the Electron runtime:  cd apps/desktop/node_modules/electron && node install.js")
    print("  Or drop --skip-build to install dependencies and build automatically.")
    return None


def _launch(workspace: Workspace, exe: Path, ctx: Context[Desktop], env: dict[str, str], flags: list[str]) -> int:
    source = ctx.args.source
    if ctx.args.build_only:
        label = f"source build ready at {workspace.app / 'dist'}" if source else f"packaged app ready: {exe}"
        print(f"✓ Desktop {label} (not launching; --build-only)")
        return 0
    if sys.platform == "linux" and not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
        print("Hermes Desktop needs an X11 or Wayland display. Run it in a desktop session or use --build-only.")
        return 1
    command = [str(exe), *(["."] if source else []), *flags]
    print("→ Launching Hermes Desktop from source build..." if source else
          f"→ Launching packaged Hermes Desktop: {exe}",
          flush=True)
    if sys.platform == "win32":
        subprocess.Popen(command, cwd=workspace.app, env=env, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
        print("✓ Hermes Desktop launched in a detached window; you can close this shell.")
        return 0
    try:
        return subprocess.run(command, cwd=workspace.app, env=env, check=False).returncode
    except KeyboardInterrupt:
        print("\n✓ Hermes Desktop closed.")
        return 0


def main(ctx: Context[Desktop]) -> int:
    workspace = Workspace(install_root())
    args = ctx.args
    if not (workspace.app / "package.json").is_file():
        print(f"Desktop GUI source not found at: {workspace.app}")
        return 1
    if args.setup_tcc_identity:
        if sys.platform != "darwin":
            print("  (--setup-tcc-identity is macOS-only; skipping)")
            return 1
        raise NotBuilt("hermes desktop --setup-tcc-identity")
    if args.install_apparmor_profile:
        if not packaged(workspace.release):
            print(f"✗ No packaged Hermes Desktop found under {workspace.release}; run `hermes desktop` first.")
            return 1
        raise NotBuilt("hermes desktop --install-apparmor-profile")
    try:
        env, flags = _launch_options(ctx)
        if args.skip_build:
            exe = _existing(workspace, args.source)
            if exe is None:
                return 1
        else:
            with workspace.lock(ctx.home.root):
                exe = workspace.prepare(source=args.source, force=args.force_build, env=env)
    except LockTimeout:
        print("✗ A Hermes update or another desktop dependency install or build is already running.")
        print("  Wait for it to finish, then retry.")
        return 2
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"✗ Desktop GUI build failed: {error}")
        return 1
    try:
        return _launch(workspace, exe, ctx, env, flags)
    except OSError as error:
        print(f"✗ Could not launch Hermes Desktop: {error}")
        return 1
