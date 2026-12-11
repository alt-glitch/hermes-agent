"""`hermes fallback`: the fallback chain shown, extended with `hermes model`'s picker, cut, cleared and checked.

- `chain`: the chain as `hermes.model.chain_entries` reads it, its lines, and its one write (setup's writer).
- `verbs`: `list` (also `ls` and the bare group), `add`, `remove` (`rm`), `clear`, with `main`'s screens.
- `check`: each entry's readiness through the resolver the switch uses; `--live` sends one request per entry.
"""

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hermes.core.home import Home


class Invocation(Protocol):
    @property
    def home(self) -> Home: ...

    @property
    def environ(self) -> Mapping[str, str]: ...


def show(ctx: Invocation) -> int:
    """`hermes fallback`, `hermes fallback list`, `hermes fallback ls`."""
    from hermes.services.fallback.verbs import show

    return show(ctx.home.path, ctx.environ, print)


def add(ctx: Invocation) -> int:
    """`hermes fallback add`."""
    from hermes.services.fallback.verbs import add

    return add(ctx.home.path, ctx.environ, print)


def remove(ctx: Invocation) -> int:
    """`hermes fallback remove`, `hermes fallback rm`."""
    from hermes.services.fallback.verbs import remove

    return remove(ctx.home.path, ctx.environ, print)


def clear(ctx: Invocation) -> int:
    """`hermes fallback clear`."""
    from hermes.services.fallback.verbs import clear

    return clear(ctx.home.path, ctx.environ, print)


__all__ = ["Invocation", "add", "clear", "remove", "show"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["chain", "check", "verbs"]
