"""`hermes update`: the command line's side. It reads the install's facts (`hermes.services.install`),
answers the metadata flags, refuses installs something else updates, and hands a git checkout to
`hermes.services.update`, which moves it and installs the new code."""

import contextlib
import json
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

import hermes.plugins as plugins
from hermes.core import fs
from hermes.core.json import JsonValue
from hermes.services import install
from hermes.services.update import configs, skills, state_guard, windows_acl
from hermes.services.update.backups import DEFAULT_KEEP, Mode, PreUpdate, Saved, mode_of, siblings
from hermes.services.update.parked import Policy
from hermes.services.update.restore import restore

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.home import Home

EXIT_REFUSED = 2


def main(ctx: Context) -> int:
    from hermes.services import update as service

    args, home, environ = ctx.args, ctx.home, ctx.environ
    if getattr(args, "prepare_plugins", False):
        return plugins.prepare_every_profile(home, environ, lambda line: print(line, flush=True))
    if getattr(args, "migrate_configs", False):
        return configs.every_profile(home, environ, _say)
    if getattr(args, "sync_skills", False):
        return skills.every_profile(home, environ, _say)
    if getattr(args, "complete_from_main", None):
        return _complete_from_main(home, environ, args.complete_from_main)
    root = install.executing_root()
    facts, stamp = install.read(root, home, environ)
    if getattr(args, "install_id", False):
        print(facts.id)
        return 0
    if getattr(args, "set_channel", None):
        return _set_channel(facts, home, args.set_channel)
    if getattr(args, "list_venv_holders", False):
        print("[]")  # no venv is ever replaced in place: pm builds a new generation beside it
        return 0
    refusal = install.update_refusal(facts, home, environ)
    if refusal is not None:
        print(refusal, file=sys.stderr)
        return EXIT_REFUSED
    if getattr(args, "plan", False):
        return _plan(facts, home)
    tree = service.Tree(Path(facts.root))
    checkout = facts.checkout or install.Checkout()
    # `main`'s target: the named branch, else `main` whatever the checkout is on (a checkout parked on another
    # branch is the parked-branch policy's to settle, never a reason to update that branch instead).
    branch = (args.branch or "main").strip() or "main"
    try:
        channel = args.channel or (
            "main"
            if args.branch
            else install.channel(facts, install.settings(stamp, str(home.root / "config.yaml"), facts.id))
        )
    except ValueError as error:
        print(f"✗ {error}", file=sys.stderr)
        return 1
    current = install.version(facts)[0]
    if args.check:
        return service.check(tree, channel, branch, current, _say, as_json=getattr(args, "json", False),
                             fork_install=not checkout.official)
    backup = _backup(args, home, environ)
    run = service.Run(
        tree=tree,
        home=home.path,
        root=home.root,
        channel=channel,
        branch=branch,
        origin=checkout.origin,
        official=checkout.official,
        keep_stash=args.keep_stash,
        restart_gateway=not args.no_gateway_restart,
        interrupt=bool(args.force),
        python=getattr(sys, "_base_executable", sys.executable),
        environ=environ,
        label=lambda: install.version(install.refresh(facts.root, home, environ))[0],
        argv=tuple(sys.argv[1:]),
        snapshot=backup.take if backup is not None else None,
        parked=Policy.of(_updates(home), switch_branch=args.switch_branch),
        maintenance=lambda say: _maintenance(home, backup.saved if backup is not None else None, say),
        checks=lambda say: _after_move(home, backup.saved if backup is not None else None, say),
        ask=_ask if _interactive(args) else None,
    )
    if getattr(args, "desktop_handoff", False):
        return service.hand_off(run, args.desktop_pid, args.relaunch, tuple(args.relaunch_arg or ()), _say)
    code = service.update(run, _say)
    if args.gateway:  # the chat's /update watches this file for the run's end (main's contract)
        with contextlib.suppress(OSError):
            fs.atomic_write(home.path / ".update_exit_code", str(code).encode())
    return code


def _say(line: str) -> None:
    print(line, flush=True)


def _complete_from_main(home: Home, environ: Mapping[str, str], snapshots: str) -> int:
    """The first update from `main`, once this tree answers: what `main`'s completion does after its code moved,
    done by this tree (the bridge runs it with the new launcher): the state.db guard, every profile's config
    pass, the Relay migration, then the safety nets, against the pre-update snapshots `main`'s updater took
    (its completion request's `snapshot_id` and `sibling_snapshots`, passed as
    `{"snapshot": ID | null, "siblings": {NAME: ID}}`). Exit 1: the invoking profile's config migration is owed.
    Not the bundled skills: the new code syncs them at its first start (gateway, terminal, RPC server), so the
    crossing itself leaves the person's files as `main` left them unless a step here finds something due."""
    try:
        given = json.loads(snapshots)
        snapshot, others = given.get("snapshot"), given.get("siblings") or {}
        if not (snapshot is None or isinstance(snapshot, str)) or not isinstance(others, dict):
            raise ValueError("expected {\"snapshot\": ID | null, \"siblings\": {NAME: ID}}")
        saved = Saved(snapshot, {str(k): v for k, v in others.items() if isinstance(v, str)}, None)
    except (ValueError, AttributeError) as error:
        print(f"✗ --complete-from-main: {error}", file=sys.stderr)
        return 2
    _after_move(home, saved, _say)
    code = configs.every_profile(home, environ, _say)
    _maintenance(home, saved, _say)
    return code


