"""Offline recovery of a damaged `state.db` into a new database (`main`'s `hermes sessions recover`).

The way on when `sessions repair` cannot heal a file (a damaged table page). The source and its sidecars are copied
to a disposable folder before SQLite opens anything, so the source is never written; the canonical rows are copied
into a fresh database of this Hermes's schema, its search index built from them, its runtime ledger left out (a
recovered store is a transcript, not a clone of accepted work), and the result is never installed over the active
store. With `allow_partial`, a table SQLite cannot read whole is copied by rowid ranges and every range it skips is
recorded. The report says what was found, copied and verified, in `main`'s shape.
"""

import contextlib
import os
import shutil
import sqlite3
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from hermes.core.json import JsonObject, JsonValue
from hermes.store.db import StoreError
from hermes.store.repair import check
from hermes.store.sessions import create_state

CANONICAL = ("system_prompts", "sessions", "messages", "session_model_usage", "compression_locks", "gateway_routing",
             "async_delegations")
TOPICS = ("telegram_dm_topic_mode", "telegram_dm_topic_bindings")
RUNTIME = ("runtime_epoch", "session_admissions", "worker_executions", "worker_receipts")
INVENTORY = (*CANONICAL, "state_meta", *TOPICS, *RUNTIME)
REQUIRED = ("sessions", "messages")
# Derived-index markers: a fresh destination makes its own.
_GENERATED_META = frozenset({"fts_storage_version", "fts_optimize_available", "fts_rebuild_high_water",
                             "fts_rebuild_progress", "fts_cjk_stale", "fts_cjk_rebuild_high_water",
                             "fts_cjk_rebuild_progress", "telegram_dm_topic_schema_version",
                             "fts_tool_full_content_high_water"})
_SIDECARS = ("", "-wal", "-shm", "-journal")
_HEADROOM = 256 * 1024 * 1024

type Row = tuple[JsonValue, ...]
type CopyStatus = Literal["copied", "partial", "failed", "missing"]


@dataclass(frozen=True, slots=True)
class Copying:
    """Progress of one table's copy: rows copied so far of the rows the source counted (None: unknown)."""
    table: str
    copied_rows: int
    source_rows: int | None


type Progress = Callable[[Copying], None]


class RecoveryError(StoreError):
    """Recovery refused or failed; the source was not replaced or deleted."""


@dataclass(frozen=True, slots=True)
class TableState:
    """One table of the source as SQLite reads it: present, its columns, its row count (None: unreadable)."""
    available: bool = False
    columns: tuple[str, ...] = ()
    rows: int | None = None
    error: str | None = None

    def json(self) -> JsonObject:
        out: JsonObject = {"available": self.available, "columns": list(self.columns), "rows": self.rows}
        if self.error is not None:
            out["error"] = self.error
        return out


@dataclass(frozen=True, slots=True)
class Inspection:
    """What a copy of the source shows: each inventoried table's state, and why it cannot be recovered whole."""
    journal_mode: str | None
    tables: dict[str, TableState]
    errors: tuple[str, ...]
    warnings: tuple[str, ...]

    @property
    def recoverable(self) -> bool:
        return not self.errors

    def json(self) -> JsonObject:
        return {"journal_mode": self.journal_mode, "tables": {name: t.json() for name, t in self.tables.items()},
                "errors": list(self.errors), "warnings": list(self.warnings)}


@dataclass(slots=True)
class Skipped:
    """A rowid range SQLite could not read, with the error it gave."""
    low: int
    high: int
    error: str


@dataclass(frozen=True, slots=True)
class Copied:
    """One table's copy into the new database."""
    status: CopyStatus
    copied_rows: int = 0
    source_rows: int | None = None
    counted: bool = True             # False: a table never looked at (an absent auxiliary one): no source count
    dropped_columns: tuple[str, ...] = ()
    error: str | None = None
    skipped: tuple[Skipped, ...] = ()

    def json(self) -> JsonObject:
        out: JsonObject = {"status": self.status, "copied_rows": self.copied_rows}
        if self.counted:
            out["source_rows"] = self.source_rows
            out["dropped_columns"] = list(self.dropped_columns)
        if self.error is not None:
            out["error"] = self.error
        if self.skipped:
            out["skipped_ranges"] = [{"low": s.low, "high": s.high, "error": s.error} for s in self.skipped]
        return out


