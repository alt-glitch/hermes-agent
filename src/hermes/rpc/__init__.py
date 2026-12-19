"""Layer 4: the wire between the agent and its graphical clients (terminal UI, desktop, web).

`types` (ids and records on the wire), `events` (the pushed event union and its frame),
`methods` (the method table: the one source for handlers and the generated TypeScript),
`commands` (the `hermes gateway ensure` / `attach` handlers the cli table names),
`transport.codec` (JSON to frozen types, strict), `typescript` (renders `packages/wire`; run
`python -m hermes.rpc.typescript --check`), `live.sessions` (busy claims, inboxes, prompts), `live.busy` (the
per-session lease across processes), `live.engine` (turns on `hermes.agent.Session`).

For the `hermes` command: `ensure_server(home)` starts the profile's WebSocket server unless one
runs and says where (`transport.daemon`); `claim_stdout()` keeps fd 1 for protocol frames (`transport.stdio`).
"""

from hermes.rpc.transport.daemon import ensure as ensure_server
from hermes.rpc.transport.stdio import claim_stdout

__all__ = ["claim_stdout", "ensure_server"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["acp", "bot_types", "commands", "cron_types", "events", "group_types", "handlers", "host", "maintenance",
            "messaging", "methods", "server", "types"]
