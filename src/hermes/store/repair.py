"""Repair a `state.db` whose schema is malformed or whose search index rejects writes (`main`'s
`persistence/sqlite/_state/repair.py`, #50502), never losing a committed row.

The two damage classes `main` repairs: a malformed `sqlite_master` (a duplicated object, "table messages_fts
already exists": even a `PRAGMA` fails, every client shows no sessions), and a full-text index that rejects
writes while reads and `integrity_check` pass (every new message fails through the `messages_fts*` triggers).
`check` finds both, and a drifted B-tree index, the way `main`'s `_db_opens_cleanly` does.

`repair` keeps `main`'s guarantees:
- the damaged file is copied raw first (`state.db.malformed-backup-<stamp>`, deduplicated by content, the newest
  three kept), and a refused copy stops the repair: it is the way back when every strategy fails;
- the strategies (FTS rebuild, REINDEX, de-duplicating `sqlite_master`, dropping the search schema and VACUUM) run
  least destructive first on a snapshot nothing else holds; only a snapshot that then checks clean is copied back,
  through SQLite's backup API under an exclusive lock, so a failed strategy cannot touch the user's rows (a VACUUM
  over a damaged schema b-tree drops every table it cannot read);
- one repairer at a time across processes, none while another process holds the file;
- the same damaged file is attempted at most three times (`<db>.repair-attempts.json`), so damage no strategy can
  heal does not take a fresh multi-hundred-MB backup on every start (#86747).
"""

import contextlib
import datetime
import hashlib
import json
import os
import shutil
import sqlite3
import time
from collections.abc import Callable, Generator
from dataclasses import dataclass
from pathlib import Path

from hermes.core.fs import FileLock, write_json
from hermes.store.db import statements
from hermes.store.holders import refusal

FTS_TABLES = ("messages_fts", "messages_fts_trigram")
MAX_ATTEMPTS = 3          # failed repairs of one damaged file before `repair` stops trying
MAX_BACKUPS = 3           # forensic copies kept
_SIDECARS = ("-wal", "-shm", "-journal")
_LOCK_TIMEOUT = 120.0     # the slowest legitimate holder: a VACUUM of a multi-GB file
_NOT_BUILT = ("no such table", "no such column")
_NO_FTS = ("no such module", "no such tokenizer")
_MANUAL = "manual restore from backup may be required"


@dataclass(frozen=True, slots=True)
class Repaired:
    """What `repair` did. *strategy*: the step that healed the file (`already_healthy` when it needed none);
    *backup*: the raw copy taken first; *error*: why it did not heal, when it did not."""

    repaired: bool
    strategy: str | None = None
    backup: Path | None = None
    error: str | None = None


def sidecars(path: Path) -> tuple[Path, ...]:
    return tuple(path.with_name(path.name + suffix) for suffix in _SIDECARS)


def _connect(path: Path, timeout: float = 5.0) -> sqlite3.Connection:
    return sqlite3.connect(path, timeout=timeout, isolation_level=None, check_same_thread=False)


def check(path: Path) -> str | None:
    """None when *path* opens cleanly, else why not: the statement that trips a malformed schema, `integrity_check`,
    a `sessions` read, a read and a rolled-back write through each search index (an index that rejects writes
    passes every read check)."""
    try:
        with contextlib.closing(_connect(path)) as conn:
            conn.execute("PRAGMA journal_mode").fetchone()
            problems = [str(row[0]) for row in conn.execute("PRAGMA integrity_check") if str(row[0]).lower() != "ok"]
            if problems:
                return "; ".join(problems[:3])
            conn.execute("SELECT COUNT(*) FROM sessions").fetchone()
            for table in FTS_TABLES:
                try:
                    conn.execute(f"SELECT 1 FROM {table} WHERE {table} MATCH '\"\"' LIMIT 1").fetchone()
                except sqlite3.DatabaseError as error:
                    if not _absent(error):
                        return f"fts5 read probe failed on {table}: {error}"
            return _write_probe(conn)
    except sqlite3.DatabaseError as error:
        return str(error)


