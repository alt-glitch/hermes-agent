"""One `Plugins` per profile per process, shared by every session the process runs.

A plugin's `setup` runs once per profile per process (the API promises it), so the sessions of one gateway
or RPC server must share one `Plugins`. It is replaced when what it was read from changes (a plugin
installed, updated, removed, enabled or disabled: the plugins folder's entries or `config.yaml` changed);
sessions already holding the old one keep it. Everything shared is closed once at interpreter exit, so
`on_close` callbacks run in a one-shot process too.
"""

import atexit
import os
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.plugins.runtime.host import Plugins


class _Shared:
    """The process's open `Plugins`, by profile; a value owned by this module's one instance."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.open: dict[str, tuple[tuple[object, ...], Plugins]] = {}
        self.retired: list[Plugins] = []
        atexit.register(self.close_all)

    def get(self, home: Home, environ: Mapping[str, str], cwd: Path | None) -> Plugins:
        from hermes.plugins.runtime.host import Plugins

        stamp = _stamp(home)
        with self.lock:
            held = self.open.get(home.key)
            if held is not None and held[0] == stamp:
                return held[1]
            plugins = Plugins.open(home, environ, cwd=cwd)
            if held is not None:
                plugins.rebuilds = held[1].rebuilds  # a request made through the old one still reaches its session
                self.retired.append(held[1])
            self.open[home.key] = (stamp, plugins)
            return plugins

    def close_all(self) -> None:
        with self.lock:
            every = [p for _, p in self.open.values()] + self.retired
            self.open.clear()
            self.retired.clear()
        for plugins in every:
            plugins.close()


def _stamp(home: Home) -> tuple[object, ...]:
    def mark(path: Path) -> object:
        try:
            st = path.stat()
            return (st.st_ino, st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    root = home.path / "plugins"
    try:
        children = sorted((name, mark(root / name)) for name in os.listdir(root))
    except OSError:
        children = []
    return (mark(home.path / "config.yaml"), mark(home.path / ".env"), tuple(children))


SHARED = _Shared()


def shared(home: Home, environ: Mapping[str, str], cwd: Path | None = None) -> Plugins:
    return SHARED.get(home, environ, cwd)
