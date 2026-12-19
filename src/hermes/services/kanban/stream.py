"""Follow one card from creation, or watch live changes across the board."""

import sqlite3
import sys
import time
from contextlib import closing
from typing import TYPE_CHECKING

from hermes.kanban.boards import BoardError, Boards
from hermes.services.kanban.verbs import _fmt_ts
from hermes.store import StoreError
from hermes.store.kanban import Reconciled, open_board

if TYPE_CHECKING:
    from hermes.services.kanban import Invocation


def command(ctx: Invocation) -> int:
    args = ctx.args
    boards = Boards.at(ctx.home.root, ctx.environ)
    task = getattr(args, "task_id", None)
    seen = Reconciled()  # the board's schema is checked on the first read, not on every poll
    kinds = {kind.strip() for kind in (getattr(args, "kinds", "") or "").split(",") if kind.strip()}
    try:
        with boards.lock():
            slug = boards.resolve(args.board)
            path = boards.database(slug, explicit=args.board is not None)
            with closing(open_board(path, reconciled=seen)) as board:
                cursor = board.event_head() if task is None else 0
        if task is None:
            print(f"Watching kanban events (initial board '{slug}'). Ctrl-C to stop.", flush=True)
        else:
            print(f"Tailing events for {task}. Ctrl-C to stop.", flush=True)

        while True:
            # Release the board and the directory lock before writing to a slow pipe or sleeping.
            with boards.lock():
                boards.resolve(slug)
                with closing(open_board(path, reconciled=seen)) as board:
                    events = board.event_batch(cursor, task)
            for event in events:
                cursor = event.id
                payload = f" {event.payload}" if event.payload else ""
                if task is not None:
                    detail = event.kind
                else:
                    if ((kinds and event.kind not in kinds) or (args.assignee and args.assignee != event.assignee)
                            or (args.tenant and args.tenant != event.tenant)):
                        continue
                    detail = f"{event.task_id:10s} {event.kind:18s} (@{event.assignee or '-'})"
                print(f"[{_fmt_ts(event.created_at)}] {detail}{payload}", flush=True)
            if not events:
                time.sleep(max(0.1, args.interval))
    except KeyboardInterrupt:
        print("\n(stopped)")
        return 0
    except (BoardError, StoreError, OSError, sqlite3.Error) as error:
        print(f"kanban: {error}", file=sys.stderr)
        return 1
