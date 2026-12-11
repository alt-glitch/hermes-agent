"""The `setup` and `model` rows' handlers: argv to a `Request`, the run drawn on this terminal."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Protocol

from hermes.services.setup import terminal
from hermes.services.setup.flow import Ctx, Wizard
from hermes.services.setup.steps import Line
from hermes.services.setup.wizard import CANCELLED, Request, model_only
from hermes.services.setup.wizard import setup as setup_flow

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from hermes.core.home import Home


class Invocation(Protocol):
    """What a command handler is given (the command line's context, read through its fields)."""

    @property
    def home(self) -> Home: ...

    @property
    def environ(self) -> Mapping[str, str]: ...

    @property
    def args(self) -> object: ...


_SECTIONS = {
    "model": Request.SECTION_MODEL,
    "tts": Request.SECTION_TTS,
    "terminal": Request.SECTION_TERMINAL,
    "gateway": Request.SECTION_GATEWAY,
    "tools": Request.SECTION_TOOLS,
    "telemetry": Request.SECTION_TELEMETRY,
    "agent": Request.SECTION_AGENT,
}


def request_of(args: object) -> Request:
    """The flags of `hermes setup` as one request (`main`'s order: portal, then a section, then the walk)."""
    section = getattr(args, "section", None)
    if getattr(args, "portal", False):
        return Request.PORTAL
    if isinstance(section, str) and section in _SECTIONS:
        return _SECTIONS[section]
    if getattr(args, "quick", False):
        return Request.QUICK
    if getattr(args, "reconfigure", False):
        return Request.RECONFIGURE
    return Request.SETUP


def start(home: Path, environ: Mapping[str, str], request: Request = Request.SETUP, *,
          interactive: bool = True, reset: bool = False) -> Wizard:
    """One run of setup on *home*; `wizard.now` is its first step. The desktop and the RPC server call
    this and answer each step; the terminal does the same in `terminal.run`."""
    ctx = Ctx(home, environ)
    if request is Request.MODEL:
        return Wizard(ctx, model_only(ctx), cancelled=(Line("  No change."),))
    return Wizard(ctx, setup_flow(ctx, request, interactive=interactive, reset=reset), cancelled=CANCELLED)


def _interactive() -> bool:
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def setup(ctx: Invocation) -> int:
    """`hermes setup [section] [--quick|--reconfigure|--reset|--portal|--non-interactive]`."""
    args = ctx.args
    interactive = _interactive() and not getattr(args, "non_interactive", False)
    wizard = start(ctx.home.path, ctx.environ, request_of(args), interactive=interactive,
                   reset=bool(getattr(args, "reset", False)))
    return terminal.run(wizard).code


def model(ctx: Invocation) -> int:
    """`hermes model`."""
    return terminal.run(start(ctx.home.path, ctx.environ, Request.MODEL)).code