@dataclass(frozen=True, slots=True)
class Verification:
    """The new database checked: integrity, the health check, and the canonical counts against the source's."""
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    table_counts: dict[str, int]
    loss_detected: bool

    @property
    def healthy(self) -> bool:
        return not self.errors

    @property
    def complete(self) -> bool:
        return not self.errors and not self.loss_detected

    def json(self) -> JsonObject:
        return {"errors": list(self.errors), "warnings": list(self.warnings),
                "table_counts": dict[str, JsonValue](self.table_counts), "healthy": self.healthy,
                "loss_detected": self.loss_detected, "complete": self.complete}


@dataclass(frozen=True, slots=True)
class Disk:
    """The free-space preflight: what the copy and the output need on the work folder's filesystem."""
    estimated_output_bytes: int
    source_bundle_bytes: int
    shared_filesystem: bool
    work_dir: Path
    work_dir_free_bytes: int
    work_dir_required_bytes: int

    def json(self) -> JsonObject:
        return {"estimated_output_bytes": self.estimated_output_bytes, "headroom_bytes": _HEADROOM,
                "shared_filesystem": self.shared_filesystem, "source_bundle_bytes": self.source_bundle_bytes,
                "work_dir": str(self.work_dir), "work_dir_free_bytes": self.work_dir_free_bytes,
                "work_dir_required_bytes": self.work_dir_required_bytes}


@dataclass(frozen=True, slots=True)
class Stamp:
    """Size and modification time of one file of the source bundle."""
    size: int
    mtime_ns: int


type Fingerprint = dict[str, Stamp]


def _fingerprint_json(found: Fingerprint) -> JsonObject:
    return {name: {"size": stamp.size, "mtime_ns": stamp.mtime_ns} for name, stamp in found.items()}


@dataclass(frozen=True, slots=True)
class InspectReport:
    """`sessions recover --inspect-only`: the inspection, read on a copy."""
    source: Path
    disk: Disk
    inspection: Inspection
    bundle: tuple[str, ...]
    fingerprint: Fingerprint
    unchanged: bool

    @property
    def recoverable(self) -> bool:
        return self.inspection.recoverable

    def json(self) -> JsonObject:
        return {"operation": "inspect", "source": str(self.source), "disk_space": self.disk.json(),
                **self.inspection.json(), "recoverable": self.recoverable, "source_bundle": list(self.bundle),
                "source_fingerprint": _fingerprint_json(self.fingerprint), "source_unchanged": self.unchanged}


@dataclass(frozen=True, slots=True)
class RecoverReport:
    """`sessions recover --output`: what was copied into the new database and how it verified."""
    source: Path
    output: Path
    disk: Disk
    inspection: Inspection
    bundle: tuple[str, ...]
    fingerprint: Fingerprint
    unchanged: bool
    allow_partial: bool
    copied: dict[str, Copied]
    verification: Verification
    errors: tuple[str, ...] = field(default=())   # found after verifying (the source changed meanwhile)

    @property
    def complete(self) -> bool:
        return self.verification.complete and not self.errors and self.unchanged

    @property
    def partial(self) -> bool:
        return self.verification.loss_detected

    @property
    def verified(self) -> bool:
        return self.verification.healthy and not self.errors and self.unchanged

    def json(self) -> JsonObject:
        verification = self.verification.json()
        if self.errors:
            verification.update(errors=[*self.verification.errors, *self.errors], complete=False)
        return {
            "operation": "recover", "source": str(self.source), "output": str(self.output),
            "source_bundle": list(self.bundle), "source_fingerprint": _fingerprint_json(self.fingerprint),
            "source_unchanged": self.unchanged, "disk_space": self.disk.json(), "inspection": self.inspection.json(),
            "allow_partial": self.allow_partial, "copy": {name: c.json() for name, c in self.copied.items()},
            "verification": verification, "complete": self.complete, "partial": self.partial,
            "verified": self.verified, "installed": False,
            "runtime_state": {"policy": "transcript-only; runtime ledger excluded; fresh epoch on activation",
                              "excluded_tables": {t: self.inspection.tables[t].json() for t in RUNTIME}},
        }


