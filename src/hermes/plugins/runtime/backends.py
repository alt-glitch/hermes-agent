"""`plugin.backends` (API 1.6): the backend families' selection, and the settings of the plugin's own backends.

Every write goes through `ConfigStore.update` (one locked, comment-preserving transaction on the profile's
config.yaml) and is refused on a package-manager-managed install (`main`'s `is_managed`). A selection is checked
before anything is written: a backend that cannot run is refused with its reason (`main`'s
`set_global_backend`). `now` (the command being run) asks the session's owner to rebuild that session's tools at its next turn
(`Plugins.request_rebuild`, taken by the session at turn start), never for a fork or a subagent.
"""

from collections.abc import Callable, Mapping
from copy import deepcopy
from typing import TYPE_CHECKING

from hermes_plugin import BACKEND_FAMILIES as FAMILIES
from hermes_plugin import BackendInfo, CommandCall, JsonValue, Manifest, PluginError

from hermes.core import ids, platform
from hermes.core.config.store import ConfigStore
from hermes.core.config.yaml import Document
from hermes.plugins.bindings.backends import backend_rows, unavailable

if TYPE_CHECKING:
    from hermes.plugins.runtime.host import Plugins

# Hermes' own backends per family, first in every listing (`main`'s bundled default delegation strategy's words).
BUILTIN: Mapping[str, tuple[BackendInfo, ...]] = {
    "delegation": (BackendInfo("default", "Default",
                               "Every subagent uses delegation.model / delegation.provider, else the parent's model."),),
}
DEFAULTS = {"delegation": "default", "terminal": "local", "memory": ""}
# Where a family keeps one backend's own settings (`main`'s layout), for the families that have such a block.
OWN_BLOCK: Mapping[str, Callable[[str], tuple[str, ...]]] = {
    "delegation": lambda name: ("delegation", "backends", name),
    "memory": lambda name: ("memory", name),
}


class HostBackends:
    """`hermes_plugin.Backends` for one plugin in one profile."""

    def __init__(self, plugins: Plugins, manifest: Manifest) -> None:
        self._plugins, self._manifest = plugins, manifest

    def _family(self, family: str) -> str:
        if family not in FAMILIES or not FAMILIES[family]:
            raise PluginError(f"{family!r} is not a backend family Hermes selects by name "
                              f"({', '.join(f for f, key in FAMILIES.items() if key)})")
        return family

    def list(self, family: str) -> tuple[BackendInfo, ...]:
        self._family(family)
        builtin = BUILTIN.get(family, ())
        rows, _clashes = backend_rows(self._plugins, family, {info.name for info in builtin})
        listed = list(builtin)
        for row in rows:
            reason = unavailable(self._plugins, row)
            listed.append(BackendInfo(row.name, row.label, row.declared.summary, reason is None, reason or "",
                                      row.declared.route_keys))
        return tuple(listed)

    def selected(self, family: str) -> str:
        key = FAMILIES[self._family(family)]
        value = _at(self._plugins.store.user(), tuple(key.split(".")))
        return value.strip().lower() if isinstance(value, str) and value.strip() else DEFAULTS.get(family, "")

    def select(self, family: str, name: str, *, now: CommandCall | None = None) -> None:
        key = FAMILIES[self._family(family)]
        wanted = name.strip().lower()
        session = None
        if now is not None:
            try:
                session = ids.session_id(now.session_id)
            except ids.InvalidId:
                raise PluginError("No session to apply the switch to: this command was not typed in a "
                                  "conversation.") from None
        info = next((info for info in self.list(family) if info.name == wanted), None)
        if info is None:
            raise PluginError(f"{family.capitalize()} backend '{wanted}' is not installed: no enabled plugin "
                              "provides it.")
        if not info.available:
            raise PluginError(info.reason or f"{family.capitalize()} backend '{wanted}' is unavailable here.")
        self._write(f"set {key}", lambda doc: doc.set(tuple(key.split(".")), wanted))
        if session is not None:
            self._plugins.request_rebuild(session)

    def section(self, family: str) -> Mapping[str, JsonValue]:
        key = FAMILIES[self._family(family)]
        value = _at(self._plugins.store.user(), (key.split(".")[0],))
        return deepcopy(value) if isinstance(value, dict) else {}

    def _own(self, name: str) -> tuple[str, ...]:
        for backend in self._manifest.backends:
            if backend.name == name and backend.family in OWN_BLOCK:
                return OWN_BLOCK[backend.family](name)
        raise PluginError(f"plugin {self._manifest.id} declares no backend {name!r} with settings of its own")

    def config(self, name: str) -> Mapping[str, JsonValue]:
        value = _at(self._plugins.store.user(), self._own(name))
        return deepcopy(value) if isinstance(value, dict) else {}

    def update_config(self, name: str, change: Callable[[dict[str, JsonValue]], None]) -> None:
        path = self._own(name)

        def edit(doc: Document) -> None:
            current = doc.get(path)
            block: dict[str, JsonValue] = deepcopy(current) if isinstance(current, dict) else {}
            change(block)
            if not isinstance(block, dict):
                raise PluginError(f"the settings of backend {name!r} must stay a mapping")
            doc.set(path, block)

        self._write(f"change {'.'.join(path)}", edit)

    def _write(self, action: str, edit: Callable[[Document], object]) -> None:
        plugins = self._plugins
        if (managed := platform.managed_system(plugins.home, plugins.environ)) is not None:
            raise PluginError(f"Cannot {action}: this Hermes installation is managed by {managed}.\n"
                              "Use your package manager to upgrade or reinstall Hermes.")
        plugins.owner.check()
        ConfigStore(plugins.home.path).update(edit)


def _at(tree: object, path: tuple[str, ...]) -> object:
    for part in path:
        tree = tree.get(part) if isinstance(tree, dict) else None
    return tree
