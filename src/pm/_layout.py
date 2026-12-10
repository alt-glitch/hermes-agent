"""`Layout`: where pm's files are, resolved once from the environment and the checkout.

pm's own small reading of `HERMES_HOME`: the active home, and the data root above a profile home
(`<root>/profiles/<name>`). Dependency state is per data root and per checkout
(`<root>/installs/<sha256(real checkout path)[:16]>`, `main`'s key, so an install `main` made is
found); the tool store is `HERMES_RUNTIME_DIR` or `<root>/tools`, shared by every checkout using
that root.
"""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from pm._target import Target, detect

PACKAGE_DIR: Final = Path(__file__).resolve().parent


def default_home(environ: Mapping[str, str]) -> Path:
    if sys.platform == "win32":
        base = environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return Path(base) / "hermes"
    return Path(environ.get("HOME") or os.path.expanduser("~")) / ".hermes"


def data_root(home: Path) -> Path:
    return home.parent.parent if home.parent.name == "profiles" else home


def install_key(checkout: Path) -> str:
    return hashlib.sha256(str(checkout.resolve()).encode("utf-8")).hexdigest()[:16]


def find_checkout(start: Path) -> Path | None:
    """The source tree pm was loaded from: the directory holding `pyproject.toml` above
    `src/pm`, or None for an installed copy of pm (a bundle's site-packages)."""
    candidate = start.parent.parent
    return candidate if (candidate / "pyproject.toml").is_file() and (candidate / "uv.lock").is_file() else None


@dataclass(frozen=True, slots=True)
class Layout:
    checkout: Path
    home: Path
    root: Path
    store: Path
    state: Path
    lock_file: Path
    mirror_file: Path
    target: Target
    environ: Mapping[str, str] = field(repr=False, compare=False)

    @classmethod
    def resolve(cls, environ: Mapping[str, str] | None = None, checkout: Path | None = None,
                target: Target | None = None) -> Layout:
        env = dict(os.environ if environ is None else environ)
        raw_home = env.get("HERMES_HOME", "").strip()
        home = Path(os.path.abspath(os.path.expanduser(raw_home))) if raw_home else default_home(env)
        root = data_root(home)
        tree = (checkout or find_checkout(PACKAGE_DIR) or Path.cwd()).resolve()
        runtime = env.get("HERMES_RUNTIME_DIR", "").strip()
        store = Path(os.path.abspath(os.path.expanduser(runtime))) if runtime else root / "tools"
        return cls(tree, home, root, store, root / "installs" / install_key(tree),
                   PACKAGE_DIR / "lock.json", PACKAGE_DIR / "artifact-mirror.json",
                   target or detect(), env)

    @property
    def receipts(self) -> Path:
        return self.home / "logs" / "update_receipts"

    @property
    def installs(self) -> Path:
        return self.root / "installs"

    @property
    def venv_family(self) -> Path:
        return self.state / "venv"

    @property
    def test_family(self) -> Path:
        return self.state / "test-environment"

    def side_family(self, name: str) -> Path:
        return self.home / "environments" / name

    @property
    def downloads(self) -> Path:
        return self.store / ".downloads"

    @property
    def uv_cache(self) -> Path:
        configured = self.environ.get("UV_CACHE_DIR", "").strip()
        return Path(configured) if configured else self.root / "cache" / "uv"
