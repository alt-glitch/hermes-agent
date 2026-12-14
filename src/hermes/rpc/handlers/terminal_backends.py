"""The terminal backend picker (`main`'s `GET /api/tools/terminal/backends` and `PUT /api/tools/terminal/backend`,
hermes_cli/web_routers/tools.py): every place the agent can run commands with a readiness probe, and the choice
written to `terminal.backend`. Choosing one that still needs setup is allowed, as the CLI allows it; the desktop
asks first."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

from hermes.core.platform import is_container, which
from hermes.core.profiles.ownership import marker
from hermes.plugins import Plugins, plugin_terminals
from hermes.rpc import methods as m
from hermes.rpc import terminal_types as tt
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Fail
from hermes.tools.exec import picker

if TYPE_CHECKING:
    from hermes.core.config.yaml import Document
    from hermes.core.home import Home
    from hermes.rpc.assembly import Services
    from hermes.rpc.server import Call, Handlers
    from hermes.tools.registry.types import PluginTerminals


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.TERMINAL_BACKENDS)(backends)
    handlers.add(m.TERMINAL_BACKEND_SELECT)(select)


def _local(home: Home) -> None:
    """A profile handed to another machine runs its commands there: this machine's probes and choice are not its."""
    if owner := marker(home):
        raise Fail("unsupported", owner.message())


def _terminal(tree: Mapping[str, object]) -> Mapping[str, object]:
    section = tree.get("terminal")
    return section if isinstance(section, Mapping) else {}


def _plugin_rows(home: Home, environ: Mapping[str, str]) -> PluginTerminals:
    plugins = Plugins.open(home, environ)
    try:
        return plugin_terminals(plugins)
    finally:
        plugins.close()


def backends(call: Call[Services], params: m.Empty) -> tt.TerminalBackends:
    home = call.services.home
    _local(home)
    environ = config_files.environ(home)
    terminal = _terminal(config_files.read(home).user)
    plugins = Plugins.open(home, environ)
    try:
        terminals = plugin_terminals(plugins)
        offered = picker.choices(terminals)
        chosen = picker.active(terminal, offered)
        host = picker.Host(environ=environ, which=which, container=is_container(),
                           docker_version=picker.docker_version, modal_login=picker.modal_login())
        rows = []
        for choice in offered:
            ready = picker.readiness(choice.name, terminal, host, terminals)
            rows.append(tt.TerminalBackend(name=choice.name, label=choice.label, description=choice.description,
                                           active=choice.name == chosen, status=ready.status, detail=ready.detail))
    finally:
        plugins.close()
    return tt.TerminalBackends(active=chosen, backends=tuple(rows))


def select(call: Call[Services], params: tt.SelectTerminalBackend) -> tt.TerminalBackendSelected:
    home = call.services.home
    _local(home)
    backend = params.backend.strip().lower()
    names = {choice.name for choice in picker.choices(_plugin_rows(home, config_files.environ(home)))}
    if backend not in names:
        raise Fail("invalid_params",
                   f"Unknown terminal backend: {params.backend!r}. Use one of: {', '.join(sorted(names))}",
                   path="$.backend")

    def change(doc: Document) -> None:
        if not isinstance(doc.data.get("terminal"), Mapping):
            doc.set(("terminal",), {})
        doc.set(("terminal", "backend"), backend)

    config_files.write(home, change)
    config_files.changed(call.services, "terminal.backend")
    return tt.TerminalBackendSelected(backend=backend)
