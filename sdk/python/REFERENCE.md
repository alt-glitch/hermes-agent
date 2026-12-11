# Plugin API 1 reference

`plugin.toml` is TOML. Top-level keys (`events`) come before the first `[table]`. Unknown keys are errors.
Paths are relative to the plugin directory and may not leave it. `module:function` names code relative to the
plugin directory (`tools.music:play` is `tools/music.py`'s `play`).

## `[plugin]`

| Key | Type | |
|---|---|---|
| `id` | string, required | `[a-z0-9][a-z0-9_-]{0,63}`; the installed directory's name |
| `name`, `version` | string, required | shown to users |
| `api` | `1` or `"1.N"`, required | the plugin API version the plugin needs |
| `description`, `author`, `license`, `homepage` | string | |
| `tags` | list of strings | |
| `setup` | `module:function` | `setup(plugin)`, once per profile per process, before first use |
| `python` | list of exact pins | `"httpx==0.28.1"` (extras and markers allowed); the environment must satisfy them at enable |
| `secrets` | list of names or `{name, description, url, required}` | read with `plugin.secret(name)` |
| `skills` | path | a folder of skills (`<name>/SKILL.md`) |

`events = ["name", ...]` (top level): the events `plugin.emit` may send (`[a-z][a-z0-9_]*` dotted).

## `[settings.<key>]`

`type` (`string`, `integer`, `number`, `boolean`, `list`, `secret`), `default`, `label`, `description`,
`choices`, `env` (a variable used when the user set nothing). Stored in `config.yaml` at
`plugins.entries.<id>.settings.<key>`; a `secret` setting in `.env` (under `env`, else
`HERMES_PLUGIN_<ID>_<KEY>`).

## Contributions (arrays of tables)

| Table | Keys | Code |
|---|---|---|
| `[[tool]]` | `name` (`[A-Za-z0-9_-]{1,64}`), `description`, `parameters` (JSON Schema table with `type = "object"`, or a `.json` path), `handler`; `toolset` (default the plugin id), `emoji`, `available`, `parallel_safe`, `max_result_chars` | `handler(args, call: ToolCall)`; `available(plugin) -> bool` |
| `[[hook]]` | `event` (see Hooks), `handler` | `handler(event, plugin)` |
| `[[prompt]]` | `id`; exactly one of `text`, `handler` | `handler(facts: PromptFacts, plugin) -> str` |
| `[[command]]` | `name` (`[a-z0-9][a-z0-9_-]{0,31}`), `description`, `handler`; `args`, `aliases` | `handler(call: CommandCall) -> str` |
| `[[cli]]` | `name`, `help`, `handler`; `description`, `arguments` | `arguments(parser: argparse.ArgumentParser)`; `handler(args, ctx: CliContext) -> int` |
| `[[platform]]` | `name`, `label`, `factory`; `env` (variables that turn it on) | `factory(setup: PlatformSetup) -> Adapter` |
| `[[provider]]` | `id`, `label`, `wire` (`chat`, `anthropic`, `responses`), `base_url` (https, or http on this machine); `key_env`, `models`, `default_model` | none |
| `[[backend]]` | `family` (`web_search`, `image`, `speech`, `memory`), `name`, `label`, `factory` | `factory(plugin) -> object` |
| `[[mcp]]` | `name`; `command` + `args`, or `url`; `env` (secret names passed to it) | none |
| `[[rpc]]` | `method` (dotted lowercase), `handler` | `handler(params, call: RpcCall) -> JSON` |
| `[[env]]` | `names` (variables), `handler` | `handler(session_id, plugin) -> {name: str or None}` |
| `[[task]]` | `name`, `label`; `description` | `plugin.complete(name, ...)` |
| `[[page]]` | `surface` (`dashboard`, `desktop`), `entry` (an ES module), `label`; `icon` | |

Names of tools, commands, CLI commands and platforms may not be a built-in's or another plugin's: a clash is
not offered (and `hermes plugins doctor` says so).

## `hermes_plugin`

| Name | |
|---|---|
| `Plugin` | the handle: `id`, `version`, `root`, `profile`, `data_dir`, `settings`, `log`, `sessions`, `secret(name)`, `set_setting(key, value)`, `emit(session_id, event, payload) -> bool`, `complete(task, system, user, *, json, max_tokens, timeout) -> Completion`, `redact(text)`, `program(name) -> Path or None`, `on_close(fn)` |
| `ToolCall` | `name`, `plugin`, `session_id`, `call_id`, `cwd`, `platform`, `progress(text)` |
| `CommandCall` | `name`, `args`, `plugin`, `session_id`, `platform` |
| `RpcCall` | `method`, `plugin`, `session_id`, `client` |
| `CliContext` | `plugin`, `hermes` (argv that runs this Hermes for this profile), `environ`, `home` |
| `PromptFacts` | `session_id`, `platform`, `source`, `client`, `cwd`, `model` |
| `Sessions` | `get(id) -> SessionFacts`, `lineage(id)`, `delegator(id)`, `resolve(name_or_id)`, `latest(sources)` |
| `SessionFacts` | `id`, `source`, `title`, `cwd`, `parent`, `delegated`, `client`, `started_at` |
| `Completion` | `text`, `model`, `data` (the JSON object when `json=True` and the answer is one) |
| `PluginError`, `ToolError`, `RpcError`, `NoModel` | what handlers raise / what `complete` raises |
| `Manifest`, `load_manifest(dir)`, `parse_manifest(text)`, `ManifestError(problems)`, `Problem(where, message)` | the manifest, parsed |
| `API_VERSION`, `ApiVersion` | `ApiVersion(1, 0)`; `API_VERSION.loads(wanted)` |

## `hermes_plugin.hooks`

| Event | Class (fields) | Rule |
|---|---|---|
| `session.start` | `SessionStart(session_id, platform, model, cwd, parent_id)` | notify |
| `session.end` | `SessionEnd(session_id, reason)` | notify |
| `turn.start` | `TurnStart(session_id, turn, message, platform, sender)` | contribute: return text |
| `turn.end` | `TurnEnd(session_id, turn, reply, reason)` | notify |
| `model.request` | `ModelRequest(session_id, request_id, provider, model, purpose, messages, tools)` | notify |
| `model.response` | `ModelResponse(..., text, tool_calls, usage: Usage, duration_ms, error)` | notify |
| `tool.before` | `ToolBefore(session_id, call_id, name, args)` | gate: return `Block(reason)` or `Rewrite(args)` |
| `tool.after` | `ToolAfter(session_id, call_id, name, args, result, status, duration_ms)` | transform: return a string |
| `subagent.start` / `subagent.end` | `SubagentStart(session_id, child_id, goal)` / `SubagentEnd(session_id, child_id, outcome, summary)` | notify |
| `approval.request` / `approval.response` | `ApprovalRequest(session_id, request_id, command, description, keys)` / `ApprovalResponse(session_id, request_id, choice, decided_by)` | notify |

## `hermes_plugin.platform`

The gateway's adapter contract, shared by Hermes' own platforms: `Adapter` (protocol: `caps`, `connect() ->
Identity`, `listen(sink)`, `render(text)`, `send(out) -> SendResult`, `draft`, `edit`, `delete`, `typing`,
`react`, `fetch`, `resolve`, `register`, `close`), `Inbound`, `Outbound`, `ChatRef`, `ChatType`, `Sender`,
`MediaRef`, `MediaKind`, `ReplyTarget`, `Button`, `OutFile`, `SendResult`, `Outcome`, `Wait`, `AdapterCaps`,
`Length`, `Settle`, `Identity`, `Sink`, `Fatal`, `Command`, `PlatformSetup(name, plugin, token, api_key,
home_channel, extra, secrets)` with `env(name)`. The rules an adapter keeps are in the module's docstring.

## `hermes_plugin.testing`

`load(dir) -> LoadedPlugin` (`manifest`, `function(ref)`, `tool(name, args, plugin, **call)`, `command(...)`,
`rpc(...)`), `FakePlugin` (`for_manifest(manifest, data_dir, settings=...)`, records `emitted`), `FakeSessions`.

## Limits Hermes applies

Import and `setup`: `plugins.load_timeout_seconds` (10 s). Hooks, prompt handlers, slash commands and RPC
methods: `plugins.hook_callback_timeout` (30 s). `available` checks: 2 s. Session environment: 2 s. Tools and
CLI commands: no deadline. A plugin with 3 calls stuck past their deadline is not called again until Hermes
restarts. Prompt sections are cut at 20,000 characters.
