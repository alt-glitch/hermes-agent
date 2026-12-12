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
from pathlib import Path

from hermes.cli.context import NotBuilt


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


def migrate_renamed(root: Path, old: str, new: str, old_dir: Path, new_dir: Path) -> None:
    """Move the renamed profile's identity: checkpoint projects, then the root's and its own `state.db`."""
    from hermes.agent.checkpoints import CheckpointStore
    from hermes.store import StoreError, open_existing_state, rekey_profile

    migrated, errors = CheckpointStore(new_dir / "checkpoints", os.environ).move_profile(old_dir)
    if migrated:
        print(f"✓ Checkpoint identity updated: {migrated} project(s)")
    if errors:
        print("⚠ Profile was renamed, but checkpoint identity migration failed for "
              f"{errors} project(s). Retry with:\n    hermes profile migrate-identity {old} {new}", file=sys.stderr)
    for home in (root, new_dir):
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
