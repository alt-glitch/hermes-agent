"""Select the file service at each call. A failed remote backend cannot fall through to host I/O."""

import base64
import hashlib
from collections.abc import Mapping
from typing import TYPE_CHECKING

from hermes.tools.exec import TerminalPolicy, policy
from hermes.tools.exec.backends import BackendError
from hermes.tools.exec.environment import active, environment
from hermes.tools.files import paths
from hermes.tools.files.write_lock import editing
from hermes.tools.registry.types import ToolContext

if TYPE_CHECKING:
    from hermes.tools.files.remote import Peer


def route(action: str, args: Mapping[str, object], ctx: ToolContext) -> str | None:
    """Only a local terminal permits ordinary host file I/O, including when backend setup fails."""
    try:
        selected = policy(ctx.config, ctx.environ)
        if selected.backend == "local" and active(ctx.state) is None:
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


def host_files(ctx: ToolContext) -> bool:
    """May a workspace reader use this host without opening or replacing a terminal?"""
    return terminal_source(ctx, policy(ctx.config, ctx.environ)) is None


def terminal_source(ctx: ToolContext, selected: TerminalPolicy) -> str | None:
    """Keep a listed file with its live environment. An unattached guest never means host."""
    env = active(ctx.state)
    if selected.backend == "local" and (env is None or env.backend.caps.host_files):
        return None
    if env is None or env.key != (selected.backend, selected.image):
        return "unavailable"
    identity = "\0".join((ctx.session_id, env.snapshot, env.cwd or env.default_cwd))
    return hashlib.sha256(identity.encode()).hexdigest()


def _attached(ctx: ToolContext, selected: TerminalPolicy) -> Peer | None:
    """Only None permits host I/O. Never launch or replace a sandbox on a keystroke."""
    env = active(ctx.state)
    if selected.backend == "local" and (env is None or env.backend.caps.host_files):
        return None
    if env is None or env.key != (selected.backend, selected.image):
        raise PermissionError
    from hermes.tools.files.remote import Peer

    return Peer(env, ctx)


def complete_remote(ctx: ToolContext, selected: TerminalPolicy, prefix: str, kind: str | None,
                    limit: int) -> tuple[str, ...] | None:
    try:
        peer = _attached(ctx, selected)
        if peer is None:
            return None
        data = peer.request("complete", ".", prefix=prefix, kind=kind, limit=limit)
    except (BackendError, OSError, ValueError, RuntimeError):
        return ()
    items = data.get("items")
    if not isinstance(items, list):
        return ()
    return tuple(item for item in items[:limit] if isinstance(item, str) and item.isprintable())


def preview_remote(ctx: ToolContext, selected: TerminalPolicy, path: str, limit: int, *,
                   source: str | None = None) -> bytes | None:
    peer = _attached(ctx, selected)
    if source is not None and (peer is None or source != terminal_source(ctx, selected)):
        raise PermissionError
    if peer is None:
        return None
    try:
        data = peer.request("preview", path, limit=limit).get("data")
    except BackendError as error:
        raise PermissionError from error
    if source is not None and source != terminal_source(ctx, selected):
        raise PermissionError
    if not isinstance(data, str) or len(data) > 4 * ((limit + 2) // 3):
        raise PermissionError
    decoded = base64.b64decode(data, validate=True)
    if len(decoded) > limit:
        raise PermissionError
    return decoded
