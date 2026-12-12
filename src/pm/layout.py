"""`Layout`: where pm's files are, resolved once from the environment and the checkout.

pm's own small reading of `HERMES_HOME`: the active home, and the data root above a profile home
(`<root>/profiles/<name>`). Dependency state is per data root and per checkout
(`<root>/installs/<sha256(real checkout path)[:16]>`, `main`'s key, so an install `main` made is
found); the tool store is `HERMES_RUNTIME_DIR` or `<root>/tools`, shared by every checkout using
that root.
"""

import hashlib
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Final, NamedTuple

from pm.artifacts.target import Target, detect
from pm.errors import InstallError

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


def _payload(start: Path, target: Target) -> Path | None:
    """Only a pm installed inside this bundle's own environment can select its store."""
    site = start.parent
    if site.name != "site-packages":
        return None
    library = site.parent if target.windows else site.parent.parent
    if library.name.lower() != "lib" or library.parent.name != "venv":
        return None
    root = library.parent.parent
    manifest = root / "manifest.json"
    if not manifest.exists():
        return None
    validate_payload(root, target)
    return root


def validate_payload(root: Path, target: Target) -> None:
    """Only accept the fixed layout and launcher for this platform."""
    manifest = root / "manifest.json"
    if manifest.is_symlink() or not manifest.is_file():
        raise InstallError("bundle", "expected a regular manifest.json")
    launchers = ("bin/hermes.exe", "bin/hermes.cmd") if target.windows else ("bin/hermes",)
    try:
        data = json.loads(manifest.read_bytes())
        if (type(data["schema"]) is not int or data["schema"] != 1 or data["target"] != target.value
                or any(data[key] != key for key in ("repo", "venv", "store"))
                or data["runtime"]["commands"]["hermes"] not in launchers):
            raise ValueError
    except (OSError, KeyError, TypeError, ValueError, RecursionError) as error:
        raise InstallError("bundle", f"invalid manifest for {target.value}: {manifest}") from error
    for path in (root / "repo", root / "store", root / "venv", root / "bin"):
        if path.is_symlink() or path.is_junction() or not path.is_dir():
            raise InstallError("bundle", f"expected the packaged directory {path}")
    for item in ("store/store.json", data["runtime"]["commands"]["hermes"]):
        path = root / item
        if path.is_symlink() or not path.is_file():
            raise InstallError("bundle", f"expected the packaged file {path}")


class Layout(NamedTuple):
    checkout: Path
    home: Path
    root: Path
    store: Path
    state: Path
    lock_file: Path
    mirror_file: Path
    target: Target
    environ: Mapping[str, str] = {}
    payload: Path | None = None

    @classmethod
    def resolve(cls, environ: Mapping[str, str] | None = None, checkout: Path | None = None,
                target: Target | None = None) -> Layout:
        env = dict(os.environ if environ is None else environ)
        raw_home = env.get("HERMES_HOME", "").strip()
        home = Path(os.path.abspath(os.path.expanduser(raw_home))) if raw_home else default_home(env)
        root = data_root(home)
        platform = target or detect()
        payload = _payload(PACKAGE_DIR, platform) if checkout is None else None
        tree = (payload / "repo" if payload else checkout or find_checkout(PACKAGE_DIR) or Path.cwd()).resolve()
        runtime = env.get("HERMES_RUNTIME_DIR", "").strip()
        store = Path(os.path.abspath(os.path.expanduser(runtime))) if runtime else root / "tools"
        return cls(tree, home, root, store, root / "installs" / install_key(tree),
                   PACKAGE_DIR / "lock.json", PACKAGE_DIR / "artifact-mirror.json",
                   platform, env, payload)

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
