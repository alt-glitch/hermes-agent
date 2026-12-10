"""Layer 4: the wire between the agent and its graphical clients (terminal UI, desktop, web).

`types` (ids and records on the wire), `events` (the pushed event union and its frame),
`methods` (the method table: the one source for handlers and the generated TypeScript),
`_codec` (JSON to frozen types, strict), `_tsgen` (renders `packages/wire`; run
`python -m hermes.rpc.gen --check`).

For the `hermes` command: `ensure_server(home)` starts the profile's WebSocket server unless one
runs and says where (`_daemon`); `claim_stdout()` keeps fd 1 for protocol frames (`_stdio`).
"""

from hermes.rpc._daemon import ensure as ensure_server
from hermes.rpc._stdio import claim_stdout

__all__ = ["claim_stdout", "ensure_server"]
