# Porting Home Assistant from the old plugin contract to plugin API 1

The old plugin was `plugin.yaml` + `register(ctx)` + imports of Hermes internals. The new one is
`plugin.toml` (everything Hermes must know before running code) + plain functions that import only
`hermes_plugin`. Follow the same steps for your plugin.

## Manifest: `plugin.yaml` -> `plugin.toml`

| Old | New |
|---|---|
| `name`, `label`, `version`, `author`, `homepage`, `description` | `[plugin] id`, `name`, `version`, `author`, `homepage`, `description` |
| `requires_hermes: ">=0.21.5"` | `api = 1` (the plugin API version, not Hermes' version) |
| `kind: platform` | nothing: what a plugin is follows from what it declares |
| `provides_tools: [...]` | one `[[tool]]` per tool, with its description and JSON Schema (moved out of Python, unchanged) |
| `requires_env: HASS_TOKEN` | `[plugin] secrets = [{ name = "HASS_TOKEN", ... }]`; `[[platform]] env = ["HASS_TOKEN"]` |
| `optional_env: HASS_URL`, `HASS_ENTITY_*`, `HASS_MAX_ENTITIES` | `[settings.<key>]` with `env = "HASS_..."`: the variable is read when the user set nothing |
| `platforms.homeassistant.extra.*` read by hand | still read from the platform block; also `[settings.*]` of the same name |
| `pyproject.toml` deps (aiohttp, tzdata) | `[plugin] python = ["websockets==15.0.1"]` (exact pins the host checks); REST is `urllib` |

## Code: each `ctx.register_*` / internal import -> what replaced it

| Old | New |
|---|---|
| `register(ctx)` doing the wiring at import | nothing to call: `plugin.toml` names `module:function`, imported on first use |
| `ctx.register_tool(name, schema, handler, check_fn)` | `[[tool]] handler = "tools:get_state"`, `available = "tools:available"` |
| handler `(args, **kw) -> str`, `tool_error(...)` JSON | `(args, call: ToolCall) -> dict`; `raise ToolError(text)` gives the same `{"error": text}` |
| `agent.secret_scope.get_secret("HASS_*")` | `call.plugin.secret("HASS_TOKEN")`, `call.plugin.settings["url"]` |
| `hermes_cli.config.cfg_get(..., "timezone")` | `[settings.timezone]` (a plugin cannot read other parts of config.yaml) |
| `logging.getLogger(__name__)` | `plugin.log` |
| `_run_async` (asyncio inside a sync handler) | sync handlers with `urllib.request` and `websockets.sync` |
| `ctx.register_platform(name, adapter_factory, check_fn, validate_config, ...)` | `[[platform]] name, label, env, factory = "adapter:create"`; `create(setup: PlatformSetup) -> Adapter` |
| `class HomeAssistantAdapter(BasePlatformAdapter)` | a plain class with `caps` + `connect/listen/render/send/...` (`hermes_plugin.platform.Adapter`) |
| `connect() -> bool` + own backoff loop + `_mark_connected` | `connect() -> Identity` (raise `Fatal` for a bad token or URL); `listen(sink)` raises when the socket drops and the gateway reconnects |
| `MessageEvent` + `self.handle_message(...)` | `Inbound(chat, sender, message_id, text, at)` and `await sink(inbound)` |
| `SendResult(success=..., error=...)` | `SendResult.ok(id)`, `.refused(why)`, `.unknown(why)` for a timeout after the request left |
| `MAX_MESSAGE_LENGTH`, `max_message_length=` | `AdapterCaps(max_len=4096, max_parts=1)` |
| `config.token`, `config.extra`, `os.environ` | `setup.token`, `setup.extra`, `setup.env(name)`, `setup.plugin.settings` |
| `_core_ships_home_assistant()`, `dataclasses.fields(PlatformEntry)` probing | gone: the API version is the contract |

## Dropped, and why

- **Cross-platform delivery** (`deliver`, `deliver_mode: broadcast|session`): it reached
  `gateway.wake.admit_internal_event`, the session store and the runner's private adapters. API 1 has no
  "send to another chat or session" call. Such config is ignored with one warning at connect.
- **Cron `deliver=homeassistant[:target]`** via `notify.<target>` (`standalone_sender_fn`,
  `cron_deliver_env_var`, `HASS_HOME_CHANNEL`): the cron delivery table is not open to plugins.
- **`trusted_inbound`**: events bypassed the user allowlist. Now the user allows them
  (`platforms.homeassistant.group_allowed_chats: [ha_events]`, or `HOMEASSISTANT_ALLOW_ALL_USERS=true`).
- **`display_tier: minimal`**, **`shared_env_prefixes`**, **`allow_update_command`**, `emoji` on the platform:
  `[[platform]]` has no such fields. Nothing visible changed in tests (no progress notifications were sent).
- **`gateway.trust_env`** proxies: a plugin cannot read it; Home Assistant is reached directly.
- **The macOS launchd hint** on `EHOSTUNREACH` (it read `gateway.restart`).
- Event filters, templates, cooldowns, notification title/id, tool names, schemas, results and refusal
  wording are unchanged.

## What the host/SDK lacks (smallest interface that would close it)

1. `available` is called with no arguments, so it cannot read a secret. Workaround: `[plugin] setup` keeps the
   handle in a module global. Fix: call `available(plugin: Plugin) -> bool`.
2. No way to say a platform's inbound is trusted. Fix: `[[platform]] trusted = true`, carried on the
   `PlatformSpec` and honoured by `Access.decide` as "allow every sender".
3. An event-only platform gets the "No home channel is set" notice (as a notification) on its first event.
   Workaround: `platforms.homeassistant.home_channel: ha_events`. Fix: `[[platform]] home_channel_prompt = false`
   -> a `PlatformSpec` field the runtime checks before sending `NO_HOME`.
4. The display tier cannot be declared. Fix: `[[platform]] tier = "minimal"` -> `PlatformSpec.tier`.
5. Sending to another platform's chat or session (needed for `deliver`). Fix: `setup.deliver(platform,
   chat_id | "home", text) -> SendResult` handed to adapters, plus a cron delivery row for `[[platform]]`.
