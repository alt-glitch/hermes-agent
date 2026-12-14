"""`hermes dashboard` (and its `register`, `password`) and `hermes serve`: the web dashboard and the headless
backend server `main` runs from the same code are not part of this build.

The operator dropped the web dashboard as deprecated (`main` already labels it so and points at the desktop
app). The command keeps its name and help, says so in one sentence, and exits 1 as `main` exits when an
optional surface cannot start (`_require_dashboard_web_deps`: a message on stdout, exit 1).
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.cli.context import Context

MESSAGE = ("The web dashboard is deprecated and not part of this build of Hermes: use `hermes`, `hermes --tui` "
           "or Hermes Desktop.")


SERVE = ("`hermes serve` is not part of this build of Hermes: the gateway is the backend for Hermes Desktop and "
         "remote clients (`hermes gateway run`, or let Hermes Desktop start it), and the web dashboard is not part "
         "of this build. Nothing was started or stopped.")


def main(ctx: Context) -> int:
    print(MESSAGE)
    return 1


def serve(ctx: Context) -> int:
    """`hermes serve` in any form (`--status` and `--stop` too): `main` runs its web server headless here, which
    this build's desktop app no longer needs (it attaches to the gateway, locally and over SSH)."""
    print(SERVE)
    return 1
