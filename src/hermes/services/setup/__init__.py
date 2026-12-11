"""`hermes model` (and, as it lands, `hermes setup` and first-run onboarding) in the terminal.

- ``_menu``: the arrow-key single-choice menu every screen uses (curses; a numbered list without it).
- ``_files``: the only writer: `config.yaml`, `.env`, `auth.json` through their stores.
- ``_model``: `hermes model`: provider menu, the provider's key and base URL, model menu, effort.
- ``picker.json``: `main`'s provider menu and each provider's key facts (data dumped from `main`).
- ``config_tail.txt``: the commented tail `main` gives a config file it creates.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hermes.core.home import Home


class Invocation(Protocol):
    """What a command handler is given (the command line's context, read through its fields)."""

    @property
    def home(self) -> Home: ...

    @property
    def environ(self) -> Mapping[str, str]: ...


def model(ctx: Invocation) -> int:
    """The `hermes model` row's handler."""
    from hermes.services.setup._model import run

    return run(ctx.home.path, ctx.environ)


__all__ = ["Invocation", "model"]
