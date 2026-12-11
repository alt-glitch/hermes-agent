"""The doctor's state.db rows: the session count, its health (main's probes: integrity, a session
read, FTS reads, an FTS write rolled back), the stats snapshot, and the WAL size.

The home is never written. The file is opened read-only, and a WAL database with no live sidecars
is opened `immutable` (a plain read-only open of one creates `-wal` and `-shm` and leaves them).
The write probe needs a writable database, so the probes run on a copy taken with SQLite's backup
API in a private temporary directory: the same pages, so the same triggers fail on the same index,
and nothing is written beside the user's file (main probes in place under a rolled-back transaction).
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import sys
import tempfile
import time
from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.cli.commands._doctor_facts import Facts
from hermes.cli.commands._doctor_host import human_bytes
from hermes.cli.commands._doctor_report import Report

FTS = ("messages_fts", "messages_fts_trigram")
LARGE = 1 << 30           # main's STATE_DB_SIZE_WARN_BYTES, and its write-probe snapshot limit
WAL_WARN, WAL_NOTE = 50 << 20, 10 << 20
MALFORMED = ("malformed database schema", "database disk image is malformed")
FIX_FTS = ("state.db FTS write corruption — run 'hermes doctor --fix' (or 'hermes sessions repair') to rebuild the "
           "FTS index")
FIX_SCHEMA = ("state.db schema malformed — run 'hermes doctor --fix' (or 'hermes sessions repair') to recover hidden "
              "sessions")
STRUCTURAL = ("state.db structural corruption (canonical tables/indexes damaged, not the FTS index) — an FTS rebuild "
              "cannot repair it. Stop the gateway, then run 'hermes {sel}sessions recover --source {db} "
              "--inspect-only' and, if it reports recoverable, 'hermes {sel}sessions recover --source {db} --output "
              "recovered-state.db'. Do NOT restore a .malformed-backup copy beside state.db: it is a snapshot of the "
              "same corrupt file.")


@dataclass(frozen=True, slots=True)
class Stats:
    pages: int | None = None
    page_size: int | None = None
    free: int | None = None
    journal: str | None = None
    messages: int | None = None
    sessions: int | None = None
    fts: tuple[str, ...] | None = None
    rebuild_pending: bool = False


def state_db(r: Report, f: Facts, selector: str) -> None:
    """main's `_check_state_db`; *selector* is the `-p NAME ` a copied command needs."""
    path = f.path / "state.db"
    shown = f"{f.shown}/state.db"
    if not path.exists():
        r.info(f"{shown} not created yet (will be created on first session)")
        return
    retired = _holders(path, retired=True)
    if retired:
        names = ", ".join(_describe(pid) for pid in retired)
        r.warn(f"{shown}: {len(retired)} process(es) still hold a retired WAL generation ({names})",
               "(every new session refuses to open until they exit; health/stats probes skipped)")
        r.issues.append(f"state.db retired WAL generation held by {names} — stop the host gateway, dashboard and "
                        f"cron writers among them ('hermes {selector}gateway stop' stops the ONE host process "
                        "serving every profile, quit the Desktop app), do not delete the WAL yourself, then rerun "
                        "'hermes doctor'")
        return
    _health(r, path, shown, selector)
    _stats(r, path)
    _wal(r, path)


@contextlib.contextmanager
def reader(path: Path) -> Generator[sqlite3.Connection]:
    """*path* open for reading only, creating nothing beside it."""
    wal_mode = _header(path)[18:19] == b"\x02"
    sidecars = all(Path(f"{path}-{s}").exists() for s in ("wal", "shm"))
    query = "immutable=1" if wal_mode and not sidecars else "mode=ro"
    conn = sqlite3.connect(f"{path.absolute().as_uri()}?{query}", uri=True, timeout=2.0)
    try:
        yield conn
    finally:
        conn.close()


def _header(path: Path) -> bytes:
    try:
        with path.open("rb") as handle:
            return handle.read(20)
    except OSError:
        return b""


def _health(r: Report, path: Path, shown: str, selector: str) -> None:
    try:
        with reader(path) as conn:
            count = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            r.ok(f"{shown} exists ({count} sessions)")
            reason = _probe(conn, path)
    except sqlite3.Error as error:
        _unreadable(r, path, shown, selector, error)
        return
    if reason is None:
        return
    if _structural(path):
        _report_structural(r, path, shown, selector, reason)
        return
    r.warn(f"{shown} fails a write-health probe (FTS index may be corrupt)", f"({reason})")
    r.issues.append(FIX_FTS)


def _probe(conn: sqlite3.Connection, path: Path) -> str | None:
    """main's `_db_opens_cleanly`, on a private copy when the write probe can run on one."""
    if path.stat().st_size > LARGE:
        return _read_probes(conn)  # main does not copy a store this size either
    with tempfile.TemporaryDirectory(prefix="hermes-doctor-") as scratch:
        copy = sqlite3.connect(Path(scratch) / "state.db")
        try:
            conn.backup(copy)
            return _read_probes(copy) or _write_probe(copy)
        finally:
            copy.close()


