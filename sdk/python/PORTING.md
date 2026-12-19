# Porting a plugin from the old contract to plugin API 1

The old contract was `plugin.yaml` plus a `register(ctx)` function that called `ctx.register_*` and, in 24 of
the 28 official plugins, imported Hermes' own modules (`hermes_cli`, `agent`, `gateway`, `tools`,
`hermes_state`, ...). Under API 1 a plugin is `plugin.toml` plus functions it names, and it imports only
`hermes_plugin`. Four plugins are ported in the Hermes repository as worked examples, each with a
`PORTING.md` of its own: `plugins/hermes-tern` (CLI command, tools, RPC methods and events, prompt sections,
session environment, side-task model), `plugins/homeassistant` (a chat platform and tools),
`plugins/spotify` (tools, a CLI command with a browser login, a slash command), and
`plugins/claude-subscription-directsdk-experimental` (a model provider and authentication). Three more show smaller shapes: `plugins/byterover` (a memory backend standing in for the catalog plugin a profile already has), `plugins/bundled/security-guidance` (two hooks and pattern data) and `plugins/bundled/disk-cleanup` (hooks, a slash command and `plugin.home`). `hermes plugins doctor <folder>` lists, for a plugin written for the previous API, what each of its registrations, hooks and imports becomes.

## Recognizing an existing installation

Run `hermes plugins list` in the profile that owns the plugin. A shipped port with the same id
can serve the existing profile without changing its old plugin folder. If no port exists, Hermes
lists the previous API plugin as incompatible and leaves its Python code unloaded. Use a separate
directory for the port while testing. A distinct disposable profile lets you confirm activation
without replacing the original installation.

```sh
hermes profile create port-test
hermes -p port-test plugins validate ./my-plugin
hermes -p port-test plugins install ./my-plugin --enable
hermes -p port-test plugins doctor my-plugin --ci
```

## Steps

1. Write `plugin.toml`: `[plugin]` with `id` (the directory name), `name`, `version`, `api = 1`.
2. For each `ctx.register_*` call, add the declaration from the table below; move JSON schemas into the
   manifest (or `schemas/<tool>.json`, named by `parameters = "schemas/<tool>.json"`).