def _fingerprint(source: Path) -> Fingerprint:
    found = {}
    for suffix in _SIDECARS:
        path = Path(f"{source}{suffix}")
        with contextlib.suppress(FileNotFoundError):
            info = path.stat()
            found["main" if not suffix else suffix.lstrip("-")] = Stamp(info.st_size, info.st_mtime_ns)
    return found


def _copy_bundle(source: Path, folder: Path) -> tuple[Path, tuple[str, ...]]:
    copied = []
    for suffix in _SIDECARS:
        path = Path(f"{source}{suffix}")
        if path.exists():
            shutil.copy2(path, folder / f"state.db{suffix}")
            copied.append(path.name)
    return folder / "state.db", tuple(copied)


def _connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path, isolation_level=None)


def _columns(conn: sqlite3.Connection, table: str) -> tuple[str, ...]:
    return tuple(str(row[1]) for row in conn.execute(f'PRAGMA table_info("{table}")'))


def _inventory(conn: sqlite3.Connection, table: str) -> TableState:
    columns: tuple[str, ...] = ()
    try:
        columns = _columns(conn, table)
        if not columns:
            return TableState()
        return TableState(True, columns, int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]))
    except sqlite3.DatabaseError as error:
        return TableState(bool(columns), columns, None, str(error))


def _inspect(conn: sqlite3.Connection) -> Inspection:
    conn.execute("PRAGMA writable_schema=ON")
    warnings: list[str] = []
    try:
        row = conn.execute("PRAGMA journal_mode").fetchone()
        journal = str(row[0]).lower() if row else None
    except sqlite3.DatabaseError as error:
        journal = None
        warnings.append(f"journal mode: {error}")
    tables = {table: _inventory(conn, table) for table in INVENTORY}
    errors = tuple(f"required table {table} is not completely readable" for table in REQUIRED
                   if not tables[table].available or tables[table].rows is None)
    return Inspection(journal, tables, errors, tuple(warnings))


def _validate(source: Path, output: Path | None, work_dir: Path | None) -> tuple[Path, Path | None, Path]:
    source = source.expanduser().resolve()
    if not source.is_file():
        raise RecoveryError(f"source database not found: {source}")
    resolved = None
    if output is not None:
        resolved = output.expanduser().parent.resolve() / output.name
        if os.path.lexists(resolved):
            raise RecoveryError(f"refusing to overwrite existing output: {resolved}")
        if any(resolved == Path(f"{source}{suffix}") for suffix in _SIDECARS):
            raise RecoveryError("the output must be a new file, not the source or one of its sidecars")
    work = (work_dir.expanduser().resolve() if work_dir is not None
            else (resolved.parent if resolved is not None else source.parent))
    if not work.is_dir():
        raise RecoveryError(f"work directory does not exist: {work}")
    return source, resolved, work


def _disk(source: Path, work: Path, output_parent: Path | None) -> Disk:
    bundle = sum(Path(f"{source}{s}").stat().st_size for s in _SIDECARS if Path(f"{source}{s}").exists())
    estimated = bundle if output_parent is not None else 0
    free = shutil.disk_usage(work).free
    shared = output_parent is None or os.stat(work).st_dev == os.stat(output_parent).st_dev
    required = bundle + _HEADROOM + (estimated if shared else 0)
    if free < required:
        raise RecoveryError(f"not enough free space in {work}: {required >> 20} MB needed, {free >> 20} MB free")
    return Disk(estimated, bundle, shared, work, free, required)


