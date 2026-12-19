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
        artifacts,
        automation,
        bots,
        capabilities,
        display,
        foreign,
        groups,
        kanban,
        links,
        local_models,
        messaging,
        pets,
        plugins,
        processes,
        profiles,
        projects,
        sessions,
        settings,
        shared_metrics,
        starmap,
        terminal,
        turns,
        webhooks,
        workspace,
    )
    from hermes.rpc.server import Handlers

    handlers: Handlers[Services] = Handlers()
    artifacts.register(handlers)
    links.register(handlers)
    sessions.register(handlers)
    foreign.register(handlers)
    bots.register(handlers)
    display.register(handlers)
    groups.register(handlers)
    turns.register(handlers)
    settings.register(handlers)
    shared_metrics.register(handlers)
    terminal.register(handlers)
    profiles.register(handlers)
    projects.register(handlers)
    workspace.register(handlers)
    capabilities.register(handlers)
    automation.register(handlers)
    kanban.register(handlers)
    messaging.register(handlers)
    webhooks.register(handlers)
    pets.register(handlers)
    plugins.register(handlers)
    local_models.register(handlers)
    starmap.register(handlers)
    processes.register(handlers)
    return handlers

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += [
    "artifacts",
    "automation",
    "bots",
    "capabilities",
    "groups",
    "kanban",
    "messaging",
    "plugins",
    "processes",
    "profiles",
    "projects",
    "records",
    "sessions",
    "settings",
    "shared_metrics",
    "slash",
    "turns",
]
