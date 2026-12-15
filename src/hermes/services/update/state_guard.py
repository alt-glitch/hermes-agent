"""After the update: each profile's `state.db` checked, and one found damaged put back from this update's own snapshot.

`main`'s post-update integrity guard (update_cmd_maint.py `_verify_and_restore_state_dbs_post_update`; #97994,
#147938, #68474), for the invoking home ("default home", as `main` names it) and then every sibling profile, each
against the snapshot this update took of it, never an older one (that would roll healthy rows back):

- the check is `main`'s `verify_sqlite_integrity`: size, SQLite's header, then `PRAGMA integrity_check` (over
  2 GiB a cheap schema probe instead: a full walk of a 30 GB database reads as a hung update, #70553);
- a database `hermes` could not even look at (its size unknown) is deferred, never restored over;
- a file SQLite cannot read even the schema of is not written over (`main` refuses: it cannot read the file's
  runtime epoch); the screen points at `hermes sessions recover`;
- before the snapshot goes in, the damaged file and its sidecars are copied aside as
  `state.db.replaced-<stamp>-<pid>`: rows newer than the snapshot are only there, and `hermes sessions recover`
  salvages them; a copy that fails stops the restore (a damaged database beats none);
- the snapshot is written into the live file page by page (a process holding it open reads the restored rows),
  else the file is replaced; the result is checked again and must hold every table the snapshot held.

`main` also takes the runtime-ownership reservation first so no gateway starts meanwhile; the page write here
takes SQLite's own lock, and the update restarts gateways only after this guard.
The pre-update side (`main`'s `_verify_state_db_after_snapshot`): `after_snapshot`.
Never raises: a guard that crashes the update is worse than what it detects.
"""

import os
import shutil
import sqlite3
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Final, NamedTuple

from hermes.core.units import ByteCount, byte_count
from hermes.services.backup.snapshot import FOLDER

Say = Callable[[str], None]

MAX_BYTES: Final = byte_count(2 << 30)
_HEADER: Final = b"SQLite format 3\0"
_SIDECARS: Final = ("", "-wal", "-shm", "-journal")


class Verdict(NamedTuple):
    valid: bool
    message: str
    size: ByteCount | None  # None: the file could not be looked at, so nothing is known about its bytes


def verify(path: Path, *, max_bytes: ByteCount = MAX_BYTES) -> Verdict:
    """`main`'s `verify_sqlite_integrity`, message for message."""
    try:
        size = byte_count(path.stat().st_size)
    except FileNotFoundError:
        return Verdict(False, f"not found: {path}", None)
    except OSError as error:
        return Verdict(False, f"cannot stat: {error}", None)
    if size < 100:
        return Verdict(False, f"too small ({size} bytes) to be a valid SQLite database", size)
    try:
        with open(path, "rb") as handle:
            head = handle.read(len(_HEADER))
    except OSError:
        return Verdict(False, "cannot read header", size)
    if head != _HEADER:
        return Verdict(False, f"missing SQLite header magic (got {head[:16].hex()!r})", size)
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=1.0)
        try:
            if max_bytes > 0 and size > max_bytes:
                conn.execute("PRAGMA schema_version").fetchone()
                conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
                return Verdict(True, f"size {size:,} bytes exceeds max_bytes {max_bytes:,}; skipped PRAGMA "
                                     "integrity_check (header + schema probe passed)", size)
            rows = [str(row[0]) for row in conn.execute("PRAGMA integrity_check")]
        finally:
            conn.close()
    except sqlite3.Error as error:
        probe = "schema probe failed" if max_bytes > 0 and size > max_bytes else "cannot open database"
        return Verdict(False, f"{probe}: {error}", size)
    if rows == ["ok"]:
        return Verdict(True, "integrity check passed", size)
    return Verdict(False, f"integrity check failed: {'; '.join(rows[:5])}", size)


def after_snapshot(home: Path, snapshot: str, say: Say, *, max_bytes: ByteCount) -> None:
    """The live `state.db` checked right after the pre-update snapshot (*max_bytes*: the snapshot's own file limit):
    one a concurrent writer damaged is said before any code moves, with whether the snapshot itself is good."""
    live = home / "state.db"
    if not live.exists() or (found := verify(live, max_bytes=max_bytes)).valid:
        return
    say(f"  ⚠ state.db integrity check FAILED after snapshot: {found.message}")
    copy = home / FOLDER / snapshot / "state.db"
    if not copy.exists():
        say("  ⚠ Snapshot does not contain state.db (was skipped or too large).")
    elif verify(copy).valid:
        say("  ✓ Snapshot copy is valid — continuing update.")
        say("    If state.db is lost after update it will be auto-restored.")
    else:
        say("  ✗ Snapshot copy ALSO failed integrity — the source was already corrupted before the backup.")
    say("")


def guard(homes: Iterable[tuple[str, Path, str | None]], say: Say) -> None:
    """Each (label, home, this update's snapshot of it), in order: the invoking home first."""
    for label, home, snapshot in homes:
        _one(home, label, snapshot, say)


