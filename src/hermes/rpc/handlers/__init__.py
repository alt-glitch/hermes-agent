"""Handlers for the method table, one module per area. `table()` builds the full set:
`sessions` (stored sessions: list, search, read, rename, delete, branch, export), `turns` (send,
interrupt, unqueue, answer a prompt)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.rpc._app import Services
    from hermes.rpc.server import Handlers

__all__ = ["table"]


def table() -> Handlers[Services]:
    from hermes.rpc.handlers import sessions, turns
    from hermes.rpc.server import Handlers

    handlers: Handlers[Services] = Handlers()
    sessions.register(handlers)
    turns.register(handlers)
    return handlers
