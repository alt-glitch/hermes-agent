"""Layer 4: the wire between the agent and its graphical clients (terminal UI, desktop, web).

`types` (ids and records on the wire), `events` (the pushed event union and its frame),
`methods` (the method table: the one source for handlers and the generated TypeScript),
`_codec` (JSON to frozen types, strict), `_tsgen` (renders `packages/wire`; run
`python -m hermes.rpc.gen --check`).
"""

__all__: list[str] = []
