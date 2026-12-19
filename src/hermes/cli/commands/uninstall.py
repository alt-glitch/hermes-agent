"""`hermes uninstall`: the command line's side (`main`'s `dispatch_uninstall`, `run_uninstall`,
`run_data_uninstall`, `run_gui_uninstall`). It reads the install's facts, routes the modes, asks the
person (or takes `--yes`), and says what was removed; `hermes.services.uninstall` does the removing.

Modes: keep data (the default: the code goes, the home stays), `--full` (the home too), `--data` (one
home's data, the code stays: the one mode for Nix, Docker and the desktop app), `--gui` (the desktop app
only), `--gui-summary` (JSON for the desktop app), `--dry-run` (the plan, nothing changed). Code is only
removed from a git checkout: anything else belongs to whatever installed it, and the refusal says how to
remove it there. `--migrate-from-source` (the bundled desktop app taking over a source install) is not
in this version: it says so and changes nothing.
"""

import json
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.home import account_home
from hermes.core.profiles.names import alias_map, our_wrapper
from hermes.services import install
from hermes.services.uninstall import code, data, desktop, guard
from hermes.services.update.checkout import running_gateway_pid

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.home import Home

EXIT_USAGE = 2
_DELETE_DATA_CLI = "To delete your Hermes data (chats, configuration, etc),\nrun:\n$ hermes uninstall --data\n"
_DELETE_DATA_DESKTOP = ("To delete your Hermes data (chats, configuration, etc),\n"
                        "Open Hermes Desktop, go to Settings -> About, and delete your data from there.\n")
#: Inside the image the home is the volume at /opt/data, which is also the account's home, so `--data` refuses
#: it (a profile's home under it is removed as anywhere else): this says where the data is and how the host
#: removes it instead.
_DELETE_DATA_DOCKER = ("Your Hermes data (chats, configuration, etc) is in {home}, the volume this container\n"
                       "mounts there. To delete it, remove the volume from the host:\n"
                       "  docker rm -v <container>     (the volume Docker made for it, with the container)\n"
                       "  docker volume rm <volume>    (a named volume, once the container is gone)\n"
                       "  rm -rf <host folder>         (a folder you mounted with -v)\n")
#: `main`'s refusal texts (hermes_cli/steward.py) for code another tool installed.
_STEWARD_MESSAGES: Mapping[str, str] = {
    "docker": ("✗ This Hermes runs from a Docker image.\n\nThere is no code to uninstall — remove the container "
               "and image:\n  docker rm <container> && docker rmi nousresearch/hermes-agent\n\n"
               + _DELETE_DATA_DOCKER),
    "apt-termux": ("✗ This Hermes was installed by a Termux APT package.\n\nThe package manager owns the code tree "
                   "— uninstall it with:\n  pkg uninstall hermes-agent\n\n" + _DELETE_DATA_CLI),
    "nix": ("✗ This Hermes was installed by Nix.\n\nThe store path is immutable — uninstall it the same way you\n"
            "installed it: remove hermes-agent from your flake / profile\n(e.g. `nix profile remove`), then "
            "rebuild.\n\n" + _DELETE_DATA_CLI),
    "desktop-app": ("✗ Hermes is managed by the desktop app.\n\n"
                    + {"win32": "Remove the app from Windows Settings → Apps → Installed apps.\n",
                       "darwin": "Quit the app and drag Hermes.app from Applications to the Trash.\n"}.get(
                        sys.platform, "Delete the Hermes AppImage (or app directory) from wherever you\nsaved it.\n")
                    + _DELETE_DATA_DESKTOP),
}
_STEWARD_FALLBACK = ("✗ Hermes is managed by {steward}.\n\nThe tree has no git checkout, so the uninstaller will not "
                     "remove it.\nRemove it with the tool that installed it.\n\n" + _DELETE_DATA_CLI)
_STEWARDS: Mapping[str, str] = {"docker": "docker", "nix": "nix", "nixos": "nix", "home-manager": "nix",
                                "termux": "apt-termux", "desktop": "desktop-app",
                                "runtime": "a self-contained runtime"}
_MIGRATION_ONLY = (("keep_checkout", "--keep-checkout"), ("force_stop", "--force-stop"),
                   ("no_reregister_service", "--no-reregister-service"), ("running_app_path", "--running-app-path"),
                   ("bundle_version", "--bundle-version"), ("bundle_commit", "--bundle-commit"),
                   ("bundle_commit_date", "--bundle-commit-date"), ("json", "--json"))
