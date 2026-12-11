"""`hermes kanban tail` and `hermes kanban watch`: a task's events, or the whole board's, printed as they are
written until Ctrl-C (`main`'s screens: a header line, one line per event, `(stopped)` and exit 0 on Ctrl-C).

Both poll the board's file (every writer is another process: a worker, the dispatcher, a person); the board
stays open across polls and each poll is one read.
"""

import time
from collections.abc import Callable

from hermes.core.units import Seconds, seconds
from hermes.services.kanban import Invocation, _request
from hermes.services.kanban._boards import slug_of
from hermes.services.kanban.verbs import Board, Flags, _fmt_ts, _run
from hermes.store.kanban_details import events_after, last_event_id


def _interval(flags: Flags, default: float) -> Seconds:
    """`--interval`, at least a tenth of a second."""
    value = getattr(flags.namespace, "interval", default)
    return seconds(max(0.1, float(value)) if isinstance(value, int | float) else default)


def poll(every: Seconds, tick: Callable[[], None]) -> int:
    """Run `tick` every `every` seconds until Ctrl-C."""
    try:
        while True:
            tick()
            time.sleep(every)
    except KeyboardInterrupt:
        print("\n(stopped)", flush=True)
        return 0


def _shown(payload: object) -> str:
    """A payload as `main` prints it: the decoded value's Python form after a space ("" for none)."""
    return f" {payload}" if payload else ""


def _tail(board: Board, flags: Flags) -> int:
    task = flags.text("task_id") or ""
    print(f"Tailing events for {task}. Ctrl-C to stop.", flush=True)
    last = 0

    def tick() -> None:
        nonlocal last
        for event in sorted(board.store.events(task), key=lambda e: (e.created_at, e.id)):
            if event.id > last:
                print(f"[{_fmt_ts(event.created_at)}] {event.kind}{_shown(event.payload)}", flush=True)
                last = event.id

    return poll(_interval(flags, 1.0), tick)


def tail_command(ctx: Invocation) -> int:
    """`hermes kanban tail`."""
    return _run(_request(ctx), _tail)


def _watch(board: Board, flags: Flags, slug: str) -> int:
    raw = flags.text("kinds")
    kinds = {k.strip() for k in raw.split(",") if k.strip()} if raw else None
    assignee, tenant = flags.text("assignee"), flags.text("tenant")
    print(f"Watching kanban events (initial board '{slug}'). Ctrl-C to stop.", flush=True)
    cursor = last_event_id(board.store)  # history is not replayed

    def tick() -> None:
        nonlocal cursor
        for event in events_after(board.store, cursor):
            cursor = max(cursor, event.id)
            if (
                (kinds and event.kind not in kinds)
                or (assignee and event.assignee != assignee)
                or (tenant and event.tenant != tenant)
            ):
                continue
            print(
                f"[{_fmt_ts(event.created_at)}] {event.task_id:10s} {event.kind:18s} (@{event.assignee or '-'})"
                f"{_shown(event.payload)}",
                flush=True,
            )

    return poll(_interval(flags, 0.5), tick)


def watch_command(ctx: Invocation) -> int:
    """`hermes kanban watch`."""
    request = _request(ctx)

    def watch(board: Board, flags: Flags) -> int:
        return _watch(board, flags, request.boards.current(slug_of(request.board)))

    return _run(request, watch)


__all__ = ["poll", "tail_command", "watch_command"]
