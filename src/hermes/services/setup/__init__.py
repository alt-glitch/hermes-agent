"""`hermes setup`, first-run onboarding and `hermes model`, as one typed description of the steps.

A run is a sequence of `Step`s (what is asked, the lines said since the last one) ending in `Done`; a client
answers each step with an `Answer`. The terminal draws them with `main`'s screens; the desktop and the RPC
server call `start` and answer the same steps. Every write goes through `Files.apply` as typed changes.

- `steps`: the vocabulary: `Ask` and `Answer` unions, `Step`, `Done`, `Line`, branded provider/model/env names.
- `flow`: the engine (`Wizard`, a run as a generator; Left-arrow navigation across sections).
- `wizard`: the flows of `hermes setup`: the first-run chooser and its branches, full, Blank Slate, quick,
  portal, the sections by name, the summary and the shared-metrics offer.
- `model_setup`: the `hermes model` flow (provider menu, key, base URL, model menu, effort).
- `tts`, `stt`: speech provider choices, voice, model and credentials.
- `changes`: what an answer writes, as values; `files`: the one writer of `config.yaml`, `.env`, `auth.json`.
- `current`: the home read once per step into a frozen `Current`.
- `first_run`: whether a home has a provider (`provider_configured`) and the chat entry's offer.
- `terminal`: draws a step on a terminal and reads the answer; `menu`: the curses menu.
- `commands`: the `setup` and `model` rows' handlers.
- `picker.json`, `config_tail.txt`: `main`'s provider menu and key facts, and the commented tail of a new
  config file (data dumped from `main`).
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from hermes.services.setup.commands import Invocation
    from hermes.services.setup.flow import Wizard
    from hermes.services.setup.wizard import Request


def start(home: Path, environ: Mapping[str, str], request: Request | None = None, *,
          interactive: bool = True, reset: bool = False) -> Wizard:
    """One run of setup on *home* (`Request.SETUP` when not given); `wizard.now` is its first step."""
    from hermes.services.setup import commands
    from hermes.services.setup.wizard import Request

    return commands.start(home, environ, request or Request.SETUP, interactive=interactive, reset=reset)


def setup(ctx: Invocation) -> int:
    """The `hermes setup` row's handler."""
    from hermes.services.setup import commands

    return commands.setup(ctx)


def model(ctx: Invocation) -> int:
    """The `hermes model` row's handler."""
    from hermes.services.setup import commands

    return commands.model(ctx)


__all__ = ["model", "setup", "start"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["changes", "commands", "current", "files", "first_run", "flow", "menu", "moa", "steps", "stt",
            "terminal", "tool_install", "tools", "tts", "wizard"]
