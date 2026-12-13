# cli-migrate: `hermes migrate` and `hermes egress` (worktree _refs/wt2/cli-migrate, branch rw/cli-migrate)

MERGE POINT: f512802dcd377fd1e93ec95a1bde07241995b6d6 (rw/cli-migrate after the review fixes, merged with rewrite/first-principles 697513e950; checks.sh output identical to that base)

Scratch: `_refs/tmp/cli-migrate/` (`mh.sh ROOT ARGS` runs main's hermes, `rh.sh ROOT ARGS` the rewrite's, both with
HERMES_HOME=ROOT/home HOME=ROOT/user). Venv built with `--no-extra silk` (pilk needs clang; unrelated).

## What main has (recovered intent)

### migrate (hermes_cli/subcommands/migrate.py, migrate.py, setup_agent_import.py, xai_retirement.py, relay_plugin_migrate.py)
"8 importers" = 6 agent importers + `xai` + `relay`. The 6 agent importers are NOT in main's core: since the
left-core move they live in the catalog plugin `agent-importers` (hermes-official-plugins@f814c83, ~6.6k lines,
`hermes import-agent <agent>`). Main's core only: detects, installs/enables the plugin, runs it in a child.
- bare `hermes migrate`: detect the 6 sources under $HOME (first dir found wins; grok-bot also `Downloads/grok-bot-export*`).
  Found and interactive (HERMES_NONINTERACTIVE unset): offer (header "Coming from another agent?", info lines,
  `Import your setup from X or Y?` / "any of them" when >2, default yes, EOF = default), checklist when >1 (non-tty:
  all), ensure plugin, run each pick's child with from_setup False (no --migrate-secrets, no --from-setup). Not found
  or non-interactive: one info line `Found: A, B. ` / `No other agent setup found on this computer. ` + `Import one
  with: hermes migrate openclaw, ...`. Exit 0 always.
- `hermes migrate <agent>`: ensure plugin (present -> `cmd_enable` "Plugin 'x' is already enabled." / "✓ Plugin x enabled.";
  missing -> catalog install brief), then child `hermes [--profile default] import-agent <agent> [--dry-run]
  [--overwrite] [--yes] [--activate-routines] [--migrate-secrets] [--source <expanduser>] [--bot N]...`; root home
  passes `--profile default` so a sticky active_profile cannot redirect. Child exit 2 -> update plugin once, retry;
  still 2 -> warning naming `hermes plugins update`; other non-zero -> "stopped with errors"; exit 1 if non-zero.
  Plugin missing and install fails -> warning, exit 1.
- `xai`: scan principal.model, auxiliary.*.model, delegation.model, tts.xai.model, plugins.image_gen.xai.model for
  8 retired ids (prefix x-ai/ xai/, case-insensitive); dry-run prints list + guide + hint; --apply round-trip rewrite
  (comments/order kept), non-reasoning variants add reasoning_effort "none", backup to backups/config (reason
  pre-migrate-xai) unless --no-backup, atomic write keeping mode, drop other access.
- `relay`: legacy HERMES_NEMO_RELAY_ATIF_*/ATOF_* in .env -> relay-plugins.toml + HERMES_NEMO_RELAY_PLUGINS_TOML,
  legacy lines commented `# migrated to relay-plugins.toml: ...`; skips: no .env / no legacy vars / TOML var already
  set / no exporter enabled. Validation through nemo_relay (not a rewrite dependency).

