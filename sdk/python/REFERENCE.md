# Plugin API 1 reference (1.1)

Added in 1.1 (declare `api = "1.1"` to use them): `[[provider]] transport`, `sign_in`, `refresh` and their keys;
`[plugin] auth` with `plugin.auth_state`/`set_auth_state`; `hermes_plugin.provider`.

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
| `auth` (1.1) | list of names | sign-in state the plugin keeps in Hermes' credential store (`auth.json` `providers.<name>`); read and replace it with `plugin.auth_state(name)` / `plugin.set_auth_state(name, state)`; a name of Hermes' own providers is refused |
| `skills` | path | a folder of skills (`<name>/SKILL.md`) |

With `id = "trail"` and `skills = "skills"`, a skill named `map` in
`skills/map/SKILL.md` appears as `trail:map` while the plugin is enabled.
Use an ASCII skill name containing letters, digits, hyphens or underscores.
The catalog reads the manifest and skill files without importing plugin code.
The existing `map` skill in a user’s profile keeps its own name.

Plugin skills appear under `plugin` in the skill catalog. Call
`skill_view(name="trail:map")` to read the instructions, or add
`file_path="references/trail.md"` to read a supporting file in that skill’s
folder. Users can disable an individual skill without disabling the plugin.
Files stay in the plugin package and are read-only in the skills editor.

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
| `[[provider]]` | `id`, `label`; either `wire` (`chat`, `anthropic`, `responses`) + `base_url` (https, or http on this machine) + `key_env`, or (1.1) `transport`; `models`, `default_model`, `aux_model`, `context_window`; (1.1) `env` (variables a program the transport starts may see), `sign_in`, `refresh`. A provider-only plugin is on while installed. | `transport(call: ProviderCall) -> Iterable[chat.completion.chunk dict]`; `sign_in(ui: SignIn) -> Credential`; `refresh(credential, plugin) -> Credential` |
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
| `CliContext` | `plugin`, `hermes` (argv that runs this Hermes for this profile), `environ`, `home`, `new_worktree(cwd) -> Path` when the launcher supports isolated checkouts |
| `PromptFacts` | `session_id`, `platform`, `source`, `client`, `cwd`, `model` |
| `Sessions` | `get(id) -> SessionFacts`, `lineage(id)`, `delegator(id)`, `resolve(name_or_id)`, `latest(sources, *, workspace=None)` to restrict a search to one Git checkout or folder |
| `SessionFacts` | `id`, `source`, `title`, `cwd`, `parent`, `delegated`, `client`, `started_at` |
| `Completion` | `text`, `model`, `data` (the JSON object when `json=True` and the answer is one) |
| `PluginError`, `ToolError`, `RpcError`, `NoModel` | what handlers raise / what `complete` raises |
| `Manifest`, `load_manifest(dir)`, `parse_manifest(text)`, `ManifestError(problems)`, `Problem(where, message)` | the manifest, parsed |
| `API_VERSION`, `ApiVersion` | `ApiVersion(1, 1)`; `API_VERSION.loads(wanted)` |

## `hermes_plugin.provider` (1.1)

| Name | |
|---|---|
| `ProviderCall` | `provider`, `model`, `messages`, `tools` (chat-completions shape; assistant rows carry the `reasoning_details` your earlier replies streamed), `plugin`, `session_id`, `purpose` (`main`, `auxiliary`), `task`, `max_tokens`, `temperature`, `reasoning` (`Reasoning(enabled, effort)` or None), `response_format`, `cache_ttl`, `timeout` (read timeout, s), `credential` (the stored `Credential` the request uses, or None), `environ` (for programs you start), `cancelled()` |
| `ProviderError(message, *, reason, retryable, fallback, status, retry_after)` | a failure in Hermes' words (`REASONS`); `fallback=False` keeps Hermes from trying the user's next provider |
| `Credential(kind, secret, label, expires_at, extra)` | a stored sign-in; Hermes keeps it as a pool row of the provider, refreshes it with your `refresh` once (under the store's lock) within 120 s of `expires_at` |
| `SignIn` | `show(text)`, `open(url)`, `ask(prompt, *, secret=False)`: what a sign-in may do with the person |

Hermes folds the chunks as it folds any chat-completions stream. A transport that raises, yields something
other than a dict, sends nothing for `timeout` seconds or cannot be imported ends that one request with a
classified error; an interrupt sets `cancelled()` and the request stops at once.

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
