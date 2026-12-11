# Porting Spotify from `register(ctx)` to plugin API 1

What changed, so you can do the same to your plugin. The model sees the same seven tools (names,
descriptions, schemas, result shapes, error texts); users see the same `hermes spotify` wording and
`/spotify` replies, except where noted below.

## Manifest: `plugin.yaml` -> `plugin.toml`

| Old key | New |
|---|---|
| `name`, `label`, `version`, `author`, `homepage`, `description` | `[plugin] id`, `name`, `version` (now 3.0.0), `author`, `homepage`, `description` |
| `kind: standalone` | dropped: every plugin is a directory with `plugin.toml` |
| `requires_hermes: ">=0.21.6"` | `api = 1` (the plugin API version, not a Hermes version) |
| `provides_tools: [...]` | one `[[tool]]` per tool, **with** its schema (`[tool.parameters]`): Hermes builds `tools[]` without importing the plugin |
| `optional_env` (client id, redirect URI) | `[settings.client_id]`, `[settings.redirect_uri]` with `env = "HERMES_SPOTIFY_..."`, so a value in `.env` keeps working |
| pyproject dependencies (httpx, cryptography, Pillow) | none: standard library only |

New settings: `default_device_name` (was `spotify.default_device_name` in `config.yaml`: move it to
`plugins.entries.spotify.settings.default_device_name`), and `api_base_url` / `accounts_base_url` (env
`HERMES_SPOTIFY_API_BASE_URL` / `..._ACCOUNTS_BASE_URL`, as before) so tests can point at a stand-in.

## Registrations -> declarations

| Old call | New |
|---|---|
| `ctx.register_tool(name, toolset, schema, handler, check_fn, emoji)` | `[[tool]]` `name`, `toolset`, `parameters`, `handler = "tools:spotify_playback"`, `available = "auth:available"`, `emoji`; handler is `(args, call: ToolCall)`, returns a dict (Hermes JSON-encodes it) or raises `ToolError(text)` |
| `ctx.register_cli_command(name, help, description, setup_fn, handler_fn)` | `[[cli]]` with `arguments = "cli:arguments"`, `handler = "cli:run"`; `run(args, ctx: CliContext) -> int` |
| `ctx.register_command("spotify", handler, description, args_hint)` | `[[command]]` with `args`; handler is `(call: CommandCall) -> str`, the text after `/spotify` is `call.args` |

## Hermes internals -> what replaced them

| Old import | New |
|---|---|
| `tools.registry.tool_error`, `tool_result` | raise `ToolError(msg)`; return the dict |
| `hermes_cli.auth`: `_auth_store_lock`, `_load_auth_store`, `_save_auth_store`, `_store_provider_state`, `_load_provider_state`, `get_provider_auth_state`, `clear_provider_auth`, `_quarantine_flat_oauth_state`, `_is_expiring`, `_coerce_ttl_seconds` | `plugin.auth_state("spotify")` / `plugin.set_auth_state(...)` (API 1.1, declared as `[plugin] auth = ["spotify"]`): the same `providers.spotify` entry of `auth.json`, written by Hermes in one locked replace; a file lock in the data folder keeps a refresh single-flight; the same state keys and the same "drop dead tokens" rule |
| `hermes_cli.auth_constants.AuthError` | the plugin's own `auth.AuthError` |
| `hermes_cli.auth_device_flow`: `_bind_loopback_callback_server`, `_make_loopback_callback_handler`, `_serve_loopback_callback`, `_pkce_code_verifier`, `_pkce_code_challenge`, `_is_remote_session`, `_can_open_graphical_browser`, `_print_loopback_ssh_hint` | `loopback.py` and `auth.py`, standard library (`http.server`, `hashlib`); same port and path, now bound *before* the URL is shown |
| `hermes_cli.config.get_env_value` | `plugin.settings[...]` (user value, else its `env` from `.env` or the environment, else default) |
| `hermes_cli.config.save_env_value` (the first-run wizard) | `hermes config set plugins.entries.spotify.settings.client_id <id>` run through `CliContext.hermes` |
| `hermes_cli.config.load_config_readonly` | the `default_device_name` setting |
| `hermes_cli.cli_output.line_input` | `input()` |
| `hermes_constants.get_hermes_home` (TLS cache) | `plugin.data_dir / "loopback-tls"` |
| `cryptography` (self-signed cert), `truststore._ssl_constants` | `selfsigned.py` (RSA + X.509 in DER by hand); the stdlib `SSLContext` found on the class's MRO |
| `httpx` | `urllib.request` |
| `model_tools._run_async`, `tools.image_source.resolve_image_source`, Pillow | `cover.py`: own fetch (public hosts only, redirects re-checked, 10 MB cap) or `data:` URL; JPEG only |

## What changed for users, and why

- **Your login carries over** (3.1.0). It stays in `auth.json` `providers.spotify`, now written through the
  plugin API; the previous Hermes and this one read the same entry. (3.0.0 kept it in
  `<profile>/plugin-data/spotify/tokens.json` and asked you to sign in again; 3.1.0 moves such a file into
  the store the first time it reads it.)
- **Playlist covers must already be a JPEG of at most 256 KB.** Re-encoding needed Pillow, and Hermes'
  image resolver is not part of the plugin API.
- `hermes spotify login` ends with `Auth state: <tokens.json path>` (the `providers.spotify` line is gone).
- `SPOTIFY_CLIENT_ID` / `SPOTIFY_REDIRECT_URI` (the unprefixed fallbacks) are no longer read: a setting
  has one `env` name.
- As in `main`, the `spotify` toolset is off until the user turns it on (`hermes tools enable spotify`), and
  its tools are offered only while a login is stored.

## Gaps in API 1 this port worked around

- (fixed in the host since: `available(plugin)` now gets the handle, so no `setup` keeps it in a global.)
- (added to API 1 since: `plugin.set_setting(key, value)`; the setup wizard saves the client id with it.)
- No URL fetch under Hermes' URL policy: `cover.py` checks hosts itself (resolve then connect, so not
  rebinding-proof). Smallest fix: `plugin.fetch(url, *, max_bytes) -> bytes`.
- (fixed in the host since: a `[[cli]]` handler's `SystemExit("message")` prints the message, as Python does.)