def _read_probes(conn: sqlite3.Connection) -> str | None:
    conn.execute("PRAGMA journal_mode").fetchone()
    problems = [str(row[0]) for row in conn.execute("PRAGMA integrity_check") if str(row[0]).lower() != "ok"]
    if problems:
        return "; ".join(problems[:3])
    conn.execute("SELECT COUNT(*) FROM sessions").fetchone()
    for table in FTS:
        try:
            conn.execute(f"SELECT 1 FROM {table} WHERE {table} MATCH '\"\"' LIMIT 1").fetchone()
        except sqlite3.OperationalError as error:
            if not _not_there(error):
                return f"fts5 read probe failed on {table}: {error}"
        except sqlite3.DatabaseError as error:
            return f"fts5 read probe failed on {table}: {error}"
    return None


def _write_probe(conn: sqlite3.Connection) -> str | None:
    """Drive one row through the FTS triggers and flush, then roll back: the corruption that lets
    reads and integrity_check pass while every append fails."""
    probe = f"_hermes_fts_health_probe_{time.time_ns()}"
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT INTO sessions (id, source, started_at) VALUES (?, ?, ?)",
                     (probe, "_health_probe", time.time()))
        conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
                     (probe, "user", "_fts_health_probe", time.time()))
        for table in FTS:
            try:
                conn.execute(f"INSERT INTO {table}({table}) VALUES('flush')")
            except sqlite3.OperationalError as error:
                if not _not_there(error):
                    raise
    except sqlite3.DatabaseError as error:
        return None if "no such table" in str(error).lower() else f"fts5 write probe failed: {error}"
    finally:
        with contextlib.suppress(sqlite3.Error):
            conn.execute("ROLLBACK")
    return None


def _not_there(error: sqlite3.OperationalError) -> bool:
    """A build without FTS5 or the trigram tokenizer, or an index not created yet: not corruption."""
    text = str(error).lower()
    return any(word in text for word in ("no such module", "no such tokenizer", "no such table", "no such column"))


def _structural(path: Path) -> bool:
    """integrity_check names damage outside the FTS shadow tables."""
    try:
        with reader(path) as conn:
            rows = [str(row[0]) for row in conn.execute("PRAGMA integrity_check")]
    except sqlite3.Error:
        return True
    damage = [row for row in rows if row.lower() != "ok"]
    return any(not any(table in row for table in FTS) for row in damage)


def _report_structural(r: Report, path: Path, shown: str, selector: str, reason: object) -> None:
    r.warn(f"{shown} has structural corruption (canonical tables/indexes damaged, not the FTS index)", f"({reason})")
    r.manual.append(STRUCTURAL.format(sel=selector, db=path))


def _unreadable(r: Report, path: Path, shown: str, selector: str, error: sqlite3.Error) -> None:
    if _structural(path):
        _report_structural(r, path, shown, selector, error)
    elif any(marker in str(error).lower() for marker in MALFORMED):
        r.warn(f"{shown} schema is malformed (sessions hidden until repaired)", f"({error})")
        r.issues.append(FIX_SCHEMA)
    else:
        r.warn(f"{shown} exists but has issues: {error}")


def _stats(r: Report, path: Path) -> None:
    try:
        stats = _collect(path)
    except sqlite3.Error as error:
        r.info(f"state.db stats unavailable ({error})")
        return
    wal = _size(Path(f"{path}-wal"))
    logical = stats.pages * stats.page_size if stats.pages is not None and stats.page_size is not None else None
    size = [f"logical size {human_bytes(logical)}" if logical is not None else "",
            f"{stats.pages:,} pages" if stats.pages is not None else "",
            f"{stats.free:,} free" if stats.free is not None else "", f"WAL {human_bytes(wal)}"]
    r.info("state.db " + ", ".join(part for part in size if part))
    holders = None if sys.platform != "linux" else len(_holders(path, retired=False))
    rows = [f"{stats.messages:,} messages" if stats.messages is not None else "",
            f"{stats.sessions:,} sessions" if stats.sessions is not None else "",
            f"journal_mode={stats.journal}" if stats.journal else "",
            f"{holders} process(es) holding the DB open" if holders is not None else ""]
    if any(rows):
        r.info(", ".join(part for part in rows if part))
    if stats.fts is not None:
        r.info("FTS tables: " + (", ".join(stats.fts) or "none"))
    if logical is not None and logical > LARGE:
        detail = "consider enabling sessions.auto_prune in config.yaml to bound growth"
        if stats.rebuild_pending:
            detail += ("; run 'hermes sessions optimize-storage' offline (with the host gateway stopped) to compact "
                       "FTS storage")
        r.warn(f"state.db is large ({human_bytes(logical)})", f"({detail})")
        r.issues.append("state.db is large — enable sessions.auto_prune in config.yaml" + (
            " and run 'hermes sessions optimize-storage' offline (gateway stopped)" if stats.rebuild_pending else ""))


