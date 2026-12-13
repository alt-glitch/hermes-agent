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
from pathlib import Path
from typing import Any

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

Progress = Callable[[dict[str, Any]], None]


class RecoveryError(StoreError):
    """Recovery refused or failed; the source was not replaced or deleted."""


def _fingerprint(source: Path) -> dict[str, dict[str, int]]:
    found = {}
    for suffix in _SIDECARS:
        path = Path(f"{source}{suffix}")
        with contextlib.suppress(FileNotFoundError):
            info = path.stat()
            found["main" if not suffix else suffix.lstrip("-")] = {"size": info.st_size, "mtime_ns": info.st_mtime_ns}
    return found


def _copy_bundle(source: Path, folder: Path) -> tuple[Path, list[str]]:
    copied = []
    for suffix in _SIDECARS:
        path = Path(f"{source}{suffix}")
        if path.exists():
            shutil.copy2(path, folder / f"state.db{suffix}")
            copied.append(path.name)
    return folder / "state.db", copied


def _connect(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path, isolation_level=None)


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')]


def _inventory(conn: sqlite3.Connection, table: str) -> dict[str, Any]:
    result: dict[str, Any] = {"available": False, "columns": [], "rows": None}
    try:
        columns = _columns(conn, table)
        if not columns:
            return result
        result.update(available=True, columns=columns)
        result["rows"] = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    except sqlite3.DatabaseError as error:
        result["error"] = str(error)
    return result


def _inspect(conn: sqlite3.Connection) -> dict[str, Any]:
    conn.execute("PRAGMA writable_schema=ON")
    report: dict[str, Any] = {"tables": {}, "errors": [], "warnings": []}
    try:
        row = conn.execute("PRAGMA journal_mode").fetchone()
        report["journal_mode"] = str(row[0]).lower() if row else None
    except sqlite3.DatabaseError as error:
        report["journal_mode"] = None
        report["warnings"].append(f"journal mode: {error}")
    report["tables"] = {table: _inventory(conn, table) for table in INVENTORY}
    for table in REQUIRED:
        if not report["tables"][table].get("available") or report["tables"][table].get("rows") is None:
            report["errors"].append(f"required table {table} is not completely readable")
    report["recoverable"] = not report["errors"]
    return report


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


def _disk(source: Path, work: Path, output_parent: Path | None) -> dict[str, Any]:
    bundle = sum(Path(f"{source}{s}").stat().st_size for s in _SIDECARS if Path(f"{source}{s}").exists())
    estimated = bundle if output_parent is not None else 0
    free = shutil.disk_usage(work).free
    shared = output_parent is None or os.stat(work).st_dev == os.stat(output_parent).st_dev
    required = bundle + _HEADROOM + (estimated if shared else 0)
    found = {"estimated_output_bytes": estimated, "headroom_bytes": _HEADROOM, "shared_filesystem": shared,
             "source_bundle_bytes": bundle, "work_dir": str(work), "work_dir_free_bytes": free,
             "work_dir_required_bytes": required}
    if free < required:
        raise RecoveryError(f"not enough free space in {work}: {required >> 20} MB needed, {free >> 20} MB free")
    return found


def inspect(source: Path, *, work_dir: Path | None = None) -> dict[str, Any]:
    """Whether *source*'s canonical tables are readable, read on a copy; the source is never opened."""
    source, _output, work = _validate(source, None, work_dir)
    disk = _disk(source, work, None)
    before = _fingerprint(source)
    with tempfile.TemporaryDirectory(prefix="hermes-session-recovery-", dir=work) as folder:
        copy, bundle = _copy_bundle(source, Path(folder))
        with contextlib.closing(_connect(copy)) as conn:
            found = _inspect(conn)
    return {"operation": "inspect", "source": str(source), "disk_space": disk, **found, "source_bundle": bundle,
            "source_fingerprint": before, "source_unchanged": _fingerprint(source) == before}


def _rows(source: sqlite3.Connection, table: str, columns: list[str], low: int, high: int) -> list[tuple[Any, ...]]:
    quoted = ", ".join(f'"{c}"' for c in columns)
    return source.execute(f'SELECT {quoted} FROM "{table}" WHERE rowid BETWEEN ? AND ? ORDER BY rowid',
                          (low, high)).fetchall()


