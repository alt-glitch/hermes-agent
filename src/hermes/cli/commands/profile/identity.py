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

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

from hermes.cli.context import NotBuilt

_LEDGER_LIMIT = 2000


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
    from hermes.store import StoreError, open_existing_state, rekey_profile

    migrated, errors = _rekey_checkpoints(old_dir, new_dir)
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


# --- checkpoint projects --------------------------------------------------------------------------


def _resolved(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def _hash(workdir: Path) -> str:
    return hashlib.sha256(str(_resolved(workdir)).encode()).hexdigest()[:16]


class _Store:
    """The bare Git store of one profile's checkpoints, with user and system Git config shut out."""

    def __init__(self, path: Path, git: str) -> None:
        self.path, self.git = path, git

    def run(self, args: list[str], workdir: Path) -> tuple[bool, str]:
        if not workdir.is_dir():
            return False, ""
        env = {k: v for k, v in os.environ.items()
               if k not in ("GIT_NAMESPACE", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_INDEX_FILE")}
        env.update(GIT_DIR=str(self.path), GIT_WORK_TREE=str(workdir), GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        try:
            done = subprocess.run([self.git, *args], env=env, cwd=workdir, capture_output=True, text=True,
                                  stdin=subprocess.DEVNULL, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return False, ""
        return done.returncode == 0, done.stdout.strip()

    def tip(self, ref: str, workdir: Path) -> str | None:
        ok, out = self.run(["rev-parse", "--verify", ref + "^{commit}"], workdir)
        return out if ok and out else None

    def meta(self, digest: str) -> Path:
        return self.path / "projects" / f"{digest}.json"

    def ledger(self, digest: str) -> Path:
        return self.path / "ledgers" / f"{digest}.json"

    def read_ledger(self, digest: str) -> dict[str, Any]:
        try:
            data = json.loads(self.ledger(digest).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def write_ledger(self, digest: str, ledger: dict[str, Any]) -> None:
        if len(ledger) > _LEDGER_LIMIT:
            def taken(item: tuple[str, Any]) -> Any:
                return item[1].get("ts", 0) if isinstance(item[1], dict) else 0

            ledger = dict(sorted(ledger.items(), key=taken, reverse=True)[:_LEDGER_LIMIT])
        path = self.ledger(digest)
        with contextlib.suppress(OSError):
            path.parent.mkdir(parents=True, exist_ok=True)
            spare = path.with_suffix(".json.tmp")
            spare.write_text(json.dumps(ledger), encoding="utf-8")
            spare.replace(path)


def _rekey_checkpoints(old_dir: Path, new_dir: Path) -> tuple[int, int]:
    """(projects moved, projects that failed) in the renamed profile's checkpoint store."""
    old_root, new_root = _resolved(old_dir), _resolved(new_dir)
    path = new_root / "checkpoints" / "store"
    if not (path / "HEAD").exists():
        return 0, 0
    git = shutil.which("git")
    if git is None:
        return 0, 1  # without Git the ref cannot move; moving only the metadata would orphan the history
    store, migrated, errors = _Store(path, git), 0, 0
    projects = path / "projects"
    for meta_path in projects.glob("*.json") if projects.is_dir() else ():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict) or not meta.get("workdir"):
            continue
        old_workdir = _resolved(str(meta["workdir"]))
        if not old_workdir.is_relative_to(old_root):
            continue
        new_workdir = new_root / old_workdir.relative_to(old_root)
        if not new_workdir.is_dir():
            continue
        try:
            _rekey_project(store, meta_path.stem, meta, old_workdir, new_workdir)
            migrated += 1
        except OSError:
            errors += 1
    return migrated, errors


def _rekey_project(store: _Store, old: str, meta: dict[str, Any], old_workdir: Path, new_workdir: Path) -> None:
    """Install the project under its new hash, then drop the old one. History already taken under
    the new path wins: the new ref is made only when absent, and the old identity goes only when
    its tip is an ancestor of the new one (otherwise the two are different projects: refuse)."""
    new = _hash(new_workdir)
    old_ref, new_ref = f"refs/hermes/{old}", f"refs/hermes/{new}"
    old_tip, new_tip = store.tip(old_ref, new_workdir), store.tip(new_ref, new_workdir)
    if old_tip and new_tip and not store.run(["merge-base", "--is-ancestor", old_tip, new_tip], new_workdir)[0]:
        raise OSError(f"target identity already exists: {new_ref} does not descend from {old_ref}")
    if not store.meta(new).exists():
        moved = dict(meta, workdir=str(new_workdir), **_parent_identity(new_workdir))
        store.meta(new).parent.mkdir(parents=True, exist_ok=True)
        store.meta(new).write_text(json.dumps(moved), encoding="utf-8")
    if store.ledger(old).exists():
        ledger = {_rebased(k, old_workdir, new_workdir): v for k, v in store.read_ledger(old).items()}
        ledger.update(store.read_ledger(new))  # written under the new name: newer
        store.write_ledger(new, ledger)
    if old_tip:
        if not new_tip and not store.run(["update-ref", new_ref, old_tip], new_workdir)[0]:
            raise OSError(f"could not create {new_ref}")
        if not store.run(["update-ref", "-d", old_ref], store.path.parent)[0]:
            raise OSError(f"could not delete {old_ref}")
    for stale in (store.meta(old), store.ledger(old), store.path / "indexes" / old):
        with contextlib.suppress(OSError):
            stale.unlink(missing_ok=True)


def _rebased(raw: str, old_workdir: Path, new_workdir: Path) -> str:
    try:
        return str(new_workdir / Path(raw).relative_to(old_workdir))
    except (TypeError, ValueError):
        return raw


def _parent_identity(workdir: Path) -> dict[str, int]:
    """The (device, inode) of the working directory's parent, which pruning uses to tell a deleted
    project from a detached volume; nothing when the filesystem has no usable identity."""
    try:
        st = workdir.parent.stat()
    except OSError:
        return {}
    return {"workdir_parent_dev": st.st_dev, "workdir_parent_ino": st.st_ino} if st.st_dev and st.st_ino else {}
