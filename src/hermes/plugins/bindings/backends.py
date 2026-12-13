"""Plugin `[[backend]]` rows of one family, as the registry that family's owner reads them.

A family's owner (the terminal table, `delegate_task`, the browser vault) keeps its built-in rows and asks here
for the enabled plugins' rows: what the manifest says (name, label, summary, route keys, setup lines) without
importing anything, and, when the backend is picked, its availability and its object, each through the plugin
call boundary. A plugin row never replaces a built-in or an earlier plugin's row of the same name: the clash is
dropped and reported (the rule `bindings.tools` keeps for tool names).
"""

from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes.plugins.runtime.call import Failed

if TYPE_CHECKING:
    from hermes_plugin import Backend

    from hermes.plugins.runtime.host import Entry, Plugins

CHECK_DEADLINE = 2.0


@dataclass(frozen=True, slots=True)
class BackendRow:
    """One enabled plugin's backend of a family."""

    plugin: str
    declared: Backend

    @property
    def name(self) -> str:
        return self.declared.name

    @property
    def label(self) -> str:
        return self.declared.label or self.declared.name


def backend_rows(plugins: Plugins, family: str, builtin: Collection[str] = ()) -> tuple[tuple[BackendRow, ...],
                                                                                         tuple[str, ...]]:
    """The enabled plugins' backends of *family* in plugin order, and the clashes that were dropped."""
    rows: list[BackendRow] = []
    clashes: list[str] = []
    taken = set(builtin)
    for entry, backend in plugins.each_enabled(lambda m: m.backends):
        if backend.family != family:
            continue
        if backend.name in taken:
            owner = "a built-in backend" if backend.name in builtin else "another plugin's backend"
            clashes.append(f"{entry.id}: {family} backend {backend.name} is not offered: {owner} has that name")
            continue
        taken.add(backend.name)
        rows.append(BackendRow(entry.id, backend))
    return tuple(rows), tuple(clashes)


def declaring(plugins: Plugins, family: str, name: str) -> Entry | None:
    """The installed plugin (enabled or not) that declares backend *name* of *family*, for a refusal that names it."""
    return next((entry for entry in plugins.entries if entry.manifest is not None
                 and any(b.family == family and b.name == name for b in entry.manifest.backends)), None)


def unavailable(plugins: Plugins, row: BackendRow) -> str | None:
    """Why the backend cannot run here (its `check`, at most `CHECK_DEADLINE` s), or None. A check that fails or
    overruns counts as the reason, never as available."""
    if row.declared.check is None:
        return None
    handle = plugins.activation(row.plugin).handle
    result = plugins.call(row.plugin, row.declared.check, handle, deadline=CHECK_DEADLINE)
    if isinstance(result, Failed):
        return f"its availability check failed ({result.reason})"
    if result is None:
        return None
    return str(result) if isinstance(result, str) and result.strip() else "its plugin reports it cannot run"