def _one(home: Path, label: str, snapshot: str | None, say: Say) -> None:
    state = home / "state.db"
    try:
        if not state.exists():
            return
        found = verify(state)
        if found.valid:
            return
        if found.size is None:
            say(f"  ⚠ state.db verification deferred ({label}): {found.message}")
            return
        say("")
        say(f"⚠ state.db is corrupted after update ({label}): {found.message}")
        copy = home / FOLDER / snapshot / "state.db" if snapshot else None
        if copy is None or not copy.is_file():
            say("  ⚠ No state.db snapshot from this update for this home; state.db left unchanged.")
            return
        if not verify(copy).valid:
            say(f"  ⚠ Snapshot {snapshot} did not verify; state.db left unchanged.")
            return
        now = verify(state)  # a repair may have finished since the first look
        if now.valid:
            say(f"  ✓ state.db verifies now ({label}); it was repaired meanwhile and left unchanged.")
        elif now.size is None:
            say(f"  ⚠ state.db verification deferred ({label}): {now.message}")
        elif _restore(state, copy, say):
            say(f"  ✓ Auto-restored from snapshot {snapshot} ({label})")
        else:
            say("  ✗ Auto-restore did not complete; see the restore diagnostic above.")
    except (OSError, sqlite3.Error) as error:
        say(f"  ✗ Auto-restore file copy failed: {error}")


def _restore(state: Path, copy: Path, say: Say) -> bool:
    if not _schema_readable(state):
        # `main` reads the damaged file's runtime epoch before writing over it and refuses when SQLite cannot read
        # even its schema: an in-place restore there is a guess; transcript salvage into a new file is not.
        for line in _REFUSED:
            say(line)
        return False
    kept = state.with_name(f"{state.name}.replaced-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{os.getpid()}")
    try:
        _keep_aside(state, kept)
    except OSError as error:
        say(f"  ✗ Auto-restore file copy failed: {error}")
        say("    state.db was not restored.")
        return False
    if not _publish(copy, state):
        if _unchanged(state, kept):
            _discard(kept)
            for line in _REFUSED:
                say(line)
        else:
            say("  ✗ Auto-restore failed part-way; state.db may be missing or changed.")
            say(f"    The pre-restore state.db is kept at {kept}")
            say(f"    Salvage it with `hermes sessions recover --source {kept} --output <new-path> --allow-partial`")
        return False
    say(f"  ⚠ Replaced state.db kept at {kept}")
    say(f"    Rows newer than snapshot {copy.parent.name} are only there: salvage them with")
    say(f"    `hermes sessions recover --source {kept} --output <new-path> --allow-partial`")
    restored = verify(state)
    missing = _missing_tables(state, copy) if restored.valid else None
    if not restored.valid or missing:
        problem = f"missing tables {', '.join(missing)}" if missing else restored.message
        say(f"  ✗ state.db WAS replaced from snapshot {copy.parent.name}, but SQLite finds the restored copy "
            f"damaged ({problem}).")
        say(f"    The database it replaced is kept at {kept}")
        return False
    return True


_REFUSED: Final = (
    "  ✗ Auto-restore refused or failed; state.db was not restored.",
    "    Stop the owning runtime and close database handles before retrying.",
    "    If the canonical runtime epoch is unreadable, do not restore in place:",
    "    use `hermes sessions recover --source <snapshot> --output <separate-path>`",
    "    to salvage transcripts into a separate output.",
)


def _pairs(state: Path, kept: Path) -> list[tuple[Path, Path]]:
    source = Path(os.path.realpath(state))  # SQLite keeps a linked database's sidecars beside its target
    return [(source.with_name(source.name + s), kept.with_name(kept.name + s)) for s in _SIDECARS]


def _keep_aside(state: Path, kept: Path) -> None:
    _discard(kept)
    try:
        for source, target in _pairs(state, kept):
            if source.exists():
                shutil.copyfile(source, target)
                target.chmod(0o600)
    except OSError:
        _discard(kept)
        raise


def _discard(kept: Path) -> None:
    for suffix in _SIDECARS:
        kept.with_name(kept.name + suffix).unlink(missing_ok=True)


def _unchanged(state: Path, kept: Path) -> bool:
    for live, copy in _pairs(state, kept):
        if live.exists() != copy.exists():
            return False
        if live.exists() and live.read_bytes() != copy.read_bytes():
            return False
    return True


def _publish(copy: Path, state: Path) -> bool:
    """The snapshot written into the live file page by page (holders read the restored rows); else, when SQLite
    cannot write into the damaged file, the file replaced (its stale sidecars removed first)."""
    try:
        source = sqlite3.connect(f"{copy.resolve().as_uri()}?mode=ro", uri=True)
        try:
            target = sqlite3.connect(state, timeout=10.0)
            try:
                source.backup(target)
            finally:
                target.close()
        finally:
            source.close()
        return True
    except sqlite3.Error:
        pass
    staged = state.with_name(f".{state.name}.restore-{os.getpid()}")
    try:
        shutil.copyfile(copy, staged)
        staged.chmod(0o600)
        for suffix in _SIDECARS[1:]:
            state.with_name(state.name + suffix).unlink(missing_ok=True)
        os.replace(staged, state)
        return True
    except OSError:
        return False
    finally:
        staged.unlink(missing_ok=True)


def _schema_readable(path: Path) -> bool:
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            conn.execute("SELECT 1 FROM sqlite_master").fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return False
    return True


def _missing_tables(state: Path, copy: Path) -> list[str] | None:
    def tables(path: Path) -> set[str]:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()

    try:
        return sorted(tables(copy) - tables(state))
    except sqlite3.Error:
        return None


__all__ = ["after_snapshot", "guard", "verify"]
