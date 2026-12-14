"""`hermes dashboard` (and its `register`, `password`), `hermes serve` and `hermes webapp` (and its `register`,
`password`): the web dashboard, the headless backend server `main` runs from the same code, and the Webapp
(the desktop workspace the gateway serves to a browser, behind the dashboard's sign-in) are not part of this
build.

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


WEBAPP = ("The Webapp (Hermes Desktop in a browser) is not part of this build of Hermes: use Hermes Desktop or "
          "`hermes --tui`. Nothing was changed; the webapp settings in config.yaml are kept.")


def webapp(ctx: Context) -> int:
    """`hermes webapp` in any form (`--status`, `--print-link`, `register`, `password`): `main`'s gateway serves
    the desktop workspace to a browser and signs people in through the dashboard's auth, which this build does
    not have; `webapp.*` stays in config.yaml for `main` or a later build."""
    print(WEBAPP)
    return 1


def serve(ctx: Context) -> int:
    """`hermes serve` in any form (`--status` and `--stop` too): `main` runs its web server headless here, which
    this build's desktop app no longer needs (it attaches to the gateway, locally and over SSH)."""
    print(SERVE)
    return 1
