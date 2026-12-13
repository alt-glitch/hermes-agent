"""Local session index maintenance, `state.db` repair and legacy tool-call marker cleanup."""

import json
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cli.commands.sessions import _confirm as confirm
from hermes.cli.commands.sessions import _with_store, with_reader
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.config.views import DatabaseSection
from hermes.core.ids import SessionId
from hermes.store import StoreError, holders, lineage, maintenance, prompt_refresh, recovery
from hermes.store import repair as state_repair
from hermes.store.sessions import upgrade_state

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.sessions import (
        SessionsCleanMarkers,
        SessionsOptimize,
        SessionsOptimizeStorage,
        SessionsRecover,
        SessionsRefreshPrompts,
        SessionsRepair,
        SessionsSetJournalMode,
    )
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


def set_journal_mode(ctx: Context[SessionsSetJournalMode]) -> int:
    """`main`'s offline conversion of a store's journal mode (#100896): `database.journal_mode: delete` never
    applies itself to a WAL file, since other processes may hold uncheckpointed commits."""
    target = ctx.args.mode
    path = Path(ctx.args.db) if ctx.args.db else ctx.home.path / "state.db"
    if not path.exists():
        print(f"No database at {path} (nothing to convert).")
        return 1
    try:
        current, after = maintenance.set_journal_mode(path, target, force=ctx.args.force)
    except maintenance.JournalRefused as refused:
        print(f"✗ {refused}")
        return 1
    if current == after:
        print(f"✓ {path} is already journal_mode={target}.")
        return 0
    print(f"✓ {path}: journal_mode {current} → {after} (header verified).")
    configured = _configured_journal_mode(ctx)
    if configured != target:
        print(f"  Note: config.yaml has database.journal_mode: {configured} — the next open would switch the file "
              f"back. Set `database.journal_mode: {target}` in config.yaml to keep it.")
    return 0


def _configured_journal_mode(ctx: Context[SessionsSetJournalMode]) -> str:
    """`database.journal_mode`, `wal` when unset, unreadable or invalid (`main`'s `resolve_journal_mode`)."""
    try:
        raw = ConfigStore(ctx.home.path).load(lookup=ctx.environ.get).view(DatabaseSection).journal_mode
    except (OSError, Unreadable):
        return "wal"
    mode = raw.strip().lower() if isinstance(raw, str) else ""
    return mode if mode in ("wal", "delete") else "wal"


def optimize_storage(ctx: Context[SessionsOptimizeStorage]) -> int:
    """`main`'s search-index migration to the compact v23 layout: the store's FTS steps rebuild the index from
    the messages (no conversation data changes), then VACUUM returns the freed pages."""
    path = ctx.home.path / "state.db"
    if not path.exists() or not state_repair.fts_work(path):
        print("Search index is already on the compact layout — nothing to do.")
        return 0
    before = path.stat().st_size
    before_mb = before / _MIB
    vacuum = not ctx.args.no_vacuum
    free = shutil.disk_usage(path.parent).free
    need = before if vacuum else int(before * 0.3)
    print(f"Search-index optimization for {path}\n  Current database size: {before_mb:.1f} MB")
    vacuuming = " incl. VACUUM" if vacuum else ""
    print(f"  Free disk: {free / _MIB:.0f} MB (need ~{need / _MIB:.0f} MB to complete{vacuuming})")
    if free < need:
        print("\n⚠ Not enough free disk to complete safely. Free up space, or run with --no-vacuum "
              "(rebuilds the index but doesn't reclaim space until a later VACUUM).")
        return 1
    if before_mb > 500:
        print("  This may take a while on a large database. It runs in the foreground with progress below; "
              "safe to Ctrl-C and re-run (it resumes).")
    if not ctx.args.yes and (refused := confirm("Proceed? [y/N] ")) is not None:
        return refused
    if not ctx.args.force and (refusal := holders.refusal(path, "optimize-storage")):
        print(refusal)
        return 1
    print("Optimizing search-index storage…")
    try:
        upgrade_state(ctx.home.path, keep_backup=False)
        if vacuum:
            with closing(sqlite3.connect(path, isolation_level=None)) as conn:
                conn.execute("VACUUM")
    except (OSError, sqlite3.Error, StoreError) as error:
        print(f"Error: optimization failed: {error}\nNo data was lost. Re-run to resume.")
        return 1
    print("✓ Search index optimized.")
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        after = conn.execute("PRAGMA page_count").fetchone()[0] * conn.execute("PRAGMA page_size").fetchone()[0]
    saved = before_mb - after / _MIB
    label = f"reclaimed {saved:.1f} MB" if saved >= 0 else f"grew by {-saved:.1f} MB"
    print(f"  Database size: {before_mb:.1f} MB -> {after / _MIB:.1f} MB ({label})")
    return 0


