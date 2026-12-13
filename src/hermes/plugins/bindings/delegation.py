"""Plugin delegation backends (`[[backend]] family = "delegation"`), opened for `delegate_task`.

`open_delegation` builds the plugin's `DelegationBackend` once per use and wraps it so every call into it goes
through the plugin boundary (deadline, every exception): a backend that raises or hangs costs its parameters or
refuses the task with the reason, never the `delegate_task` tool. The rules about what a backend may answer
(parameter names, enums, undeclared parameters, route fields) are `delegate_task`'s and live with it.
"""

import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from hermes_plugin.delegation import DelegationBackend, DelegationConfig, Route, RouteRefused, TaskRequest

from hermes.plugins.bindings.backends import BackendRow, backend_rows, declaring, unavailable
from hermes.plugins.runtime.call import Failed, call

if TYPE_CHECKING:
    from hermes.plugins.runtime.host import Plugins

log = logging.getLogger(__name__)
FAMILY = "delegation"
BUILTIN = ("default",)


class PluginDelegation:
    """One plugin's delegation backend, every call bounded by the plugin's hook deadline."""

    def __init__(self, plugins: Plugins, row: BackendRow, backend: DelegationBackend) -> None:
        self._plugins, self._row, self._backend = plugins, row, backend

    @property
    def name(self) -> str:
        return self._row.name

    @property
    def label(self) -> str:
        return self._row.label

    def _call(self, what: str, fn: Any, *args: Any) -> Any:
        activation = self._plugins.activation(self._row.plugin)
        return call(fn, *args, deadline=self._plugins.hook_timeout, stuck=activation.stuck,
                    name=f"{self._row.plugin}:{self.name}.{what}")

    def task_parameters(self, config: DelegationConfig) -> Mapping[str, Any]:
        result = self._call("task_parameters", self._backend.task_parameters, config)
        if isinstance(result, Failed):
            log.warning("delegation backend %s: task_parameters failed (%s); no extra parameters", self.name,
                        result.reason)
            return {}
        return result if isinstance(result, Mapping) else {}

    def description(self, config: DelegationConfig) -> str:
        result = self._call("description", self._backend.description, config)
        if isinstance(result, Failed):
            log.warning("delegation backend %s: description failed (%s)", self.name, result.reason)
            return ""
        return result.strip() if isinstance(result, str) else ""

    def route_task(self, task: TaskRequest, config: DelegationConfig) -> Route:
        """The plugin's route. Raises `RouteRefused`: the backend's own refusal, or why it failed."""
        result = self._call("route_task", self._backend.route_task, task, config)
        if isinstance(result, Failed):
            if isinstance(result.error, RouteRefused):
                raise RouteRefused(str(result.error))
            raise RouteRefused(f"delegation backend '{self.name}' failed: {result.reason}")
        if not isinstance(result, Route):
            raise RouteRefused(f"delegation backend '{self.name}' returned no route.")
        return result


def delegation_rows(plugins: Plugins) -> tuple[BackendRow, ...]:
    rows, clashes = backend_rows(plugins, FAMILY, BUILTIN)
    for clash in clashes:
        log.warning("%s", clash)
    return rows


def open_delegation(plugins: Plugins, name: str) -> PluginDelegation | str:
    """Backend *name* ready to route, or the user-facing reason it cannot run (`main`'s wording)."""
    row = next((r for r in delegation_rows(plugins) if r.name == name), None)
    if row is None:
        owner = declaring(plugins, FAMILY, name)
        where = f" (it comes from the plugin {owner.id}, which is {owner.state.value})" if owner is not None else ""
        return (f"Delegation backend '{name}' is not installed: no enabled plugin provides it{where}. Install or "
                f"enable the plugin that does (`hermes plugins list`), or switch back to the default backend "
                f"(`hermes config set delegation.backend default`).")
    if (reason := unavailable(plugins, row)) is not None:
        return (f"Delegation backend '{name}' is unavailable here ({reason}). Fix its setup, or switch back to the "
                f"default backend: `/delegation default` for this session, or "
                f"`hermes config set delegation.backend default`.")
    handle = plugins.activation(row.plugin).handle
    built = plugins.call(row.plugin, row.declared.factory, handle, deadline=plugins.load_timeout)
    if isinstance(built, Failed) or not isinstance(built, DelegationBackend):
        why = built.reason if isinstance(built, Failed) else "its factory did not return a DelegationBackend"
        return (f"Delegation backend '{name}' is unavailable here (its plugin {row.plugin} failed to start it: {why}). "
                f"Switch back to the default backend: `hermes config set delegation.backend default`.")
    return PluginDelegation(plugins, row, built)
