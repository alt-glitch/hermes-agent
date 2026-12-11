"""`hermes kanban context`: the briefing a worker reads about its task (`hermes.store.kanban_details.worker_context`),
printed as `main` prints it."""

import time

from hermes.core.units import Seconds, epoch_seconds, seconds
from hermes.services.kanban import Invocation, _request
from hermes.services.kanban.verbs import Board, Flags, _id, _run
from hermes.store.kanban_details import worker_context
from hermes.store.kanban_transaction import KanbanRefused


def terminal_timeout(raw: str | None) -> Seconds | None:
    """`TERMINAL_TIMEOUT` as the worker's environment holds it (None when unset or not a number)."""
    try:
        return seconds(int(raw.strip())) if raw and raw.strip() else None
    except ValueError:
        return None


def context_command(ctx: Invocation) -> int:
    """`hermes kanban context`."""
    request = _request(ctx)

    def show(board: Board, flags: Flags) -> int:
        raw = flags.text("task_id") or ""
        timeout = terminal_timeout(request.environ.get("TERMINAL_TIMEOUT"))
        try:
            text = worker_context(board.store, _id(raw), epoch_seconds(time.time()), timeout=timeout)
        except LookupError as error:
            raise KanbanRefused(str(error)) from error
        print(text)
        return 0

    return _run(request, show)


__all__ = ["context_command", "terminal_timeout"]
