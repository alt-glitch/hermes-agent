"""`hermes kanban` and `hermes project`: boards shared by every profile, read and changed through
`hermes.store.kanban` and `hermes.store.projects` (the stores lead's), never a second store.

- ``boards``: which board a command means (`--board`, `HERMES_KANBAN_BOARD`, `kanban/current`,
  `HERMES_KANBAN_DB`), board metadata (`board.json`), the board list.
- ``listing``: `kanban list`, `kanban boards list`, as `main` prints them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hermes.core.home import Home


class Invocation(Protocol):
    @property
    def home(self) -> Home: ...

    @property
    def environ(self) -> Mapping[str, str]: ...

    @property
    def args(self) -> Any: ...


def _request(ctx: Invocation) -> Any:
    from hermes.services.kanban.listing import request_of

    return request_of(ctx.home.root, ctx.environ, ctx.args, ctx.environ.get("HERMES_PROFILE") or ctx.home.profile.name)


def list_command(ctx: Invocation) -> int:
    """`hermes kanban list`."""
    from hermes.services.kanban.listing import list_tasks

    return list_tasks(_request(ctx), print)


def boards_list_command(ctx: Invocation) -> int:
    """`hermes kanban boards list`."""
    from hermes.services.kanban.listing import list_boards

    return list_boards(_request(ctx), print)


__all__ = ["Invocation", "boards_list_command", "list_command"]
