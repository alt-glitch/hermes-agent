"""Activation: importing one plugin in one profile, the first time something of it is needed.

The plugin's directory becomes a package under `hermes_plugins.<id>_<digest>` (a namespace Hermes owns,
as Home Assistant imports custom integrations under `custom_components.<domain>`), so its modules import
each other relatively and two profiles holding different copies never share a module. `[plugin] setup`
runs once, after the import. Both run through `runtime.call.call` under `plugins.load_timeout_seconds`; any
failure leaves the activation `FAILED` with the stage and reason, and nothing of the plugin is called.

    NOT_LOADED -> LOADING -> ACTIVE | FAILED;  ACTIVE -> FAILED | CLOSED;  FAILED -> CLOSED
"""

import enum
import hashlib
import importlib
import importlib.machinery
import importlib.util
import sys
import threading
import types
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes_plugin import Ref

from hermes.core.home import Home
from hermes.plugins import requirements
from hermes.plugins.runtime.call import Failed, Stuck, call
from hermes.plugins.runtime.handle import PluginHandle
from pm import InstallError, SideEnvironment

NAMESPACE = "hermes_plugins"
DEFAULT_LOAD_TIMEOUT = 10.0


class Phase(enum.StrEnum):
    NOT_LOADED = "not loaded"
    LOADING = "loading"
    ACTIVE = "active"
    FAILED = "failed"
    CLOSED = "closed"


_TRANSITIONS = {
    Phase.NOT_LOADED: {Phase.LOADING, Phase.CLOSED},
    Phase.LOADING: {Phase.ACTIVE, Phase.FAILED},
    Phase.ACTIVE: {Phase.CLOSED, Phase.FAILED},   # a later module of the plugin fails to import
    Phase.FAILED: {Phase.CLOSED},
    Phase.CLOSED: set(),
}


@dataclass(frozen=True, slots=True)
class Unavailable(Exception):
    """The plugin cannot be used in this process: `stage` is `requirements`, `import`, `setup`, `resolve` or
    `closed`."""

    plugin: str
    stage: str
    reason: str

    def __str__(self) -> str:
        return f"plugin {self.plugin} is unavailable ({self.stage}: {self.reason})"


def package_name(plugin_id: str, root: Path) -> str:
    """Unique per directory *and* per installed copy: an update swaps in a new directory (a new inode), so a
    process that activates the plugin again imports the new code under a new name instead of finding the old
    module in `sys.modules`."""
    try:
        stat, manifest = root.stat(), (root / "plugin.toml").stat()
        identity = f"{root.resolve()}\0{stat.st_dev}:{stat.st_ino}\0{manifest.st_mtime_ns}:{manifest.st_size}"
    except OSError:
        identity = str(root)
    digest = hashlib.sha256(identity.encode()).hexdigest()[:10]
    return f"{NAMESPACE}.{plugin_id.replace('-', '_')}_{digest}"


class Activation:
    """One plugin in one profile in this process."""

    def __init__(self, handle: PluginHandle, home: Home, environ: Mapping[str, str], *,
                 load_timeout: float = DEFAULT_LOAD_TIMEOUT) -> None:
        self.handle = handle
        self.home, self.environ = home, environ
        self.package = package_name(handle.id, handle.root)
        self.load_timeout = load_timeout
        self.phase = Phase.NOT_LOADED
        self.failure: Unavailable | None = None
        self.stuck = Stuck()
        self.packages: SideEnvironment | None = None  # the plugin's own packages, held while it is loaded
        self._lock = threading.Lock()

    def _move(self, to: Phase) -> None:
        if to not in _TRANSITIONS[self.phase]:
            raise RuntimeError(f"plugin {self.handle.id}: {self.phase} -> {to} is not a transition")
        self.phase = to

    def ensure(self) -> None:
        """Load the plugin if it is not yet; raise `Unavailable` when it cannot be used."""
        with self._lock:
            if self.phase is Phase.NOT_LOADED:
                self._move(Phase.LOADING)
                self.failure = self._load()
                self._move(Phase.FAILED if self.failure else Phase.ACTIVE)
            if self.phase is Phase.CLOSED:
                raise Unavailable(self.handle.id, "closed", "the plugin was stopped")
            if self.failure is not None:
                raise self.failure

    def _load(self) -> Unavailable | None:
        try:
            self.packages = requirements.activate(self.handle.manifest, self.home, self.environ)
        except InstallError as missing:
            return Unavailable(self.handle.id, "requirements", missing.cause + (f"; {missing.remedy}"
                                                                                if missing.remedy else ""))
        result = call(_import_package, self.package, self.handle.root, deadline=self.load_timeout,
                      stuck=self.stuck, name=f"{self.handle.id}:import")
        if isinstance(result, Failed):
            return Unavailable(self.handle.id, "import", result.reason)
        setup = self.handle.manifest.setup
        if setup is None:
            return None
        try:
            fn = self._attribute(setup)
        except Unavailable as missing:
            return missing
        result = call(fn, self.handle, deadline=self.load_timeout, stuck=self.stuck, name=f"{self.handle.id}:setup")
        if isinstance(result, Failed):
            return Unavailable(self.handle.id, "setup", result.reason)
        self.handle.adopt(result)
        return None

    def resolve(self, ref: Ref) -> Callable[..., Any]:
        """The callable *ref* names, importing the plugin first if needed. A module of the plugin that fails
        to import fails the whole activation: retrying would run (or hang in) the same code again."""
        self.ensure()
        try:
            return self._attribute(ref)
        except Unavailable as missing:
            if missing.stage == "import":
                with self._lock:
                    if self.phase is Phase.ACTIVE:
                        self._move(Phase.FAILED)
                        self.failure = missing
            raise

    def _attribute(self, ref: Ref) -> Callable[..., Any]:
        module_name = f"{self.package}.{ref.module}"
        result = call(importlib.import_module, module_name, deadline=self.load_timeout, stuck=self.stuck,
                      name=f"{self.handle.id}:import")
        if isinstance(result, Failed):
            raise Unavailable(self.handle.id, "import", f"{ref.module}: {result.reason}")
        value = getattr(result, ref.attribute, None)
        if not callable(value):
            raise Unavailable(self.handle.id, "resolve", f"{ref} is not a function in the plugin")
        return value

    def close(self) -> None:
        with self._lock:
            if self.phase is Phase.CLOSED:
                return
            was_active = self.phase is Phase.ACTIVE
            self.phase = Phase.CLOSED
        if was_active:
            self.handle.close()


def _import_package(name: str, root: Path) -> types.ModuleType:
    """Import the plugin directory *root* as package *name* (its `__init__.py` runs when it has one)."""
    if NAMESPACE not in sys.modules:
        namespace = types.ModuleType(NAMESPACE)
        namespace.__path__ = []
        sys.modules[NAMESPACE] = namespace
    if name in sys.modules:
        return sys.modules[name]
    init = root / "__init__.py"
    if init.is_file():
        spec = importlib.util.spec_from_file_location(name, init, submodule_search_locations=[str(root)])
    else:
        spec = importlib.machinery.ModuleSpec(name, None, is_package=True)
        spec.submodule_search_locations = [str(root)]
    if spec is None:
        raise ImportError(f"cannot import {root} as a package")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        if spec.loader is not None:
            spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module