MIGRATION_UNAVAILABLE = ("`hermes uninstall --migrate-from-source` is not available in this version: the desktop "
                         "app does not take over a source install. Nothing was changed. To remove the source install "
                         "and keep your data, run `hermes uninstall` from it.")
_BOX = "┌─────────────────────────────────────────────────────────┐"
_BOX_END = "└─────────────────────────────────────────────────────────┘"


def main(ctx: Context) -> int:
    args, home, environ = ctx.args, ctx.home, ctx.environ
    account = account_home(environ)
    facts, _stamp = install.read(install.executing_root(), home, environ)
    steward = steward_of(facts)
    if args.gui_summary:
        print(json.dumps(desktop.summary(home.root, account, environ, steward=steward)))
        return 0
    if args.migrate_from_source is not None or args.inspect_source_migration:
        if args.migrate_from_source is not None and not str(args.migrate_from_source).strip():
            print("Error: --migrate-from-source requires a non-empty checkout path.", file=sys.stderr)
            return EXIT_USAGE
        print(json.dumps({"ok": False, "error": MIGRATION_UNAVAILABLE}) if args.json else MIGRATION_UNAVAILABLE)
        return 1
    misplaced = [flag for attr, flag in _MIGRATION_ONLY if getattr(args, attr) not in (None, False)]
    if misplaced:
        print(f"Error: {', '.join(misplaced)} can only be used with --migrate-from-source <PATH>.", file=sys.stderr)
        return EXIT_USAGE
    if not args.yes and not args.dry_run and not sys.stdin.isatty():
        mode = " --data" if args.data else " --gui" if args.gui else ""
        print(f"Error: 'hermes uninstall{mode}' requires an interactive terminal.\nIt cannot be run through a pipe "
              "or non-interactive subprocess.\nRun it directly in your terminal instead.", file=sys.stderr)
        return 1
    if args.data:
        return _data(args, home, account, Path(facts.root), environ, in_image=steward == "docker")
    if steward is not None:
        print(f"\n{(_STEWARD_MESSAGES.get(steward) or _STEWARD_FALLBACK).format(steward=steward, home=home.root)}")
        return 1
    if args.gui:
        return _gui(args, home, account, environ)
    return _code(args, home, account, Path(facts.root), environ)


def steward_of(facts: install.Install) -> str | None:
    """Who owns the code: None for a git checkout (ours to remove), else the tool that installed it."""
    if facts.method == "git" and facts.root_is_checkout:
        return None
    if facts.method == "docker":  # the image's payload is a runtime bundle; the image is what owns it
        return "docker"
    # The build stamp names its steward (`main`'s steward.py reads `distribution` the same way).
    distribution = facts.packaged.get("distribution")
    if isinstance(distribution, str) and distribution:
        return _STEWARDS.get(distribution, distribution)
    return _STEWARDS.get(facts.method, facts.method or "an external steward")


def _say(line: str) -> None:
    print(line, flush=True)


def _prompt(text: str) -> str | None:
    try:
        return input(text).strip().lower()
    except KeyboardInterrupt, EOFError:
        print("\nCancelled.")
        return None


def _confirmed(what: str) -> bool:
    answer = _prompt(f"Type 'yes' {what}: ")
    if answer is not None and answer != "yes":
        print("\nUninstall cancelled.")
    return answer == "yes"


def _data(args: object, home: Home, account: Path, root: Path, environ: Mapping[str, str], *,
          in_image: bool) -> int:
    userdata = getattr(args, "desktop_userdata", None)
    try:
        vetted = guard.data_home(home.path, root, account)
        planned = data.plan(vetted, root, home.root, account,
                            Path(userdata) if userdata else desktop.userdata_dir(account, environ))
    except (guard.Refused, OSError) as refused:
        print(f"\n{_DELETE_DATA_DOCKER.format(home=home.path)}" if in_image else f"⚠ {refused}")
        return 1
    if not planned.remove:
        print(f"No Hermes user data found in {vetted}.")
        return 0
    print("Data-only removal: installed code and other profiles stay intact.")
    print("Will remove:")
    print("\n".join(f"  {path}" for path in planned.remove))
    if planned.keep:
        print("Kept intact:")
        print("\n".join(f"  {path}" for path in planned.keep))
    if getattr(args, "dry_run", False):
        print("Dry run: no data or processes changed.")
        return 0
    if not getattr(args, "yes", False) and not _confirmed("to remove this home's data"):
        return 0
    if (pid := running_gateway_pid(vetted)) is not None:
        print(f"⚠ No data removed: the gateway of this home is running (pid {pid}). Stop it with "
              "`hermes gateway stop`, then run this again.")
        return 1
    removed, failed = data.remove(planned)
    for path in removed:
        print(f"✓ Removed {path}")
    if failed:
        print("Hermes data was only partially removed. Surviving targets:")
        for path, reason in failed:
            print(f"⚠ {path}: {reason}")
        return 1
    print("✓ Hermes data removed.")
    return 0


