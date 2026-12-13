# Plan: cli-v1 (W2: every `hermes` command present and working 1-to-1)

Worker `cli`. Worktree `/home/dev/workspaces/_refs/wt2/cli-v1`, branch `rw/cli-v1` (from rewrite/first-principles
bf52a6ce76), wrapper `/home/dev/workspaces/_refs/wt2/cli-v1.sh`. Scratch `/home/dev/workspaces/_refs/tmp/cli-v1/`.
Brief `briefs/WORKER-v1.md`; spec `SPEC-v1.md` W2 (+ W7 note: egress section in `hermes status`). Older plan
`plans/cli.md` (table, typed `Args`, comparison harness). Audit `tmp/audit-1213/cli_tui.md`. No helper agents.

## Merge points
(none yet)

## Scope (from the kickoff, 2026-12-13)
Recount at bf52a6ce76 (`new_tree.py` -> `tmp/cli-v1/out/new_tree.json`): 98 help-only leaves + 10 handlers with a
NotBuilt branch; 74 `raise NotBuilt` sites. Owned elsewhere: sessions maintenance 12 + `sessions browse/delete`
branches and `profile install|update|info` (users), secrets 13 (plugins-v1), uninstall + update (shipping), lsp 6
(out of scope, operator decision 7), tui/repl/chat/oneshot NotBuilt (terminal). Mine: 44 leaves below.

Each item: recover main's behaviour + fix history (notes below), build with typed `Args` (no getattr on args;
config through kernel views), differential vs main on generated scratch homes, ledger row proven.

Correction (advisor): 77 help-only leaves at base (44 mine) + 21 group rows with no handler; group rows count
(main runs something for bare groups). Ledger = `contracts/parity/proofs.toml` + `scripts/parity/ledger.py`
(a differential test whose docstring/argv names the leaf proves it).

### MP-A1 (local, deterministic)
- [x] `clipboard image` (b13da376d9; test_cli_clipboard_vs_main 28 cases)
- [x] `monitoring`, `monitoring status` (b13da376d9; test_cli_monitoring_vs_main 21)
- [x] bare groups: kanban, kanban boards, skills snapshot, skills tap, browser, codex-runtime, security (b13da376d9;
      test_cli_bare_groups_vs_main 7)
- [x] egress section in `hermes status`: nothing to add. main's `hermes status` has no egress section (only `/status`,
      cli_session_mixin.py:373), and `/status` has it already (cli-migrate, hermes.tools.exec.egress.report).
- [ ] `journey`, `journey list|edit|delete`: waits for rw/desktop-v1-star's `hermes.tools.knowledge.journey` (graph +
      mutations, not on the integration branch yet); build the CLI on it once it lands (no second copy).
- plugins pack bare: plugins-v1's (`plugins pack` refuses "not part of this build" in plugins/commands.py:320).
### MP-A2 network leaves
- [ ] `usage` (account limits: Codex/Anthropic/OpenRouter fetch; shared with /usage of slash worker)
- [ ] `send`
- [ ] `debug`, `debug share`, `debug delete`
- [ ] `verify`
- [ ] `console`
- [ ] `webapp register|password` (decide: browser-hosted desktop, not the web dashboard?)
- [ ] `codex-runtime migrate`
### MP-B peer (7): add, dm, list, remove, run, status, stop
### MP-C gateway service (5): enroll, migrate, migrate-legacy, service-status, tickets
### MP-D accounts: portal (5: info, login, open, status, tools), cloud (3: list, transfer, undo), proxy (3)
### MP-E serve; browser close-profile, export-signins; computer-use screen install|start|status|stop
### MP-F doctor `--fix`, `--live`; conditional NotBuilt in doctor (25), status (3), config (5), skin, desktop,
  skills, cron; egress section in `hermes status` (main `egress_status_section`)
### MP-G output drift: auth list (extra pooled credential), insights costs, prompt-size bytes

## Intent notes (main's code and fix history)

## Log
- 2026-12-13 13:20 worktree created at bf52a6ce76.

## From the overall lead (2026-12-13 14:10 UTC): rule for everything left out of v1.0
The operator: "for anything and everything that I am saying that I don't care about and you don't need to implement,
make sure that the proper structures around it are still there and that things fail and degrade gracefully." For each
out-of-scope item that touches your area (list: SPEC-v1.md section 6), keep its typed seam (plugin kind, provider row,
platform slot, runtime interface, command row, config key), give the user one plain message saying it is not available
in this version and what happens instead, never a crash, hang, silent loss or silent behaviour change, leave its stored
data untouched, and prove it with one test. Also added to briefs/WORKER-v1.md.
