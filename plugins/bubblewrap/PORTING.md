# Porting Bubblewrap from `register(ctx)` to plugin API 1.6

`terminal.backend: bubblewrap` and every `plugins.entries.bubblewrap.settings.*` key mean what they meant. A profile
that had the previous plugin installed and enabled keeps it with no step of its own: this port stands in for
`<profile>/plugins/bubblewrap`. The sandbox code (argv builder, HOME policy, bind checks, probes) is the previous
plugin's own; what changed is how it plugs in.

| Before | Now |
|---|---|
| `ctx.register_terminal_environment_provider(BubblewrapProvider)` | `[[backend]] family = "terminal"`, `factory = "provider:create"` |
| `BubblewrapEnvironment(LocalEnvironment)`: overrides `_run_bash`, `_wrap_popen_args`, `execute` | `BubblewrapBackend`: `setup.host_shell(wrap)` is Hermes' local shell; `wrap` adds prlimit + bwrap |
| `is_available`, `probe`, `doctor_checks`, `setup_instructions` | `check`, `doctor` (`DoctorRow`), `setup` lines in the manifest |
| `ctx.register_system_prompt_section(prompt_note)` reading `TERMINAL_ENV` | `[[prompt]]` reading `PromptFacts.terminal_backend` / `terminal_home_mode` |
| `get_hermes_home`, `get_real_home`, `get_sandbox_dir`, `get_scratch_dir`, `TERMINAL_CWD`, `agent.file_safety` | `TerminalSetup.home`, `user_home`, `sandbox_dir`, `scratch_dir`, `configured_cwd`, `write_denied(_prefixes)` |
| module-level probe caches and writable-roots record | `Host`, what `setup` returns (`plugin.state`) |
| `ctx.get_config` (raw values, parsed by the plugin) | strict settings: a wrong type stops the backend naming the key (the plugin still parses lists, lowercases names) |
| background launch detected in `execute` | `start()` raises `BackendError` with the same text |

## What changed for users

- **`hermes doctor`'s "bubblewrap settings" row** checks the settings themselves; a bind or HOME-layout refusal shows
  when a conversation builds the sandbox (main ran the construction checks at doctor time).
- **`hermes setup terminal`** lists Bubblewrap and prints its five lines; it does not then ask for the profile
  (`hermes config set plugins.entries.bubblewrap.settings.profile ...`, as the last line says).
- **The default writable root** (when `terminal.cwd` is unset) is the conversation's directory, which for the CLI is
  where Hermes was started, as before; for the desktop and the gateway it is their conversation directory.
- **A JSON string** stored for a list setting (`binds`, `home_allow`, `hide`) by hand is refused with the key named;
  `hermes config set ... '[...]'` stores a list, as main's did.
- **Chat inputs** show read-only from where this Hermes stages them: `attachments/` (desktop) and `cache/images`,
  `cache/audio`, `cache/videos`, `cache/documents` (gateway media), as `TerminalSetup.staging_dirs` lists them. The
  backend no longer creates `images/` and `composer-pastes/` in the Hermes home (main's folders, which nothing here
  writes); files a previous version left there stay hidden like the rest of the Hermes home.
