# Porting Advanced Delegation from `register(ctx)` to plugin API 1

A profile that had the previous plugin installed (`<profile>/plugins/advanced-delegation`), enabled, and
`delegation.backend` set to `model_map` or `profile_routes` keeps routing its subagents the same way with no step
of its own: this port stands in for that folder, and its settings stay where they were
(`delegation.backend`, `delegation.backends.model_map`, `delegation.backends.profile_routes`).

| Before | Now (API 1.6) |
|---|---|
| `ctx.register_delegation_provider(ModelMapDelegationProvider())`, `ProfilesDelegationProvider()` | two `[[backend]] family = "delegation"` rows (`label`, `summary`, `route_keys`), factories in `routes.py` returning `hermes_plugin.delegation.DelegationBackend` |
| `route_task(task: dict, config: dict) -> dict` | `route_task(task: TaskRequest, config: DelegationConfig) -> Route`; refuse with `RouteRefused` |
| `self.settings(config)` | `config.settings` (`delegation.backends.<name>`); `config.section` is the whole `delegation` section |
| `ctx.register_command("delegation", ...)`, `ctx.ask_choice` | `[[command]]`; `call.ask_choice(title, [Choice(value, label, description)])` |
| `ctx.delegation_backends.list_backends()` / `set_global_backend(name, session_key=, apply_now=)` | `plugin.backends.list("delegation")` / `select("delegation", name, session_id=, apply_now=)` |
| `hermes_cli.config.update_user_config` / `atomic_config_write` | `plugin.backends.update_config(name, change)` (only this plugin's own backends' blocks) |
| `hermes_cli.config.load_config_readonly()["delegation"]` | `plugin.backends.section("delegation")` |
| `ctx.register_cli_command(...)`, curses menus, `inventory.build_aux_picker_rows`, `prompt_model_selection`, the reasoning picker, `list_profile_names` | `[[cli]]`; `ctx.ui.choose/checklist/ask/confirm`; `plugin.models.providers/models/efforts/known`; `plugin.profiles()` |
| `redact_config_value` | `plugin.redact_value` |
| `ctx.register_skill(...)` | `[plugin] skills = "skills"` (same name `advanced-delegation:model-routing`) |
| `dashboard/api.py` `/presets` GET/POST | `[[rpc]] presets.list`, `presets.change` (names only, as before) |

## What changed for users

- **Daybreak routes** (`daybreak: true`) are refused with a plain message ("not available in this version of
  Hermes"): this Hermes has no Daybreak access program. The editor drops the switch from a route it edits.
- **Speed tiers**: this Hermes offers none, so a route with `service_tier: fast` or `ultrafast` is refused at spawn
  and by the editor's check (the previous plugin's own wording for a tier the route does not offer).
- **Pickers in chats**: `/delegation` with no argument lists the modes; switch by typing `/delegation <mode>`
  (the surfaces have no button picker for plugin commands yet).
- **Presets in the desktop**: the methods exist (`presets.list`, `presets.change`); the desktop's Subagents
  settings page that called them is the desktop's to add.
