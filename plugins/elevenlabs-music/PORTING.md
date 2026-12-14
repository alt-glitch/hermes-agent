# Porting ElevenLabs Music from `register(ctx)` to plugin API 1

The model sees the same eight tools (names, toolset `elevenlabs_music`, emoji, descriptions, schemas byte for byte)
with the same refusals, errors and results. A profile that had the previous plugin installed and enabled keeps it with
no step of its own: this port stands in for `<profile>/plugins/elevenlabs-music`, and opens the previous data folder
`plugin-data/agent-plugin-elevenlabs-music-cb9c7304/` in place (library `tracks.jsonl`, `details/`, `jobs/`), so
earlier songs stay editable, splittable and listed, and jobs started before the upgrade are reported.

| Before | Now |
|---|---|
| `plugin.yaml` `requires_env`, `config_schema` | `[plugin] secrets`, `[settings.*]` (same keys, choices, defaults); `strict = true` keeps main's refusal of a bad stored value |
| `ctx.register_tool(..., check_fn, requires_env)` | `[[tool]]` with `available = "elevenlabs_api:available"`; schemas in `schemas/*.json` |
| `ctx.register_skill(...)` | `[plugin] skills = "skills"` (`elevenlabs-music:elevenlabs-music`) |
| `ctx.get_config(key)`, `read_settings` | `plugin.settings[key]` (a refused strict value raises `SettingError` with main's words) |
| `ctx.session_surface()`, `ctx.session_cwd()` | `call.surface`, `call.cwd` |
| `agent.secret_scope.get_secret` | `plugin.secret("ELEVENLABS_API_KEY")` |
| `tools.registry.tool_error` / `tool_result` | raise `ToolError` / return the dict |
| `hermes_constants.get_hermes_home() / "cache/generated/audio"` | `plugin.cache_dir("generated/audio")` |
| `PluginState(...).data_dir` | `plugin.data_dir` |
| `jobs._live` (a module-level dict) | `Jobs`, what `setup` returns (`plugin.state`), closed with the plugin |
| hand-written multipart splitter | the standard library's MIME parser (byte-equal on a generated corpus) |
| `dashboard/plugin_api.py` routes `/tracks`, `/track`, `/audio` | `[[rpc]]` `tracks.list`, `tracks.get`, `tracks.audio` |

## What changed for users

- **A refused setting's words**: `music_model` lists its choices in the settings picker's order (newest first) where
  main listed `music_v1, music_v2, music_v2_5`; a non-number `chat_app_wait_seconds` says "must be a whole number"
  where main said "must be a number from 0 to 240" (a number outside 0-240 keeps main's words). A hand-edited string
  `"true"` for `store_for_editing` or `"30"` for the wait is refused (main read them); an empty `music_model` is
  refused (main used the default). Plugin API 1 settings are typed.
- **`tracks.audio` names a file** in `cache/generated/audio` (a converted copy in `converted/` there, kept an hour)
  instead of sending a `data:` URL: the RPC wire carries at most 1 MiB. ffmpeg conversions stop at 25 s (main: 45 s),
  under Hermes' 30 s limit for an RPC method.
- **No Desktop half yet**: no music card, no library tab. Desktop plays the `MEDIA:` line itself.
- A conversation on a surface main did not name (`rpc`, from a client that names none; the `loopback` test platform)
  gets the chat-app wait, as on main.
