# Intended differences from main

`contracts/` holds what the original code on `main` does, captured by running it, and
it is never edited. When the rewrite differs from `main` on purpose, the file the
rewrite should produce goes here under the same relative path, and this page says why.
The contract check compares against the file here when one exists, and counts how many
files it did that for.

| File | Difference | Why |
|---|---|---|
| `db/state.db.sql` | Schema version 36: two lineage columns on `sessions`, two indexes, ten triggers that keep them current. | Listing sessions ran a recursive query over every session (3.94 ms for 20 of 2,000). With the lineage kept on write it is one indexed read (0.89 ms). A version 35 database is migrated on open. |
| `home/layout.txt` | No gateway daemon files after a one-shot `hermes -z`. | `main` starts a background gateway for a one-shot and spends about 7 of its 9 seconds doing it. Nothing the user sees from a one-shot depends on that gateway. |
| `fixtures/provider_wire_snapshot.json` (`azure-foundry`, `bedrock`, `commandcode-anthropic`, `opencode-zen`), `fixtures/provider_wire_snapshot_variants.json` (`variant:openrouter-gpt-5.5-max-tokens`) | These five cells hold the request `main` sends on its user path, not the one its snapshot test records. | `main`'s snapshot test builds `AIAgent(provider, model, base_url)` without `api_mode`, so the agent picks a wire by its own ladder. `hermes chat`, the gateway and the TUI pass the wire `resolve_runtime_provider` returns (`hermes_cli/cli_agent_setup_mixin.py:705`, `tui_gateway/agent_factory.py:694`, `gateway/run.py:2175`), and for these cells it differs: Azure gpt-5.5 and Ramp-style GPT-5 go to Responses, Bedrock Claude and CommandCode Anthropic and Zen Claude to Messages, OpenRouter gpt-5.5 stays on chat completions. Captured by running `main`'s own snapshot helpers with that `api_mode` (`_refs/tmp/model/scripts/intended_cells.py`). |
