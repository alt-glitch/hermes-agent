# Porting ElevenLabs Sound Effects from `register(ctx)` to plugin API 1

The model sees the same tool (`elevenlabs_sound_effect`: toolset, emoji, description, schema), with the same
refusals, errors and results. A profile that had the previous plugin installed and enabled keeps it with no
step of its own: this port stands in for `<profile>/plugins/elevenlabs-sound-effects`.

| Before | Now |
|---|---|
| `plugin.yaml` `requires_env`, `config_schema` | `[plugin] secrets`, `[settings.*]` (same keys, choices, defaults) |
| `ctx.register_tool(..., check_fn, requires_env)` | `[[tool]]` with `available = "sound_effects:available"` |
| `ctx.register_skill(...)` | `[plugin] skills = "skills"` (the skill is unchanged; same name `elevenlabs-sound-effects:elevenlabs-sound-design`) |
| `ctx.get_config(key)` | `plugin.settings[key]` |
| `agent.secret_scope.get_secret` | `plugin.secret("ELEVENLABS_API_KEY")` |
| `tools.registry.tool_error` / `tool_result` | raise `ToolError` / return the dict |
| `hermes_constants.get_hermes_home()` | `plugin.home` (API 1.4), for `cache/generated/audio` |
| `PluginState(...).data_dir` | `plugin.data_dir` |
| pyproject `httpx>=0.27,<1` | `[plugin] python = ["httpx==0.28.1"]` (Hermes' own pin: nothing to install) |

## What changed for users

- **A setting outside its choices** (only possible by editing `config.yaml` by hand) now gets the default;
  the previous plugin refused the call. Plugin API 1 validates settings against the manifest.
- **The library file** is `plugin-data/elevenlabs-sound-effects/sounds.jsonl`; the previous Hermes kept it in
  `plugin-data/agent-plugin-elevenlabs-sound-effects-3de37d3f/`. The tool never reads it.
- **No Desktop half yet**: no sound card, no sound library tab. Desktop plays the `MEDIA:` line itself, as it
  did on Desktops without tool-media renderers. The desktop plugin SDK has no tool-media area, no way to call
  the plugin's methods and no workspace tabs (requested of the plugin API).
