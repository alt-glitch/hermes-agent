"""Local session index maintenance and legacy tool-call marker cleanup."""

import sqlite3
from typing import TYPE_CHECKING

from hermes.cli.commands.sessions import _with_reader, _with_store
from hermes.store import StoreError, holders, maintenance

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.sessions import SessionsCleanMarkers, SessionsOptimize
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
            ids = _with_reader(ctx, "clean-markers", lambda reader: reader.db.read(maintenance.stale_markers), empty)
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