def _absent(error: sqlite3.DatabaseError) -> bool:
    """A search index this file or this SQLite build lacks: not damage (repair would drop the index)."""
    text = str(error).lower()
    return isinstance(error, sqlite3.OperationalError) and any(mark in text for mark in (*_NO_FTS, *_NOT_BUILT))


def _write_probe(conn: sqlite3.Connection) -> str | None:
    """A row through the `messages_fts*` triggers, each index flushed to its segments as a committed append
    would be, then rolled back."""
    probe = f"_hermes_fts_health_probe_{time.time_ns()}"
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT INTO sessions (id, source, started_at) VALUES (?, ?, ?)", (probe, "_health_probe",
                                                                                         time.time()))
        conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
                     (probe, "user", "_fts_health_probe", time.time()))
        for table in FTS_TABLES:
            try:
                conn.execute(f"INSERT INTO {table}({table}) VALUES('flush')")
            except sqlite3.OperationalError as error:
                if not _absent(error):
                    raise
    except sqlite3.DatabaseError as error:
        if any(mark in str(error).lower() for mark in _NOT_BUILT):
            return None  # a file still being created
        return f"fts5 write probe failed: {error}"
    finally:
        with contextlib.suppress(sqlite3.Error):
            conn.execute("ROLLBACK")
    return None


# The canonical history tables, in the order `main` reports their drift.
HISTORY = ("sessions", "messages")


def drift(path: Path) -> str | None:
    """For a file that opens cleanly: the first column of a history table (`HISTORY`) of the schema this Hermes
    writes that the file lacks, worded as the read error it causes (`no such column: sessions.project_id`), or
    None. That is an older Hermes's file, which the store's upgrade brings up to date: not damage. Read only."""
    declared = sqlite3.connect(":memory:")
    try:
        for statement in statements((Path(__file__).parent / "schema" / "state.sql").read_text(encoding="utf-8")):
            declared.execute(statement)
        wanted = {table: [row[1] for row in declared.execute(f'PRAGMA table_info("{table}")')] for table in HISTORY}
    finally:
        declared.close()
    with contextlib.closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        for table, columns in wanted.items():
            have = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
            if not have:
                return f"no such table: {table}"
            if missing := next((column for column in columns if column not in have), None):
                return f"no such column: {table}.{missing}"
    return None


# --- the strategies, least destructive first; each changes the snapshot it is given ---------------------


def _rebuild_fts(conn: sqlite3.Connection) -> None:
    """Rewrite each index from its content: an index that rejects writes while reads work."""
    for table in FTS_TABLES:
        with contextlib.suppress(sqlite3.OperationalError):  # an index this file does not have
            conn.execute(f"INSERT INTO {table}({table}) VALUES('rebuild')")


def _reindex(conn: sqlite3.Connection) -> None:
    """A B-tree index drifted from its table ("wrong # of entries in index"): rebuilt from the table's rows."""
    conn.execute("REINDEX")


def _edit_master(conn: sqlite3.Connection, edit: Callable[[], bool]) -> None:
    conn.execute("PRAGMA writable_schema=ON")
    if edit():  # live readers drop their cached schema
        cookie = conn.execute("PRAGMA schema_version").fetchone()[0]
        conn.execute(f"PRAGMA schema_version={cookie + 1}")
    conn.execute("PRAGMA writable_schema=OFF")


def _dedup_schema(conn: sqlite3.Connection) -> None:
    """A duplicated `sqlite_master` entry: the lowest rowid of each (type, name) is kept."""
    def edit() -> bool:
        twins = conn.execute("SELECT type, name, MIN(rowid) FROM sqlite_master GROUP BY type, name "
                             "HAVING COUNT(*) > 1").fetchall()
        for kind, name, keep in twins:
            conn.execute("DELETE FROM sqlite_master WHERE type IS ? AND name IS ? AND rowid <> ?", (kind, name, keep))
        return bool(twins)

    _edit_master(conn, edit)


def _drop_fts(conn: sqlite3.Connection) -> None:
    """Every search object dropped and the file rebuilt: the indexes come back from the messages when the store
    next opens (`state_upgrade`). The destructive step, and why every step runs on a snapshot."""
    def edit() -> bool:
        return conn.execute("DELETE FROM sqlite_master WHERE name LIKE 'messages_fts%'").rowcount > 0

    _edit_master(conn, edit)
    conn.execute("VACUUM")


