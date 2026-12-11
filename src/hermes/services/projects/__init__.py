"""`hermes project`: named multi-folder workspaces in the profile's `projects.db`, through
`hermes.store.projects` (the stores lead's store; its writes are typed operations there).

- `request`: argv parsed once into one frozen request per verb; `ProjectRef`, slugs and folder paths.
- `verbs`: each request run against the store, with `main`'s screens and exit codes.

Binding a board stores its slug and, as `main` does, points the bound board's `board.json` `default_workdir`
at the project's primary folder through the kanban service's writer (`point_board_at`, best effort).
"""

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


def command(ctx: Invocation) -> int:
    """`hermes project <verb> ...` (the verb is argparse's `project_action`)."""
    import sys

    from hermes.services.projects.request import Invalid, parse
    from hermes.services.projects.verbs import run
    from hermes.store.projects import open_projects

    store = open_projects(ctx.home.path)  # as `main`: the file exists after any verb, refused or not
    try:
        try:
            request = parse(str(ctx.args.project_action), ctx.args, ctx.environ)
        except Invalid as invalid:
            print(f"project: {invalid}", file=sys.stderr)
            return 2
        from hermes.services.kanban import point_board_at

        return run(store, request, print,
                   lambda board, folder: point_board_at(ctx.home.root, ctx.environ, board, folder))
    finally:
        store.close()


__all__ = ["Invocation", "command"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["request", "verbs"]
