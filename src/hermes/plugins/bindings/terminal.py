"""Plugin terminal backends (`[[backend]] family = "terminal"`), bound into the terminal backend table.

`plugin_terminals` gives the tools layer the enabled plugins' backends as `hermes.tools` rows (`PluginTerminals`),
and, for a `terminal.backend` an installed plugin declares but cannot serve now, the sentence that says so. Every call
into the plugin goes through its call boundary: `check` bounded at 2 s, the factory and the backend's own `run`,
`start` and `close` caught (a plugin exception becomes the `BackendError` the model reads, never a crash of the
terminal tool). A backend that fails is never replaced by another: the command fails closed with the reason.
"""

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from hermes_plugin.terminal import Backend, BackendError, Capabilities, DoctorRow, Finished, Job, TerminalSetup

from hermes.plugins.bindings.backends import BackendRow, backend_rows, unavailable
from hermes.plugins.runtime.call import Failed, call
from hermes.plugins.runtime.host import State
from hermes.tools.registry.types import PluginTerminals

if TYPE_CHECKING:
    from hermes.plugins.runtime.host import Plugins

FAMILY = "terminal"
BUILTIN = ("local", "docker", "ssh", "singularity", "modal", "daytona", "vercel_sandbox", "managed_modal")


def _failed(row: BackendRow, what: str, result: Failed) -> BackendError:
    if isinstance(result.error, BackendError):
        return result.error
    return BackendError(f"the {row.label} terminal backend (plugin {row.plugin}) failed in {what}: {result.reason}")


class _Guarded:
    """A plugin's `Backend` with each call through the plugin boundary."""

    def __init__(self, plugins: Plugins, row: BackendRow, backend: Backend) -> None:
        self._plugins, self._row, self._backend = plugins, row, backend
        self.name: str = row.name
        self.caps: Capabilities = backend.caps
        self.scratch: str = backend.scratch
        self.home: str = backend.home

    def _call[R](self, what: str, fn: Callable[[], R]) -> R:
        activation = self._plugins.activation(self._row.plugin)
        result = call(fn, stuck=activation.stuck, name=f"{self._row.plugin}:{self.name}.{what}")
        if isinstance(result, Failed):
            raise _failed(self._row, what, result)
        return result

    def run(self, script: str, *, cwd: str, timeout: float, stop: Callable[[], bool],
            stdin: bytes | None = None) -> Finished:
        result = self._call("run", lambda: self._backend.run(script, cwd=cwd, timeout=timeout, stop=stop, stdin=stdin))
        if not isinstance(result, Finished):
            raise BackendError(f"the {self._row.label} terminal backend returned no command result")
        return result

    def start(self, script: str, *, cwd: str, pty: bool) -> Job:
        """The plugin's background process. Its `Job` is called directly: for a backend on `host_shell` it is
        Hermes' own."""
        return self._call("start", lambda: self._backend.start(script, cwd=cwd, pty=pty))

    def close(self) -> None:
        self._call("close", self._backend.close)


class PluginTerminal:
    """One enabled plugin's terminal backend as the tools layer reads it (`hermes.tools.registry.types`)."""

    def __init__(self, plugins: Plugins, row: BackendRow) -> None:
        self._plugins, self._row = plugins, row
        self.name, self.label = row.name, row.label

    def unavailable(self) -> str | None:
        return unavailable(self._plugins, self._row)

    def create(self, setup: TerminalSetup) -> Backend:
        handle = self._plugins.activation(self._row.plugin).handle
        result = self._plugins.call(self._row.plugin, self._row.declared.factory, setup, handle)
        if isinstance(result, Failed):
            raise _failed(self._row, "its factory", result)
        return _Guarded(self._plugins, self._row, result)

    def doctor(self) -> tuple[DoctorRow, ...]:
        """`hermes doctor` rows: the plugin's own, or why it gave none."""
        if self._row.declared.doctor is None:
            reason = self.unavailable()
            return (DoctorRow(reason is None, f"{self.label} terminal backend", reason or "(available)"),)
        handle = self._plugins.activation(self._row.plugin).handle
        result = self._plugins.call(self._row.plugin, self._row.declared.doctor, handle, deadline=10.0)
        if isinstance(result, Failed) or not isinstance(result, Sequence):
            why = result.reason if isinstance(result, Failed) else "no rows"
            return (DoctorRow(False, f"{self.label} terminal backend", f"(its doctor check failed: {why})"),)
        return tuple(row if isinstance(row, DoctorRow) else DoctorRow(bool(row[0]), str(row[1]), str(row[2]))
                     for row in result if isinstance(row, DoctorRow) or (isinstance(row, Sequence) and len(row) == 3))


def _refusals(plugins: Plugins, offered: set[str]) -> dict[str, str]:
    """For each terminal backend an installed plugin declares but cannot serve now: the sentence saying so."""
    refused: dict[str, str] = {}
    for entry in plugins.entries:
        if entry.manifest is None:
            if entry.state is State.PREVIOUS_API and entry.id not in offered:
                refused.setdefault(entry.id, (
                    f"terminal.backend {entry.id} needs the {entry.id} plugin, which is written for the previous "
                    f"plugin API and this build of Hermes cannot run it; set terminal.backend to local or docker. "
                    f"Nothing ran."))
            continue
        for backend in entry.manifest.backends:
            if backend.family != FAMILY or backend.name in offered or backend.name in refused:
                continue
            off = entry.state in (State.NOT_ENABLED, State.DISABLED)
            fix = (f"enable it with `hermes plugins enable {entry.id}`" if off
                   else f"see `hermes plugins doctor` ({'; '.join(entry.problems) or entry.state.value})")
            label = backend.label or backend.name
            refused[backend.name] = (f"terminal.backend {backend.name} is the {label} plugin's "
                                     f"backend, and the plugin {entry.id} is {entry.state.value}: {fix}, or set "
                                     f"terminal.backend to local. Nothing ran.")
    return refused


def plugin_terminals(plugins: Plugins | None) -> PluginTerminals:
    """The enabled plugins' terminal backends as the tools layer's rows (none without plugins)."""
    if plugins is None:
        return PluginTerminals()
    rows, _clashes = backend_rows(plugins, FAMILY, BUILTIN)
    terminals = tuple(PluginTerminal(plugins, row) for row in rows)
    return PluginTerminals(terminals, _refusals(plugins, {row.name for row in rows}))
