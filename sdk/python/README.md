# Writing a Hermes plugin

A plugin adds things to Hermes: tools the model can call, slash commands, `hermes <name>` commands, chat
platforms, model providers, prompt text, code that runs at moments of a session (hooks), RPC methods for a
frontend, pages for the dashboard or the desktop app, MCP servers and skills. This package, `hermes-plugin-sdk`
(imported as `hermes_plugin`), is the only part of Hermes a plugin imports. `REFERENCE.md` lists every key and
name; `PORTING.md` maps the old plugin contract to this one.

## The smallest plugin

```
hello/
├── plugin.toml
└── hello.py
```

```toml
# plugin.toml
[plugin]
id = "hello"
name = "Hello"
version = "0.1.0"
api = 1
description = "Greets people by name."

[[tool]]
name = "greet"
description = "Greet someone by name."
handler = "hello:greet"

[tool.parameters]
type = "object"
required = ["name"]
properties.name = { type = "string", description = "Who to greet" }
```

```python
# hello.py
from hermes_plugin import ToolCall


def greet(args: dict, call: ToolCall) -> str:
    return f"Hello, {args['name']}!"
```

```sh
hermes plugins validate ./hello     # the manifest and the files it names, without running anything
hermes plugins install ./hello      # copies it into the profile, shows what it adds, asks
hermes plugins enable hello         # plugins are off until enabled
hermes plugins doctor hello         # imports it and checks every function it names
```

New chats now offer `greet` to the model (plugin tools are listed in `tool_search`'s catalog and the model calls
them by name, as with MCP tools, so the prompt stays small and cache-stable).

## How it fits together

- **Everything Hermes must know before running your code is in `plugin.toml`**: who the plugin is, the API
  version it targets (`api`), what it contributes (tool schemas, command names, platform names, prompt text)
  and what it needs (settings, secrets, Python packages). Hermes lists, validates and describes a plugin, and
  builds a conversation's tool list, without importing it.
- **Code is named by `module:function`**, relative to the plugin directory (`hello:greet` is `hello.py`'s
  `greet`; `tools.music:play` is `tools/music.py`). Hermes imports your plugin the first time one of those
  functions is needed, as a package of its own, so your modules import each other relatively (`from . import
  client`).
- **Every function is handed what it needs**: a tool gets `(args, call)` where `call.plugin` is your plugin's
  handle; a hook gets `(event, plugin)`; a command gets `call`; a CLI command `(args, ctx)`. Never read Hermes'
  files or import its modules: if you need something the handle does not offer, ask for it.

## What a plugin can contribute

| Kind | In `plugin.toml` | Your function |
|---|---|---|
| Tool | `[[tool]]` name, description, parameters (a table, or `"schemas/x.json"`), handler | `handler(args, call: ToolCall) -> str \| dict \| list`; raise `ToolError("why")` |
| Slash command | `[[command]]` name, description, args, aliases, handler | `handler(call: CommandCall) -> str` (`call.args` is the text after the name) |
| CLI command | `[[cli]]` name, help, arguments, handler | `arguments(parser)`; `handler(args, ctx: CliContext) -> int` |
| Prompt section | `[[prompt]]` id, text or handler | `handler(facts: PromptFacts, plugin) -> str` |
| Hook | `[[hook]]` event, handler | `handler(event, plugin) -> answer` (see Hooks) |
| Chat platform | `[[platform]]` name, label, env, factory | `factory(setup: PlatformSetup) -> Adapter` (`hermes_plugin.platform`) |
| Model provider | `[[provider]]` id, label, wire, base_url, key_env, models | none: an endpoint on one of Hermes' wires |
| RPC method | `[[rpc]]` method, handler; `events = [...]` | `handler(params, call: RpcCall) -> JSON`; `plugin.emit(session, event, payload)` |
| Session environment | `[[env]]` names, handler | `handler(session_id, plugin) -> {name: value or None}` |
| Side-task model | `[[task]]` name, label | call `plugin.complete(task, system, user, json=True)` |
| MCP server | `[[mcp]]` name, command + args, or url | none |
| Page | `[[page]]` surface, entry, label | an ES module the app loads |
| Skills | `[plugin] skills = "skills/"` | `SKILL.md` folders |
| Setup | `[plugin] setup = "mod:setup"` | `setup(plugin)`, once per profile per process; `plugin.on_close(fn)` |

## Your plugin's handle

`plugin.id`, `plugin.version`, `plugin.root` (your directory: read, never write), `plugin.profile`,
`plugin.data_dir` (`<profile>/plugin-data/<id>/`, kept across updates), `plugin.settings` (your declared settings
as the user set them), `plugin.secret(name)` (only names you declared), `plugin.log`, `plugin.sessions`
(read-only session facts: `get`, `lineage`, `delegator`, `resolve`, `latest`), `plugin.emit(...)`,
`plugin.complete(...)`, `plugin.redact(text)`, `plugin.program("node")` (a program Hermes provisions),
`plugin.on_close(fn)`.

## Settings and secrets

```toml
[plugin]
secrets = ["SPOTIFY_TOKEN"]          # read with plugin.secret("SPOTIFY_TOKEN"), stored in the profile's .env

[settings.client_id]
type = "string"                      # string, integer, number, boolean, list, secret
default = ""
env = "HERMES_SPOTIFY_CLIENT_ID"     # used when the user set nothing
description = "Client ID of your Spotify developer app"
```

Users see and change them with `hermes plugins config <id>`; they live in `config.yaml` under
`plugins.entries.<id>.settings` (a `secret` setting lives in `.env`).

## Hooks

| Event | Rule | What an answer does |
|---|---|---|
| `session.start`, `session.end`, `turn.end`, `model.request`, `model.response`, `subagent.start`, `subagent.end`, `approval.request`, `approval.response`, `question.open`, `question.close` (1.6) | notify | nothing; run on a background worker so a slow hook never holds up a turn |
| `turn.start` | contribute | text you return is added as context to the model's copy of the user's message |
| `tool.before` | gate | `Block(reason)` stops the call; `Rewrite(args)` changes its arguments; a hook that fails blocks |
| `tool.after` | transform | a string you return replaces the result the model sees |

The event classes are in `hermes_plugin.hooks`. Each hook runs under a deadline (`plugins.hook_callback_timeout`,
30 s).

## When something goes wrong

Hermes calls your code through one boundary: an exception, `SystemExit` or an overrun deadline fails that call
only (a tool answers the model with the error; a hook is logged once; `tool.before` blocks). An import or
`setup` that fails or takes longer than `plugins.load_timeout_seconds` (10 s) marks the plugin failed for that
process, and `hermes plugins doctor <id>` says where. Start background work in `setup` or on first use, never
at import, and close it in `on_close`.

## Testing

```python
from hermes_plugin.testing import FakePlugin, load

plugin = load("path/to/hello")
handle = FakePlugin.for_manifest(plugin.manifest, tmp_path)
assert plugin.tool("greet", {"name": "Ada"}, handle) == "Hello, Ada!"
```

## Versions and trust

`api = 1` targets plugin API 1.0; write `api = "1.2"` once you use something added in 1.2. Within API 1
nothing is removed, so a plugin written today keeps loading; Hermes refuses a plugin that needs a newer API
with a message saying to update Hermes. Plugins run inside Hermes with the user's permissions: the manifest
tells the user what the plugin adds and asks for before they install it, and that is a consent, not a sandbox.
A plugin cannot replace a built-in tool, platform or command, and only loads when the user enabled it.
