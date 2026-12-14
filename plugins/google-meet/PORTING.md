# Porting Google Meet from `register(ctx)` to plugin API 1.6

Source: hermes-official-plugins@b108680 `google-meet` 0.4.1 (Hermes core's `plugins/google_meet` before
fdba7e748c). Tool names, descriptions and schemas are the ones the model saw (`schemas/` is byte-equal). Data stays
where the previous Hermes kept it, `<profile>/workspace/meetings/` (`.active.json`, `auth.json`, `nodes.json`,
`node_token.json`, one folder per meeting), so a profile that had the plugin keeps its sign-in, its approved nodes
and a call still running across the upgrade (an older `.active.json` without a start time is matched by the bot's
command line, as before).

| Before | Now |
|---|---|
| `ctx.register_tool(...)` x5, `check_fn=check_meet_requirements` | `[[tool]]` rows, `available = "tools:available"` (Linux/macOS with `playwright` importable) |
| `ctx.register_cli_command("meet", setup_fn, handler_fn)` | `[[cli]] name = "meet"` |
| `ctx.register_hook("on_session_finalize", ...)` | `[[hook]] event = "session.end"` (lineage-aware owner check kept) |
| `persistence_assembly` lineage lookup | `plugin.sessions.lineage(session_id)` |
| `get_secret("HERMES_MEET_REALTIME_KEY")` / `OPENAI_API_KEY` at spawn (99533f70b1) | `plugin.secret(...)` at spawn, passed to the bot by name |
| `sys.executable -m plugins.google_meet.meet_bot`, the launcher's PYTHONPATH, `served_profile_child_env()` | `plugin.python_child()`: Hermes' interpreter (`-P`), the environment every Hermes child gets (no provider credentials), the plugin's side environment on PYTHONPATH |
| `chromium_executable()` inside the bot | `plugin.program("chromium")`, handed to the bot as `_HERMES_MEET_CHROMIUM` |
| `pm.ensure("chromium", explicit=True)` in `hermes meet install` | `CliContext.install_program("chromium")` |
| `utils.atomic_json_write`, `hermes_cli.auth._file_lock` | `jsonfile.py` (atomic writes; 0600 for tokens and the sign-in; the say-queue lock, d5442d0a47) |
| `gateway.status._pid_exists` / `get_process_start_time` | `procs.py` (same reads: a reused pid is never signalled) |
| `HERMES_MEET_REALTIME_MODEL/_VOICE/_INSTRUCTIONS`, `HERMES_MEET_LOBBY_TIMEOUT` from the profile's environment | settings of the same meaning with `env =` those names (still read from there when unset) |

## What changed for users

- **Nothing a person sees in a call.** The bot, its audio bridge, the realtime client and the remote node are
  main's code with Hermes' imports replaced.
- **When the call is left**: an interactive conversation (CLI, terminal UI, desktop, a chat) leaves the call it
  joined when it ends, as main's `on_session_finalize` did. A `hermes -z` run and a cron run hand the call over
  instead: main finalized neither when the run ended (`-z` ran in main's gateway, cron in its scheduler), so the
  bot stays for its own `duration` and lobby limits and a later `meet_status`, `meet_transcript` or `meet_leave`
  finds it.
- **Settings of the wrong type** (a quoted number where text is expected) are read as their default, as for every
  plugin setting.
- **`SKILL.md`** of the previous plugin is not shipped: main never registered it (`register` added tools, the CLI
  command and the hook only), so no person or model saw it as a skill.

## Proof

- `tests/differential/test_plugins_google_meet_vs_main.py`: no meeting and every refused join, a recorded meeting
  read/spoken to/left in both modes, a reused pid never signalled, a join whose bot sees main's environment and
  stays after a `-z` run, and the `hermes meet` commands (registry and sign-in written 0600) against main.
- `tests/integration/test_plugins_google_meet.py`: interactive conversations leave at their end, one-shot and
  cron runs hand over; the bot never imports from the folder Hermes was started in.
- `tests/e2e/test_plugins_requirements.py`: `python_child()` imports from a real side environment and carries no
  provider credential.
