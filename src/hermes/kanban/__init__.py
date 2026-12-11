"""The kanban board's runtime: the dispatcher loop and the workers it starts.

A board is rows in `hermes.store` (its writes in `kanban_writes`, `kanban_claims`); this package runs them. Each tick
of `host.serve` ends dead and expired claims, lands waiting tasks and starts one worker process per ready task
(`python -m hermes.kanban.worker`), which holds the claim and runs the assignee's agent. It sits beside `hermes.cron`
for the same reason: the gateway hosts both loops (`hermes.gateway.kanban_host`), `hermes kanban daemon --force` runs
the same loop in the foreground and `hermes kanban dispatch` one pass of it. The verbs a person and an agent use on a
board are `hermes.services.kanban`'s and `hermes.tools.kanban`'s.
"""

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ = ["boards", "dispatcher", "host", "settings", "spawn", "worker", "workers", "workspaces"]
