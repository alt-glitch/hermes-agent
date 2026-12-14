"""Plugin terminal backends (`[[backend]] family = "terminal"`), bound into the terminal backend table.

`plugin_terminals` gives the tools layer the enabled plugins' backends as `hermes.tools` rows (`PluginTerminals`),
and, for a `terminal.backend` an installed plugin declares but cannot serve now, the sentence that says so. Every call
into the plugin goes through its call boundary: `check` bounded at 2 s, the factory and the backend's own `run`,
`start` and `close` caught (a plugin exception becomes the `BackendError` the model reads, never a crash of the
terminal tool). A backend that fails is never replaced by another: the command fails closed with the reason.
"""

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from hermes_plugin.terminal import (
    Backend,
    BackendError,
    Capabilities,
    DoctorRow,
    ExitUnseen,
    Finished,
    Job,
    TerminalSetup,
)

from hermes.plugins.bindings.backends import BackendRow, backend_rows, unavailable
from hermes.plugins.runtime.call import Failed, call
from hermes.plugins.runtime.host import State
from hermes.tools.exec.backends import Backend as CoreBackend
from hermes.tools.exec.backends import Job as CoreJob
from hermes.tools.exec.backends.local import LocalJob
from hermes.tools.registry.types import PluginTerminals

if TYPE_CHECKING:
    from hermes.plugins.runtime.host import Plugins

FAMILY = "terminal"
BUILTIN = ("local", "docker", "ssh", "singularity", "modal", "daytona", "vercel_sandbox", "managed_modal")


def _failed(row: BackendRow, what: str, result: Failed) -> BackendError:
    if isinstance(result.error, BackendError):
        return result.error
    return BackendError(f"the {row.label} terminal backend (plugin {row.plugin}) failed in {what}: {result.reason}")


def _sandboxed(start: Callable[..., Job]) -> Callable[..., CoreJob]:
    """A job the plugin's own code made is kept with no host tree; one it got from `setup.host_shell` is Hermes'
    own local job, kept as it is (its process tree is on this host: reattached after a restart, ended at close)."""
    def started(*args: object, **kwargs: object) -> CoreJob:
        job = start(*args, **kwargs)
        return job if isinstance(job, LocalJob) else _SandboxJob(job)

    return started


class _Guarded:
    """A plugin's `Backend` with each of its calls through the plugin boundary (same signatures: `_bounded`)."""

    run: Callable[..., Finished]
    start: Callable[..., CoreJob]
    close: Callable[[], None]

    def __init__(self, plugins: Plugins, row: BackendRow, backend: Backend) -> None:
        self._plugins, self._row = plugins, row
        self.name: str = row.name
        self.caps: Capabilities = backend.caps
        self.scratch: str = backend.scratch
        self.home: str = backend.home
        self.run = self._bounded("run", backend.run)
        self.start = _sandboxed(self._bounded("start", backend.start))
        self.close = self._bounded("close", backend.close)

    def _bounded[**P, R](self, what: str, fn: Callable[P, R]) -> Callable[P, R]:
        """*fn* through the plugin's call boundary: a plugin exception becomes the `BackendError` the model reads."""
        plugins, row = self._plugins, self._row

        def bounded(*args: P.args, **kwargs: P.kwargs) -> R:
            result = call(lambda: fn(*args, **kwargs), stuck=plugins.activation(row.plugin).stuck,
                          name=f"{row.plugin}:{row.name}.{what}")
            if isinstance(result, Failed):
                raise _failed(row, what, result)
            return result

        return bounded


class _SandboxJob:
    """A background job the plugin's code made itself, as the tools keep one: Hermes cannot see where its processes
    run, so there is no host process tree to reattach or end from another program (`tree` None, like `FileJob`)."""

    tree = None

    def __init__(self, job: Job) -> None:
        self._job = job
        self.pid: int | None = job.pid
        self.stdin: str | None = job.stdin
        self.interval: float = job.interval

    def fileno(self) -> int | None:
        return self._job.fileno()

    def read(self) -> bytes | None:
        return self._job.read()

    def poll(self) -> int | ExitUnseen | None:
        return self._job.poll()

    def kill(self, grace: float) -> bool:
        return self._job.kill(grace)

    def write(self, data: bytes) -> int:
        return self._job.write(data)

    def close_stdin(self) -> None:
        self._job.close_stdin()

    def release(self) -> None:
        self._job.release()


class BoundTerminal:
    """One enabled plugin's terminal backend as the tools layer reads it (`hermes.tools.registry.types`)."""

    def __init__(self, plugins: Plugins, row: BackendRow) -> None:
        self._plugins, self._row = plugins, row
        self.name, self.label = row.name, row.label

    def unavailable(self) -> str | None:
        return unavailable(self._plugins, self._row)

    def create(self, setup: TerminalSetup) -> CoreBackend:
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
    terminals = tuple(BoundTerminal(plugins, row) for row in rows)
    return PluginTerminals(terminals, _refusals(plugins, {row.name for row in rows}))


def terminal_choices(plugins: Plugins) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """Enabled plugins' terminal backends for a picker: `(name, label - summary, lines to print after the pick)`."""
    rows, _clashes = backend_rows(plugins, FAMILY, BUILTIN)
    return tuple((row.name, f"{row.label} - {row.declared.summary}" if row.declared.summary else row.label,
                  row.declared.setup) for row in rows)