STRATEGIES: tuple[tuple[str, Callable[[sqlite3.Connection], None]], ...] = (
    ("rebuild_fts", _rebuild_fts),
    ("reindex_btree", _reindex),
    ("dedup_schema", _dedup_schema),
    ("drop_fts_rebuild", _drop_fts),
)


# --- the attempt ledger and the forensic copies ---------------------------------------------------------


def _fingerprint(path: Path) -> str | None:
    """The damaged file's identity: its size and a bounded sample, so a repaired or replaced file starts over."""
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            head = handle.read(1 << 16)
            handle.seek(max(0, size - (1 << 16)))
            tail = handle.read(1 << 16)
    except OSError:
        return None
    return hashlib.sha256(str(size).encode() + head + tail).hexdigest()


def _ledger(path: Path) -> Path:
    return path.with_name(path.name + ".repair-attempts.json")


def attempts_spent(path: Path) -> bool:
    """Whether this damaged file has had its three failed repairs."""
    try:
        data = json.loads(_ledger(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (isinstance(data, dict) and data.get("fingerprint") == _fingerprint(path)
            and int(data.get("attempts") or 0) >= MAX_ATTEMPTS)


def _record(path: Path, *, repaired: bool, fingerprint: str | None) -> None:
    ledger = _ledger(path)
    if repaired:
        ledger.unlink(missing_ok=True)
        return
    try:
        data = json.loads(ledger.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    spent = int(data.get("attempts") or 0) if isinstance(data, dict) and data.get("fingerprint") == fingerprint else 0
    with contextlib.suppress(OSError):
        write_json(ledger, {"fingerprint": fingerprint, "attempts": spent + 1})


def backups(path: Path) -> list[Path]:
    """The forensic copies of *path*, newest first."""
    prefix = f"{path.name}.malformed-backup-"
    found = [p for p in path.parent.glob(prefix + "*") if not p.name.endswith(_SIDECARS)]
    return sorted(found, key=lambda p: p.name, reverse=True)


def _content(path: Path) -> str | None:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
    except OSError:
        return None
    return digest.hexdigest()


def backup(path: Path) -> tuple[Path | None, str | None]:
    """A raw copy of *path* and its sidecars (it may not open, so its bytes are kept as they are); the newest
    copy again when it holds the same bytes. (copy, None) or (None, why it was refused)."""
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    target = path.with_name(f"{path.name}.malformed-backup-{stamp}")
    sequence = 0
    while target.exists():
        sequence += 1
        target = path.with_name(f"{path.name}.malformed-backup-{stamp}_{sequence}")
    newest = backups(path)[:1]
    if newest and _content(newest[0]) == _content(path):
        return newest[0], None
    size = sum(p.stat().st_size for p in (path, *sidecars(path)) if p.exists())
    if shutil.disk_usage(path.parent).free < 2 * size + (64 << 20):
        return None, f"not enough free space beside {path} for a backup copy ({size >> 20} MB)"
    staged = path.with_name(f"{path.name}.backup-staging-{stamp}")
    pairs = [(path, staged, target)] + [
        (side, staged.with_name(staged.name + suffix), target.with_name(target.name + suffix))
        for side, suffix in zip(sidecars(path), _SIDECARS, strict=True) if side.exists()]
    try:
        for source, stage, _ in pairs:
            shutil.copy2(source, stage)
        for _, stage, final in reversed(pairs):  # the database last: its name is what counts as a copy
            os.replace(stage, final)
    except OSError as error:
        for _, stage, final in pairs:
            stage.unlink(missing_ok=True)
            final.unlink(missing_ok=True)
        return None, f"backup copy failed: {error}"
    for stale in backups(path)[MAX_BACKUPS:]:
        for victim in (stale, *sidecars(stale)):
            victim.unlink(missing_ok=True)
    return target, None


def _unlink_all(path: Path) -> None:
    for victim in (path, *sidecars(path)):
        victim.unlink(missing_ok=True)


@contextlib.contextmanager
def _exclusive(path: Path) -> Generator[sqlite3.Connection]:
    """One connection that keeps every other writer out from the snapshot to the copy back (`locking_mode=
    EXCLUSIVE` holds after the short exclusive transaction is rolled back: the backup API needs none open)."""
    conn = _connect(path, timeout=0.0)
    try:
        conn.execute("PRAGMA locking_mode=EXCLUSIVE")
        conn.execute("BEGIN EXCLUSIVE")
        conn.execute("ROLLBACK")
        yield conn
    finally:
        with contextlib.suppress(sqlite3.Error):
            conn.execute("PRAGMA locking_mode=NORMAL")
        conn.close()


def repair(path: Path, *, keep_backup: bool = True) -> Repaired:
    """Heal *path* (see the module); the user's rows are never changed by a strategy that fails."""
    if not path.exists():
        return Repaired(False, error=f"{path} does not exist")
    if attempts_spent(path):
        return Repaired(False, error=f"{path} was already repaired {MAX_ATTEMPTS} times without healing; "
                                     f"{_MANUAL}. Run: hermes sessions recover --source {path} --inspect-only")
    with FileLock(f"{path}.repair.lock", timeout=_LOCK_TIMEOUT):
        if (reason := check(path)) is None:  # another repairer may have healed it while this one waited
            return Repaired(True, "already_healthy")
        if refusal(path, "repair") is not None:
            return Repaired(False, error="a live writer still holds state.db; skipped schema surgery to avoid tearing "
                                         "b-tree pages under a concurrent writer. Stop the gateway (hermes gateway "
                                         "stop) and retry.")
        fingerprint = _fingerprint(path)
        kept = None
        if keep_backup:
            kept, refused = backup(path)
            if kept is None:
                return Repaired(False, error=f"pre-repair backup refused; aborting schema repair to avoid mutating "
                                             f"the only copy of the damaged DB: {refused}")
        try:
            healed, strategy, error = _repair_locked(path, reason)
        except (sqlite3.Error, OSError) as refused:  # not proof the damage cannot heal: no attempt is spent
            return Repaired(False, backup=kept, error=f"could not acquire exclusive state.db repair ownership; "
                                                      f"skipped schema surgery to avoid overwriting a concurrent "
                                                      f"writer. Stop the gateway and retry: {refused}")
        _record(path, repaired=healed, fingerprint=fingerprint)
        return Repaired(healed, strategy, kept, error)


def _repair_locked(path: Path, reason: str) -> tuple[bool, str | None, str | None]:
    """(healed, the strategy that healed it, why not) on a snapshot of *path*, copied back only when healed."""
    scratch = path.with_name(f"{path.name}.repair-scratch")
    _unlink_all(scratch)
    with _exclusive(path) as live:
        try:
            with contextlib.closing(_connect(scratch)) as copy:
                live.backup(copy)
            for name, strategy in STRATEGIES:
                try:
                    with contextlib.closing(_connect(scratch)) as conn:
                        strategy(conn)
                    reason = check(scratch) or ""
                except sqlite3.DatabaseError as error:
                    reason = str(error)
                if not reason:
                    with contextlib.closing(_connect(scratch)) as healed:
                        healed.backup(live)
                    return True, name, None
            return False, None, reason
        finally:
            _unlink_all(scratch)


_attempted: set[Path] = set()  # one automatic repair per file per process: no repair loop
# SQLite primary result codes that say nothing about the file's content: permission, busy, locked, read-only,
# I/O, full, cannot open. A writer meeting one of these leaves the file alone.
_NOT_DAMAGE = frozenset({3, 5, 6, 8, 10, 13, 14})


def heal_on_open(path: Path, error: sqlite3.DatabaseError) -> bool:
    """`main`'s repair when a writer opens a damaged `state.db`: once per file per process, never past the attempt
    ledger, and only when *error* can be damage and `check` finds some. True when the file now opens cleanly."""
    if (error.sqlite_errorcode & 0xFF) in _NOT_DAMAGE or path in _attempted or not path.exists():
        return False
    _attempted.add(path)
    return check(path) is not None and repair(path).repaired
