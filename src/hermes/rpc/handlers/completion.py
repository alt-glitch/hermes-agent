"""Desktop @references and shell path completion, on the requested conversation's filesystem."""

import os
from itertools import islice
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import TYPE_CHECKING

from hermes.core.config.store import Config
from hermes.core.paths import TaskHome, effective_cwd, parse_cwd
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail
from hermes.rpc.types import SessionId
from hermes.tools import ConversationState, ToolContext
from hermes.tools.exec import TerminalPolicy, policy
from hermes.tools.files.completion import directory_items, ranked_items, workspace_names
from hermes.tools.files.routing import complete_remote
from hermes.tools.files.search import PRUNE_DIRS

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.rpc.assembly import Services
    from hermes.store.catalog import SessionRow


def terminal(services: Services, row: SessionRow | None,
             draft: str | None = None, *, home: Home | None = None) -> tuple[ToolContext, TerminalPolicy]:
    """Every compression segment shares the root conversation's active terminal."""
    key = SessionId(row.id) if row else None
    cwd = row.cwd if row else draft
    home = home or services.home
    snapshot = config_files.read(home)
    config, environ = Config(snapshot.merged, snapshot.user), config_files.environ(home)
    # A peer's stored chat can have the same ID. Its terminal is never this gateway's.
    state = services.engine.active_tools(key) if key and home.profile == services.home.profile else None
    ctx = ToolContext(home, Path(cwd) if cwd else home.path, environ, config, key or "",
                      "desktop", state or ConversationState())
    return ctx, policy(config, environ)


class Files:
    """A window of keystrokes shares the most recent workspace index in this profile's dispatcher."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._key: tuple[Path, int] | None = None
        self._expires = 0.0
        self._names: tuple[str, ...] = ()

    def _index(self, root: Path, exclude: Path) -> tuple[str, ...]:
        key = root, root.stat().st_mtime_ns
        with self._lock:
            if self._key != key or monotonic() >= self._expires:
                self._names = tuple(islice(workspace_names(root, exclude, PRUNE_DIRS), 20_000))
                self._key = key
                self._expires = monotonic() + 5
            return self._names

    def complete(self, call: Call[Services], params: m.CompletePath) -> m.Completions:
        try:
            return m.Completions(items=self._suggest(call, params))
        except (OSError, RuntimeError, ValueError):
            return m.Completions(items=())

    def _suggest(self, call: Call[Services], params: m.CompletePath) -> tuple[str, ...]:
        services = call.services
        home = services.home
        limit = max(1, min(params.limit, 500))
        prefix, kind = params.prefix, params.reference
        cwd = params.cwd
        row = None
        if params.session:
            row = services.catalog.get(params.session)
            if not row:
                return ()
            cwd = row.cwd

        # A remote cwd (including ~) belongs to the terminal. Never probe it on the gateway host.
        ctx, selected = terminal(services, row, cwd)
        remote = complete_remote(ctx, selected, prefix, kind, limit)
        if remote is not None:
            return remote

        if cwd is None:
            chosen = parse_cwd(selected.cwd, TaskHome(str(Path.home())))
            cwd = effective_cwd(chosen, str(home.path))
        if cwd.replace("\\", "/").startswith(("//", "/??/")):
            return ()
        root = Path(cwd)
        if not root.is_absolute() or not root.is_dir():
            raise Fail("invalid_params", "cwd must be an existing absolute directory", path="$.cwd")
        root = root.resolve(strict=True)
        exclude = home.root / "profiles" if home.profile.is_default else home.root
        if root.is_relative_to(exclude):
            if home.profile.is_default or not root.is_relative_to(home.path):
                return ()
            exclude = home.path / "profiles"
        bare = "/" not in prefix and os.sep not in prefix and not prefix.startswith("~")
        if kind in ("file", "any") and bare and root.name and len(prefix.strip()) >= 2:
            return ranked_items(self._index(root, exclude), prefix, kind, limit)
        return directory_items(root, prefix, kind, limit, exclude=exclude)