def _collect(path: Path) -> Stats:
    with reader(path) as conn:
        def one(sql: str, *params: object) -> Any:
            try:
                row = conn.execute(sql, params).fetchone()
            except sqlite3.Error:
                return None
            return row[0] if row else None

        def number(sql: str, *params: object) -> int | None:
            value = one(sql, *params)
            try:
                return int(value) if value is not None else None
            except (TypeError, ValueError):
                return None

        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        high, done = (number("SELECT value FROM state_meta WHERE key = ?", key)
                      for key in ("fts_rebuild_high_water", "fts_rebuild_progress"))
        # an immutable open reads a WAL file as a rollback one: its header says what the file is
        journal = "wal" if _header(path)[18:19] == b"\x02" else one("PRAGMA journal_mode")
        return Stats(number("PRAGMA page_count"), number("PRAGMA page_size"), number("PRAGMA freelist_count"),
                     str(journal) if journal is not None else None, number("SELECT COUNT(*) FROM messages"),
                     number("SELECT COUNT(*) FROM sessions"), tuple(t for t in FTS if t in names),
                     high is not None and (done or 0) < high)


def _wal(r: Report, path: Path) -> None:
    size = _size(Path(f"{path}-wal"))
    title = f"WAL file is large ({size // (1 << 20)} MB)"
    if size > WAL_WARN and (sys.platform != "linux" or _holders(path, retired=False)):
        r.warn(title, "(normal while Desktop or the gateway is running, or state.db cannot be inspected — checkpoint "
                      "only with them stopped)")
        r.issues.append("Large WAL file — cannot prove state.db is quiet (stop the profile's gateway first, then run "
                        "'hermes doctor --fix' to checkpoint)")
    elif size > WAL_WARN:
        r.warn(title, "(may indicate missed checkpoints)")
        r.issues.append("Large WAL file — stop the profile's gateway, then run 'hermes doctor --fix' to checkpoint")
    elif size > WAL_NOTE:
        r.info(f"WAL file is {size // (1 << 20)} MB (normal for active sessions)")


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _holders(path: Path, *, retired: bool) -> list[int]:
    """PIDs other than this one with *path* open (or, *retired*, an unlinked `-wal`/`-shm` of it),
    from `/proc/*/fd`; processes this user cannot inspect are skipped, so it is a lower bound."""
    real = os.path.realpath(path)
    wanted = {f"{real}-wal (deleted)", f"{real}-shm (deleted)"} if retired else {real}
    found = []
    try:
        pids = [int(name) for name in os.listdir("/proc") if name.isdigit()]
    except OSError:
        return []
    for pid in pids:
        if pid == os.getpid():
            continue
        try:
            fds = os.listdir(f"/proc/{pid}/fd")
        except OSError:
            continue
        for fd in fds:
            try:
                if os.readlink(f"/proc/{pid}/fd/{fd}") in wanted:
                    found.append(pid)
                    break
            except OSError:
                continue
    return found


def _describe(pid: int) -> str:
    try:
        argv = [part for part in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace").split("\0")
                if part]
    except OSError:
        argv = []
    who = " ".join(" ".join([os.path.basename(argv[0]), *argv[1:]]).split())[:80] if argv else ""
    return f"PID {pid} ({who or 'command line unavailable'})"


def checkpoint_notice(r: Report, f: Facts) -> None:
    """main's `/rollback` footprint row: checkpoints on and their store at or above its cap."""
    from hermes.core.scalars import parse_bool

    section = f.section("checkpoints")
    if not parse_bool(section.get("enabled", False), False):
        return
    try:
        cap = int(section.get("max_total_size_mb", 500) or 0)
    except (TypeError, ValueError):
        return
    base = f.path / "checkpoints"
    size = sum(_size(Path(d) / name) for d, _, names in os.walk(base) for name in names)
    if cap <= 0 or size < cap << 20:
        return
    store = base / "store"
    projects = 0
    if (store / "HEAD").exists():
        for meta in (store / "projects").glob("*.json"):
            with contextlib.suppress(OSError, ValueError):
                projects += isinstance(json.loads(meta.read_text(encoding="utf-8-sig")), dict)
    r.warn(f"Filesystem checkpoints (/rollback) are on: {human_bytes(size)} across {projects} project(s), above the "
           f"{cap} MB cap (one snapshot per project is always kept). Not using /rollback? `hermes config set "
           "checkpoints.enabled false` then `hermes checkpoints clear`; or lower `checkpoints.retention_days`.")