def _salvage(source: sqlite3.Connection, table: str, columns: list[str], low: int, high: int,
             skipped: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    """Every row of [low, high] SQLite can read; an unreadable range is halved until single rowids."""
    try:
        return _rows(source, table, columns, low, high)
    except sqlite3.DatabaseError as error:
        if low == high:
            if skipped and skipped[-1]["high"] + 1 == low and skipped[-1]["error"] == str(error):
                skipped[-1]["high"] = high
            else:
                skipped.append({"low": low, "high": high, "error": str(error)})
            return []
        middle = (low + high) // 2
        return [*_salvage(source, table, columns, low, middle, skipped),
                *_salvage(source, table, columns, middle + 1, high, skipped)]


def _copy(source: sqlite3.Connection, destination: sqlite3.Connection, table: str, *, partial: bool,
          chunk: int, expected: int | None, progress: Progress | None) -> dict[str, Any]:
    result: dict[str, Any] = {"source_rows": expected, "copied_rows": 0}
    try:
        theirs = _columns(source, table)
    except sqlite3.DatabaseError as error:
        result.update(status="failed", error=str(error))
        return result
    ours = _columns(destination, table)
    columns = [c for c in theirs if c in ours]
    result["dropped_columns"] = [c for c in theirs if c not in ours]
    if not columns:
        result["status"] = "missing"
        return result
    where = ""
    if table == "state_meta":
        where = f" WHERE key NOT IN ({', '.join('?' * len(_GENERATED_META))})"
    quoted, marks = ", ".join(f'"{c}"' for c in columns), ", ".join("?" * len(columns))
    insert = f'INSERT OR REPLACE INTO "{table}" ({quoted}) VALUES ({marks})'
    skipped: list[dict[str, Any]] = []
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
        result.update(status="failed", error=str(error))
        return result
    destination.execute("BEGIN")
    for start in range(0, len(rows), chunk):
        destination.executemany(insert, rows[start:start + chunk])
        result["copied_rows"] += len(rows[start:start + chunk])
        if progress is not None:
            progress({"table": table, "copied_rows": result["copied_rows"], "source_rows": expected})
    destination.execute("COMMIT")
    # Nothing readable where the source counted rows: the salvage found no range to copy (`main` says failed).
    result["status"] = "failed" if skipped and not rows and expected else "partial" if skipped else "copied"
    if skipped:
        result["skipped_ranges"] = skipped
    return result


def recover(source: Path, output: Path, *, work_dir: Path | None = None, chunk_size: int = 1000,
            allow_partial: bool = False, progress: Progress | None = None) -> dict[str, Any]:
    """The canonical rows of *source* (read on a copy) in a new database at *output*, verified; see the module."""
    if chunk_size <= 0:
        raise RecoveryError("chunk_size must be greater than zero")
    source, target, work = _validate(source, output, work_dir)
    assert target is not None
    disk = _disk(source, work, target.parent)
    before = _fingerprint(source)
    with tempfile.TemporaryDirectory(prefix="hermes-session-recovery-", dir=work) as folder:
        copy, bundle = _copy_bundle(source, Path(folder))
        with contextlib.closing(_connect(copy)) as conn:
            inspection = _inspect(conn)
            if not inspection["recoverable"] and not allow_partial:
                raise RecoveryError(f"Required canonical tables are not readable: {'; '.join(inspection['errors'])}. "
                                    "Re-run with --allow-partial to salvage every readable row into a new database "
                                    "(the source is never modified).")
            if any(not inspection["tables"][t].get("available") for t in REQUIRED):
                raise RecoveryError("the source's sessions or messages schema is unreadable: page-level salvage "
                                    "of such a file is not in this build; keep the file and its backup")
            _fresh(target)
            copied: dict[str, dict[str, Any]] = {}
            with contextlib.closing(_connect(target)) as destination:
                destination.execute("PRAGMA foreign_keys=OFF")
                for table in (*CANONICAL, "state_meta", *TOPICS):
                    if table not in CANONICAL and not inspection["tables"][table].get("available"):
                        copied[table] = {"status": "missing", "copied_rows": 0}
                        continue
                    expected = inspection["tables"][table].get("rows")
                    if table == "state_meta" and not allow_partial and expected is not None:
                        expected -= conn.execute(f"SELECT COUNT(*) FROM state_meta WHERE key IN "
                                                 f"({', '.join('?' * len(_GENERATED_META))})",
                                                 tuple(_GENERATED_META)).fetchone()[0]
                    copied[table] = _copy(conn, destination, table, partial=allow_partial, chunk=chunk_size,
                                          expected=expected, progress=progress)
                for index in ("messages_fts", "messages_fts_trigram"):
                    with contextlib.suppress(sqlite3.OperationalError):
                        destination.execute(f"INSERT INTO {index}({index}) VALUES('rebuild')")
    verification = _verify(target, inspection, copied, allow_partial)
    unchanged = _fingerprint(source) == before
    if not unchanged:
        verification["errors"].append("the source database bundle changed during recovery")
        verification["complete"] = False
    return {
        "operation": "recover", "source": str(source), "output": str(target), "source_bundle": bundle,
        "source_fingerprint": before, "source_unchanged": unchanged, "disk_space": disk,
        "inspection": {key: inspection[key] for key in ("journal_mode", "tables", "errors", "warnings")},
        "allow_partial": allow_partial, "copy": copied, "verification": verification,
        "complete": bool(verification["complete"] and unchanged), "partial": bool(verification["loss_detected"]),
        "verified": bool(verification["healthy"] and unchanged), "installed": False,
        "runtime_state": {"policy": "transcript-only; runtime ledger excluded; fresh epoch on activation",
                          "excluded_tables": {t: inspection["tables"].get(t, {}) for t in RUNTIME}},
    }


def _fresh(target: Path) -> None:
    """A new database of this Hermes's schema at *target*."""
    create_state(target).close()


def _verify(target: Path, inspection: dict[str, Any], copied: dict[str, dict[str, Any]],
            allow_partial: bool) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    counts: dict[str, int] = {}
    with contextlib.closing(_connect(target)) as conn:
        problems = [str(r[0]) for r in conn.execute("PRAGMA integrity_check") if str(r[0]).lower() != "ok"]
        errors += [f"integrity_check: {p}" for p in problems[:3]]
        for table in (*CANONICAL, "state_meta", *RUNTIME):
            with contextlib.suppress(sqlite3.Error):
                counts[table] = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    if (reason := check(target)) is not None:
        errors.append(f"health check: {reason}")
    lost = False  # a salvage's loss; without --allow-partial a shortfall is an error, not a loss
    for table in CANONICAL:
        expected = inspection["tables"][table].get("rows")
        if expected is not None and counts.get(table) != expected:
            message = f"{table} count is {counts.get(table)}, expected {expected}"
            (warnings if allow_partial else errors).append(message)
            lost = lost or allow_partial
        if copied.get(table, {}).get("status") == "failed":
            errors.append(f"{table} copy status is failed")
        lost = lost or (allow_partial and copied.get(table, {}).get("status") == "partial")
    return {"errors": errors, "warnings": warnings, "table_counts": counts, "healthy": not errors,
            "loss_detected": lost, "complete": not errors and not lost}
