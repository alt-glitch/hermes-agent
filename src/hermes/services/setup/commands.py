"""The `setup` and `model` rows' handlers: argv to a `Request`, the run drawn on this terminal."""

import getpass
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import hermes.plugins as plugins
from hermes.core.metrics import DISCARD, Recorder
from hermes.services.setup import terminal
from hermes.services.setup.flow import Ctx, Wizard
from hermes.services.setup.steps import Answer, Line, SignedIn, SignIn, SignInFailed, Tone
from hermes.services.setup.wizard import CANCELLED, Request, model_only
from hermes.services.setup.wizard import setup as setup_flow

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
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
          interactive: bool = True, reset: bool = False, cli: bool = False, metrics: Recorder = DISCARD) -> Wizard:
    """One run of setup on *home*; `wizard.now` is its first step. The desktop and the RPC server call
    this and answer each step; the terminal does the same in `terminal.run`. *metrics* hears that a
    flow finished (`hermes.setup.completed`)."""
    ctx = Ctx(home, environ, metrics=metrics)
    if request is Request.MODEL:
        return Wizard(ctx, model_only(ctx), cancelled=(Line(""), Line("  No change.", Tone.INFO)))
    return Wizard(ctx, setup_flow(ctx, request, interactive=interactive, reset=reset, cli=cli), cancelled=CANCELLED)


def _interactive() -> bool:
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def setup(ctx: Invocation, metrics: Recorder = DISCARD) -> int:
    """`hermes setup [section] [--quick|--reconfigure|--reset|--portal|--non-interactive]`."""
    args = ctx.args
    interactive = _interactive() and not getattr(args, "non_interactive", False)
    if interactive:   # the catalog's default plugins first, so the wizard offers their providers (google)
        plugins.enable_defaults_at_start(ctx.home, ctx.environ)
    wizard = start(ctx.home.path, ctx.environ, request_of(args), interactive=interactive,
                   reset=bool(getattr(args, "reset", False)), cli=True, metrics=metrics)
    return terminal.run(wizard, terminal_sign_in(ctx.home.path, ctx.environ)).code


def gateway_setup(ctx: Invocation) -> int:
    """`hermes gateway setup` uses the same wizard as `hermes setup gateway`."""
    wizard = start(ctx.home.path, ctx.environ, Request.SECTION_GATEWAY, interactive=_interactive())
    return terminal.run(wizard, terminal_sign_in(ctx.home.path, ctx.environ)).code


def model(ctx: Invocation) -> int:
    """`hermes model`."""
    plugins.enable_defaults_at_start(ctx.home, ctx.environ)   # its menu offers the default plugins' providers
    wizard = start(ctx.home.path, ctx.environ, Request.MODEL)
    return terminal.run(wizard, terminal_sign_in(ctx.home.path, ctx.environ)).code


def terminal_sign_in(home: Path, environ: Mapping[str, str]) -> Callable[[SignIn], Answer]:
    """The model layer's sign-in run on this terminal (`hermes.model.sign_in`: it prints `main`'s lines and
    stores the login as `main` does); a failure comes back in `main`'s words, naming the step's command."""

    def run(ask: SignIn) -> Answer:

        from hermes.model import AuthStore, SignInOptions, SignInSources, sign_in
        from hermes.model.credentials.login import Console
        from hermes.model.credentials.signin import failure_of

        if ask.welcome:
            from hermes.services.setup import welcome

            reason = welcome.claim(home, environ)
            return SignInFailed(ask.provider, (reason,)) if reason else SignedIn(ask.provider)

        provider = str(ask.provider)
        console = Console(say=lambda line: print(line, flush=True), ask=input, secret=getpass.getpass,
                          environ=dict(environ))
        sources = SignInSources(environ, home=home, user_home=Path(environ.get("HOME") or Path.home()))
        try:
            sign_in(provider, AuthStore.at(home), sources, console,
                    SignInOptions(activate_if_unset=ask.activate_if_unset))
        except (KeyboardInterrupt, EOFError):
            return SignInFailed(ask.provider, ("", "Login cancelled."))
        except Exception as error:  # every failure a sign-in can meet is worded by failure_of
            words = failure_of(error, provider, home.name).message
            words = words.replace(f"`hermes auth add {provider}`", f"`{ask.command}`")
            return SignInFailed(ask.provider, tuple(words.splitlines()))
        return SignedIn(ask.provider)

    return run
