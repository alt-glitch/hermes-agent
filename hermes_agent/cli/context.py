"""What a new command handler is given: the parsed invocation, its resolved home, the environment
it started with and argparse's namespace for its command path.

A handler is `def main(ctx: Context) -> int`; the int is the process exit code. A handler that
meets a case it does not cover yet raises `Decline` before printing anything, and the old code
runs the command instead.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import argparse
    from collections.abc import Mapping

    from hermes_agent.cli.argv import Invocation
    from hermes_core.home import Home


class Decline(Exception):  # noqa: N818 -- a request, not an error
    """Raised by a handler, before any output, for a case only the old code covers yet."""


@dataclass(frozen=True, slots=True)
class Context:
    invocation: Invocation
    home: Home
    environ: Mapping[str, str]
    args: argparse.Namespace
