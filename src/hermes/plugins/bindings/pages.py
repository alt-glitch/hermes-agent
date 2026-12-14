"""Plugin browsers that hold their own pages (`[[backend]] family = "browser_page"`), bound into browser_vault.

`plugin_pages` gives the tools layer the enabled plugins' page backends as `hermes.tools` rows (`PluginPages`).
browser_vault asks them, before CDP, whether one holds the conversation's live page, and runs its scripts there.
Every call into the plugin goes through its call boundary: the factory, `has_page` (bounded at 2 s; a failure
means "no page") and `evaluate` (a failure is a `RuntimeError` with the reason, fixed words on the secret path, so
a plugin's error text that might quote the script never reaches a result).
"""

from typing import TYPE_CHECKING

from hermes_plugin.browser import PageBackend, PageSessionId

from hermes.core.ids import SessionId
from hermes.plugins.bindings.backends import BackendRow, backend_rows
from hermes.plugins.runtime.call import Failed, Stuck, call
from hermes.tools.registry.types import PluginPages

if TYPE_CHECKING:
    from hermes.plugins.runtime.host import Plugins

FAMILY = "browser_page"
HAS_PAGE_DEADLINE = 2.0
EVALUATE_DEADLINE = 30.0


class BoundPage:
    """One enabled plugin's page backend for one conversation, as the tools layer reads it
    (`hermes.tools.registry.types.PluginPage`)."""

    def __init__(self, plugins: Plugins, row: BackendRow, session: SessionId) -> None:
        self._plugins, self._row, self._session = plugins, row, PageSessionId(session)
        self.name, self.label = row.name, row.label
        self._backend: PageBackend | None = None

    def _made(self) -> PageBackend | None:
        if self._backend is None:
            handle = self._plugins.activation(self._row.plugin).handle
            made = self._plugins.call(self._row.plugin, self._row.declared.factory, handle)
            if isinstance(made, Failed) or not isinstance(made, PageBackend):
                why = made.reason if isinstance(made, Failed) else f"it returned {type(made).__name__}"
                self._plugins.activation(self._row.plugin).handle.log.warning(
                    "browser_page backend %s is not offered: %s", self.name, why)
                return None
            self._backend = made
        return self._backend

    def _stuck(self) -> Stuck:
        return self._plugins.activation(self._row.plugin).stuck

    def has_page(self) -> bool:
        backend = self._made()
        if backend is None:
            return False
        result = call(backend.has_page, self._session, deadline=HAS_PAGE_DEADLINE, stuck=self._stuck(),
                      name=f"{self._row.plugin}:{self.name}.has_page")
        return result is True

    def evaluate(self, expression: str, *, secret: bool) -> object:
        backend = self._made()
        if backend is None:
            raise RuntimeError(f"the {self.label} browser is not available")
        result = call(lambda: backend.evaluate(self._session, expression, secret=secret), deadline=EVALUATE_DEADLINE,
                      stuck=self._stuck(), name=f"{self._row.plugin}:{self.name}.evaluate")
        if isinstance(result, Failed):
            raise RuntimeError("" if secret else result.reason)
        return result


def plugin_pages(plugins: Plugins | None, session: SessionId) -> PluginPages:
    """The enabled plugins' page-holding browsers for the conversation *session*, as the tools layer's rows (none
    without plugins)."""
    if plugins is None:
        return PluginPages()
    rows, _clashes = backend_rows(plugins, FAMILY)
    return PluginPages(tuple(BoundPage(plugins, row, session) for row in rows))
