# Porting Claude Subscription DirectSDK to plugin API 1.1

The provider's own modules are upstream's (`hermes-official-plugins` b108680, `claude-subscription-directsdk/`):
`admission.py`, `concurrency.py`, `directsdk.py`, `directsdk_setup.py`, `extra_usage.py`, `inert_mcp.py`,
`model_catalog.py`, `process_tree.py`. What Claude Code receives (argv, system prompt, request body, tool
manifest, stdin frames, the variables that steer it) is what `main` with the original plugin sends, byte for
byte, for a greeting, a tool round trip with the replay carrier, and `reasoning_effort: high`
(`tests/e2e/fake_claude.py` records it; the pairing script is in the Hermes plan). Read the port as a diff
against those files.

## Registration -> declaration

| Old | New |
|---|---|
| `plugin.yaml` `kind: model-provider`, `config_schema` | `plugin.toml`: `[[provider]]` with `transport = "provider:stream"`, `sign_in = "signin:sign_in"`; every `config_schema` key is a `[settings.<key>]` with the same name and default, so `plugins.entries.claude-subscription-directsdk-experimental.settings.*` keeps working |
| `register_provider(ClaudeOAuthDirectSDKProfile(...))` at import | nothing runs at import; `provider.stream(call)` builds the same `directsdk.Client` per request and hands it the keyword arguments core used to |
| `classify_api_error` | `provider.translate`: the same verdicts as `ProviderError(reason=, retryable=, fallback=)` (a plan limit still never falls back) |
| `auth_handler` (`login_pool.add_login`) | `signin.sign_in(ui) -> Credential`; Hermes stores the row (`claude-config-dir:<path>` or the token, as before) and hands it back as `call.credential` |
| `fetch_models`, `discover_models`, `setup_status`, `fetch_account_usage`, `get_usage_cost` | not in API 1.1 yet: the picker lists the declared `models`; `/usage` and cost estimates are not shown |

## Hermes internals -> `_hermes.py`

| Old import | New |
|---|---|
| `hermes_cli.config.load_config_readonly` (settings) | `_hermes.settings()` = `call.plugin.settings` |
| `agent.secret_scope.*` (the served profile's `.env`) | `_hermes.secret(name)` = `call.plugin.secret(name)` (`[plugin] secrets`); every request is bound to its own profile, so nothing is "routed" |
| `tools.environments.local_env_policy.*` (scrub) | `call.environ`: Hermes' child allowlist plus `[[provider]] env`; the scrub is now a no-op |
| `hermes_constants.get_hermes_home` (the CLI's working folder) | `_hermes.data_root()`: the same `<profile>/plugin-data/claude-subscription-directsdk/workdir`, so the start of every request does not move |
| `agent.credential_pool*` | `call.credential` |
| `agent.reasoning_effort.clamp_effort`, `tools.schema_sanitizer.strip_nullable_unions` | `_hermes.clamp_effort`, `_hermes.strip_nullable_unions` (the plugin's own, same rules) |

## What changed for users

- Nothing to do: a home with the original plugin installed loads this port in its place (same id, settings, data).
- `isolate_profile_logins` is read from the profile's own settings; every request already carries only its
  profile's login, so it matters only to a future multi-profile host.
- `/usage`, the live model picker and cost estimates are not shown (see above).