def _interactive(args: object) -> bool:
    """A person can answer: a terminal on both ends, not `--yes`, not a chat's `/update` (`main` b33fa127d2)."""
    if getattr(args, "yes", False) or getattr(args, "gateway", False):
        return False
    return sys.stdin.isatty() and sys.stdout.isatty()


def _ask(question: str) -> str:
    try:
        return input(question)
    except (EOFError, KeyboardInterrupt, UnicodeDecodeError):
        print()
        return "n"


def _set_channel(facts: install.Install, home: Home, channel: str) -> int:
    from hermes.core.config.store import ConfigStore, Unreadable

    if install.package_channel(facts.packaged):
        steward = facts.packaged.get("distribution") or "an external steward"
        print(f"channels don't apply here; updates are owned by {steward}")
        return 2
    store = ConfigStore(home.root)
    try:
        user = store.user()
        record = ((user.get("update") or {}).get("installs") or {}).get(facts.id)
        store.set(
            ("update", "installs", facts.id),
            {**(record if isinstance(record, dict) else {}), "path": facts.root, "channel": channel},
        )
    except (Unreadable, AttributeError, OSError) as error:
        print(f"Could not record the channel: {error}")
        return 2
    print(f"Update channel for {facts.id}: {channel}")
    if channel == "canary":
        print("Canary builds can write forward-incompatible state. Back up your data before switching.")
    elif channel == "stable":
        print("Switching to an older stable release may not read state written by canary. Back up your data first.")
    return 0


def _plan(facts: install.Install, home: Home) -> int:
    derived, commit = install.version(facts)
    print("Update plan:")
    print(f"  Install: {facts.method} (v{derived} @ {(commit or 'unknown')[:8]})")
    print(f"  Profiles: {', '.join(_profiles(home.root))}")
    print("  Running Hermes services: none restarted in place — a running gateway restarts on the new code.")
    return 0


def _profiles(root: Path) -> list[str]:
    names = sorted(p.name for p in (root / "profiles").iterdir()) if (root / "profiles").is_dir() else []
    return ["default", *names]


def migrate_profiles(home: Home) -> None:
    """`main`'s post-update maintenance (`_migrate_relay_exporter_env`): every profile's legacy Relay
    exporter variables, which Relay stopped reading, turned into its `relay-plugins.toml`; the notice names
    each migrated profile and says to restart the gateway, which the update then does."""
    from hermes.cli.commands.migrate.relay import report
    from hermes.core.config.store import Unreadable
    from hermes.core.home import ProfileId
    from hermes.services.migrate import relay

    store = home.store
    outcomes: list[relay.Outcome] = []
    for path in (store.home(ProfileId.DEFAULT).path, *(store.home(p).path for p in store.profiles())):
        try:
            outcomes.append(relay.migrate(path))
        except (Unreadable, OSError, ValueError) as error:  # one profile's files never stop the others
            print(f"  ⚠ Relay exporter migration skipped for {path}: {error}")
    report(outcomes)


def _updates(home: Home) -> dict[str, JsonValue]:
    """The profile's `updates` table; an unreadable config keeps the defaults, as `main` does."""
    from hermes.core.config.store import ConfigStore, Unreadable

    try:
        updates = ConfigStore(home.path).user().get("updates") or {}
    except (Unreadable, OSError):
        return {}
    return updates if isinstance(updates, dict) else {}


def _maintenance(home: Home, saved: Saved | None, say: Callable[[str], None]) -> None:
    """Once the new code answers: `main`'s relay migration, then its snapshot safety nets (cron jobs, agent
    prompts, model settings put back from this update's own snapshots)."""
    migrate_profiles(home)
    if saved is not None:
        restore(home.root, home.path, saved, say)


def _after_move(home: Home, saved: Saved | None, say: Callable[[str], None]) -> None:
    """`main`'s first post-update steps, in its order: an elevated Windows update gives the person back access
    to their home (`windows_home_acl`), then the state.db guard."""
    windows_acl.repair_home(home.path, say)
    _state_guard(home, saved, say)


def _state_guard(home: Home, saved: Saved | None, say: Callable[[str], None]) -> None:
    """`main`'s post-update state.db guard: the invoking home ("default home", `main`'s label), then each sibling,
    each against this update's own snapshot of it (none when the backup was off: a damaged one is only said)."""
    others = saved.siblings if saved is not None else {}
    state_guard.guard([("default home", home.path, saved.snapshot if saved is not None else None),
                       *((f"profile {name}", path, others.get(name)) for name, path in siblings(home.root, home.path))],
                      say)


def _backup(args: object, home: Home, environ: Mapping[str, str]) -> PreUpdate | None:
    """`updates.pre_update_backup` (quick, the default; full; off; `main`'s legacy booleans) under `--no-backup`
    / `--backup`: what `hermes.services.update.backups` saves before any code moves, or None when off."""
    updates = _updates(home)
    backup, no_backup = bool(getattr(args, "backup", False)), bool(getattr(args, "no_backup", False))
    mode = mode_of(updates, backup=backup, no_backup=no_backup)
    if mode is Mode.OFF:
        if getattr(args, "no_backup", False):
            print("◆ Pre-update backup: skipped (--no-backup)")
            print()
        return None
    keep = updates.get("backup_keep", DEFAULT_KEEP)
    keep = keep if isinstance(keep, int) and not isinstance(keep, bool) else DEFAULT_KEEP
    return PreUpdate(home.root, home.path, mode, keep, environ)
