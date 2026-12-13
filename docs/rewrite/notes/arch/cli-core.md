# cli-core: survey of the old code (baseline 770108ef16)

All paths are relative to `/home/dev/workspaces/_refs/hermes-baseline`. Scope: 347 files and 128,185 lines. That is `cli.py`, the root `hermes_*` modules and `hermes_platform/`, plus the core half of `hermes_cli/` (the file list is in `_refs/tmp/cli-core/myfiles.txt`). I wrote §8 (startup) and the dispatch and entry findings myself. Four helper agents surveyed the config, auth/models/setup, REPL/slash and profiles/home slices, and I spot-checked their claims. Measurement scripts are in `_refs/tmp/cli-core/scripts/` (`phase_time.py`, `audit_run.py`, `audit_stack.py`).

**`hermes_cli/` split, files and lines by name prefix.** My half: cli 49/24.9k, config 34/12.6k, auth 21/12.3k, main 17/10.2k, model+models 29/14.4k, subcommands/ 66/4.9k, doctor 9/4.2k, profile+profiles 18/7.1k, runtime 7/3.4k, setup 9/2.9k, nous+anon 8/4.4k, commands 3/1.7k, _early_recovery 2/1.8k, env_loader 1.5k, banner 0.8k, status 4/0.8k, skin 2/0.7k, and other small files. The other half: gateway 78/34k, update 46/24k, web_routers 46/24k, web 46/17k, kanban 32/17k, plugins+plugin 66/25k, observability 35/12k, backup, bundle_migration, local_runtime, worktree, and others.

## 1. Purpose

`hermes` is the user's single front door. It does four things:

- Resolves which profile home the process runs in (`-p`, the sticky `active_profile` file, or `HERMES_HOME`).
- Loads `config.yaml` and `.env` for that home.
- Dispatches about 73 top-level commands and about 342 subcommands.
- With no command, opens an interactive chat REPL. The REPL is a thin prompt_toolkit client of a gateway process; turns and the session store live in the gateway.

Around that core sit onboarding and setup, provider login and the credential store, model picking, `/slash` commands, skins, `doctor`, `status`, `logs` and shell completion.

## 2. User-facing contracts (must stay 1-to-1)

### 2.1 Entry points and process-level behaviour

- **Console scripts** (`pyproject.toml [project.scripts]`): `hermes` → `hermes_cli.main:main`, `hermes-agent` → `agent.legacy_cli:main`, `hermes-acp` → `acp_adapter.entry:main`. Also the repo-root `hermes` script (11 lines) and `python -m hermes_cli.main`.
- **`--version` / `-V`** (`_startup_fast.py:222-278`) prints 5 lines:
  - `Hermes Agent v<derived> (<release date>)` plus a channel or upstream suffix (`banner.py:206-248`)
  - `Install directory:`
  - `Install method:`
  - `Python:`
  - `OpenAI SDK:`
  - Then one update line: `Up to date`, `Update available: N commits behind — run '<cmd>'`, or the rollback text.
  - There is no `version` subcommand (`_startup_fast.py:284`).
- **Top-level flags** (`_parser.py:146-222`): `-h --version/-V -z/--oneshot --usage-file --cpu-profile -m/--model --provider --reasoning -t/--toolsets -r/--resume --no-restore-cwd --in -c/--continue [NAME] -w/--worktree --accept-hooks -s/--skills --yolo --pass-session-id --checkpoints --ignore-user-config --ignore-rules --safe-mode --tui --native/--tui-native --cli --dev`.
  - `-p/--profile NAME` and `--profile=NAME` are pre-scanned anywhere in argv before `--` and before the `mcp add --args` region, then stripped from argv (`_parser.py:440-480`, `main.py:432-503`).
