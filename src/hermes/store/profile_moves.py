"""Crash recovery for the directory and two SQLite files of a profile rename.

The directory rename is the decision point. Before it, restore the old name. After it,
complete both idempotent rekeys. Neither name may start a gateway or be reused until the
durable record is gone. Never replay a move onto an unrelated replacement directory.
"""

import logging
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing, suppress
from pathlib import Path

from hermes.core import fs, liveness
from hermes.core.config import yaml
from hermes.core.home import RESERVED_NAMES, Home, ProfileId, ProfileState, ProfileStore, Tomb
from hermes.store.db import Database, StoreBusy, StoreError
from hermes.store.identity import open_existing_state, purge_profile, rekey_profile

log = logging.getLogger(__name__)

type CheckpointMove = Callable[[Home, Path], tuple[int, int]]


def delete(home: Home, routes: Database | None) -> None:
    """Keep the routes if deleting the directory fails, including a refused tombstone."""
    def remove() -> None:
        home.store.delete(home.profile)

    if routes is None:
        remove()
    else:
        purge_profile(routes, home.profile.name, before_commit=remove)


def _check(home: Home) -> None:
    if home.has_linked_history():
        raise StoreError("This profile uses a linked history or home. Move it to its own directory first.")


def _history(target: Home, old: ProfileId, before_commit: Callable[[], None] | None = None) -> None:
    history = open_existing_state(target.path)
    if history is not None:
        with closing(history):
            rekey_profile(history, old.name, target.profile.name, home=target.path, before_commit=before_commit)


def _finish(record: Path, target: Home, old: ProfileId, checkpoints: CheckpointMove) -> tuple[int, int]:
    moved = failed = 0
    if (target.path / "checkpoints" / "store" / "HEAD").exists():
        moved, failed = checkpoints(target, target.store.home(old).path)
        if failed:
            log.warning("Some checkpoints still use the old name. Retry with hermes profile migrate-identity %s %s",
                        old.name, target.profile.name)
    # The old name is advisory metadata for group chat members, as in the CLI.
    with suppress(OSError, ValueError):
        path = target.path / "profile.yaml"
        with fs.FileLock.beside(path):
            doc = yaml.Document(path.read_text(encoding="utf-8")) if path.exists() else yaml.Document()
            names = doc.get(("previous_names",))
            history = list(names) if isinstance(names, list) else []
            if old.name not in history:
                doc.set(("previous_names",), [*history, old.name])
                fs.atomic_write(path, doc.text)
    record.unlink()
    fs.fsync_dir(record.parent)
    return moved, failed


def rename(store: ProfileStore, old: ProfileId, target: Home, routes: Database | None,
           checkpoints: CheckpointMove) -> tuple[int, int]:
    new = target.profile
    previous = store.tomb(new)
    source = store.home(old).path
    if old.name in RESERVED_NAMES:
        raise StoreError("This profile has a reserved name.")
    if store.state(old) is not ProfileState.LIVE:
        raise StoreError("The profile is incomplete. Finish its recovery before renaming.")
    _check(store.home(old))
    original = source.stat()
    record = liveness.rename_record(target)

    def publish() -> None:
        # A lost acknowledgement or an interrupted close can follow a successful COMMIT.
        # After that boundary recovery must finish forward, never put new history under old.
        committing = False

        def begin_commit() -> None:
            nonlocal committing
            committing = True

        fs.write_json(record, {"old": old.name, "new": new.name, "device": original.st_dev, "inode": original.st_ino})
        try:
            store.rename(old, new)
            fs.fsync_dir(record.parent)
            _history(target, old, begin_commit)
        except BaseException:
            if committing:
                raise
            if not source.exists() and target.path.is_dir() and os.path.samestat(original, target.path.stat()):
                store.rename(new, old)
                store.mark(new, previous)
            if source.is_dir() and os.path.samestat(original, source.stat()):
                fs.fsync_dir(record.parent)
                record.unlink()
            raise

    with fs.FileLock.beside(record, timeout=0):
        if os.path.lexists(record):
            raise StoreBusy("A profile rename needs recovery. Restart the default gateway.")
        if routes is None:
            publish()
        else:
            rekey_profile(routes, old.name, new.name, before_commit=publish)
        return _finish(record, target, old, checkpoints)


def recover(home: Home, routes: Database, checkpoints: CheckpointMove) -> None:
    """Only the root owning the routes settles an interrupted move, before adopting peers."""
    if not home.profile.is_default:
        return
    record = liveness.rename_record(home)
    if not os.path.lexists(record):
        return
    try:
        with fs.FileLock.beside(record, timeout=0):
            pending = liveness.pending_rename(home)
            if pending is None:
                return
            old, new = pending.old, pending.new
            store = home.store
            source, target = store.home(old), store.home(new)
            with liveness.change_lock(source), liveness.change_lock(target):
                moved = not os.path.lexists(source.path)
                current = target if moved else source
                _check(current)
                identity = current.path.stat()
                if (identity.st_dev, identity.st_ino) != (pending.device, pending.inode):
                    raise ValueError("the original directory is missing or replaced")
                if liveness.gateway(current.path) is not None:
                    raise ValueError("a gateway still owns this directory")
                if not moved:
                    store.mark(old, Tomb.NONE)
                    record.unlink()
                    fs.fsync_dir(record.parent)
                    return
                rekey_profile(routes, old.name, new.name, before_commit=lambda: _history(target, old))
                store.mark(old, Tomb.INCOMPLETE)
                store.mark(new, Tomb.NONE)
                store.retarget_sticky(old, new)
                _finish(record, target, old, checkpoints)
    except fs.LockTimeout:
        return  # A live editor is still changing the profile.
    except (ValueError, StoreError, sqlite3.Error, OSError) as error:
        log.warning("Could not finish profile rename in %s: %s", record, error)
