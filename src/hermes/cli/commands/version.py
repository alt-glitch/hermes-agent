"""`hermes --version`: the version report (`hermes.services.version`), printed."""

from typing import TYPE_CHECKING

from hermes.services import install
from hermes.services.version import report

if TYPE_CHECKING:
    from hermes.cli.context import Context


def main(ctx: Context) -> int:
    for line in report(install.executing_root(), ctx.home, ctx.environ):
        print(line)
    return 0
