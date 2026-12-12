"""What a profile's name and path key outside its directory, settled when `hermes profile delete` or
`rename` changes them.

Session identity lives in `state.db` (the root's, and a profile's own): `hermes.store.identity`
moves it on a rename and settles it on a delete. A delete settles the root's file only: the
profile's own goes with its directory. Checkpoint history lives in the profile's
`checkpoints/store` (a bare Git store), one project per working directory, keyed by a hash of
the directory's absolute path: a working directory inside the profile moved with it, so its
project is installed under the new path's hash and the old one dropped.

Failures never undo the delete or rename; each is reported on stderr in the old words.
"""

import os
import sqlite3
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cli.commands.profile.names import Refused
from hermes.cli.context import NotBuilt
from hermes.core import liveness
from hermes.core.home import Home, ProfileState
from hermes.core.profiles import names

if TYPE_CHECKING:
    from hermes.cli.context import Context


def check_stores(action: str, *homes: Path) -> None:
    """Refuse, before anything is written, a `state.db` this build cannot write (another schema
    version, not SQLite): the old code would migrate or repair it on the way."""
    from hermes.store import StoreError
    from hermes.store.sessions import open_state_reader

    for home in homes:
        try:
            db = open_state_reader(home)
        except (StoreError, sqlite3.Error):
            raise NotBuilt(f"hermes profile {action} (a state.db this build does not write)") from None
        if db is not None:
            db.close()


def _error_text(error: Exception) -> str:
    from hermes.store import IdentityCollision

    kind = "ValueError" if isinstance(error, IdentityCollision) else type(error).__name__
    return f"{kind}: {error}"


def purge_deleted(root: Path, name: str) -> bool:
    """Settle deleted profile *name*'s identity in the root's `state.db`. False when it failed."""
    from hermes.store import StoreError, open_existing_state, purge_profile

    try:
        db = open_existing_state(root)
        if db is None:
            return True
        try:
            purge_profile(db, name)
        finally:
            db.close()
    except (StoreError, sqlite3.Error, OSError, ValueError) as error:
        print(f"⚠ Profile was deleted, but identity purge failed for {root / 'state.db'}: {_error_text(error)}",
              file=sys.stderr)
        return False
    return True


def report_checkpoints(old: str, new: str, migrated: int, errors: int) -> None:
    if migrated:
        print(f"✓ Checkpoint identity updated: {migrated} project(s)")
    if errors:
        print("⚠ Profile was renamed, but checkpoint identity migration failed for "
              f"{errors} project(s). Retry with:\n    hermes profile migrate-identity {old} {new}", file=sys.stderr)


def migrate_renamed(ctx: Context, old: str, new: str, old_dir: Path, new_dir: Path) -> bool:
    """Move the renamed profile's identity: checkpoint projects, then the root's and its own `state.db`."""
    from hermes.agent.checkpoints import CheckpointStore
    from hermes.store import StoreError, open_existing_state, rekey_profile

    migrated, errors = CheckpointStore(new_dir / "checkpoints", ctx.environ).move_profile(old_dir)
    report_checkpoints(old, new, migrated, errors)
    success = not errors
    for home in (ctx.home.root, new_dir):
        try:
            db = open_existing_state(home)
            if db is None:
                continue
            try:
                rekey_profile(db, old, new, home=home)
            finally:
                db.close()
        except (StoreError, sqlite3.Error, OSError, ValueError) as error:
            print(f"⚠ Profile was renamed, but identity migration failed for {home / 'state.db'}: "
                  f"{_error_text(error)}", file=sys.stderr)
            success = False
    return success


@contextmanager
def _retired(source: Home, action: str) -> Generator[None]:
    """A re-created name now owns its own routes. Keep it reserved through settlement."""
    name = source.profile.name
    root = liveness.gateway(source.root)
    if root and not root.owner:
        raise Refused("Error: Stop the older gateway before repairing profile identity.")
    source.store.profiles_dir.mkdir(parents=True, exist_ok=True)
    if liveness.changing(source):
        raise Refused("Error: A profile change is pending. Restart the default gateway to finish it.")
    with liveness.change_lock(source):
        if os.path.lexists(source.path):
            raise Refused(f"Error: Profile '{name}' exists; {action} only settles the identity of a "
                          f"{'delete' if action == 'purge-identity' else 'rename'} that has already completed.")
        yield


def purge_identity(ctx: Context) -> int:
    raw = ctx.args.profile_name
    try:
        profile = names.parse(raw)
        if profile.is_default:
            raise Refused("Error: Identity purge applies to named profiles only.")
        with _retired(ctx.home.store.home(profile), "purge-identity"):
            success = purge_deleted(ctx.home.root, profile.name)
    except Refused as refused:
        return refused.report()
    except (ValueError, OSError) as error:
        return Refused(f"Error: {error}").report()
    if not success:
        return Refused("Error: session identity was not purged. Restart or stop the gateway, then run:\n"
                       f"    hermes profile purge-identity {raw}", stderr=True).report()
    print(f"✓ Session/routing identity purged: {raw}")
    return 0


def migrate_identity(ctx: Context) -> int:
    args, store = ctx.args, ctx.home.store
    try:
        old, new = names.parse(args.old_name), names.parse(args.new_name)
        if old.is_default or new.is_default:
            raise Refused("Error: Identity migration applies to named profiles only.")
        if store.state(new) is not ProfileState.LIVE:
            raise Refused(f"Error: {names.unknown(new)}")
        source, target = store.home(old), store.home(new)
        if liveness.changing(target):
            raise Refused("Error: A profile change is pending. Restart the default gateway to finish it.")
        if target.has_linked_history():
            raise Refused("Error: This profile uses a linked history or home.")
        identity = target.path.stat()
        with _retired(source, "migrate-identity"), liveness.change_lock(target):
            liveness.wait_for_release(target)
            if store.state(new) is not ProfileState.LIVE or not os.path.samestat(identity, target.path.lstat()):
                raise Refused("Error: The profile was moved or replaced.")
            success = migrate_renamed(ctx, old.name, new.name, source.path, target.path)
    except Refused as refused:
        return refused.report()
    except (ValueError, OSError, liveness.ProfileBusy) as error:
        return Refused(f"Error: {error}").report()
    if not success:
        return Refused("Error: session identity was not migrated. Restart or stop the gateway, then run:\n"
                       f"    hermes profile migrate-identity {args.old_name} {args.new_name}", stderr=True).report()
    print(f"✓ Session/routing identity migrated: {args.old_name} → {args.new_name}")
    return 0
