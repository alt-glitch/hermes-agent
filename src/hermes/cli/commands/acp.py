"""`hermes acp`: Hermes as an Agent Client Protocol server for an editor, on stdin/stdout.

The server is `hermes.rpc`'s (`serve`); this command picks the form: print the version, check the
adapter imports, or serve. Setup forms need commands this build does not have yet.
"""

import os
import sys
from typing import TYPE_CHECKING

import hermes.plugins as plugins
from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.context import Context

# Launch flags the server reads from the environment it runs in (this process).
_ENVIRONMENT_FLAGS = (("accept_hooks", "HERMES_ACCEPT_HOOKS", "1"), ("ignore_rules", "HERMES_IGNORE_RULES", "1"),
                      ("model", "HERMES_MODEL", None), ("provider", "HERMES_INFERENCE_PROVIDER", None))


def main(ctx: Context) -> int:
    args = ctx.args
    if args.acp_version:
        from hermes.services import install

        facts, _stamp = install.read(install.executing_root(), ctx.home, ctx.environ)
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

    # Before any session: enabled plugins' packages this build has not prepared (stdout is the protocol's, so the
    # lines go to the log, as a gateway's do).
    plugins.enable_defaults_at_start(ctx.home, ctx.environ)
    if plugins.has_any(ctx.home):
        plugins.prepare_at_start(ctx.home, ctx.environ, server=True)
    return serve(ctx.home, sys.stdin.buffer, claim_stdout())