def inspect(source: Path, *, work_dir: Path | None = None) -> InspectReport:
    """Whether *source*'s canonical tables are readable, read on a copy; the source is never opened."""
    source, _output, work = _validate(source, None, work_dir)
    disk = _disk(source, work, None)
    before = _fingerprint(source)
    with tempfile.TemporaryDirectory(prefix="hermes-session-recovery-", dir=work) as folder:
        copy, bundle = _copy_bundle(source, Path(folder))
        with contextlib.closing(_connect(copy)) as conn:
            found = _inspect(conn)
    return InspectReport(source, disk, found, bundle, before, _fingerprint(source) == before)


def _rows(source: sqlite3.Connection, table: str, columns: tuple[str, ...], low: int, high: int) -> list[Row]:
    quoted = ", ".join(f'"{c}"' for c in columns)
    return source.execute(f'SELECT {quoted} FROM "{table}" WHERE rowid BETWEEN ? AND ? ORDER BY rowid',
                          (low, high)).fetchall()


def _salvage(source: sqlite3.Connection, table: str, columns: tuple[str, ...], low: int, high: int,
             skipped: list[Skipped]) -> list[Row]:
    """Every row of [low, high] SQLite can read; an unreadable range is halved until single rowids."""
    try:
        return _rows(source, table, columns, low, high)
    except sqlite3.DatabaseError as error:
        if low == high:
            if skipped and skipped[-1].high + 1 == low and skipped[-1].error == str(error):
                skipped[-1].high = high
            else:
                skipped.append(Skipped(low, high, str(error)))
            return []
        middle = (low + high) // 2
        return [*_salvage(source, table, columns, low, middle, skipped),
                *_salvage(source, table, columns, middle + 1, high, skipped)]


def _copy(source: sqlite3.Connection, destination: sqlite3.Connection, table: str, *, partial: bool,
          chunk: int, expected: int | None, progress: Progress | None) -> Copied:
    try:
        theirs = _columns(source, table)
    except sqlite3.DatabaseError as error:
        return Copied("failed", source_rows=expected, error=str(error))
    ours = _columns(destination, table)
    columns = tuple(c for c in theirs if c in ours)
    dropped = tuple(c for c in theirs if c not in ours)
    if not columns:
        return Copied("missing", source_rows=expected, dropped_columns=dropped)
    where = ""
    if table == "state_meta":
        where = f" WHERE key NOT IN ({', '.join('?' * len(_GENERATED_META))})"
    quoted, marks = ", ".join(f'"{c}"' for c in columns), ", ".join("?" * len(columns))
    insert = f'INSERT OR REPLACE INTO "{table}" ({quoted}) VALUES ({marks})'
    skipped: list[Skipped] = []
    try:
        if partial:
            bounds = source.execute(f'SELECT MIN(rowid), MAX(rowid) FROM "{table}"').fetchone()
            rows = [] if bounds[0] is None else _salvage(source, table, columns, bounds[0], bounds[1], skipped)
            if table == "state_meta":
                rows = [r for r in rows if r[columns.index("key")] not in _GENERATED_META]
        else:
            rows = source.execute(f'SELECT {quoted} FROM "{table}"{where}', tuple(_GENERATED_META) if where else ()
                                  ).fetchall()
    except sqlite3.DatabaseError as error:
        return Copied("failed", source_rows=expected, dropped_columns=dropped, error=str(error))
    destination.execute("BEGIN")
    copied = 0
    for start in range(0, len(rows), chunk):
        destination.executemany(insert, rows[start:start + chunk])
        copied += len(rows[start:start + chunk])
        if progress is not None:
            progress(Copying(table, copied, expected))
    destination.execute("COMMIT")
    # Nothing readable where the source counted rows: the salvage found no range to copy (`main` says failed).
    status: CopyStatus = "failed" if skipped and not rows and expected else "partial" if skipped else "copied"
    return Copied(status, copied, expected, dropped_columns=dropped, skipped=tuple(skipped))


