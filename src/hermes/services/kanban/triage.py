"""The single-card and tenant-wide specify and decompose commands."""

import json
import sqlite3
from typing import TYPE_CHECKING

from hermes.kanban.boards import BoardError, Boards
from hermes.kanban.triage import Outcome, Triage
from hermes.plugins.providers import ask
from hermes.services.kanban.verbs import _err
from hermes.store import StoreError

if TYPE_CHECKING:
    from hermes.services.kanban import Invocation


def _report(verb: str, result: Outcome, structured: bool) -> None:
    if structured:
        row = {"task_id": result.task_id, "ok": result.ok, "reason": result.reason}
        if verb == "decompose":
            row.update(fanout=result.fanout, child_ids=result.child_ids)
        row["new_title"] = result.new_title
        print(json.dumps(row))
    elif not result.ok:
        _err(f"kanban: {verb} {result.task_id}: {result.reason}")
    elif result.child_ids:
        print(f"Decomposed {result.task_id} → {len(result.child_ids)} "
              f"children ({', '.join(result.child_ids)}); root promoted to todo")
    else:
        suffix = " (no fanout)" if verb == "decompose" else ""
        title = f" — retitled: {result.new_title!r}" if result.new_title else ""
        print(f"Specified {result.task_id} → todo{suffix}{title}")


def command(ctx: Invocation) -> int:
    args = ctx.args
    verb = args.kanban_action
    decompose = verb == "decompose"
    if args.task_id and args.all_triage:
        return _err("kanban: pass either a task id OR --all, not both", 2)
    if not args.task_id and not args.all_triage:
        return _err(f"kanban: {verb} requires a task id or --all", 2)
    author = args.author or ctx.environ.get("HERMES_PROFILE") or ctx.home.profile.name
    try:
        triage = Triage(ctx.home, Boards.at(ctx.home.root, ctx.environ), args.board, ask)
        keys = triage.candidates(args.tenant) if args.all_triage else [args.task_id]
    except (OSError, BoardError, sqlite3.Error, StoreError) as error:
        return _err(f"kanban: {error}")
    if not keys:
        if args.json:
            print(json.dumps({"decomposed" if decompose else "specified": 0, "total": 0}))
        else:
            print("No triage tasks" + (f" for tenant {args.tenant!r}" if args.tenant else "") + ".")
        return 0
    successes = 0
    for key in keys:
        result = triage.run(key, decompose=decompose, author=author)
        _report(verb, result, args.json)
        successes += int(result.ok)
    return int(not successes)
