"""Kanban maintenance commands run against one locked board directory."""

import json
import sqlite3
import sys
import time
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from hermes.core.units import epoch_seconds
from hermes.kanban import cleanup
from hermes.services.kanban.listing import Request, _open
from hermes.store import StoreError
from hermes.store.kanban_health import repair
from hermes.store.kanban_writes import BoardWriter


def repair_command(request: Request) -> int:
    boards = request.boards
    slug = boards.resolve(request.board)
    try:
        report = repair(boards.database(slug, explicit=request.board is not None))
    except (sqlite3.Error, StoreError, OSError) as error:
        print(f"kanban repair: {error}", file=sys.stderr)
        return 1
    if request.args.json:
        print(json.dumps(asdict(report), default=str, indent=2))
    elif report.status == "missing":
        print(f"No kanban DB at {report.db_path} — nothing to repair.")
    elif report.status == "ok":
        print(f"{report.db_path}: integrity_check ok — no repair needed.")
    elif report.status == "repaired":
        print(f"{report.db_path}: repaired.")
        print(f"  reindexed: {', '.join(report.reindexed)}")
        print(f"  pre-repair backup: {report.backup_path}")
        print("  integrity_check now ok.")
    else:
        print(f"{report.db_path}: CORRUPT.", file=sys.stderr)
        for message in report.messages[:10]:
            print(f"  {message}", file=sys.stderr)
        if report.reindexed:
            print(f"  REINDEX ({', '.join(report.reindexed)}) attempted but integrity_check is still failing:",
                  file=sys.stderr)
            for message in report.post_repair_messages[:10]:
                print(f"    {message}", file=sys.stderr)
        else:
            print("  Not an index-only failure — automatic REINDEX repair does not apply (fail-closed).",
                  file=sys.stderr)
        print(f"  corrupt copy quarantined at: {report.backup_path}", file=sys.stderr)
        print('  Recover manually (copy kanban.db aside FIRST, then run `sqlite3 <copy> ".recover"` into a '
              'fresh file — never against the live path, a WAL-reset-vulnerable sqlite3 CLI can corrupt it '
              'further) or move the file aside to start a new board.', file=sys.stderr)
    return int(report.status == "corrupt")


def _expire_logs(folder: Path, cutoff: int) -> int:
    if not folder.is_dir() or folder.is_symlink():
        return 0
    removed = 0
    for path in folder.iterdir():
        try:
            if not path.is_symlink() and path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except FileNotFoundError:
            continue  # Worker log rotation.
    return removed


def gc_command(request: Request) -> int:
    event_days = request.args.event_retention_days
    log_days = request.args.log_retention_days
    if min(event_days, log_days) < 0:
        print("kanban gc: retention days must be >= 0 (0 disables that sweep)", file=sys.stderr)
        return 2
    now = epoch_seconds(time.time())
    slug, store = _open(request)
    with closing(store):
        count = cleanup.collect(request.boards, slug, store, explicit=request.board is not None)
        events = BoardWriter(store.db).prune_events(now, event_days)
    folder = request.boards.files(slug) / "logs"
    logs = _expire_logs(folder, now - log_days * 86_400) if log_days else 0
    print(f"GC complete: {count} workspace(s), {events} event row(s), {logs} log file(s) removed")
    return 0
