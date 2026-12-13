"""`hermes update`: the command line's side. It reads the install's facts (`hermes.services.install`),
answers the metadata flags, refuses installs something else updates, and hands a git checkout to
`hermes.services.update`, which moves it and installs the new code."""

import contextlib
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core import fs
from hermes.core.json import JsonValue
from hermes.services import install
from hermes.services.update.backups import DEFAULT_KEEP, Mode, mode_of, save
from hermes.services.update.parked import Policy

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.home import Home

#: `main`'s text for `hermes update` inside the published image (hermes_cli/config.py), carried as is.
DOCKER_MESSAGE = """\
✗ ``hermes update`` doesn't apply inside the Docker container.

Hermes Agent runs as a published image (nousresearch/hermes-agent), not a
git checkout — the container has no working tree to pull into.  Update by
pulling a fresh image and restarting your container instead:

  docker pull nousresearch/hermes-agent:latest
  # then restart whatever started the container, e.g.:
  docker compose up -d --force-recreate hermes-agent
  # or, for ad-hoc runs, exit the current container and `docker run` again

Verify the new version after restart:
  docker run --rm nousresearch/hermes-agent:latest --version

Notes:
  • If you pinned a specific tag (e.g. ``:v0.14.0``) the ``:latest`` tag
    won't move your container — pull the newer tag you actually want, or
    switch to ``:latest`` / ``:main`` for rolling updates.  See available
    tags at https://hub.docker.com/r/nousresearch/hermes-agent/tags
  • On a ``-desktop`` tag (the one carrying Bot Screen)?  Keep the suffix:
    the unsuffixed image has no Xvnc/Xfce and no sudo to add them, so
    pulling it stops the bots' screens from starting.
  • Your config and session history live under ``$HERMES_HOME`` (``/opt/data``
    in the container, typically bind-mounted from the host) and persist
    across image upgrades — re-pulling doesn't lose any state.
  • Running a fork?  Build your own image with this repo's ``Dockerfile``
    and replace the ``docker pull`` step with your build/push pipeline."""
EXIT_REFUSED = 2


def main(ctx: Context) -> int:
    from hermes.services import update as service

    args, home, environ = ctx.args, ctx.home, ctx.environ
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
    refusal = _refusal(facts, home, environ)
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
        return service.check(tree, channel, branch, current, _say, as_json=getattr(args, "json", False))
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
        snapshot=_snapshot(args, home),
        parked=Policy.of(_updates(home), switch_branch=args.switch_branch),
        maintenance=lambda _say: migrate_profiles(home),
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


def _refusal(facts: install.Install, home: Home, environ: Mapping[str, str]) -> str | None:
    method = facts.method
    if method == "docker":
        return DOCKER_MESSAGE
    if method != "git" or not facts.root_is_checkout:
        command = install.update_command(facts, home, environ)
        return f"✗ `hermes update` does not apply to this install ({method}). Update it with:\n  {command}"
    return None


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


def _snapshot(args: object, home: Home) -> Callable[[Callable[[str], None]], str | None] | None:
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
    return lambda say: save(home.root, home.path, mode, keep, say).snapshot