- **Command set** (`main.py:3007-3116`; registration order is the `--help` order):
  - 73 distinct commands with 342 subcommands, enumerated by walking the built parser.
  - Aliases: `desktop` ↔ `gui`; `journey` ↔ `learning` ↔ `memory-graph`.
  - `pm` is dispatched before argparse (`main.py:522`).
  - Plugins add commands: `_register_plugin_cli_commands` (`main.py:2976`) and `plugins.memory.discover_plugin_cli_commands`.
  - Top level (walk `_build_cli_parser()`'s subparsers for the 342 subcommands): `chat model moa fallback worktree browser secrets egress migrate codex-runtime gateway proxy lsp setup whatsapp whatsapp-cloud slack send login logout auth status pause resume cron webhook peer portal kanban project hooks doctor verify security approvals dump debug backup checkpoints import cloud config skin console pairing skills bundles plugins curator pets clipboard journey memory tools computer-use mcp connectors sessions insights usage monitoring vault update uninstall acp profile completion dashboard serve webapp desktop logs prompt-size`.
- **Exit codes:**
  - A handler's int return becomes the exit code (`main.py:3273-3276`).
  - 2 for an invalid `-p` value before the subcommand (`_parser.py:426`) and for an unparseable user config under `-q`/`-z` (`main.py:2710-2712`).
  - 1 for a missing or stale profile (`main.py:486-496`) and for a command refused under `--ignore-user-config` (`main_ignored_config.py:31-38`).
  - 78 when the gateway refuses because the profile runs elsewhere (`main.py:2616`).
  - 75 when the gateway startup watchdog fires (`hermes_startup_watchdog.py`).
  - Single-query: 0 completed, 1 failed or partial, 130 interrupted (`turn_exit.py:16-42`).
  - `-z` deliberately differs: 0 ok, 130 interrupted, 2 failed or partial, 1 no text (`oneshot.py:95-110`).
- **Commands allowed while `--ignore-user-config`/`--safe-mode` is set:** the table at `main_ignored_config.py:15-23`.
- **First run:** with no provider, the classic CLI prints "It looks like Hermes isn't configured yet…" and asks `Run setup now? [Y/n]`; with no TTY it exits 1 (`main.py:1432-1457`).
- **Environment advertised to children:** `AI_AGENT=hermes-agent` and `HERMES_AGENT=true`, both via setdefault (`main.py:2959`). Process title `hermes` (`main.py:125`); PID-1 warning text `main.py:115-121`.

### 2.2 Home, profiles, on-disk layout

- **`HERMES_HOME` resolution:** ContextVar override → env (expanduser/expandvars) → platform default (`hermes_constants.py:237,57-80`).
  - The POSIX default is `~/.hermes` plus `HERMES_DATA_DIR_SUFFIX`; Windows uses `%LOCALAPPDATA%\hermes`.
  - The CLI expands a literal `~` once at entry (`_startup_fast.py:69`).
- **Root of a home** (`hermes_constants.py:115-150,345`):
  - `<root>/profiles/<name>` maps to `<root>`.
  - `..` is applied by a POSIX component walk that takes realpath only of a symlink followed by `..` (commits 770108ef16, bf40bb771a, 2c35a29d22).
  - A `..`-free path keeps its symlink spelling (#82581).
- **Sticky profile file:** `<root>/active_profile` holds `name\n`; `default` unlinks it (`profiles.py:1955`).
  - It is ignored under a gateway supervisor, an s6 `gateway run`, or the Desktop SSH backend (`main.py:371-420,453`).
  - A root-shaped `HERMES_HOME` still honours it (#22502); a profile-shaped one is trusted (`main.py:448`).
  - The sudo fallback goes through `SUDO_USER` (`main.py:353`).
- **Profile names:** `^[a-z0-9][a-z0-9_-]{0,63}$` after `strip().casefold()` (`hermes_constants.py:451`). Reserved: `hermes default test tmp root sudo` (`profiles.py:281`).
- **Layout:** the names are scattered and there is no single table. Sources:
  - Identity markers `config.yaml .env SOUL.md profile.yaml auth.json state.db` (`hermes_constants.py:449`).
  - Subdirectories ensured on every config load (`config.py:560`).
  - Subdirectories of a new profile (`profiles.py:46`).
  - Tombstones at `profiles/.deleted/<name>` containing `incomplete`/`deleted` (`hermes_constants.py:492`).
  - Root-only entries: `installs/`, `tools/`, `cache/`, `profile-exports/`.
  - `.hermes_history` (`cli_init_mixin.py:435`), `pastes/paste_N_HHMMSS.txt`, `skins/*.yaml`, `cache/scratch/`, `source-checks/<install_id>.json`, `backups/config/config.yaml.<reason>.<ts>`.
- **`hermes profile`** actions: `list use create delete describe show alias rename purge-identity migrate-identity export import install update info` (`subcommands/profile.py`; flags listed there).
  - Export is a tar.gz with a single top directory. Credential and scrub rules are at `profiles.py:166-278,2029-2189` and `profiles_export_scrub.py`.
  - Alias wrapper: `~/.local/bin/<alias>` runs `exec hermes -p <name>` (`profiles.py:310-331`).
- **User-visible profile strings** (with the number of test files that pin each):
  - "no longer exists" (34)
  - "is reserved" (24)
  - "Named profile home does not exist" (11)
  - `Saved profile 'X' no longer exists. Switch back with: hermes profile use default` (`main.py:486`)
  - `Error: profile override failed (...)` (`main.py:495`)

### 2.3 Config (`config.yaml`, `.env`)

- **Schema:** `DEFAULT_CONFIG` at `hermes_cli/config_defaults.py:22-2664` has 101 top-level keys and 976 leaf keys, with `_config_version: 57` at `:2663`.
  - Another 26 legal roots are in `config.py:946-964` (`custom_providers`, `fallback_model`, `mcp_servers`, `platforms`, …).
  - Dynamic sections are listed at `config.py:2723-2751`; runtime-only keys at `config_runtime_keys.py:29-35`.
- **Migrations:** v12 to v57 (`config_migrations.py:933-1091`, step 52 in `config_migrations_browser.py`).
  - Below v12 a file is refused with a warning (`config.py:1198`).
  - Steps 46 and 50 are stamp-independent (`:1113`).
  - `disable_suspicious_mcp_servers` runs after every pass (`:895`).
  - Each step and its line is listed in the helper's notes.
  - The rewrite must import any v12–v57 file into its own schema.
- **Merge:** a dict recurses; `None` over a section is ignored (#58277); lists and scalars replace wholesale.
  - Layer order: defaults → user → canonicalize → `${VAR}`/`${env:VAR}` expansion (no `:-default` form) → managed overlay, which wins at the leaf (`config.py:1334-1349,1366-1419,2008-2118`).
- **Write:**
  - Uses a ruamel round-trip that keeps comments.
  - Strips values equal to the default unless the user wrote the path.
  - Refuses a write that would drop existing paths ("would lose settings").
  - Backs up before a shrinking write, keeping 5 per reason; sets mode 0600 except in managed or container mode.
  - Restores `${REF}` templates so secrets are never written back (`config.py:1461-1537,1742-1791,2203`; `config_backups.py:21`).
- **`.env`:**
  - Parsed by python-dotenv `interpolate=False` plus our own `${VAR}`/`${VAR:-d}` handling, BOM/UTF-16/latin-1 decoding and NUL stripping (`dotenv_parser.py:21-105`).
  - Writes quote values containing `#`, quotes or whitespace and replace an existing line in place.
  - Writes take an flock on `.env.lock` (15 s), then tmp + fsync + rename, mode 0600 (`config.py:2340-2429`).
  - A writer denylist is enforced (`:103-163`).
  - A credential field passed to `config set` goes to `.env` as `HERMES_<PATH>`, and the YAML gets `${NAME}` (`config_secret_refs.py`, `config.py:3105-3128`).
- **`hermes config`** subcommands: `show (default) | edit | get <k> [--json --raw] | set [--force] <k> <v> | unset | path | env-path | check | migrate` (`subcommands/config.py:10-43`).
- **Env var tables:**
  - `OPTIONAL_ENV_VARS` has 138 static entries (`config_defaults.py:2673`) and grows to 331 once plugin manifests are added (`config.py:3663`).
  - About 290 env vars are read without being registered (`config_env_routing.py:9-13`).
  - The tree has 492 distinct `HERMES_*` literals; many are internal parent→child IPC rather than user knobs.
- **Strings pinned by tests:** "Did you mean" (9 test files), "managed by your administrator" (6), "predates version" (2), "writer denylist" (2), "would lose settings", "Configuration is up to date", "Config version:".

### 2.4 Auth store, providers, models, setup

- **`auth.json`** lives in the profile home. Schema: `{version:1, updated_at, active_provider, providers:{id:state}, credential_pool:{id:[PooledCredential]}, suppressed_sources}` (`auth.py:716,776-789,1116-1175`; `agent/credential_pool.py:213-242`).
  - Legacy `systems.nous_portal` is migrated on read.
  - Atomic write, mode 0600, parent 0700.
  - `auth.lock` flock (15 s), reentrant per thread, placed next to the symlink target (`auth.py:567-713`).
  - Lock order: profile → root `<root>/auth.json` → `<root>/shared/nous_auth.json` (`auth.py:827-841`).
  - Credential files borrowed from other CLIs: `~/.codex/auth.json`, `~/.qwen/oauth_creds.json` (rewritten on refresh), `~/.claude/.credentials.json`, `~/.minimax/credentials.json`.
- **OAuth flows** (client ids and endpoints in `auth_constants.py`):
  - Nous: RFC 8628 device flow, refresh token in the `x-nous-refresh-token` header, client `hermes-cli`, 120 s skew (`auth_nous.py:343-357,846`).
  - Codex: proprietary device flow plus PKCE loopback on `:1455`.
  - xAI: device flow via OIDC discovery.
  - MiniMax: user_code plus PKCE.
  - OpenRouter: PKCE that yields an API key.
  - Qwen: external file only.
  - Plugins: `OAuthPKCEConfig` in the published API (`hermes_cli/data/plugin_api.json:48`).
- **Commands:**
  - `hermes login` is a removed-command stub with 9 ignored flags; it exits 0 (`auth.py:2334`).
  - `hermes logout [--provider nous|openai-codex|xai-oauth]`.
  - `hermes auth add|list|remove|reset|priority|refresh|status|logout|disconnect|upgrade`; with no action it opens an interactive menu (`subcommands/auth.py:10-79`).
  - `hermes model [--refresh]` requires a TTY.
  - `hermes setup [model|tts|terminal|gateway|tools|telemetry|agent] [--non-interactive --reset --reconfigure --quick --portal]`.
  - `hermes fallback list|add|remove|clear|check [--live --json]`.
- **Caches** under the home:
  - `cache/model_catalog.json` (20 min)
  - `cache/openrouter_curated_catalog.json`
  - `cache/nous_recommended_cache.json` (600 s)
  - `provider_models_cache.json` (1 h, up to 7 d stale; the only locked cache)
  - `ollama_cloud_models_cache.json`
  - `cache/reasoning_caps.json` (24 h)
  - `models_dev_cache.json` (6.9 MB) with its `.etag`
- **Config keys written:** `model.{default,provider,base_url,api_mode,context_length,openai_runtime}`, `providers.<n>.*`, `custom_providers[]`, `fallback_providers[]`, `credential_pool_strategies.*`, `onboarding.{run,step,seen}`.
- **Setup:** "How do you want to power Hermes?" offers imported / free / portal / own / Full / Blank Slate (`setup_quick.py:171`). The existing-user path runs model → terminal → gateway → tools (`setup.py:660-664`).
- **Strings pinned by tests:** "Unknown provider" (30 test files), "Timed out waiting for auth store lock", "No credentials", "Run setup now?", "Model: nous/welcome (free)", "No fallback providers configured."

### 2.5 REPL, slash commands, skins

- **Slash registry:** `COMMAND_REGISTRY` in `hermes_cli/commands.py:85-337` has 91 `CommandDef`s.
  - Each has a name, aliases, an args hint, a category, `cli_only`/`gateway_only`, `busy_policy`, `gateway_config_gate` and a desktop flag.
  - By surface: 8 gateway-only, 26 CLI-only, 57 both.
  - 26 retired names print one notice line (`:206-233`).
  - Fallback order for a name that is not built in: quick_commands → plugin → bundle → skill → unique-prefix (`cli.py:1227-1256`).
- **Key bindings** (`cli_tui_mixin.py:1867-1933`, `cli_backtrack.py:342-386`):
  - Enter submits; `\`+Enter continues the line; Alt-Enter (and Ctrl-J where enabled) inserts a newline.
  - Ctrl-C: two-stage interrupt, with force-exit on a second press within 2.0 s.
  - Ctrl-D: exit, or detach when pressed mid-turn.
  - Esc-Esc: discard the draft, or open the rewind browser.
  - Others: Ctrl-R/F7 subagent dock, Ctrl-T/F6, Ctrl-P palette, Ctrl-G editor, Ctrl-V image, Ctrl-S stash, Ctrl-B voice, Ctrl-L redraw, Ctrl-Z suspend.
- **Paste collapse:** at 5 lines or 2000 characters (`config_defaults.py:2453-2455`), the paste becomes `[Pasted text #N: K lines → path]`. **Busy input:** `display.busy_input_mode` is interrupt, queue or steer.
- **History:** prompt_toolkit `FileHistory`, never trimmed. **`!cmd`:** bang shell (`bang_shell.py`). Exit 124 on timeout, 130 on Ctrl-C. Disabled under gateway, cron and platforms.
- **Skins:** the YAML fields of `SkinConfig` (`skin_engine.py:14-41`). There are 9 built-ins: default ares mono slate daylight warm-lightmode poseidon sisyphus charizard. User skins live in `$HERMES_HOME/skins/*.yaml`; precedence is user → built-in → default.
- **Chat flags** (`_parser.py:224-332`): `-q --query-file -Q --format text|stream-json -r -c --create-if-missing -m --provider --reasoning -t -s -w --checkpoints --yolo --max-turns --run-budget --in --safe-mode --ignore-user-config --ignore-rules --tui/--cli`.
- **Output contracts:**
  - `-Q`: stdout carries only the response; `session_id:` goes to stderr.
  - stream-json event types `system/init text tool_use tool_result result` (`stream_json.py:44-101`).
- **Strings pinned by tests:** "Welcome to Hermes Agent! Type your message or /help for commands.", `Resume this session with:\n  hermes --resume {sid}`, "EXPENSIVE MODEL WARNING", "No session found matching", status-bar formats `12.4K/200K` and `Σ12.4K`.

### 2.6 doctor / status / logs / completion / logging

- **`hermes doctor [--fix] [--live] [--ack ID]`:** walks the table at `doctor.py:113`. The exit code is 1 if issues remain (`doctor.py:177-202`).
- **`hermes status [--full|--all] [--deep]`:**
  - The default view prints Model, Provider, Providers, Gateway, Web, Platforms and Jobs (`status.py:403-418`).
  - `--full` prints 13 sections (`status.py:422-426`).
  - Header box and footer text: `status.py:129-138`.
- **`hermes logs [name] [-n N] [-f] [--level] [--session] [--since] [--component]`:**
  - Names map to files: `agent errors gateway gui desktop update handoff mcp` → `*.log` (`logs.py:35-54`). `mcp` is missing from the help text.
  - `list` lists the files.
- **Log files:**

  | File | Rotation | Notes |
  |---|---|---|
  | `logs/agent.log` | `logging.max_size_mb` 5 × `backup_count` 3 | |
  | `logs/errors.log` | 2 MB × 2 | WARNING and above |
  | `logs/gateway.log` | 5 × 3 | |
  | `logs/gui.log` | 10 × 5 | |

  - Format: `%(asctime)s %(levelname)s%(session_tag)s %(name)s: %(message)s` (`hermes_logging.py:107-108,414-439`).
- **`hermes completion [bash|zsh|fish]`:** generated by walking the argparse tree (`completion.py:10-249`). The output changes whenever a command changes.

## 3. Module map

Sizes, owners and arrows; "→" means "imports". **EP** marks an entry point; **HOT** means it runs on every `hermes` invocation.

| Module | Lines | Owns |
|---|---|---|
| `hermes_cli/main.py` **EP HOT** | 3,282 | Import-time startup sequence (`:15-611`), `main()` (`:3166`), chat helpers, `select_provider_and_model` (`:1770`), `_has_any_provider_configured` (`:938`), frozen updater `__getattr__` (`:1913`), 3 Termux/fast-chat/fast-serve launch variants (`:2764-2944`) |
| `hermes_cli/main_*.py` (16) | 6,872 | Split-outs of main: desktop 1,967, dashboard 1,340, provider_setup 1,000, tui_launch 605, install_repair 365, platform_setup 335, … |
| `_parser.py` **HOT** | 526 | Top-level and chat parsers, `scan_profile_flag`, `command_argv` |
| `subcommands/*.py` (66) | 4,942 | One `build_<x>_parser(subparsers, cmd_x=…)` per group. 21 of the builders import their handler module while the parser is being built (`subcommands/bundles.py:13`, `secrets.py:27`, `vault.py:18`, …) |
| `_startup_fast.py` **HOT** | 297 | stdlib `--version` fast path, `HERMES_HOME` normalisation |
| `_early_recovery*.py` **HOT** | 1,769 | Repairs an interrupted `hermes update` git pull before any other import (`main.py:26-29`). Update-domain code on the hot path |
| `hermes_bootstrap.py` **HOT** | 749 | 14 import-time steps: Windows stdio/VT, glibc environ patch, path hardening, torn-update repair, compat finder, PM `prepare_launch`/`activate_dependencies` (may `execv`), happy-eyeballs socket patch, scratch TMPDIR export (`:590-749`) |
| `hermes_constants.py` **HOT** | 1,778 | Home and profile resolution (about 600 lines). The rest is misplaced: reasoning-effort parsing `:1360-1499`, Node discovery, OpenRouter URLs, IPv4 patch, retired-home audit hook `:534-587` |
| `hermes_scope.py` | 330 | ContextVar profile scope with fold/replay for unpaired legacy setters |
| `hermes_logging.py` **HOT** (full path) | 1,077 | Handlers, per-record home routing, QueueListener |
| `hermes_yaml`, `hermes_time`, `hermes_dir_acl`, `hermes_startup_watchdog` | 197 / 170 / 485 / 513 | ruamel safe/C loader; timezone; Windows ACLs; gateway pre-loop watchdog |
| `hermes_constants_scratch*.py` | 860 | Idle prune of `cache/scratch` in a detached child |
| `hermes_platform/` | 2,676 | Host facts and executable resolvers (MCP app requirements). Off the profile path |
| `config*.py` (34) + `env_loader` + `dotenv_parser` | 14,283 | Schema, 7 read paths, 9 writers, migrations, `.env`, external secret sources |
| `profiles*.py` + `profile_*.py` | 7,067 | Profile CRUD, export/import, distribution, channels, identity |
| `auth*.py` (21) + `nous_*` + `anon_*` | 16,665 | Store, pool merge, 6 OAuth implementations, Nous account and free tier |
| `models*`, `model_*`, `runtime_provider*`, `providers.py`, `setup*`, `onboarding*`, `fallback*`, `codex_*` | ~23,600 | Catalogs, 2 picker stacks, runtime resolution, wizard |
| `cli.py` **EP** (chat) | 1,837 | `HermesCLI(…20 mixins)` (`cli.py:895`), `main()` (`:1715`), slash dispatch (`:1133-1256`) |
| `cli_*.py` (49) + `commands*.py` + `skin_engine` + `banner` + … | ~31,400 | REPL mixins (the C3 MRO has 21 classes and 284 instance attributes), registry, completion, rendering |
| `doctor*` / `status*` / `logs` / `completion` | 4,194 / 843 / 351 / 249 | Diagnostics and reporting |

**Dependency direction (intended):** entry → `_parser`/`subcommands` → handler modules → config/auth/profiles → `hermes_constants`.

**Dependency direction (actual), with violations:**
- 36 non-test modules import `hermes_cli.main`, among them `gateway/session_readiness.py`, `gateway/code_skew.py`, `tui_gateway/methods_config.py` and `acp_adapter/entry.py`. They want `_has_any_provider_configured`, `_read_git_revision_fingerprint` and `PROJECT_ROOT`. Importing `main` runs its import-time startup: profile override from `sys.argv`, dotenv load, logging setup (`main.py:510-611`).
- 550 files import `hermes_cli.config`.
- The "stdlib-only" root modules lazily import upward: `hermes_constants` → `agent.runtime_scope`, `pm`; `hermes_logging` → `agent.redact`, `hermes_cli.config`.
- `auth` ↔ `agent/credential_pool` is a two-way lazy cycle.
- `models_catalog_static` → `agent.model_metadata` → `persistence`.

**Hot startup path, in order** (`main.py`):
1. `hermes_bootstrap`
2. `_early_recovery.restore_interrupted_pull`
3. `suppress_platform_ver_console`
4. `normalize_hermes_home_env`
5. Arm the watchdog if argv is `gateway run`
6. Mouse-residue suppression, which may read config through `config_backend`
7. `try_fast_version`
8. stdlib imports and 63 `build_*_parser` imports (`:253-325`)
9. `_apply_profile_override` (`:510`)
10. `export_scratch_tmp_env`
11. `pm` dispatch
12. `load_hermes_dotenv` (`:551`)
13. Effective-config parse, which bridges `security.redact_secrets` → `HERMES_REDACT_SECRETS` and reads `network.force_ipv4` (`:557-580`)
14. Malloc arena cap
15. `setup_logging`
16. IPv4 preference
17. Eager imports of `model_setup_flows*`, `main_*` and `old_updater_main` (`:616-757`)
18. `main()`:
    - process title
    - `install_truststore` (`:3187`)
    - `_cleanup_quarantined_exes`
    - `_sweep_stale_bytecode_if_checkout_changed`
    - `_recover_update_debts_on_startup`
    - `maybe_run_boot_bootstrap`
    - `check_runtime`
    - container routing
    - 4 fast launches (Termux TUI, Termux CLI, serve, chat)
    - `_build_cli_parser` (all 73 groups)
    - `_parse_cli_args` (speculative double-parse, `:3119`)
    - `_prepare_agent_startup` (plugins, MCP, hooks)
    - `run_command`

## 4. State and lifecycles

**Process state shared through `os.environ`.** Startup ordering depends on these writes, and nothing enforces the ordering.
- `HERMES_HOME` is rewritten by `_apply_profile_override` (`main.py:497`). Modules that cache the home at import must not load before step 9 (`main.py:344-347`).
- `HERMES_REDACT_SECRETS` must be set before `agent.redact` is imported, because redact snapshots it once (`agent/redact.py:76`). The bridge is duplicated in `main.py:568`, `cli_config_load.py` and `gateway/run.py`.
- `HERMES_YOLO_MODE` must be set before `approval.gate` freezes `_YOLO_MODE_FROZEN`. It is set in 4 places (`main.py:2597,2844,3255,1502`).
- From flags (`main.py:2672-2683`) and launch paths: `HERMES_IGNORE_USER_CONFIG`/`HERMES_SAFE_MODE`/`HERMES_IGNORE_RULES`, `HERMES_ACCEPT_HOOKS`, `HERMES_SESSION_SOURCE[_EXPLICIT]`, `HERMES_DEFER_AGENT_STARTUP`, `HERMES_FAST_STARTUP_BANNER`; `TERMINAL_*` is bridged from config in 3 places (§6).
- The malloc arena cap must run before any thread exists (`main.py:582`). The truststore must be installed before the first HTTPS client.

**In-memory caches (module globals):**
- Config: `_LOAD_CONFIG_CACHE`, `_RAW_CONFIG_CACHE`, `_LAST_EXPANDED_CONFIG_BY_PATH`, the `config_effective` and `config_strict_read` caches, and `_ENV_FILE_CACHE` (`config.py:173-190`).
- Home: `_HOME_KEY_CACHE`, `_default_hermes_root_memo` (single slot), `_HERMES_HOME_ENSURED`, and 15+ per-home dicts elsewhere.
- `_EARLY_INTERFACE_CACHE` (`main.py:162`), `_cached_version_info` (`version_info.py:305`).
- Locks: `_CONFIG_LOCK` and `CONFIG_MUTATION_LOCK`, two in-process RLocks.
- The `.env` flock and the auth flock work across processes.
- **config.yaml has no cross-process lock** (`config_migrations.py:101-102` says so). A CLI `config set` racing the gateway or dashboard can lose an update.

**On-disk state written by startup on read-only commands.** Even `hermes --version` on an empty home creates `cache/scratch/.last_prune`, `logs/` and `source-checks/`, and spawns a detached prune child (profiles helper, from `hermes_bootstrap.py:749` and `hermes_constants.py:1271`). `load_config` calls `ensure_hermes_home`, which creates 11 directories plus SOUL.md, and writes a "good" backup on each fresh parse (`config.py:2075,2104`). `boot_bootstrap` writes a once-per-revision record under a lock (`boot_bootstrap.py:271-304`).

**State machines (implicit, with no enum):**
- **Profile lifecycle:** absent → (create: staging + publish) → live → (delete: tombstone `incomplete` → rmtree → `deleted`) / (rename: old name gets `incomplete`, new name's record cleared). A retired home is guarded by a process-wide `sys.addaudithook` on `os.mkdir` (`hermes_constants.py:534-587`) that can never be removed.
- **Active profile:** file absent (default) or a name. Consumers disagree on which root's file they read (`_warn_profile_fallback_once` reads the platform default's file, `hermes_constants.py:216`).
- **Boot maintenance per revision:** identity = git HEAD (subprocess) or stamp. Record states: unknown → running (lock) → done | owed-steps. Owed steps are retried on every start, and `_recheck_default_plugins` runs on every start (`boot_bootstrap.py:271-330`).
- **Config read:** fresh parse → cache hit (stat tuple + racy digest) | parse failure → serve last-known-good plus a warning (`config.py:176,2050-2136`).
- **REPL turn** (`cli_tui_runtime_mixin.py:44-205`): idle → held behind the gateway `/queue` → routed (file drop / resume pick / `!` / slash / chat) → running → streaming → interrupted (Ctrl-C hard interrupt, busy redirect, inline `/stop`) → settle and drain the interrupt queue. Modals are parallel `_X_state`/`_X_deadline` pairs (approval, clarify, sudo, secret, slash_confirm, connection). Their priority is encoded only in the order of the Ctrl-C and Esc handlers (`cli_tui_mixin.py:934-959,1086-1103`).
- **Nous token** (`auth_nous.py:1307-1420`): missing → relogin; guest → anon re-exchange; expiring within 120 s → refresh POST → ok | retryable (5xx/429) | quarantine (`invalid_grant`/401/403: strip tokens, mark error, delete the shared store, drop pool rows). The other providers each have their own, inconsistent copy, and Codex never quarantines.

**Implicit invariants nobody enforces in one place:**
- No hermes module may import before the profile override, except the bootstrap and early-recovery code (`main.py:344,531-533`).
- `process_command` runs on two threads: the process loop, and the UI thread for inline `/model /steer /queue /bg /btw /pause /stop` (`cli_tui/inline_commands.py:17-27`). Handlers must be thread-safe, and nothing documents that.
- `auth.json` is written before config in `_update_config_for_provider` (`auth.py:2254-2258`). A crash between the two writes leaves `active_provider` and `model.provider` disagreeing.
- Credentials copied into up to three stores (profile, root, shared Nous) are kept consistent by a three-way pool merge plus `auth_oauth_grants` (879 lines of heal code).
- Registration order of `_build_cli_parser` is the `--help` order (`main.py:3010`), and `_BUILTIN_SUBCOMMANDS` (`main.py:2477`) must mirror it by hand (see §7).

## 5. Bloat map (ranked by estimated lines saved in this scope)

| # | Item | Evidence | Est. lines |
|---|---|---|---|
| 1 | One slash registry served by 5+ dispatch tables and 3 handler sets (CLI mixins, gateway `slash_commands_*` 4,056, TUI `methods_slash`/`slash_worker` ~1k, which runs a headless HermesCLI) | `cli.py:1133-1168`; `gateway/run_busy.py:1194`; `tui_gateway/slash_worker.py:111-143`; shared executor covers 5 of 91 commands (`slash_exec.py:178-183`) | 5,000–7,000 (half on the gateway/TUI side) |
| 2 | HermesCLI as 21 mixins of one class: 207 attributes born in `CLIInitMixin`, 378 `getattr(self,…)` guards, 383 `except Exception` | REPL helper `attrs.py`; split history 0904bc7ea2, eb74a00c71 | 2,000–3,000 (with the defensive clutter) |
| 3 | Comment and docstring archaeology: REPL 6,036 lines (18%), models ~3,800, config 803 in `config.py`, `config_defaults.py` 1,566 comment lines, duplicated paragraphs (`env_loader.py:1039-1064`, `cli.py:1196,1416`) | `wc`/`cnt.py` | ~5,000 |
| 4 | Schema written 3×: `config_defaults` comments, `cli-config.yaml.example` (2,475), docs | `config.py:507-521` | 3,900 (1,566 in Python) |
| 5 | Every-start update-recovery chain: 7 independent "did an update go wrong" checks (`_early_recovery` 1,769, bootstrap torn-update step, `venv_sync.prepare_launch`, bytecode sweep, update debts, `boot_bootstrap` 372, `check_runtime`), plus the frozen updater surface (`old_updater_main` 159, `_old_updater` 279, `main.py:668-749,1913`). Owned by the update subsystem, paid for here | `main.py:26,3193-3220`; `hermes_bootstrap.py:627-747` | ~3,500 if updates become an atomic directory swap |
| 6 | Pre-gateway local fallbacks in the REPL: `connection_for(cli) is None` branches, local `/bg` building an `AIAgent`, agent-runtime prewarm importing `run_agent`+openai in a `GatewayAgent` process | `cli_commands_mixin.py:1185-1215`; `cli_tui_runtime_mixin.py:391-403`; 107 "main's" references | 1,500–3,000 (guess) |
| 7 | Test-shaped indirection: `auth.py:38-110` re-exports ~120 names, `OAuthProviderFlow` resolving callables via `globals()` (`auth.py:1917`), the `main.py:1657` lambda table, eager `model_setup_flows` imports kept "so monkeypatches intercept" (`main.py:616-638`), `runtime_provider._rp()` (65 sites), `PYTEST_CURRENT_TEST` and `"pytest" in sys.modules` checks in production (`auth.py:485`, `banner.py:262`) | auth helper | ~2,500 |
| 8 | Two model-picker stacks (`model_setup_flows*` 2,540 vs `model_switch_providers` 1,562). "Has credentials" exists in 3 versions; provider lists are built in 4 places (`provider_catalog.py:65`, `models.py:825`, `msp.py:1236`, `main.py:1770`) | `msp.py:443` "Mirrors _model_flow_nous" | ~1,800 |
| 9 | Config loader/writer sprawl: 7 read entry points + `cli_config_load` + 6 private `_load_config` wrappers; 9 writer functions; 5 caches | config helper §4.2/§4.4 | ~1,400 |
| 10 | Six copies of the OAuth refresh POST and error classification (Nous `:842`, Codex `:477`, xAI `:417`, MiniMax `:236`, Qwen `:64`, PKCE `:124`); two loopback handlers; seven portal-URL resolvers | auth helper | ~1,100 |
| 11 | Migrations: 17 of 32 steps are "drop key" or "rewrite stale default" rows; `deepcopy` per step | `config_migrations.py:933-1091` | ~1,000 (1,396 → ~350) |
| 12 | Credential triplication: root fallback and write-through, shared Nous store, forked-grant heal (`auth_oauth_grants` 879), three-way merge (`auth.py:952-1113`) | auth helper | ~900 |
| 13 | Provider identity declared in 5+ tables (auth rows, `providers.py` overlay, `models_catalog_static` aliases and labels, `model_normalize`, 38 plugin `ProviderProfile`s) | stepfun aliases at 5 sites | ~900 |
| 14 | `hermes_logging` per-record home routing (one process, many homes) | `hermes_logging.py:282,350-378,662-813` | ~670 |
| 15 | Scratch prune with process and worktree reaping (25 of 28 commits are fixes) | `git log -- hermes_constants_scratch.py` | ~600 |
| 16 | Misplaced content in `hermes_constants.py` (reasoning effort, Node discovery, OpenRouter, WSL, IPv4) | `hermes_constants.py:678-786,1360-1644` | ~450 (moved, not deleted) |
| 17 | Overlapping home-entry lists: clone strip, export include/exclude, credential paths, 2 marker lists, 2 subdirectory lists | `profiles.py:46-278,2108`; `hermes_constants.py:363,449`; `config.py:560` | ~300 |
| 18 | `main.py` launch variants: `_try_termux_fast_cli_launch`, `_try_termux_fast_tui_launch`, `_try_fast_chat_launch` and `_try_fast_serve_launch` re-implement "is this certainly chat/serve" four times, because the full parser is slow | `main.py:2764-2944` | ~250 (disappears once dispatch is lazy) |
| 19 | `hermes_scope` fold/replay plus `legacy_switch`, for 162 unpaired `set_hermes_home_override` calls | `hermes_scope.py:266-330` | ~230 |
| 20 | Plugin-manifest env scan at `hermes_cli.config` import: parses 21 `plugin.yaml` files to fill a display table | `config.py:3512-3700` | ~190 |
| 21 | Three config→`TERMINAL_*` env bridges with different key sets | `config.py:1848`; `cli_config_load.py:84`; `gateway/run.py:1835` | ~170 |
| 22 | Dead code (proof: `rg` across the tree including tests): `REQUIRED_ENV_VARS={}` and its prompts (`config.py:629,1231,3439`); `ENV_VARS_BY_VERSION` below the v12 floor (`:619`); `refresh_nous_oauth_pure` (0 callers); `_prompt_int_setting`; `_BORROWED_MODEL_PROVIDERS=frozenset()` loops (`models.py:1007,1066`); `node_tool_runnable` and helpers (`hermes_constants.py:696-731`, tests only); `main._exit_after_oneshot` (tests only); `_SLASH_DISPATCH["exit"]`; the `"rl"` command in `_AGENT_COMMANDS` (`main.py:2548`; no `add_parser("rl")` anywhere); `hermes login`'s 9 flags | as listed | ~400 |
| 23 | Qwen OAuth: the service was discontinued 2026-04-15 (`auth_qwen.py:22-26`), yet it is wired into ~25 modules | product decision | ~300 |

**Constraint that blocks a lot of this deletion.** `tests/compat/old_updater_surface.json` freezes 605 module→name entries that already-shipped `hermes update` processes import from the NEW tree after the checkout swap. "Deleting a bare name bricks every release that loads it, mid-update." 46 of those names are in `hermes_cli.config*`, and a list of `main.py` attributes is resolved lazily through `main.py:1883-1923`. The lead must decide how the rewrite is reached: either ship a bridge release that still serves the surface, or ship the rewrite as a fresh install. Most of rows 5, 7 and 22 depend on that decision.

## 6. Conflicts

- **Checkout identity ("which revision am I") is computed 5 ways:**
  - `main._read_git_revision_fingerprint` parses `.git` by hand (`main.py:790`; used by the bytecode sweep, `gateway/code_skew.py:25` and the Termux skills stamp).
  - `boot_bootstrap.read_git_head` runs a subprocess and explicitly says not to hand-parse (`boot_bootstrap.py:38-50`).
  - `version_info._git_version_info` runs 7 git commands (`version_info.py:218`).
  - `banner.py:238` and `source_check._read_checkout` run their own git calls.
  - `update_cmd_git._git_stdout`.
  - Result: `--version` spawns git 16 times, 3 of them `rev-parse HEAD`.
- **`main.py` is both an entry point and a library.** Gateway, TUI gateway and ACP import it for `_has_any_provider_configured` and friends (§3), which runs entry-point side effects inside a server process. `main.py:506-509` adds a `sys.modules` alias to avoid running them twice under `-m`, which shows the hazard is known.
- **"Is a provider configured?" has 5 predicates:**
  - `main.py:938`, also used by `gateway/session_readiness.py` and `tui_gateway/methods_config.py`
  - `setup.py:712`
  - `welcome_trial.py:35`
  - `setup_migration.py:14`
  - `free_tier_bootstrap.py:149`
  - Plus `resolve_provider` vs `list_authenticated_providers`, which disagree on borrowed `~/.claude` credentials. Observed `status` output: `Provider: Auto` next to `Providers: Anthropic`.
- **Profile identity travels on 3 channels:** ContextVar (`hermes_scope.py:233`), `os.environ["HERMES_HOME"]` (~152 raw reads in 108 files), and `_PINNED_PROCESS_HERMES_HOME` (`hermes_constants.py:299`). There are also the `HERMES_PROFILE`/`HERMES_PROFILE_NAME` labels.
- **Root resolvers disagree:**
  - `get_default_hermes_root` uses realpath "under native" (`hermes_constants.py:134`).
  - `profile_layout_root` is lexical (`:145`).
  - `get_active_profile_name` resolves `relative_to` (`profiles.py:1978`).
  - `profile_name_for_home` (`:404`).
  - `_startup_fast._default_home` ignores the suffix and Windows (`_startup_fast.py:140`).
  - `dashboard_procs._hermes_home_for_pid` re-implements the profile override without casefold or the `--` stop.
  - More than 20 sites re-derive `parent.name == "profiles"` (profiles helper §4.1). This is the bug class behind the last three commits.
- **Config vs env:**
  - `terminal.*` vs `TERMINAL_*`: `config set` writes both, and `.env` is then overridden by config again (`env_loader.py:1056-1065`).
  - Root scalars are exported to env (`env_loader.py:665`).
  - The turn limit lives in 3 places: root `max_turns`, `agent.max_turns`, `HERMES_MAX_ITERATIONS`.
  - The prefill file lives in 3.
  - Fallback is `fallback_providers` vs legacy `fallback_model`, yet `save_config` still seeds a `fallback_model:` example (`config.py:2152`).
  - Platform settings live in up to 5 places (`config.py:2974-3016`).
  - CLI defaults differ from `DEFAULT_CONFIG`: `display.streaming`, `cli_refresh_interval` and `openrouter.min_coding_score` (`cli_config_load.py:124-130`).
- **Active provider has 3 sources:** `auth.json active_provider` vs `model.provider` vs `HERMES_INFERENCE_PROVIDER`, with precedence differing between `runtime_provider.py:622` and `main.py:1785`. Logout sets `model.base_url` to the OpenRouter URL (`auth.py:2326`).
- **Command availability has 4 sources:** registry flags, `gateway_config_gate`, `desktop=`, and hardcoded CLI checks. Busy policy: the registry `busy_policy` drives the gateway, but the CLI hardcodes `steer/queue/bg/btw/pause/stop/model` (`cli_info_mixin.py:506-521`), so 19 registry-busy commands queue in the CLI instead.
- **Built-in command names live in 3 places:** registrations in `_build_cli_parser`, `_BUILTIN_SUBCOMMANDS` (`main.py:2477`), and `_RUNS_IGNORING_CONFIG` (`main_ignored_config.py:15`). They drift (§7).
- **Threading:** prompt_toolkit's loop on the main thread, a process-loop thread polling at 10 Hz, an agent thread per turn, and stream callbacks into rich through `patch_stdout`. Module-global output history is mutated from several threads (`cli.py:626-630`).

## 7. Misaligned execution

1. **`hermes webapp` pays for plugin discovery it does not need.** `webapp` was registered (463af9d5c7) but never added to `_BUILTIN_SUBCOMMANDS` (`main.py:2477-2495`), so `_plugin_cli_discovery_needed()` (`main.py:2510`) returns True and every `hermes webapp …` runs full plugin discovery. Measured at load average about 7: `webapp --help` 879 ms vs `webhook --help` 372 ms (best of 7). `help` is in the set but is not a command.
2. **Phantom `"rl"` command.** It appears in `_AGENT_COMMANDS` and in two `{None,"chat","rl"}` checks (`main.py:2548,2578,2663`), but no parser registers `rl`. The branch is dead.
3. **`--version` with `-p` loses the fast path.** `-p X --version` misses `try_fast_version` (`main.py:250`, which runs before the profile override at `:510`). It loads 820 modules instead of 327, scaffolds the profile home, and writes `installs/<key>/.install.lock` (profiles helper, measured).
4. **`--profile=X` is unvalidated** (`_parser.py:471`). It gives exit 1 with a different message, where `-p X` gives exit 2.
5. **Scratch export runs before the profile override** (`hermes_bootstrap.py:749` vs `main.py:514`). A profile run first creates and prunes the root's scratch dir.
6. **The update-check cache cannot skip the expensive part.** The cache key needs `_read_checkout` (several git spawns) before it can look up the cache (`source_check.py:666-686`), so the "6-hour cache" never avoids the subprocesses.
7. **`hermes status` asks systemd the same question 3 times.** It runs `systemctl is-system-running` 3 times and 5 `systemctl` processes in total, with no memo (`hermes_cli/gateway.py:1919-1936`, through `_gateway_state`; stack from `audit_stack.py`). It also runs 7 git spawns via plugin `requires_hermes` → `get_version_info` (`plugins_manifest.py:467-509`).
8. **Docstring and floor disagree.** `_parse_cli_args` says it works around bpo-9338 "on Python <3.11", but `requires-python` is `>=3.11` (`main.py:3119-3156`, `pyproject.toml:15`). Every parse with a subcommand token runs argparse speculatively under redirected stdout. Whether 3.11+ still needs this is unverified (guess).
9. **Config settings that do nothing:**
   - `display.show_cost` is never read (`config_defaults.py:877`).
   - `discord.allow_any_attachment` is a no-op.
   - `smart_model_routing` is written only by `setup_quick.py:302`.
   - The required-env prompts can never print (§5 row 22).
10. **Read-only commands that write:**
    - `get_qwen_auth_status` rewrites `~/.qwen/oauth_creds.json` without a lock (`auth_qwen.py:154`).
    - `hermes auth status` can heal and write the pool (`auth_commands.py:811`).
    - The `/model` picker's read path writes `custom_providers[].models` (`model_switch_providers.py:29-67`).
11. **Two Nous login flows.** `hermes model`'s Nous device login reads `HERMES_PORTAL_BASE_URL` raw and builds TLS settings ad hoc, bypassing `_resolve_verify` (`auth_nous.py:1668`); `run_sign_in` does both correctly.
12. **`hermes model --refresh` clears only `provider_models_cache.json`** (`models.py:2052`), contrary to `model_catalog.py:413`.
13. **`hermes logout` rejects providers the code supports.** It accepts only 3 providers (`subcommands/logout.py:14`), so the unknown-provider guard in `auth.py:2358` is unreachable, and `qwen-oauth`/`minimax-oauth` logout is reachable only through `hermes auth logout`.
14. **Slash-command mismatches:**
    - TUI `/models`, `/rename`, `/effort` are answered by `_LIVE_SLASH_OUTPUT` (`tui_gateway/methods_slash.py:373-375`) but are unknown in the CLI.
    - `_SLASH_BUILTINS["focus"]` can never be reached (retired-name check first).
    - `hermes skin set` promises a live apply that no CLI watcher performs (`skin_cmd.py:3-5`, guess).
15. **`main.py` imports the whole provider-setup and updater surface at module top.** That costs about 70 ms of `--help` for code only `hermes model`/`hermes update` use (`main.py:616-757`).

## 8. Performance

**Measured** best of 7 on the baseline venv with the baseline home, at load average 7–12, using `/home/dev/workspaces/_refs/b.sh`:

| Run | Time |
|---|---|
| `python -S -c pass` | 7 ms |
| `python -c pass` (site + editable finder) | 16 ms |
| `import hermes_bootstrap` | 53 ms |
| `import hermes_cli.config` | 83 ms |
| **`--version`** | **184 ms** |
| **`--help`** | **365 ms** |
| **`status`** | **1,285–1,296 ms** |

These match the lead's 175 / 357 / 1,249 ms. Phases come from `phase_time.py`, which wraps each `main()` step.

**`hermes --version` (184 ms).**
- Interpreter and site: 16 ms.
- Imports: ~94 ms across 326 modules (`-X importtime`, top-level cumulative):
  - `hermes_cli.config` 32 ms, imported only for `detect_install_method` and `recommended_update_command` (`_startup_fast.py:245,263`).
  - `hermes_bootstrap` 28 ms (PM activation, `pathlib`/`dataclasses`/`inspect`).
  - `hermes_cli.banner` 15 ms, which pulls `source_check` and ruamel through config.
  - `site` 8 ms, `hermes_platform.resolver` 3 ms.
- **16 git subprocesses, ~60–70 ms** (`audit_run.py`): 7 from `version_info` (`rev-parse`, `branch`, `log`, `status --porcelain -uno`, `tag --merged`, `describe`, `rev-parse --short`) and 9 from `check_for_updates` and the banner (`config --system/--global safe.directory`, `rev-parse origin/main`, `rev-list --count`, `remote get-url`, `status --porcelain`, …).
- No network. The "fast path" is fast only at the Python level, and it creates home directories as a side effect (§4).

**`hermes --help` (365 ms; 810 modules, 372 of them first-party).**
- Interpreter 16 ms.
- `main.py` module body: **~120 ms**. That is the bootstrap, early recovery, the config import, the dotenv load, the effective-config parse, `setup_logging`, and the eager imports of `model_setup_flows*` and `main_*` (`main.py:616-757`).
- `main()`: **~170 ms**:

  | Step | Time | Source |
  |---|---|---|
  | `install_truststore` (imports truststore + ssl and injects the OS trust store, though `--help` makes no TLS call) | 29 ms | `agent/ssl_verify.py:38` |
  | `_recover_update_debts_on_startup` | 16 ms | `main_install_repair.py:189` |
  | `maybe_run_boot_bootstrap` (a `git rev-parse HEAD` subprocess plus `_recheck_default_plugins` on every start) | 22 ms | `boot_bootstrap.py:38,307` |
  | **`_build_cli_parser`** | **99 ms** | 73 groups and 342 subparsers. Builders import handler modules while building: `hermes_cli.bundles` 27 ms (→ `agent.skill_bundles` → `persistence`), `secrets_cli` 12 ms (rich), kanban 13 ms, `update_cmd` 11 ms, `requests`/`urllib3` ~28 ms, `agent.redact` 18 ms, `agent.lsp.cli` 4 ms |
  | parse | 1.5 ms | |
  | `print_help` | ~8 ms | |

- Root cause: argparse needs the whole tree built just to print help, and the builders are not lazy. The four `_try_fast_*` launchers (`main.py:2764-2944`) exist only to dodge this tree.

**`hermes status` (1,290 ms; prints 10 lines).**
- Startup as for `--help`: ~290 ms.
- `run_command`: ~775 ms (phase timer). The breakdown below comes from cProfile on a loaded host (absolute times inflated):
  - Importing `hermes_cli.status` pulls `auth` (~47 ms), `models` (`models_catalog_static` runs `_codex_curated_models()` and plugin catalog sync **at import**, `:213,672`), and `runtime_provider` → `agent.session_client_env` → `tools.code_execution_env` → `tools.terminal_tool` → `approval.gate` → `approval.detection.patterns` (~366 regex compiles). That whole chain exists to get one `is_secret_env_name` (`agent/session_client_env.py:20`).
  - The `Platforms:` row → `load_gateway_config` → plugin discovery (imports plugin modules). Each plugin's `requires_hermes` check → `get_version_info` → 7 git spawns.
  - The `Providers:` row → `list_authenticated_providers`. On a warm second call it still makes `load_pool` ×89, `_load_config_impl` ×104, `_load_auth_store` ×296 and `resolve_provider` ×27 calls; nothing memoises per command. `_overlay_has_env_creds` imports `google.auth` through `agent.vertex_adapter` (~159 ms on the loaded host). Decoding the 6.9 MB models.dev JSON costs ~0.25 s.
  - The `Gateway:` row: 5 `systemctl` spawns (3× the same `is-system-running`).
- Subprocesses in all: ~15. File opens: 2,743. The run hits the network on a cold cache (models.dev and the catalog manifest).

**Other hot-path costs:**
- The log record factory calls `get_hermes_home().resolve()` on **every LogRecord** (`hermes_logging.py:282`): 10 → 74 µs per record, 146 µs with a symlinked home.
- The audit hook adds a Python call to every audit event in the process.
- A `load_config()` cache hit costs 0.5–0.7 ms, almost all of it a defensive deepcopy of the 976-leaf tree. With no `config.yaml` there is no signature, so every call rebuilds.
- `save_config` on a 134 KB file takes 166 ms (ruamel round-trip).
- Building the slash registry localizes descriptions at import by parsing 22 i18n YAML catalogs (118 ms; `commands_completion.py:19`).
- `import cli` loads 912 modules. 495 ms of `cli_commands_mixin`'s import comes from a single line, `cli_commands_mixin.py:33`, which imports `agent.turn_context` → `credential_pool`: the agent stack inside a thin client.
- The REPL process loop polls at 10 Hz. `@file` completion runs `rg --files --sortr=modified` on a 5 s TTL.

## 9. Proposed shape

**Core data types.** Each is parsed once at the edge and frozen.
- `Invocation(argv, profile_flag, command_path, flags)`: a stdlib argv scan that is total over argv. It replaces `scan_profile_flag`, `command_argv`, `_first_positional_argv` and the four fast-launch guesses.
- `HomeLayout(root, profile, home)`: resolved once from `(environ, Invocation, sticky file, fixed_identity)` by one pure function that encodes the `..`/symlink rules. Every path is a derived property, with one entry table classifying identity / credential / history / runtime / export entries. It is passed explicitly; nothing mutates env, and code uses `ProfileScope` with-blocks only.
- `CommandSpec(name, aliases, help, args: tuple[Arg,...], handler: "module:attr", needs: {config, agent, plugins, tty})`: a static table, one row per command and subcommand. `--help`, completion, `_BUILTIN_SUBCOMMANDS`, the ignore-config allowlist and the docs are all generated from it. argparse, if used at all, is built only for the selected command path.
- `Config(defaults, user_raw, managed)`: an immutable layered mapping from a typed schema. One `load`, one `update(fn)` under an flock (this fixes the lost-update race), and one importer for v12–v57 files.
- `Provider` (one table: aliases, URLs, key envs, api_mode, `auth: ApiKey|OAuth(spec)|External|AwsSdk|Vertex`, catalog), `CredentialStore` (one `auth.json` per profile, CAS on token generation), and `OAuthSpec` with one engine.
- `CommandDef` (slash): a single registry and a single dispatcher on the gateway side, returning `CommandReply(text, data, effects)`. The REPL, TUI and messaging surfaces only render.
- `InstallIdentity`: a stamp file written by install/update (for git checkouts, recomputed when `.git/HEAD` or the ref mtime changes). It is the only "which revision" source, read by `--version`, boot maintenance, code-skew and bytecode logic, with no git at runtime.

**Modules (rough lines):**

| Module | Lines | Job |
|---|---|---|
| `entry.py` | 250 | Order: Windows stdio → `Invocation` → `HomeLayout` → `InstallIdentity` check (one stamp compare replaces the 7 recovery checks) → look up `CommandSpec` → import its handler |
| `commands/table.py` + `commands/help.py` + `completion.py` | 900 | Table data and generated help/completion |
| `home/` | 700 | Layout, scope, profile store, tombstones as an `Enum`. Only `create` makes a home, which removes the audit hook |
| `profiles/` | 1,400 | CRUD, archive, clone (distribution/channels/identity ~1.8k stay as features, plugin candidates) |
| `config/` | 3,500 | Schema data 1.5k, loader/writer 450, dotenv 300, importer 350, CLI 450, managed + secret refs 300, env bridges 100 |
| `auth/`, `models/`, `setup/`, `free_tier/`, `fallback/` | 7,500–8,000 | Per the helper's design |
| `repl/` | 4,000 | Objects, not mixins (`app`, `keys`, `input`, `turn` with an `Enum`, a modal stack, `pickers`, `render`, `statusbar`, `banner`), plus `skins.py` with 9 YAML data files |
| `slash/` | 4,000 | Registry, dispatcher, handlers, shared with gateway and TUI |
| `doctor/` + `status.py` + `logs.py` | 2,000 | `status` reads config, `auth.json` and the pool once each; no imports of tools/approval/persistence; no network unless `--deep` |
| `logging.py` | 400 | Handler per bound scope; home captured at bind |
| `boot.py` | 250 | Windows stdio/VT/cwd-exe and path hardening (PM activation belongs to `pm`) |
| `yaml.py`, `time.py`, `dir_acl.py`, `watchdog.py`, `scratch.py` | ~1,100 | |
| `hermes_platform/` | ~2,000 | Mostly unchanged; off the hot path |

**Target:** about 28–30k lines for this scope versus 128k today, ≈77% smaller. About 2k of that is the slash-handler share that today is duplicated on the gateway/TUI side.

**Startup budget** (guesses grounded in the floor of 16 ms):
- `--version` ≤ 30 ms: stamp read, no git, no config import.
- `--help` ≤ 50 ms: table render, no handler imports, no truststore.
- `status` ≤ 150 ms: one config, auth and pool read; cached catalogs only; one memoised systemd probe.
- Bare `hermes` to first prompt ≤ 250 ms: prompt_toolkit plus the registry, with no agent-stack imports.

**Contracts that constrain the shape:**
- Every command, flag, alias and exit code in §2.1. Help text order is user-visible, so the table keeps registration order.
- `-p` accepted anywhere before `--`, plus the sticky-profile rules, the supervisor/s6/Desktop exemptions, sudo fallback, and `..`/symlink semantics (§2.2).
- The config schema, merge, interpolation and write-preservation rules, and importing every v12–v57 file (§2.3).
- The `auth.json` schema, lock file location and lock order, while other processes (an old gateway) may still write it (§2.4).
- Slash names, aliases and retired names; key bindings; paste/history paths; skin YAML (§2.5).
- `HERMES_REDACT_SECRETS` must stay unchangeable mid-session (`agent/redact.py:69-76`): pass it explicitly at boot, not as an import-time env snapshot.
- **Open decisions for the lead:**
  1. The old-updater frozen surface (605 entries, §5): bridge release or fresh install.
  2. Whether the classic layout (`display.cli_layout: classic`), Qwen OAuth, the shared Nous credential store and the remote config backend (`config_backend.py` + 1,732-line plugin) stay.
  3. Whether a non-profile home under `~/.hermes` keeps mapping to the native root (profiles helper §5 table).
