"""`hermes acp`: Hermes as an Agent Client Protocol server for an editor, on stdin/stdout.

The server is `hermes.rpc`'s (`serve`); this command picks the form: print the version, check the
adapter imports, or serve. Setup forms need commands this build does not have yet.
"""

import os
import sys
from typing import TYPE_CHECKING

from hermes.cli.context import NotBuilt
from hermes.cli.table.acp import Acp

if TYPE_CHECKING:
    from hermes.cli.context import Context

def main(ctx: Context[Acp]) -> int:
    args = ctx.args
    if args.acp_version:
        from hermes.cli import install

        facts, _stamp = install.read(_root(), ctx.home, ctx.environ)
        print(install.version(facts)[0])
        return 0
    if args.check:
        import hermes.rpc.acp  # noqa: F401  # the check is that the adapter imports

        print("Hermes ACP check OK")
        return 0
    if args.setup:
        raise NotBuilt("hermes acp --setup")
    if args.setup_browser:
        raise NotBuilt("hermes acp --setup-browser")
    # Launch flags the server reads from the environment it runs in (this process).
    launch = (("HERMES_ACCEPT_HOOKS", "1" if args.accept_hooks else None),
              ("HERMES_IGNORE_RULES", "1" if ctx.root.ignore_rules else None),
              ("HERMES_MODEL", ctx.root.model), ("HERMES_INFERENCE_PROVIDER", ctx.root.provider))
    for name, value in launch:
        if value:
            os.environ[name] = value
    from hermes.rpc import claim_stdout
    from hermes.rpc.acp import serve

    return serve(ctx.home, sys.stdin.buffer, claim_stdout())


def _root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.realpath(__file__))))))