def _gui(args: object, home: Home, account: Path, environ: Mapping[str, str]) -> int:
    found = desktop.summary(home.root, account, environ, steward=None)
    print(f"\n{_BOX}\n│         ☤ Hermes Chat GUI Uninstaller                  │\n{_BOX_END}\n")
    if not found["gui_installed"]:
        print("No Hermes Chat GUI installation was found.")
        print(f"  Checked: {home.root}, and the standard app locations for this OS.")
        return 0
    print("This removes the Chat GUI only. The Hermes agent stays installed.\n")
    print("Will remove:")
    for path in (*_strings(found["source_built_artifacts"]), *_strings(found["packaged_app_paths"])):
        print(f"  • {path}")
    if (record := desktop.install_record(home.root)).exists():
        print(f"  • {record}  (desktop install record)")
    if found["userdata_exists"]:
        print(f"  • {found['userdata_dir']}  (desktop app data)")
    print()
    if found["agent_installed"]:
        print("Kept intact:")
        print(f"  • The Hermes agent at {home.root / 'hermes-agent'}")
        print(f"  • Your config, sessions, and secrets under {home.root}\n")
    if getattr(args, "dry_run", False):
        print("Dry run: no files or processes changed.")
        return 0
    if not getattr(args, "yes", False) and not _confirmed("to remove the Chat GUI"):
        return 0
    print("\nUninstalling Chat GUI...\n")
    desktop.uninstall(home.root, account, environ, _say)
    print(f"\n{_BOX}\n│            ✓ Chat GUI Uninstalled!                      │\n{_BOX_END}\n")
    print("The Hermes agent is still installed. Run 'hermes' to use the CLI,")
    print("or 'hermes uninstall' to remove the agent too.\n")
    return 0


def _strings(value: object) -> list[str]:
    return [str(item) for item in value] if isinstance(value, list) else []


def _vetted(check: Callable[[Path, Path, Path], Path], home: Path, root: Path, account: Path) -> Path | None:
    try:
        return check(home, root, account)
    except (guard.Refused, OSError) as refused:
        print(f"⚠ {refused}")
        print(f"→ Nothing was removed. HERMES_HOME is {home}: check where it is set "
              "(shell profile, service environment, or a Hermes .env file).")
        return None


def _profiles(home: Home, environ: Mapping[str, str]) -> list[code.Profile]:
    """The named profiles, when uninstalling from the default root (their homes are under it)."""
    if not home.profile.is_default or not (home.root / "profiles").is_dir():
        return []
    aliases = alias_map(environ)
    found = []
    for path in sorted(p for p in (home.root / "profiles").iterdir() if p.is_dir()):
        alias = aliases.get(path.name)
        found.append(code.Profile(path.name, path, our_wrapper(environ, alias) if alias else None))
    return found


