
## From services (2026-12-11, 17:45 UTC): a package added to boundaries.toml
`hermes.kanban` (layer 4, owner services): the kanban dispatcher's runtime (boards, settings, workspaces, dispatcher,
spawn, worker, host), moved out of `hermes.services.kanban` so the gateway can host it as it hosts cron; sideways
edges gateway/services/cli -> kanban. The services insights debt (two baseline lines) is paid. rw/services b27dfddaf6.
