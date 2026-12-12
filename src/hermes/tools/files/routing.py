"""Select the file service at each call. A failed remote backend cannot fall through to host I/O."""

from collections.abc import Mapping

from hermes.tools.exec import policy
from hermes.tools.exec.backends import BackendError
from hermes.tools.exec.environment import environment
from hermes.tools.files import paths
from hermes.tools.files.write_lock import editing
from hermes.tools.registry.types import ToolContext


def route(action: str, args: Mapping[str, object], ctx: ToolContext) -> str | None:
    """Only a local terminal permits ordinary host file I/O, including when backend setup fails."""
    try:
        selected = policy(ctx.config, ctx.environ)
        if selected.backend == "local" and "exec.environment" not in ctx.state.extra:
            return None
        env = environment(ctx, selected)
        if selected.backend == "local" and env.backend.caps.host_files:
            return None
        from hermes.tools.files.remote import Peer

        peer = Peer(env, ctx)
        if action == "read":
            return peer.page(args)
        if action == "search":
            return peer.search(args)
        with editing(f"remote:{env.snapshot}"):
            if action == "batch":
                return peer.apply_batch(str(args["patch"]))
            return peer.edit(args, replace_text=action == "replace")
    except (BackendError, ImportError, OSError, ValueError, KeyError, TypeError) as exc:
        ctx.cancel.check()
        return paths.error(f"File operation failed in the terminal environment: {exc}")
