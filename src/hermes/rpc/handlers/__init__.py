"""Handlers for the method table, one module per area. `table()` builds the full set:
`sessions` (stored sessions: list, search, read, rename, delete, branch, export), `turns` (send,
interrupt, unqueue, answer a prompt), `settings` (models, config, secrets),
`profiles` (profile lifecycle, identity, archives),
`capabilities` (skills, toolsets, memory, slash commands, path completion, attachments, voice),
`kanban` (task boards), `automation` (cron jobs and the gateway's status), `plugins` (`plugin.call`), `processes`
(a session's background processes: list, stop)."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services
    from hermes.rpc.server import Handlers

__all__ = ["table"]


def table() -> Handlers[Services]:
    from hermes.rpc.handlers import (
        automation,
        bots,
        capabilities,
        kanban,
        plugins,
        processes,
        profiles,
        projects,
        sessions,
        settings,
        turns,
    )
    from hermes.rpc.server import Handlers

    handlers: Handlers[Services] = Handlers()
    sessions.register(handlers)
    bots.register(handlers)
    turns.register(handlers)
    settings.register(handlers)
    profiles.register(handlers)
    projects.register(handlers)
    capabilities.register(handlers)
    automation.register(handlers)
    kanban.register(handlers)
    plugins.register(handlers)
    processes.register(handlers)
    return handlers

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += [
    "automation", "bots", "capabilities", "kanban", "plugins", "processes", "profiles", "projects", "sessions",
    "settings", "turns",
]
