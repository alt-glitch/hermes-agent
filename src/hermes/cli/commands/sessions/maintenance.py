"""Local session index maintenance, `state.db` repair and legacy tool-call marker cleanup."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cli.commands.sessions import _with_store, with_reader
from hermes.store import StoreError, holders, maintenance
from hermes.store import repair as state_repair
from hermes.store.sessions import upgrade_state

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.sessions import SessionsCleanMarkers, SessionsOptimize, SessionsRepair
    from hermes.store.sessions import SessionStore

_MIB = 1024 ** 2


def optimize(ctx: Context[SessionsOptimize]) -> int:
    try:
        original = maintenance.StoreFile.bind(ctx.home.path)
        if not ctx.args.force and (refusal := holders.refusal(original.path, "optimize")):
            print(refusal)
            return 1

        def run(store: SessionStore) -> int:
            print("Optimizing session store (FTS merge + VACUUM)…")
            target = original if original.identity else maintenance.StoreFile.bind(ctx.home.path)
            original.owner.check()
            report = maintenance.optimize(store.db, target)
            print(f"Optimized {report.indexes} FTS index(es).")
            before, after = report.before / _MIB, report.after / _MIB
            label = f"reclaimed {before - after:.1f} MB" if before >= after else f"grew by {after - before:.1f} MB"
            print(f"Database size: {before:.1f} MB -> {after:.1f} MB ({label})")
            return 0

        return _with_store(ctx, "optimize", run)
    except (OSError, sqlite3.Error, StoreError, ValueError) as error:
        print(f"Error: optimization failed: {error}")
        return 1


def clean_markers(ctx: Context[SessionsCleanMarkers]) -> int:
    print(f"{'Dry run — scanning' if ctx.args.dry_run else 'Scanning'} for stale tool-call marker rows (#78148)…")
    empty = "✓ No affected rows found — nothing to clean."
    try:
        target = maintenance.StoreFile.bind(ctx.home.path)
        if target.identity is None:
            print(empty)
            return 0
        if ctx.args.dry_run:
            ids = with_reader(ctx, "clean-markers", lambda reader: reader.db.read(maintenance.stale_markers), empty)
            if isinstance(ids, int):
                return ids
            print(f"Would clear {len(ids)} row(s): ids {ids}" if ids else empty)
            return 0

        def run(store: SessionStore) -> int:
            ids, backup = maintenance.clear_markers(store.db, target, backup=not ctx.args.no_backup)
            if backup:
                print(f"  backup: {backup}")
            print(f"✓ Cleared {len(ids)} row(s)." if ids else empty)
            return 0

        return _with_store(ctx, "clean-markers", run)
    except (OSError, sqlite3.Error, StoreError, ValueError) as error:
        print(f"Error: marker cleanup failed: {error}")
        return 1


def repair(ctx: Context[SessionsRepair]) -> int:
    """`main`'s `sessions repair`: a malformed or write-rejecting `state.db` healed on a snapshot (`store.repair`),
    an older Hermes's file brought up to date by the store's upgrade; the way on when neither works."""
    path = ctx.home.path / "state.db"
    if not path.exists():
        print(f"No session database at {path} (nothing to repair).")
        return 0
    reason = state_repair.check(path)
    drifted = reason is None
    if drifted:
        try:
            reason = state_repair.drift(path)
        except sqlite3.Error as error:
            print(f"✗ Could not check session schema: {error}")
            return 1
    if reason is None:
        print(f"✓ {path} opens cleanly — no repair needed.")
        return 0
    print(f"✗ {path} does not open cleanly: {reason}")
    if ctx.args.check_only:
        return 1
    print("Repairing (a backup copy is made first)…")
    if drifted:
        return _brought_up_to_date(ctx, path)
    report = state_repair.repair(path, keep_backup=not ctx.args.no_backup)
    if isinstance(report, state_repair.Healed):
        return _repaired(path, report.backup, report.strategy)
    print(f"✗ Repair failed: {report.error}")
    if report.backup:
        print(f"  A backup is preserved at: {report.backup}")
    source = report.backup or path
    print("  Keep state.db and the backup; do not delete them.\n"
          "\n  Next step — offline recovery (never modifies the source):\n"
          f"    hermes sessions recover --source {source} \\\n"
          "        --inspect-only\n"
          "  If that reports the data is recoverable, rebuild it into\n"
          "  a NEW database (the active one is left untouched):\n"
          f"    hermes sessions recover --source {source} \\\n"
          "        --output recovered-state.db")
    return 1


def _brought_up_to_date(ctx: Context[SessionsRepair], path: Path) -> int:
    if refusal := holders.refusal(path, "repair"):
        print(f"✗ Repair failed: {refusal}")
        return 1
    kept = None
    if not ctx.args.no_backup:  # `main`'s raw copy and name, as for damage
        kept, refused = state_repair.backup(path)
        if kept is None:
            print(f"✗ Repair failed: pre-repair backup refused: {refused}")
            return 1
    try:
        upgrade_state(ctx.home.path, keep_backup=False)
    except (OSError, sqlite3.Error, StoreError) as error:
        print(f"✗ Repair failed: {error}")
        if kept:
            print(f"  A backup is preserved at: {kept}")
        return 1
    return _repaired(path, kept, "reconcile_declarative_schema")


def _repaired(path: Path, backup: Path | None, strategy: str) -> int:
    if backup:
        print(f"  backup: {backup}")
    print(f"  strategy: {strategy}")
    try:
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            count = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    except sqlite3.Error:
        print("✓ Repaired.")
        return 0
    print(f"✓ Repaired — {count} sessions recovered.")
    return 0