def recover(source: Path, output: Path, *, work_dir: Path | None = None, batch_rows: int = 1000,
            allow_partial: bool = False, progress: Progress | None = None) -> RecoverReport:
    """The canonical rows of *source* (read on a copy) in a new database at *output*, verified; see the module."""
    if batch_rows <= 0:
        raise RecoveryError("chunk size must be greater than zero")
    source, target, work = _validate(source, output, work_dir)
    assert target is not None
    disk = _disk(source, work, target.parent)
    before = _fingerprint(source)
    with tempfile.TemporaryDirectory(prefix="hermes-session-recovery-", dir=work) as folder:
        copy, bundle = _copy_bundle(source, Path(folder))
        with contextlib.closing(_connect(copy)) as conn:
            inspection = _inspect(conn)
            if not inspection.recoverable and not allow_partial:
                raise RecoveryError(f"Required canonical tables are not readable: {'; '.join(inspection.errors)}. "
                                    "Re-run with --allow-partial to salvage every readable row into a new database "
                                    "(the source is never modified).")
            if any(not inspection.tables[t].available for t in REQUIRED):
                raise RecoveryError("the source's sessions or messages schema is unreadable: page-level salvage "
                                    "of such a file is not in this build; keep the file and its backup")
            _fresh(target)
            copied: dict[str, Copied] = {}
            with contextlib.closing(_connect(target)) as destination:
                destination.execute("PRAGMA foreign_keys=OFF")
                for table in (*CANONICAL, "state_meta", *TOPICS):
                    if table not in CANONICAL and not inspection.tables[table].available:
                        copied[table] = Copied("missing", counted=False)
                        continue
                    expected = inspection.tables[table].rows
                    if table == "state_meta" and not allow_partial and expected is not None:
                        expected -= conn.execute(f"SELECT COUNT(*) FROM state_meta WHERE key IN "
                                                 f"({', '.join('?' * len(_GENERATED_META))})",
                                                 tuple(_GENERATED_META)).fetchone()[0]
                    copied[table] = _copy(conn, destination, table, partial=allow_partial, chunk=batch_rows,
                                          expected=expected, progress=progress)
                for index in ("messages_fts", "messages_fts_trigram"):
                    with contextlib.suppress(sqlite3.OperationalError):
                        destination.execute(f"INSERT INTO {index}({index}) VALUES('rebuild')")
    verification = _verify(target, inspection, copied, allow_partial)
    unchanged = _fingerprint(source) == before
    late = () if unchanged else ("the source database bundle changed during recovery",)
    return RecoverReport(source, target, disk, inspection, bundle, before, unchanged, allow_partial, copied,
                         verification, late)


def _fresh(target: Path) -> None:
    """A new database of this Hermes's schema at *target*."""
    create_state(target).close()


def _verify(target: Path, inspection: Inspection, copied: dict[str, Copied], allow_partial: bool) -> Verification:
    errors: list[str] = []
    warnings: list[str] = []
    counts: dict[str, int] = {}
    with contextlib.closing(_connect(target)) as conn:
        problems = [str(r[0]) for r in conn.execute("PRAGMA integrity_check") if str(r[0]).lower() != "ok"]
        errors += [f"integrity_check: {p}" for p in problems[:3]]
        for table in (*CANONICAL, "state_meta", *RUNTIME):
            with contextlib.suppress(sqlite3.Error):
                counts[table] = int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
    if (reason := check(target)) is not None:
        errors.append(f"health check: {reason}")
    lost = False  # a salvage's loss; without --allow-partial a shortfall is an error, not a loss
    for table in CANONICAL:
        expected = inspection.tables[table].rows
        if expected is not None and counts.get(table) != expected:
            message = f"{table} count is {counts.get(table)}, expected {expected}"
            (warnings if allow_partial else errors).append(message)
            lost = lost or allow_partial
        status = copied[table].status if table in copied else None
        if status == "failed":
            errors.append(f"{table} copy status is failed")
        lost = lost or (allow_partial and status == "partial")
    return Verification(tuple(errors), tuple(warnings), counts, lost)