### egress (hermes_cli/proxy_cli.py, agent/proxy_sources/iron_proxy.py, terminal_backends/docker_egress.py)
Policy: `proxy.*` in config.yaml (enabled, tunnel_port 9090, auto_install, credential_source env|bitwarden,
enforce_on_docker, allow_env_fallback, upstream_deny_cidrs, extra_allowed_hosts). State in `<home>/proxy/` (0700):
ca.crt (0644)/ca.key (0600), proxy.yaml (0600, iron-proxy v0.39 schema), mappings.json (0600, version 1 tokens),
management.token, iron-proxy.pid/.nonce, iron-proxy.log, audit.log. Enforcement: Docker backend only ("Scope:
Docker backend only in this release"): CA mount, HTTPS_PROXY/HTTP_PROXY/NO_PROXY/CA-bundle env, proxy tokens under
provider names + aliases, --add-host host-gateway, reuse label fingerprint; refuses to start (enforce) on half-set-up
state; collision guards on docker_forward_env / docker_env / docker_extra_args. The rewrite's
`tests/property/test_gateway_egress.py` is the gateway reply write-log (outbound messages), unrelated to iron-proxy.

## Fix history mined (property tests)
- ae1bfa1806 GOOGLE_API_KEY alias collapses into one GEMINI mapping; 0600 from creation (no chmod-after).
- 86fcb2fe5f x-api-key providers (match_headers) + management reload listener at tunnel+2.
- 578c7aeae4 every egress-written env name is critical in collision checks (not a suffix heuristic).
- 10c30c8264 docker_extra_args env flags scanned under pflag shorthand (-iteNAME=v, -eNAME, --env=).
- b534f4b8c8 credential names matched case-insensitively (Windows getenv).
- 1fcaeb0ab3 / 41e93c0100 Bitwarden error text is escaped (rich markup) in start/setup.
- c6d6538c51 a process reaped mid-probe reads as gone.
- merge_mappings keeps existing tokens unless --rotate-tokens; rotate backs up mappings.json.rotated-<ts>.
- setup never downgrades credential_source bitwarden without --no-bitwarden.

## Checklist
- [x] migrate xai (services/migrate/xai.py; intended difference: scans model.default, REASONS.md row)
- [x] migrate relay (services/migrate/relay.py, tomli-w added at main's pin)
- [x] migrate bare + 6 agents (services/migrate/agents.py, cli/commands/migrate/agents.py)
- [x] egress core in hermes.tools.exec.egress (providers, state, daemon, bitwarden, sandbox)
- [x] egress CLI 9 leaves + group help (cli/commands/egress.py)
- [x] docker enforcement (tools/exec/backends/docker.py) + generated guard properties vs main
- [x] ledger: 19 cli rows + 41 cli-flags rows proven (scratch ledger run on proof-final.log); checks.sh no rise

## Review round (2026-12-13): each finding checked
- BLOCKER holds: the 7 agent paths (bare `hermes migrate` + 6 agents) and their 29 flags would read proven
  against a stand-in. Fixed: `PENDING_CLI` in tests/differential/test_cli_migrate_vs_main.py lists them, the
  ledger (scripts/parity/surfaces/cli.py `_pending`, cli and cli-flags) reads them as failing, and
  `test_the_catalog_importers_still_cannot_install` asserts the gap on the real catalog pin (goes red when the
  plugin installs, so the list cannot outlive it). Ledger now: 12 cli + 12 flag rows provable, 7 + 29 failing.
- D1 holds (no test on argv secrets). Fixed: `test_no_secret_value_is_in_a_docker_argv` (real Docker, a `docker`
  spy first on PATH logging every argv; token, real key and a forwarded secret must not appear). Red on D1.
- D3 holds (reuse label unguarded). Fixed: `test_a_container_from_other_egress_settings_is_not_reused` (same
  conversation, proxy off then on: a different container that holds the token). Red on D3.
- E3 holds (pid-reuse unguarded). Fixed: `test_a_reused_pid_is_ours_only_with_our_nonce[unrelated|carries-the-nonce]`
  differential vs main (a detached `sleep` in iron-proxy.pid: stopped and left alive; with the nonce in its
  environment: ours, and stop ends it). Red on E3.
- SimpleNamespace holds. Fixed: plugins expose typed `install_plugin`, `enable_plugin`, `update_plugins`
  (hermes.plugins.commands; the argparse handlers are thin adapters over them); migrate calls them.
- /status egress section holds. Built: hermes.tools.exec.egress.report (`rows`, `status_text`, `status_section`,
  config read fresh), appended by slash/reports.status (REPL, TUI, desktop) and the gateway's /status with main's
  gating (status-egress alone gets only the egress text; Runtime gained `environ`). Proven: section text vs main's
  `egress_status_lines` over a lifecycle + enabled-not-set-up (test_cli_egress_vs_main.py), REPL pty scenario
  `slash-status-egress` (test_cli_slash_vs_main.py), gateway e2e gating test (tests/e2e/test_gateway_loopback.py).
  `hermes status` (the command) has no egress section in main either (only /status), so nothing to add there.
- Nit relay (inline comment, CRLF, --no-validate): recorded in contracts/intended/REASONS.md (main's own runtime
  loader, python-dotenv, reads `true # on` as `true`; checked).
- Nit xai quoting: recorded in REASONS.md; docstring corrected. Not fixed: matching ruamel's re-emission would
  need a second YAML writer beside the kernel's Document.
- Nit painter: fixed, one `hermes.cli.paint` used by migrate, status and mcp. relay's raw `\033[1;33m` kept: main
  prints it unconditionally (hermes_cli/relay_plugin_migrate.py:218), so it is parity.
- Nit egress.setup isinstance on user config: fixed, reads the typed ProxySection (main reads the effective config too).
- Nit xai.scan walking to_dict: rejected. scan is the boundary that turns config into `Issue`s; the slots include
  `auxiliary.<any name>`, and main's scan matches any string there, so a typed view would have to expose the raw
  values anyway.
- Nit hasattr/getattr probes in egress daemon/state: fixed (sys.platform branches).

## Open / operator
- agent-importers plugin is main-API (plugin.yaml); the rewrite refuses it at install
  (`hermes plugins install agent-importers` -> "needs porting to plugin.toml", checked 2026-12-13). Until it is ported
  (hermes-official-plugins + repin, or a port shipped in plugins/), `hermes migrate <agent>` cannot import anything.

## Progress log
- 2026-12-13: built and proven. Tests: tests/differential/test_cli_migrate_vs_main.py (60), test_cli_egress_vs_main.py
  (12, install needs GitHub), test_egress_guards_vs_main.py (2 x 600 generated cases), tests/integration/
  test_tools_exec_docker_egress.py (6, real Docker). Fix replays red: b534f4b8c8, 10c30c8264, ae1bfa1806.
- Gaps seen outside this slice: the rewrite has no boot-time Bitwarden secret injection (`hermes secrets bitwarden`),
  no NeMo Relay runtime, no setup "Coming from another agent?" step, `hermes update` does not run the relay
  migration, `/status` and `hermes status` have no egress section (main's egress_status_section).
- 2026-12-13 (review round): fixes above. Proof on the merged head: slice + touched suites 839 passed, 2 failed
  under load (test_cli_repl_status context gauge, test_gateway_loopback restart), both pass alone and on two more
  runs; per-test log _refs/tmp/cli-migrate/proof-r2-ledger.log (87 passed, 0 failed); scratch ledger: cli 12 proven
  + 7 failing, cli-flags 12 proven + 29 failing (the PENDING_CLI agent paths).
- Base issue: `uv lock --check` fails on rewrite/first-principles itself ("Supported environments changed").
