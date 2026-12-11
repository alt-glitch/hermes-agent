"""`hermes sessions browse`: pick a conversation from the list and resume it.

The rows are `hermes sessions list`'s (the one session query), up to `--limit`, each with how its last turn
ended and its message count. Away from a terminal it is `main`'s numbered list: the rows, then a prompt that
reads a number from stdin (end of input or `q` cancels). The full-screen picker with live search is the
terminal UI's; on a terminal this build says it does not have it yet.
"""

import sys
import time

from hermes.cli import entry
from hermes.cli.argv import scan
from hermes.cli.commands.sessions.access import listing_scope, with_reader
from hermes.cli.context import Context, NotBuilt
from hermes.cli.table.sessions import SessionsBrowse
from hermes.slash import relative_time
from hermes.store.sessions import LastTurn, ListedSession, SessionReader

TAGS = {LastTurn.COMPLETE: "done", LastTurn.INTERRUPTED: "intr", LastTurn.ERROR: "err", LastTurn.EMPTY: "empty"}


def main(ctx: Context[SessionsBrowse]) -> int:
    if sys.stdin.isatty() and sys.stdout.isatty():
        raise NotBuilt("hermes sessions browse (the interactive picker)")
    admit = listing_scope(ctx.args.source, ctx.args.all)
    limit = ctx.args.limit or 500

    def load(reader: SessionReader) -> tuple[list[ListedSession], dict[str, LastTurn]]:
        rows = reader.list_conversations(admit, limit)
        return rows, reader.last_turns([row.id for row in rows])

    found = with_reader(ctx, "browse", load)
    if isinstance(found, int):
        return found
    rows, turns = found
    if not rows:
        print("No sessions found.")
        return 0
    chosen = pick(rows, turns, time.time())
    if chosen is None:
        print("Cancelled.")
        return 0
    print(f"Resuming session: {chosen}")
    return resume(ctx, chosen)


def row_line(n: int, row: ListedSession, turn: LastTurn | None, now: float) -> str:
    label = (row.title or "").strip() or row.preview.strip() or row.id
    label = label if len(label) <= 50 else label[:47] + "..."
    tag = TAGS[turn] if turn is not None else "-"
    return (f"  {n:>3}. {label:<50}  {tag:<5}  {row.message_count:>5}  {relative_time(row.last_active, now):<10}"
            f"  {row.source[:6]}")


def pick(rows: list[ListedSession], turns: dict[str, LastTurn], now: float) -> str | None:
    """The numbered list and its prompt; the chosen id, or None when cancelled."""
    print("\n  Browse sessions  (enter number to resume, q to cancel)\n")
    for n, row in enumerate(rows, start=1):
        print(row_line(n, row, turns.get(row.id), now))
    while True:
        try:
            answer = input(f"\n  Select [1-{len(rows)}]: ").strip()
        except (KeyboardInterrupt, EOFError):
            print()
            return None
        if not answer or answer.lower() in {"q", "quit", "exit"}:
            return None
        try:
            index = int(answer)
        except ValueError:
            print("  Invalid input. Enter a number or q to cancel.")
            continue
        if 1 <= index <= len(rows):
            return rows[index - 1].id
        print(f"  Invalid selection. Enter 1-{len(rows)} or q to cancel.")


def resume(ctx: Context[SessionsBrowse], session_id: str) -> int:
    """`hermes --resume <id>` in this process, in the same profile (`main` re-executes itself the same way)."""
    profile = ("-p", ctx.invocation.profile) if ctx.invocation.profile else ()
    return entry.run(scan([*profile, "--resume", session_id]), ctx.environ)