3. Change each function to the new signature (it is handed the plugin's handle); replace every import of a
   Hermes module with the handle's member in the second table.
4. Delete `register(ctx)` and `__init__.py`'s side effects (keep `__init__.py` empty or remove it).
5. `hermes plugins validate <dir>`, `hermes plugins install <dir> --enable`, `hermes plugins doctor <id>`.
6. Test with `hermes_plugin.testing` (no Hermes needed) and with the real `hermes` against a stand-in.

## Manifest keys

| `plugin.yaml` | `plugin.toml` |
|---|---|
| `name`, `version`, `description`, `author`, `license`, `homepage`, `tags` | `[plugin]` `id`, `version`, `description`, `author`, `license`, `homepage`, `tags` (`label` -> `name`) |
| `manifest_version`, `api_version`, `requires_hermes`, `kind` | `api = 1` (no kinds: what a plugin is follows from what it declares) |
| `provides_tools`, `provides_hooks`, `hooks` | `[[tool]]`, `[[hook]]` (the declaration is the contribution, not a list beside it) |
| `requires_env` (secret) | `[plugin] secrets = [...]` |
| `optional_env`, `config_schema` | `[settings.<key>]` with `type`, `default`, `label`, `description`, `choices`, `env` |
| `python_dependencies`, pyproject `dependencies` | `[plugin] python = ["pkg==1.2.3"]` (exact pins; checked at enable) |
| `capabilities` | gone: what the manifest declares is what the user is shown and agrees to |
| `requires_plugins`, `emits`, `listens` | gone (no inter-plugin bus in API 1) |
| `config_keys`, `requires_auth`, `oauth`, `update_url`, `provides_locales` | gone |
| `dashboard/manifest.json` | `[[page]] surface = "dashboard"`, `entry`, `label`, `icon`; its `plugin_api.py` routes become `[[rpc]]` methods |
| `desktop/plugin.js` | `[[page]] surface = "desktop"` |
| `plugin.json` + `mcp.json` (portable packages) | `[[mcp]]` name, command + args or url, env |

## Registrations

| Old `ctx` call | API 1 |
|---|---|
| `register_tool(name, toolset, schema, handler, check_fn, ...)` | `[[tool]]` name, description, parameters, toolset, `handler(args, call: ToolCall)`, `available(plugin)`; return a dict or string, raise `ToolError` |
| `register_hook(name, fn)` | `[[hook]] event = ...` (table below), `handler(event, plugin)` |
| `register_command(name, handler, description, args_hint)` | `[[command]]` name, description, args, aliases, `handler(call: CommandCall) -> str` |
| `register_cli_command(name, help, setup_fn, handler_fn)` | `[[cli]]` name, help, `arguments(parser)`, `handler(args, ctx: CliContext) -> int` |
| `register_system_prompt_section(id, content)` | `[[prompt]]` id, `text` or `handler(facts: PromptFacts, plugin)` |
| `register_platform(name, label, adapter_factory, check_fn, ...)` | `[[platform]]` name, label, env, `factory(setup: PlatformSetup) -> Adapter`; implement `hermes_plugin.platform.Adapter` instead of subclassing `BasePlatformAdapter` |
| `providers.register_provider(ProviderProfile)` at import | `[[provider]]` id, label, wire, base_url, key_env, models (endpoints on Hermes' wires) |
| `register_rpc(method, fn)`, `emit_to_session(...)` | `[[rpc]]` method, `handler(params, call: RpcCall)`; `events = [...]` and `plugin.emit(session, event, payload)` |
| `register_session_env(names, resolver)` | `[[env]]` names, `handler(session_id, plugin)` |
| `register_auxiliary_task(key, ...)`, `ctx.llm` | `[[task]]` name, label; `plugin.complete(task, system, user, json=...)` |
| `register_skill(...)` | `[plugin] skills = "skills/"` |
| `get_config` / `set_config` | `plugin.settings[key]` / `plugin.set_setting(key, value)` |
| `state`, `plugins.plugin_storage.plugin_data_dir` | `plugin.data_dir`: `plugin-data/<id>/`, or the folder `main` used for the same id (`plugin-data/agent-plugin-<slug>-<digest>/`) when only that one exists, opened in place |
| `on_unload(fn)`, `spawn_task(...)` | `plugin.on_close(fn)`; start work in `[plugin] setup` or on first use |
| `profile_name` | `plugin.profile` |
| `redact_text(text)` | `plugin.redact(text)` |
| `inject_message`, `post_message`, `post_card`, `fork_session`, `side_question` | not in API 1 |
| `register_memory_provider(provider)` | Declare a [memory backend](REFERENCE.md#hermes_pluginmemory). Replace the old base import with `from hermes_plugin.memory import MemoryProvider, registered`. The factory can return `registered(register)` when the old callback only registered the provider. `get_tool_schemas` remains supported. |
| `register_delegation_provider(provider)` | (1.6) `[[backend]] family = "delegation"`: `factory(plugin) -> hermes_plugin.delegation.DelegationBackend` (`route_task` returns a `Route`, raises `RouteRefused`); `summary`, `route_keys` in the manifest. `ctx.delegation_backends` is `plugin.backends`; `ctx.ask_choice` is `CommandCall.ask_choice`. Worked example: `plugins/advanced-delegation` |
| `ctx.register_terminal_environment_provider(...)` (`create_environment`, `is_available`, `doctor_checks`, `setup_instructions`) | `[[backend]] family = "terminal"` (1.6): `factory(setup, plugin) -> Backend` on `setup.host_shell(wrap)`, `check`, `doctor`, `setup` |
| `register_*_provider` for image, video, web search, browser, TTS, transcription, secret source, login, dashboard auth; `register_context_engine`, `register_middleware`, `register_approval_transport`, `register_idle_task`, `emit`/`subscribe` | not in API 1 (`[[backend]]` names web_search, image and speech families, bound as their owners open them) |

## Hooks

| Old hook | API 1 event |
|---|---|
| `on_session_start` | `session.start` |
| `on_session_finalize`, `on_session_reset` | `session.end` (`reason`: closed, reset, deleted, expired) |
| `on_session_end` (`main` fired it at the end of every turn, not of the session) | `turn.end` |
| `pre_llm_call` (context) | `turn.start` (returned text is added to the model's copy of the message) |
| `post_llm_call` | `turn.end` |
| `pre_api_request`, `pre_auxiliary_call` | `model.request` (`purpose` says main or the side task) |
| `post_api_request`, `api_request_error`, `post_auxiliary_call` | `model.response` (`error` set when it failed) |
| `pre_tool_call` | `tool.before`: return `Block(reason)` or `Rewrite(args)`; one failing hook blocks |
| `post_tool_call`, `transform_tool_result` | `tool.after`: return a string to replace the result |
| `subagent_start`, `subagent_stop` | `subagent.start`, `subagent.end` |
| `pre_approval_request`, `post_approval_response` | `approval.request`, `approval.response` |
| `on_human_input_request`, `on_session_prompt` / `on_human_input_resolved`, `on_session_prompt_settled` | (1.6) `question.open` / `question.close`: every wait on a person (approval, clarify, secret) on any surface |
| `on_stream_start` | (1.6) `stream.start` |
| `on_tool_start` | (1.6) `tool.start` (observes; `tool.before` gates) |
| the other 26 (`on_stream_delta`, `on_stream_end`, `pre_gateway_dispatch`, `transform_llm_output`, kanban, ...) | not in API 1 |

## Imports of Hermes internals

| Old import (what it was for) | API 1 |
|---|---|
| `hermes_constants.get_hermes_home` and friends (paths, profile) | `plugin.data_dir`, `plugin.profile`, `plugin.home` (1.4), `ctx.home` (CLI) |
| `hermes_cli.config.load_config`, `cfg_get` (read your settings) | `plugin.settings` |
| `hermes_cli.config.save_*` (write settings) | `plugin.set_setting`; nothing writes other parts of Hermes' config |
| `agent.secret_scope.get_secret` | `plugin.secret(name)` (declared names only) |
| `hermes_state.SessionDB` (rows, lineage, resolve) | `plugin.sessions.get/lineage/delegator/resolve/latest` |
| `tools.registry.tool_error` / `tool_result` | raise `ToolError` / return a dict |
| `agent.redact` | `plugin.redact` |
| `agent.auxiliary_client`, `ctx.llm` | `plugin.complete` |
| `pm.ensure`, `pm.uv_launcher` | `plugin.program("node" \| "uv")` |
| `ctx.turn_client()`, `ctx.active_clients()` / `ctx.session_viewers()`, `ctx.turn_origin()` (who sent the turn, who sits at a client, what Hermes started it for) | (1.6) `TurnEnd.client`, `TurnEnd.present` (`Client(kind, idle_seconds, can_alert)` per connected client; None where Hermes cannot tell), `TurnEnd.origin`; read them in your `turn.end` handler. Per-session viewers are not offered: `present` lists every connection |
| `cron.plugin_api.ensure_named_job`, `agent_scheduling_allowed` | (1.6) `plugin.cron.ensure(name, ...)`, `plugin.cron.scheduling_allowed()` (the plugin's own profile; no `home=`) |
| `hermes_cli.chat_launch.hermes_command` | `ctx.hermes` |
| `gateway.platforms.base.BasePlatformAdapter`, `gateway.platforms.event`, `gateway.config` | `hermes_plugin.platform` (`Adapter`, `Inbound`, `Outbound`, `SendResult`, `AdapterCaps`, `PlatformSetup`) |
| `hermes_cli.auth` token stores, credential pool | keep your own tokens in `plugin.data_dir` (0600); never Hermes' `auth.json` |
| `hasattr(ctx, ...)`, `dataclasses.fields(PlatformEntry)`, "does core still ship me?" probes | `api = "1.N"`: Hermes says plainly when it is too old |

## What does not port yet

Sending to a chat or session later (5 official plugins), reading transcripts (3),
model providers with their own transport and OAuth (2), creating cron jobs (2), writing Hermes' config,
memories, skills or `.env` (agent-importers). Each is a candidate for a later minor version of the API.
