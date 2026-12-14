# Porting Camofox from `register(ctx)` to plugin API 1.6

`CAMOFOX_URL`, the other `CAMOFOX_*` variables and every `browser.camofox.*` / `browser.*` key mean what they meant,
and with `managed_persistence: true` the same profile-scoped Camofox `userId` is sent (derived from
`<profile>/browser_auth/camofox`), so saved logins carry over. A profile that had the previous plugin installed and
enabled keeps it with no step of its own: this port stands in for `<profile>/plugins/camofox`.

| Before | Now |
|---|---|
| `ctx.register_tool(...)` x11, `check_fn` | `[[tool]]` rows (schemas byte-equal), `available = "tools:configured"` |
| `ctx.register_auxiliary_task(..., inherit_from="vision")` + `ctx.llm.complete(messages, temperature, timeout)` | `[[task]] inherit = "vision"` + `plugin.complete(task, "", question, images=[png], temperature=0.1, timeout=120)`: `auxiliary.camofox_vision`, then `auxiliary.vision`, win over those defaults |
| `ctx.register_browser_page_backend(...)` | `[[backend]] family = "browser_page"`, `factory = "vault:pages"` |
| `on_session_end` (every turn) / `on_session_finalize` hooks | `turn.end` / `session.end` hooks |
| `ctx.register_cli_command(camofox, setup_fn, handler_fn)` | `[[cli]] name = "camofox"` |
| `get_secret("CAMOFOX_*")`, `cfg_get(read_raw_config(), "browser", ...)` | `[plugin] secrets` and settings with `config = "browser.camofox.<key>"` (`env_first` for the CAMOFOX_* ones) |
| `tools.url_safety` + `tools.website_policy` | `plugin.check_url(url)` (private addresses allowed: Camofox runs here) |
| `agent.redact.redact_sensitive_text`, `redact_registered_vault_values` | `plugin.redact(text)`, `ToolCall.redact(text)` |
| `get_hermes_dir("cache/web")`, `("cache/screenshots")` | `plugin.cache_dir("web")`, `plugin.cache_dir("screenshots")` |
| module dicts `_sessions`, `_vnc_url_by_camofox_url` keyed by profile | `client.Camofox`, what `setup` returns (`plugin.state`): one per profile |
| task id `cron:<job>:<run>` for the durable identity | `plugin.sessions.get(session_id).cron_job` (same `cron:<job>` key, same derived userId) |

## What changed for users

- **Every Camofox result passes Hermes' browser redaction** (secrets and vault-filled values) value by value; main
  masked secrets only in page text, typed text, evaluate results and image entries, and scrubbed only vault values
  elsewhere (titles, landed URLs). A landed URL carrying a token is now masked too.
- **Settings of the wrong type** in `browser.camofox.*` (a quoted `"true"`, a number where text is expected) are
  read as their default, as for every plugin setting; main coerced them (`str(value)`).
- **`hermes camofox setup`** asks through Hermes' terminal prompts; without a terminal it needs `--url`.
- **The stored-snapshot path** is the host path: this Hermes does not sync `cache/web` into Docker or SSH terminals
  (main named the path those terminals see).
- **`browser_screenshots/`**, main's legacy screenshot folder, is no longer written; screenshots go to
  `cache/screenshots` (main's default).
