"""One dispatcher pass from the command line."""

import json
import sqlite3
import sys
from typing import TYPE_CHECKING

from hermes.core.config.store import Unreadable
from hermes.core.config.views import KanbanSection
from hermes.gateway import KANBAN_WORKER
from hermes.kanban.dispatcher import TickResult
from hermes.kanban.runner import Runner
from hermes.store import StoreError

if TYPE_CHECKING:
    from hermes.services.kanban import Invocation


def _json(res: TickResult) -> str:
    return json.dumps(
        dict(
            reclaimed=len(res.reclaimed),
            crashed=res.crashed,
            timed_out=res.timed_out,
            stale=res.stale,
            auto_blocked=res.auto_blocked,
            promoted=res.promoted,
            reaped_terminal_workers=res.reaped,
            spawned=[
                dict(task_id=tid, assignee=who, workspace=res.workspaces.get(tid, "")) for tid, who, _ in res.spawned
            ],
            skipped_unassigned=res.skipped_unassigned,
            skipped_nonspawnable=res.skipped_nonspawnable,
            skipped_per_profile_capped=[
                dict(task_id=tid, assignee=who, current=count) for tid, who, count in res.per_profile_capped
            ],
            auto_assigned_default=res.assigned,
            respawn_guarded=[dict(task_id=tid, reason=reason) for tid, reason in res.guarded],
            rate_limited=res.rate_limited,
            skipped_locked=res.skipped_locked,
            memory_pressure=res.memory_pressure,
        )
    )


def command(ctx: Invocation) -> int:
    args = ctx.args
    runner = Runner(ctx.home, ctx.environ, worker=KANBAN_WORKER)
    try:
        config = runner.config()
        res = runner.once(config, args.board, maximum=args.max, limit=args.failure_limit, dry_run=args.dry_run)
    except (OSError, sqlite3.Error, StoreError, Unreadable, ValueError) as error:
        print(f"kanban: {error}", file=sys.stderr)
        return 1
    if args.json:
        print(_json(res))
        return 0
    print(f"Reclaimed:    {len(res.reclaimed)}")
    if res.reaped:
        print(f"Reaped workers of finished tasks: {', '.join(res.reaped)}")
    for label, items in (
        ("Crashed:     ", res.crashed),
        ("Timed out:   ", res.timed_out),
        ("Stale:       ", res.stale),
        ("Auto-blocked:", res.auto_blocked),
    ):
        print(f"{label} {len(items)}")
        if items:
            print(f"  {', '.join(items)}")
    print(f"Promoted:     {res.promoted}")
    print(f"Spawned:      {len(res.spawned)}")
    tag = " (dry)" if args.dry_run else ""
    for tid, who, _ in res.spawned:
        print(f"  - {tid}  ->  {who}  @ {res.workspaces.get(tid) or '-'}{tag}")
    if res.assigned:
        print(
            f"Auto-assigned to kanban.default_assignee={config.view(KanbanSection).default_assignee!r}: "
            f"{', '.join(res.assigned)}"
        )
    if res.skipped_unassigned:
        print(f"Skipped (unassigned): {', '.join(res.skipped_unassigned)}")
    for tid, who, count in res.per_profile_capped:
        print(f"Deferred ({who} at per-profile cap, {count} running): {tid}")
    if res.skipped_nonspawnable:
        print(f"Skipped (non-spawnable assignee — terminal lane, OK): {', '.join(res.skipped_nonspawnable)}")
    for tid, reason in res.guarded:
        print(f"Guarded ({reason}): {tid}")
    if res.rate_limited:
        print(f"Rate-limited (released to ready, no failure counted): {', '.join(res.rate_limited)}")
    if res.skipped_locked:
        print("Skipped: another dispatcher holds this board's lock (no writes this tick)")
    if res.memory_pressure:
        print(f"Memory pressure {res.memory_pressure}: new workers restricted this tick")
    return 0
