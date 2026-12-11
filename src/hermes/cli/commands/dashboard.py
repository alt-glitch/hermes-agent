"""`hermes dashboard` (and its `register`, `password`): the web dashboard is not part of this build.

The operator dropped the web dashboard as deprecated (`main` already labels it so and points at the desktop
app). The command keeps its name and help, says so in one sentence, and exits 1 as `main` exits when an
optional surface cannot start (`_require_dashboard_web_deps`: a message on stdout, exit 1).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.cli.context import Context

MESSAGE = ("The web dashboard is deprecated and not part of this build of Hermes: use `hermes`, `hermes --tui` "
           "or Hermes Desktop.")


def main(ctx: Context) -> int:
    print(MESSAGE)
    return 1
