"""Layer 4: the wire between the agent and its graphical clients (terminal UI, desktop, web).

`types` (ids and records on the wire), `events` (the pushed event union and its frame),
`methods` (the method table: the one source for handlers and the generated TypeScript),
`commands` (the `hermes gateway ensure` / `attach` handlers the cli table names),
`_codec` (JSON to frozen types, strict), `_tsgen` (renders `packages/wire`; run
`python -m hermes.rpc._tsgen --check`), `_live` (busy claims, inboxes, prompts), `_busy` (the
per-session lease across processes), `_agent` (turns on `hermes.agent.Session`).
"""

__all__: list[str] = []
