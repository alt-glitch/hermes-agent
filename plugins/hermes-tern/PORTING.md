# hermes-tern: what changed from the old plugin contract

The old plugin was a `register(ctx)` function plus imports of Hermes internals (`hermes_state`,
`hermes_cli.*`, `agent.*`, `tools.registry`, `plugins.plugin_storage`, `pm`). Under plugin API 1 everything
Hermes must know is declared in `plugin.toml`, the code imports only `hermes_plugin`, and each function is
handed the plugin's handle (`plugin`, or `call.plugin` / `ctx.plugin`).

## Manifest

| Old `plugin.yaml` | New `plugin.toml` |
|---|---|
| `name`, `label`, `version`, `description`, `author`, `license`, `homepage`, `tags` | `[plugin]` `id`, `name`, `version`, ... |
| `manifest_version: 2`, `requires_hermes: ">=0.23.0"`, `kind: standalone` | `api = 1` (the plugin API version; no kinds) |
| `provides_tools: [...]` | one `[[tool]]` per tool, with its description and schema (`schemas/*.json`) |
| `config_schema.enterprise_hosts` | `[settings.enterprise_hosts]` (same config path, so a user's value is kept) |

## Registrations

| Old | New |
|---|---|
| `ctx.register_cli_command("tern", setup_fn=..., handler_fn=...)` | `[[cli]] name = "tern"`, `arguments = "launch.launcher:arguments"`, `handler = "launch.launcher:run"`; `run(args, ctx)` returns the exit code instead of calling `sys.exit` |
| `ctx.register_tool(name, toolset, schema, handler)` x4 | `[[tool]]` x4; handlers are `(args, call: ToolCall)`, return a dict, raise `ToolError` |
| `ctx.register_system_prompt_section(id, text_or_fn)` x2 | `[[prompt]]` x2; handlers are `(facts: PromptFacts, plugin)` |
| `ctx.register_session_env(names, resolver)` | `[[env]] names = [...]`; `pane_env(session_id, plugin)` |
| `ctx.register_rpc(method, fn)` x6 | `[[rpc]]` x6; handlers are `(params, call: RpcCall)`, the session is `call.session_id`, bad input raises `RpcError` |
| `ctx.emit_to_session(session, event, payload)` | `plugin.emit(session, event, payload)`; events are declared in `events = [...]` |
| `ctx.register_auxiliary_task("tern_charts", ...)` + `ctx.llm.complete_structured(...)` | `[[task]] name = "tern_charts"` + `plugin.complete("tern_charts", system, user, json=True)`; "no model configured" is `NoModel` instead of a class-name match on `AuxiliaryClientUnavailable` |
| `ctx.get_config("enterprise_hosts")` | `plugin.settings["enterprise_hosts"]` |

## Internal imports

| Old import | New |
|---|---|
| `hermes_state.SessionDB` (row, lineage, compression tip, delegator, resolve, search) | `plugin.sessions.get/lineage/delegator/resolve/latest` |
| `plugins.plugin_storage.plugin_data_dir` | `plugin.data_dir` (the same folder, `plugin-data/hermes-tern/`, so links and pane files survive) |
| `tools.registry.tool_error/tool_result` | raise `ToolError(message)` / return a dict |
| `agent.redact.redact_sensitive_text` | `plugin.redact(text)` |
| `agent.runtime_cwd.resolve_agent_cwd` | `call.cwd` |
| `pm.ensure("node")`, `pm.uv_launcher("uv")` | `plugin.program("node")`, `plugin.program("uv")` |
| `hermes_cli.chat_launch.hermes_command` | `ctx.hermes` |
| `hermes_constants.get_hermes_home` | `ctx.home` |
| `hermes_cli.config.load_config` (is the terminal local?) | dropped: a new session starts in the launch folder |

## Launch behavior

- `-w` uses the launch context's `new_worktree` callback and retains the checkout so the gateway can
  finish work after a pane closes and the session can resume in its original folder.
- The "resume with" exit summary: replaced by one line, `Resume this session with: hermes tern -r <id>`.
- `hermes_cli.gateway_chat.shell_client_env`: no longer needed by the launch spec.

## The frontend

The Node entry in `frontend/dist/` is built from `apps/tern`, using the Tern Surface Protocol SDK.
The composer is adapted from upstream hermes-tern commit `36190fd`. The frontend and the terminal UI
share the transcript model and prompt history through `@hermes/terminal-model`.

The frontend obtains a single-use ticket with `hermes gateway attach --json --start` and follows
the session with `@hermes/wire`. Viewer registration and pull request links use `plugin.call`
and `plugin.event`. Each pane keeps a recovery record until the user quits. Reconnection uses
the wire client's replay cursor and renews the viewer registration. A send interrupted
before its receipt retries the same request id and payload so an admitted message stays unique.

Job charts retain the `charts.author` request and `charts.authored` event. This frontend
uses an opaque per-request identifier in `job` so two viewers can chart the same process
independently. It sends the gateway’s redacted output tail when requested, or automatically
with the existing `jobCharts: true` preference. The pane accepts a literal marker and numeric
column for one measurement. It has no model-supplied regular expressions or file readers.
