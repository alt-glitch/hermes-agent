"""`hermes tools`: the interactive per-platform tool configuration, and its listing.

Bare `hermes tools` (also with `--summary`) needs a terminal, as main does. The listing waits for
plugin discovery: main lists each plugin's toolsets after the built-in ones (its bundled plugins
give every home at least one), and this build has no plugins yet.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.context import Context

NO_TERMINAL = ("Error: 'hermes tools' requires an interactive terminal.\n"
               "It cannot be run through a pipe or non-interactive subprocess.\n"
               "Run it directly in your terminal instead.\n")


def main(ctx: Context) -> int:
    if not sys.stdin.isatty():
        sys.stderr.write(NO_TERMINAL)
        return 1
    raise NotBuilt("hermes tools (the interactive configuration)")


def list_toolsets(ctx: Context) -> int:
    raise NotBuilt("hermes tools list (plugin toolsets)")