def _code(args: object, home: Home, account: Path, root: Path, environ: Mapping[str, str]) -> int:
    full = bool(getattr(args, "full", False))
    vetted = _vetted(guard.whole_home if full else guard.data_home, home.path, root, account)
    if vetted is None:
        return 1
    target = code.Install(root, vetted, home.root, account, environ)
    userdata = desktop.userdata_dir(account, environ)
    profiles = _profiles(home, environ)
    if getattr(args, "dry_run", False):
        _dry_run(target, userdata, profiles, full=full)
        return 0
    if getattr(args, "yes", False):  # the desktop app's unattended run: never removes other profiles
        if not code.perform(target, _say, full=full, registry=code.user_environment()):
            return 1
        _closing(target, userdata, full=full)
        return 0
    print(f"\n{_BOX}\n│            ☤ Hermes Agent Uninstaller                  │\n{_BOX_END}\n")
    print("Current Installation:")
    print(f"  Code:    {root}")
    print(f"  Config:  {vetted / 'config.yaml'}")
    print(f"  Secrets: {vetted / '.env'}")
    print(f"  Data:    {vetted / 'cron/'}, {vetted / 'sessions/'}, {vetted / 'logs/'}")
    if userdata.exists():
        print(f"  Desktop: {userdata}  (app data - kept by 'Keep data', removed by 'Full uninstall')")
    print()
    if profiles:
        print("Other profiles detected:")
        for profile in profiles:
            running = " (gateway running)" if running_gateway_pid(profile.path) is not None else ""
            print(f"  • {profile.name}{running}: {profile.path}")
        print()
    print("Uninstall Options:\n")
    print("  1) Keep data - Remove code only, keep configs/sessions/logs")
    print("     (Recommended - you can reinstall later with your settings intact)\n")
    print("  2) Full uninstall - Remove everything including all data")
    print("     (Warning: This deletes all configs, sessions, and logs permanently)\n")
    print("  3) Cancel - Don't uninstall\n")
    choice = _prompt("Select option [1/2/3]: ")
    if choice is None:
        return 0
    if choice in ("3", "c", "cancel", "q", "quit", "n", "no"):
        print("\nUninstall cancelled.")
        return 0
    full = choice == "2"
    if full:
        whole = _vetted(guard.whole_home, home.path, root, account)
        if whole is None:
            return 1
        vetted = whole
    chosen: list[code.Profile] = []
    if full and profiles:
        names = ", ".join(p.name for p in profiles)
        print(f"\nOther profiles will NOT be removed by default.\nFound {len(profiles)} named profile(s): {names}\n")
        answer = _prompt(f"Also stop and remove these {len(profiles)} profile(s)? [y/N]: ")
        if answer is None:
            return 0
        chosen = profiles if answer in ("y", "yes") else []
    print()
    if full:
        print("⚠️  WARNING: This will permanently delete ALL Hermes data!")
        print("   Including: configs, API keys, sessions, scheduled jobs, logs")
        if chosen:
            print(f"   Plus {len(chosen)} profile(s): {', '.join(p.name for p in chosen)}")
    else:
        print("This will remove the Hermes code but keep your configuration and data.")
    print()
    if not _confirmed("to confirm"):
        return 0
    print("\nUninstalling...\n")
    if not code.perform(target._replace(home=vetted), _say, full=full, profiles=chosen,
                        registry=code.user_environment()):
        return 1
    _closing(target, userdata, full=full)
    return 0


def _dry_run(target: code.Install, userdata: Path, profiles: list[code.Profile], *, full: bool) -> None:
    print("\nDry run: no files, services, or environment entries will be changed.\n")
    print("Would inspect/remove:")
    print("  • Gateway services and standalone gateway processes")
    print("  • Hermes PATH entries from shell configs / Windows User PATH")
    print("  • Hermes wrapper scripts and Hermes-managed node/npm/npx symlinks")
    print("  • Desktop Chat GUI artifacts")
    print(f"  • Code checkout: {target.code}")
    if not full:
        print(f"  • Keep Hermes config/data: {target.home}")
        if userdata.exists():
            print(f"  • Keep desktop app data: {userdata}")
    else:
        print(f"  • Hermes config/data: {target.home}")
        if userdata.exists():
            print(f"  • Desktop app data: {userdata}")
        if profiles:
            print("  • Named profiles (interactive uninstall asks before removing):")
            for profile in profiles:
                print(f"    - {profile.name}: {profile.path}")
    print()


def _closing(target: code.Install, userdata: Path, *, full: bool) -> None:
    print(f"\n{_BOX}\n│              ✓ Uninstall Complete!                      │\n{_BOX_END}\n")
    if not full:
        print("Your configuration and data have been preserved:")
        print(f"  {target.home}/")
        if userdata.exists():
            print(f"  {userdata}  (desktop app data)")
        for path in code.preserved_leftovers(target):
            print(f"  {path}/")
        print("\nTo reinstall later with your existing settings:")
        print("  iex (irm https://hermes-agent.nousresearch.com/install.ps1)" if sys.platform == "win32"
              else "  curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash")
        print()
    if sys.platform == "win32":
        print("Open a new terminal (PowerShell / Windows Terminal) to pick up\n"
              "the updated User PATH and environment variables.")
    else:
        print("Reload your shell to complete the process:\n  source ~/.bashrc  # or ~/.zshrc")
    print("\nThank you for using Hermes Agent! ☤\n")