def recover(ctx: Context[SessionsRecover]) -> int:
    """`main`'s offline recovery: on a disposable copy of the source, never touching the active database."""
    args = ctx.args
    report_path = args.report
    if not args.inspect_only and args.output is not None and report_path is None:
        report_path = args.output.with_name(args.output.name + ".recovery.json")
    usage = ((args.inspect_only and args.output is not None, "--output cannot be used with --inspect-only."),
             (args.inspect_only and args.allow_partial, "--allow-partial cannot be used with --inspect-only."),
             (not args.inspect_only and args.output is None, "--output is required unless --inspect-only is used."),
             (report_path is not None and os.path.lexists(report_path.expanduser()),
              f"refusing to overwrite existing report: {report_path}"))
    for bad, message in usage:
        if bad:
            print(f"Error: {message}")
            return 2
    try:
        if args.inspect_only:
            report = recovery.inspect(args.source, work_dir=args.work_dir)
        else:
            print("Recovering canonical session data into a new database…")
            progress = _Progress()
            assert args.output is not None
            report = recovery.recover(args.source, args.output, work_dir=args.work_dir, batch_rows=args.chunk_size,
                                      allow_partial=args.allow_partial, progress=progress)
            progress.finish()
    except (recovery.RecoveryError, OSError, sqlite3.DatabaseError) as error:
        print(f"Error: session recovery failed: {error}\nThe supplied source database was not replaced or deleted.")
        return 1
    document = report.json()
    if report_path is None:
        print(json.dumps(document, indent=2, sort_keys=True))
    else:
        try:
            destination = report_path.expanduser().parent.resolve(strict=True) / report_path.name
            with destination.open("x", encoding="utf-8") as handle:
                json.dump(document, handle, indent=2, sort_keys=True)
                handle.write("\n")
        except OSError as error:
            print(f"Error: could not write recovery report: {error}")
            return 1
        print(f"Recovery report: {destination}")
    match report:
        case recovery.InspectReport():
            return 0 if report.recoverable else 1
        case recovery.RecoverReport():
            return _verdict(report, args.output, args.allow_partial)


class _Progress:
    """One live-updating `  <table>: n/total` line per table, as `main` draws it."""

    def __init__(self) -> None:
        self.table: str | None = None

    def __call__(self, info: recovery.Copying) -> None:
        table = info.table
        if table != self.table:
            self.finish()
            print(f"  {table}: ", end="", flush=True)
            self.table = table
        suffix = f"/{info.source_rows:,}" if info.source_rows is not None else ""
        print(f"\r  {table}: {info.copied_rows:,}{suffix}", end="", flush=True)

    def finish(self) -> None:
        if self.table is not None:
            print()


def _verdict(report: recovery.RecoverReport, output: Path | None, allow_partial: bool) -> int:
    if report.complete:
        print(f"✓ Recovered database verified at: {output}\n"
              "  The active session database was not changed.\n"
              "  Review the JSON report before installing this database.")
        return 0
    if allow_partial and report.verified:
        counts = report.verification.table_counts
        print(f"✓ Partial recovery output verified at: {output}")
        print(f"  Recovered {counts.get('sessions', 0):,} sessions and {counts.get('messages', 0):,} "
              "messages.\n  The active session database was not changed.\n"
              "  This output is incomplete. Review every skipped range and orphan count in the JSON report before "
              "installing it.")
        return 0
    print("✗ Recovery output did not pass every verification check.\n"
          "  Do not install it. Review the JSON report for partial data or errors.")
    return 1


def _tip(conn: sqlite3.Connection, session: SessionId) -> SessionId:
    """The session a conversation continues on: its newest member, *session* itself when it has no lineage."""
    root = lineage.root_of(conn, session)
    members = lineage.members(conn, root) if root is not None else []
    return members[-1] if members else session


def refresh_prompts(ctx: Context[SessionsRefreshPrompts]) -> int:
    """`main`'s request that continuing sessions rebuild their stored prompt once, on their next turn: an epoch in
    `state_meta`, so it works with the gateway running and across restarts; history and ids are kept."""
    def run(store: SessionStore) -> int:
        session = None
        if target := ctx.args.session:
            if (found := store.resolve_id(target)) is None:
                print(f"No session matches {target!r}.")
                return 1
            # A compacted conversation continues on its tip: a request keyed on the ended root never fires.
            session = store.db.read(lambda conn: _tip(conn, found))
            count = 1 if prompt_refresh.has_prompt(store.db, session) else 0
        else:
            count = prompt_refresh.stored_prompts(store.db)
        epoch = prompt_refresh.request(store.db, session)
        if ctx.args.json:
            print(json.dumps({"epoch": epoch, "session_id": session, "sessions": count}))
            return 0
        print(f"Requested a system prompt refresh for {session or 'every session in this profile'} ({count} "
              "session(s) with a stored prompt).")
        print("Each rebuilds its prompt from the current SOUL.md, skills and context files on its next turn "
              "(one prompt-cache miss per session); conversation history is kept.")
        return 0

    return _with_store(ctx, "refresh-prompts", run)
