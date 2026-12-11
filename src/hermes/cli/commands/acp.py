"""`hermes acp`: Hermes as an Agent Client Protocol server for an editor, on stdin/stdout.

The server is `hermes.rpc`'s (`serve`); this command picks the form: print the version, check the
adapter imports, or serve. Setup forms need commands this build does not have yet.
"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.context import Context

# Launch flags the server reads from the environment it runs in (this process).
_ENVIRONMENT_FLAGS = (("accept_hooks", "HERMES_ACCEPT_HOOKS", "1"), ("ignore_rules", "HERMES_IGNORE_RULES", "1"),
                      ("model", "HERMES_MODEL", None), ("provider", "HERMES_INFERENCE_PROVIDER", None))


def main(ctx: Context) -> int:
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
    for dest, name, fixed in _ENVIRONMENT_FLAGS:
        value = getattr(args, dest, None)
        if value:
            os.environ[name] = fixed or value
    from hermes.rpc import claim_stdout
    from hermes.rpc.acp import serve

    return serve(ctx.home, sys.stdin.buffer, claim_stdout())


def _root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.realpath(__file__))))))
