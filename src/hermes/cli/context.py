"""What a command handler is given: the parsed invocation, its resolved home, the environment it
started with and the parsed arguments of its command path.

A handler is `def main(ctx: Context) -> int`; the int is the process exit code. A handler that
meets a form of its command this build does not have yet raises `NotBuilt` before any output.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    import argparse
    from collections.abc import Mapping
    from types import SimpleNamespace

    from hermes.cli.argv import Invocation
    from hermes.core.home import Home

NOT_BUILT = 69  # EX_UNAVAILABLE: distinct from every exit code a built command uses


class NotBuilt(Exception):  # a fact about the build, not an error in the input
    """This build does not have *what* yet (a command, or one form of it)."""

    def __init__(self, what: str) -> None:
        super().__init__(what)
        self.what = what


def not_built_message(what: str) -> str:
    return f"`{what}` is not in this build of Hermes yet.\n"


class Context[T = argparse.Namespace | SimpleNamespace](NamedTuple):
    """`args` is the command path's typed value (`hermes.cli.spec.Args`) when its row declares one, else
    argparse's answer (paths not converted yet; `--version` alone needs no parser)."""

    invocation: Invocation
    home: Home
    environ: Mapping[str, str]
    args: T
    config_ignored: bool = False   # the root's `--ignore-user-config`/`--safe-mode`, or the environment's

    @property
    def ignores_user_config(self) -> bool:
        """`--ignore-user-config`, `--safe-mode` or `HERMES_IGNORE_USER_CONFIG=1`: config.yaml is
        not read, and nothing may change it."""
        return self.config_ignored or user_config_ignored(self.args, self.environ)


def user_config_ignored(args: object, environ: Mapping[str, str]) -> bool:
    return (bool(getattr(args, "ignore_user_config", False)) or bool(getattr(args, "safe_mode", False))
            or environ.get("HERMES_IGNORE_USER_CONFIG") == "1")
