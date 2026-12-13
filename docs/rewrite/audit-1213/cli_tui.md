# Audit: the `hermes` command, slash commands, terminal UI, line fallback, Hermes Tern (key `cli_tui`)

Audited 2026-12-13 against `rewrite/first-principles` at `1c755887ac` (last commit 2026-12-12 16:10 UTC) plus the
26 uncommitted files, which I left alone. Five of them are TUI sources (`apps/tui/src/app/{app,commands,queue}.ts`,
`apps/tui/src/run/{app,inputs,menu}.ts`), so I read and built the working tree, not HEAD. The reference is the
frozen `main` at `/home/dev/workspaces/_refs/hermes-baseline` (`770108ef16`). This area does not depend on the
newer `main` checkouts (the Portal redesign only matters to desktop). Hermes Tern's upstream is
`/home/dev/workspaces/_refs/repos/hermes-tern` at `36190fd`.

Scratch, scripts and raw outputs: `/home/dev/workspaces/_refs/tmp/audit-1213/cli_tui/` (`scripts/`, `out/`).
Labels: **verified** (I ran it or read the code just now), **reported** (a document says so: path given),
**inferred** (my reading, not checked).

## Verdict

The command surface is wide, and the built part is fast and mostly matches main. The interactive surface is
much less finished than the release documents suggest.

- **Commands.** All 397 leaf commands and all 1,233 leaf flags exist in the rewrite's table. 297 have handlers;
  100 only print help and exit 69, "not in this build". 6 handlers refuse some forms. Of 24 everyday commands I
  ran on a copy of a real home, 13 gave byte-identical output and 23/24 had matching exit codes. Warm runs were
  2 to 6 times faster.
- **Slash commands, default terminal UI.** Bare `hermes` opens the OpenTUI app. There, 54 of the 84 registry
  commands offered in the terminal reply "/x is not in this build of Hermes yet". That includes /compress,
  /status, /usage, /config, /context, /queue, /undo, /retry, /yolo, /tools, /mcp, /cron, /version and
  /approvals. 2 more (/skin, /redraw) return a protocol error. Two of main's aliases now do something else:
  `/compact` changes display density instead of compacting the conversation, and `/q` quits instead of
  queueing.
- **Unified UI not delivered.** The plan said to delete the Python REPL, prompt_toolkit and the old TUI (plan
  step MP7.4). None of the three was deleted. The rewrite still ships three interactive terminal UIs plus a
  line fallback.
- **Tern.** The port works in its own tests. It is about 2.7k lines against about 38k in upstream's frontend,
  so its feature coverage is not established.

## Numbers

| Metric | Value | Source |
|---|---|---|
| main leaf commands (argparse leaves, aliases counted once) | 397 (plus 56 groups, 45 of which run something with no subcommand) | verified: `scripts/main_tree.py` run with main's venv python through `b.sh` -> `out/main_tree.json` |
| main leaf flags | 1,233 | same |
| Rewrite table: leaves present | 397/397; 0 missing, 0 extra | verified: `scripts/new_tree.py` with `.venv/bin/python` through `n.sh` -> `out/new_tree.json` |
| Rewrite table: leaf flags present | 1,233/1,233 (5 extra) | same |
| Leaves with a handler, no NotBuilt in the handler body | 291 | same (static check of each handler function's source) |
| Leaves whose handler has a NotBuilt branch | 6 (`acp`, `config` 1, `doctor`, `desktop`, `profile` 1, `sessions` 1) | same |
| Leaves with no handler (help only, exit 69) | 100. Largest groups: `secrets` 13/13, `sessions` 12/25, `egress` 9/9, `migrate` 8/8, `peer` 7/7, `lsp` 6/6, `gateway` 5/16, `portal` 5/5, `computer-use` 4/9 | same; per-group table below |
| `raise NotBuilt` sites in `src/hermes` | 73 across 34 files. `doctor` alone has about 30 conditional refusals | verified: `grep -rn "raise NotBuilt" src/hermes` |
| Built leaves referenced by a test that runs main too | 85 (strict: the argv tokens appear together) to 182 (generous: the file quotes the top word and last word) of 297 | verified heuristic: `scripts/diffcov.py` over 200 files (`tests/differential/*` plus tests that use `requires_main`/`b.sh`) -> `out/diffcov*.json` |
| RELEASE.md's handler count | "279 of 397" at `4ce4e89c1d` | reported: `RELEASE.md:56`; HEAD now has 297 |
| main slash registry | 91 commands, 16 aliases (28 CLI-only, 7 gateway-only); plus 20 Ink-only TUI commands | verified: `scripts/main_slash.py` -> `out/main_slash.json`; `ui-tui/src/app/slash/commands/*.ts` |
| Rewrite slash registry | 91/91 names (`src/hermes/slash/commands.json`) | verified: `scripts/new_slash.py` -> `out/new_slash.json` |
| Slash commands that work in the default terminal UI (OpenTUI) | 28 of 84 terminal-offered: 8 handled in the UI, 20 on the server. 54 not built, 2 refused | verified: RPC run below plus static table |
| Slash commands that work in the classic REPL (`--cli`) | 36 of 84 | verified, static (handler table plus `SlashHost` attributes) |
| Slash commands that work in the gateway (my area only as a surface) | 23 of 63 gateway-offered (static; the gateway's own `match` covers 13) | verified, static |
| Ink-only TUI commands (20) the OpenTUI has | 2 to 3 (`/details`, `/logs`, density under the wrong name `/compact`) | verified: `apps/tui/src/run/app.ts:609-660` |
| OpenTUI integration test (fresh bundle built from the working tree) | 28 pass, 1 fail of 29 | verified, command below |
| Tern tests | frontend 25/25; Python integration 10/10 | verified, commands below |
| Interactive UI code still shipped | Python REPL `src/hermes/cli/repl/` 6,319 lines; prompt_toolkit pinned in `pyproject.toml:53`; old TUI bundle `dist/hermes-tui.js` (`entry.ts` -> `app/app.ts`) | verified: `wc -l`, `grep` |
| Sample of 24 commands on a scratch copy of one real home | stdout identical 13/24; exit codes equal 23/24 | verified, details below |
| Warm timings (3 runs, ms, main vs rewrite) | `--version` 242-275 vs 38-44; `sessions list` 688-745 vs 203-238; `config show` 806-991 vs 515-554; `status` 1894-1951 vs 282-360; `sessions stats` 675-749 vs 179-206 | verified (the first rewrite run of `--version` took 1,049 ms cold) |

## How I checked (exact commands)

```sh
S=/home/dev/workspaces/_refs/tmp/audit-1213/cli_tui
MPY=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin/python
# main's argparse tree (397 leaves, 1,233 flags)
BENCH_HOME=$S/homes/empty-main bash /home/dev/workspaces/_refs/b.sh $MPY $S/scripts/main_tree.py $S/out/main_tree.json
# rewrite command table (397 leaves: handler 291, NotBuilt branch 6, no handler 100)
bash /home/dev/workspaces/_refs/n.sh /home/dev/workspaces/hermes-agent/.venv/bin/python $S/scripts/new_tree.py $S/out/new_tree.json
# slash registries
BENCH_HOME=$S/homes/empty-main bash /home/dev/workspaces/_refs/b.sh $MPY $S/scripts/main_slash.py $S/out/main_slash.json
bash /home/dev/workspaces/_refs/n.sh .venv/bin/python $S/scripts/new_slash.py $S/out/new_slash.json
# slash commands through the default UI's own path: `hermes.rpc --stdio`, client "tui", `commands.run`
bash /home/dev/workspaces/_refs/n.sh .venv/bin/python $S/scripts/rpc_slash.py $S/homes/z-new /help /status /usage ...
# OpenTUI integration test against a bundle built from the working tree into scratch
bun --no-install $S/scripts/build_tui.ts $S/tui/dist
HERMES_TUI_JUDGE_ROOT=$S/tj bun --no-install test $S/tui/tests/terminal.test.ts   # copy with paths repointed -> 28 pass 1 fail
# Tern
(cd apps/tern && bun --no-install test tests)                                      # 25 pass 0 fail
.venv/bin/python -m pytest -q -p no:cacheprovider --basetemp=$S/tmp/pt-tern \
  tests/integration/test_plugins_tern.py tests/integration/test_tern_surface.py    # 10 passed
# sample comparison: $S/scripts/sample.sh {main,new} on two cp -a copies of the home-b home
```

## Capability table

### A. The `hermes` command

Fine-grained rows: 397 leaves and 1,233 flags, grouped below into user-meaningful capabilities. The full
per-top-level table is at the end.

| Capability (from main) | State | Evidence |
|---|---|---|
| Command tree, help pages, flags and argparse errors | **verified** | 397/397 leaves and 1,233/1,233 flags in the table (scripts above). `contracts/cli/*.txt` hold help-page snapshots (reported). A matching help page proves only the help page |
| Read commands on a real home: sessions list/stats, profile list, skills list, cron list, mcp list, fallback list, hooks list, memory status, skin list | **verified** | byte-identical stdout and equal exit codes on a copied home (sample below) |
| status | **partial** | output matches except the providers line (main lists 4, rewrite 3: a plugin provider is missing). It raises NotBuilt for an unreadable config or a refused model section (`status/__init__.py:66,77`) and for the standalone serve/dashboard Web row (`status/facts.py:141`) |
| config show / check / path / set / edit | **partial** | show/path differ only in install path. `config check` omits 28 rows (the QQ platform variables). `config set display.language`, `config set api_base`, set under managed settings and edit without the example file raise NotBuilt (`config/write.py:89,124,305`, `config/placement.py:186`) |
| doctor | **partial** | runs on this home (exit 1 on both sides, 92 differing lines), but `--fix` and `--live` are not built (`doctor/__init__.py:31,33`). verified: `hermes doctor --fix` -> rc 69, even though the doctor output ends with "Tip: run 'hermes doctor --fix'". About 30 environment-conditional refusals: container, installed gateway service, AWS/Azure/Kimi credentials, macOS/Windows rows, lightpanda, WAL conversion (`doctor/host.py:60-76,168,328`, `doctor/config.py:101-716`, `doctor/network.py:103-119`) |
| Session maintenance (`sessions` repair, recover, adopt, optimize-storage, set-journal-mode, refresh-prompts, retitle-skills, discard, browse picker) | **stubbed** (12 of 25 leaves help-only) | `out/new_tree.json`; verified: `hermes sessions browse` -> rc 69 |
| Session export in md/qmd/html/trace, `--only`, `--redact` | **stubbed** | `sessions/jsonl_export.py:164-168`; verified: `sessions export --format md` -> rc 69. jsonl is built |
| Secret sources (Bitwarden, 1Password) | **stubbed** 13/13 | help only |
| Egress firewall, migrate-from-other-agent, peer, lsp, portal, cloud, proxy, moa, journey | **stubbed** (all help only) | `out/group_table.md` |
| `hermes send` (scripts, cron, CI) | **stubbed** | no handler; scripted delivery from shell scripts is lost |
| `hermes usage` | **stubbed** | verified: rc 69 against main's rc 1 with a message |
| `hermes debug share/delete`, `uninstall`, `serve`, `webapp`, `console`, `clipboard`, `verify`, `monitoring`, `codex-runtime` | **stubbed** | help only. `serve` is the headless backend for desktop and remote use (whether desktop needs it is the desktop audit's question) |
| Profiles | **partial** | 11 of 15 leaves built and 10 to 12 compared. `info`, `install` and `update` are help-only. NotBuilt with a running gateway, a gateway service, live backends or an unusual profile.yaml (`profile/manage.py:98-105`, `profile/__init__.py:62-588`, `profile/create.py:154-234`) |
| auth, login/logout, vault, webhook, cron, kanban, skills, tools, plugins, mcp, insights, dump, prompt-size, backup/import, checkpoints, curator, pets, bundles, hooks, worktree, pairing | **built**; comparison coverage uneven | auth 10/10, vault 5/5 and webhook 4/4 compared. kanban (53 leaves), curator (19), plugins (21), skills (23), project (11) and pets (8) are mostly uncompared (generous heuristic) |
| `hermes -z/--oneshot` scripting | **partial** | `--tui/--native/--cli/--dev/--worktree/--in/--resume/--continue` with `-z` raise NotBuilt (`commands/oneshot.py:21-28`) |
| `hermes chat -q` single query, `--format stream-json` | **built** (stream-json has a comparison test, `tests/differential/test_cli_stream_json_vs_main.py`, not run by me) | `--base-url/--api-key/--run-budget` raise NotBuilt (`repl/launch.py:27-29,88-91`) |
| Piped bare `hermes` (stdin not a terminal) | **stubbed** | verified: `echo hi \| hermes` -> rc 69, "`hermes (the chat REPL) without a terminal` is not in this build" (`commands/chat.py:62-63`). The line fallback exists but only `hermes --tui` without a terminal reaches it. Main's behaviour here not checked (it would call a model) |
| Start-up and read latency | **verified, better** | warm timings in Numbers |

### B. Slash commands

Main has 91 registry commands, 16 aliases and 20 commands only its Ink TUI has. The per-command table for each
surface is at the end.

| Capability | State | Evidence |
|---|---|---|
| One registry for every surface (names, aliases, retired names, busy policy) | **verified** | 91/91 names in `src/hermes/slash/commands.json`. One `dispatch` (`src/hermes/slash/dispatch.py:68-87`) |
| Slash commands in the default terminal UI | **partial: 28 of 84 work** | verified over the UI's own RPC path (`commands.run`, client `tui`) on a copied home. "not in this build" for /status /usage /config /context /compress /queue /undo /retry /yolo /tools /mcp /cron /version /insights /personality /save /diff /bg /goal /plan /debug /update /approvals. /skin and /redraw -> `ERROR /x is drawn by the client, not run on the server`, because `rpc/handlers/slash.py:33` lists them as client-drawn and `run/app.ts:609-660` does not draw them. Working: /help /reasoning /toolsets /skills /memory /history /title /branch /model /resume /new /clear /quit /stop /steer /profile /statusbar /timestamps /verbose /busy /autoprune /suggestions /blueprint /bundles; /platforms needs a gateway |
| The same commands in the classic REPL | **partial: 36 of 84** | static: `cli/slash/__init__.py` plus `cli/repl/slash_host.py`. The REPL host has `facts`, `queued`, `rewind` and `context_breakdown`, which the RPC host lacks, so /status /usage /config /context /queue /undo /retry work only in `--cli` |
| Why the default UI loses commands the REPL has | **quality** | `dispatch.py:85` probes `hasattr(host, need)` and silently answers "not built" when a host lacks a capability. The RPC host (`rpc/handlers/slash.py:45-108`) has no `facts`, `queued`, `rewind`, `retry_target` or `context_breakdown` |
| Main's aliases keep their meaning | **different, not recorded** | `/compact` is `/compress` in main (registry alias) but toggles display density in the OpenTUI (`run/app.ts:654-656`). `/q` is `/queue` in main but quits the OpenTUI (`run/app.ts:612-614`), so `/q text` exits instead of queueing. The UI's own context-overflow message tells the user to run `/compress` (`views/states.ts:87`), which is not built. Neither difference appears in `contracts/intended/REASONS.md` |
| /compress (manual compaction) | **missing** on every surface | not built in the shared, terminal or gateway handler tables |
| Ink-only commands (/density, /theme, /mouse, /focus, /replay, /setup, /subscription, /topup, /connectors, /terminal-setup, /heapdump, /fortune, /indicator, /battery, /mem, /theme-info, /widgets-reload, /replay-diff, /details, /logs) | **mostly missing** (2 present; density only under the conflicting name `/compact`) | `out/ink_local.txt` against `run/app.ts` |
| `!cmd` shell escape (main: `hermes_cli/bang_shell.py`, Ink `{!cmd}`) | **missing** in the OpenTUI | no handler in `apps/tui/src/run`. The terminal plan lists it as "left before MP7" (`_refs/notes/plans/terminal.md:101`) |
| Skill slash commands (`/<skill>`) | **built** | `commands.list` appends skills (`rpc/handlers/capabilities.py:440-449`). The Tern skill completion test passes |
| Comparison tests for slash commands | **partial and aimed at the REPL** | `tests/differential/test_cli_slash_vs_main.py` drives the classic REPL through `test_cli_repl_vs_main.run_side`, not the default UI. Without `HERMES_MAIN` set, 7 of its cases fail with `AssertionError` in `main_tree.environment()` instead of skipping (verified, first run). Result with `HERMES_MAIN` set: see "Slash comparison run" at the end |

### C. Terminal UI (`apps/tui`, OpenTUI, opened by bare `hermes`)

| Capability (main's REPL plus Ink TUI, `contracts/tui/INVENTORY.md`) | State | Evidence |
|---|---|---|
| Bare `hermes` on a terminal opens the OpenTUI app | **verified (code)** | `commands/tui/__init__.py:47-70,309-334` picks `dist/hermes-terminal.js` unless `HERMES_TERMINAL=0` |
| Tool turn, clarify, Esc Esc interrupt, wheel scroll, busy queue with Up recall, paste chips, Ctrl+R history, Ctrl+O tool output, Ctrl+G $EDITOR, Ctrl+Z job control, take back the last message, normal screen after quit, backend crash and restart, `@` path completion, image drop and caption edit, Ctrl+D delete in switcher | **verified** | `apps/tui/tests/integration/terminal.test.ts`, 28/29 pass on a fresh bundle |
| Process panel (`/ps`, Ctrl+B): stop a process, open the delegated transcript, steer, interrupt or stop a child without touching the parent draft | **verified** | same file, "background work: ..." cases pass |
| Delegation tree (nested children, statuses, failure reasons, folded) | **built-unverified for live nesting** | `views/delegation.ts`. The gallery (`_refs/tmp/terminal/gallery/11a,11b`) is rendered from these view functions with synthetic values (`apps/tui/scripts/gallery.ts:1-3`). Live tests cover one level (open a child, steer it), not a nested tree or the folded view |
| Session switcher: browse by day, search inside messages, page past a title-only hit, split preview from 110 columns | **verified** for search and paging; **built-unverified** for the split layout and day theme | integration cases 111 and 126 pass. Gallery 12a-12c come from `views/switcher.ts` with synthetic rows |
| Tool and turn states (pending, awaiting approval, running, failed, interrupted; failed-turn lines by error kind) | **built**; approval and interrupt verified | `views/states.ts`; gallery 13 is synthetic. Approval and Esc Esc are in the integration test |
| Model picker, typed `/model ... --session/--global` | **verified** (OpenTUI); **failing** in the fallback mode | case "typed model choice reaches a fresh fallback chat" failed: `error: no session 20261213_...` |
| Skins/themes, `/skin`, `/theme`, live skin change | **stubbed** in the OpenTUI | `/skin` -> protocol error (above). No `/theme` |
| Voice (`/voice`, `/wake`, push-to-talk) | **missing** in the OpenTUI | not built over RPC. Works in the REPL only (`cli/slash/__init__.py:14-15`) |
| Search within one session, help overlay, bell setting, `/new` confirm, delete a queued message without editing | **missing** | listed as not built in `_refs/notes/plans/terminal.md:101` (reported); no code found in `run/` (verified by grep) |
| Status line, intro banner, session panel | **built** | visible in the failing test's captured frame (banner, tools, skills, status rule) |
| Visual comparison of the OpenTUI against main's Ink screens | **not done** | the 82-screen judge (`apps/tui/judge`, `contracts/tui/INDEX.md`) compares against main's goldens, but its targets are the old UI and main. No OpenTUI-vs-main screen comparison found |
| "Clearly beats main's REPL and Ink TUI on every view" | **not met** | it is faster to first paint (reported, terminal plan) and its process, delegation and switcher views are richer, but 54 server slash commands, voice, skins, `!cmd` and most Ink-only commands are missing |
| Flags the TUI cannot carry: `-q`, `--query-file`, `--image`, `--verbose`, `--quiet`, `--source`, `--run-budget`, `--oneshot` with `--tui`; `--safe-mode`/`--ignore-user-config` with `--tui`; `--api-key/--base-url/--reasoning` | **stubbed or refused** | `commands/tui/__init__.py:36-44,88-111` (NotBuilt or exit 2) |
| Stale bundle in the checkout | **risk** | `apps/tui/dist/hermes-terminal.js` (163 KB, built 2026-12-12 06:36) is older than the sources (a fresh build is 215 KB). The launcher runs the checkout's `dist` (`tui/__init__.py:318-323`), so a source-checkout user gets a UI about 10 hours behind. Packaged installs not checked |

### D. Line fallback

| Capability | State | Evidence |
|---|---|---|
| Plain-line chat without a terminal, `TERM=dumb`, pipe: no escape bytes | **verified** | `terminal.test.ts` "the line fallback never draws a frame" passes. `apps/tui/src/lines/run.ts` (156 lines) |
| Reachable from plain `hermes` when stdin/stdout is not a terminal | **missing** | the Python launcher sends non-tty to the REPL path, which raises NotBuilt (`commands/chat.py:62-63`, `tui/__init__.py:62-68`). Plan step MP7.3 ("the line fallback takes the non-tty chat") not done |

### E. Old REPL and prompt_toolkit removal (plan MP7.4)

| Item | State | Evidence |
|---|---|---|
| Delete `src/hermes/cli/repl/` | **not done** | 6,319 lines across 21 modules plus `display/` and `skins/`. Reachable with `hermes --cli`, `hermes chat --cli`, non-tty forms, `-q` and stream-json. Parts (`launch.py`, `named.py`, `directory.py`) are imported by the TUI launcher, so they must move out first |
| Remove prompt_toolkit | **not done** | `pyproject.toml:53` pins `prompt_toolkit==3.0.53`; 37 references in 10 files (`grep -rn prompt_toolkit src`) |
| Remove the old TUI (`entry.ts`, `app/app.ts`, `dist/hermes-tui.js`) | **not done** | still built (`apps/tui/scripts/build.ts:15-27`) and selectable with `HERMES_TERMINAL=0` (`tui/__init__.py:318`) |
| REASONS.md rows for the deletions | **missing** | no matching row in `contracts/intended/REASONS.md` or `DECISIONS.md` for `--cli`, prompt_toolkit or `hermes-tui.js` (verified by grep) |

### F. Hermes Tern

In main, Hermes Tern is an external plugin (upstream repo `_refs/repos/hermes-tern`: a `plugin.yaml` plus a Node
frontend for a Tern pane) that the user installs. The copied home has it installed and enabled (counts only). In
the rewrite it is a ported plugin, `plugins/hermes-tern` (`plugin.toml`, API 1; migration notes in
`plugins/hermes-tern/PORTING.md`), with its frontend rebuilt as `apps/tern` on the shared
`@hermes/terminal-model` and `@hermes/wire`.

| Capability | State | Evidence |
|---|---|---|
| `hermes tern` launch, `-q`, `-c`, `-r`, `-w`, model flags in either order; explains a terminal that is not Tern | **verified** | `tests/integration/test_plugins_tern.py` (6 functions) plus `test_tern_surface.py` (stream, quit, resume, with and without worktree): 10 passed |
| PR link tools, review guides, RPC methods and events, per-pane session environment | **verified** | same tests (through the model and the server) |
| Frontend composer, figures, pane and reviews logic | **verified** | `apps/tern` bun tests 25/25 |
| Reconnect with replay cursor | **reported** | `RELEASE.md:46` ("Tern reconnect") |
| Upstream frontend breadth: processes view (4.5k lines), agents (1.4k), overlays (4.1k), connections, git, watch, usage, charts | **partial / not compared** | upstream frontend is about 37.9k production lines (55,993 including 18,139 test lines) against 2,364 in `apps/tern/src` (verified `wc -l`). `activity.tsx` (189 lines) covers processes and delegation. No feature-by-feature comparison exists, so some upstream panes are probably missing (inferred) |
| Display name in `hermes tools list` | **different** | main shows a labelled, iconised name; the rewrite shows the bare id (sample #12) |

## Sample comparison: 24 commands on a scratch copy of one real home

Two `cp -a` copies of the `home-b` fixture: one per side, run with `COLUMNS=100 NO_COLOR=1 TERM=dumb TZ=UTC`,
stdin `/dev/null`. Paths were normalised before diffing. Only structure is reported here.

| # | Command | main rc | rewrite rc | stdout |
|---|---|---|---|---|
| 1 | `--version` | 0 | 0 | differs (expected: install facts. The rewrite reports the OpenAI SDK "Not installed" and drops main's "Up to date" line) |
| 2 | `status` | 0 | 0 | 1 line differs: providers list has 3 of main's 4 (a plugin provider missing). Both sides upgraded config.yaml 56 -> 57 with a `.bak`; the rewrite also says so on stderr |
| 3 | `config show` | 0 | 0 | install path only |
| 4 | `config check` | 0 | 0 | rewrite omits 28 rows (QQ platform variables) |
| 5 | `config path` | 0 | 0 | home path only (expected) |
| 6-11 | `sessions list`, `sessions list --limit 5 --all`, `sessions stats`, `profile list`, `skills list`, `cron list` | 0 | 0 | identical |
| 12 | `tools list` | 0 | 0 | rewrite labels a plugin toolset differently, omits one plugin toolset and reports 5 installed plugins "written for the previous plugin API" as not loaded |
| 13 | `mcp list` | 0 | 0 | identical |
| 14 | `plugins list` | 0 | 0 | main lists 63 plugins (58 enabled); the rewrite lists 7 (3 enabled, 5 "previous API"). Bundled platform/browser plugins became built-ins (inferred); the user's 5 old-API plugins do not load (plugins audit) |
| 15 | `auth list` | 0 | 0 | rewrite shows one extra pooled OAuth credential that main does not list |
| 16 | `doctor` | 1 | 1 | 92 differing lines; rewrite recommends `doctor --fix`, which is not built |
| 17 | `insights` | 0 | 0 | estimated cost and unpriced-session count differ (pricing table differs) |
| 18 | `dump` | 0 | 0 | version lines; OpenAI SDK "not installed"; one provider's key state differs (follows #15) |
| 19 | `prompt-size` | 0 | 0 | system prompt about 1.2 KB smaller; per-section bytes differ |
| 20-22 | `fallback list`, `hooks list`, `memory status` | 0 | 0 | identical |
| 23 | `usage` | 1 | **69** | rewrite: not in this build |
| 24 | `skin list` | 0 | 0 | identical |

## Gaps, ordered by user impact

| # | Gap | User impact | Size |
|---|---|---|---|
| 1 | Default terminal UI cannot run 54 of 84 slash commands (/compress, /status, /usage, /config, /context, /undo, /retry, /yolo, /approvals, /tools, /mcp, /cron, /version, /personality, /save, /diff, /bg, /goal, /plan, /update, /debug, /insights and more); /skin and /redraw error out | A daily user who types the commands they know mostly gets "not in this build" in the UI that bare `hermes` opens | L (the RPC host must gain facts, queue, rewind and context; the shared handlers for the about 34 commands built nowhere must be written) |
| 2 | Alias conflicts: `/compact` and `/q` changed meaning; context-overflow advice points at the unbuilt /compress | `/q msg` quits the session; `/compact` silently fails to compact; the overflow advice is a dead end | S |
| 3 | 100 leaf commands only print help (secrets 13, sessions maintenance 12, egress 9, migrate 8, peer 7, lsp 6, gateway 5, portal 5, `send`, `usage`, `debug share`, `uninstall`, `serve`, ...) | Scripts and recovery flows (`hermes send`, `sessions repair/recover`, `debug share`, `uninstall`) exit 69 | XL in total; individual items S to M |
| 4 | Conditional NotBuilt refusals in `doctor` (about 30), `status`, `profile`, `config set`, `sessions export` formats | `doctor` refuses outright on common setups (container, gateway service, cloud credentials) and `--fix` is missing although recommended | M to L |
| 5 | Unification not done: REPL (6.3k lines, prompt_toolkit), old TUI bundle and OpenTUI coexist; piped `hermes` hits NotBuilt instead of the line fallback; `--cli` still has commands the default UI lacks | Two to three diverging interactive behaviours; the plan's MP7 deletion never happened; contributors copy whichever path they find | M (after gap 1) |
| 6 | OpenTUI missing views and features: voice, skins/themes, `!cmd`, search within a session, help overlay, `/new` confirm, 18 of 20 Ink-only commands | Main users lose established workflows (voice, shell escape, theming) | L |
| 7 | Flags the TUI drops (`-q`, `--image`, `--query-file`, `--safe-mode` with `--tui`, `--api-key/--base-url/--reasoning`) and `-z` with `--resume/--continue/--worktree` | Some scripted and troubleshooting launches exit 69 or 2 | M |
| 8 | Comparison evidence is thin for the default UI: slash comparisons drive the REPL; no OpenTUI-vs-main screen comparison; nested delegation and split switcher only in synthetic gallery frames | Regressions in the shipped UI go unseen | M |
| 9 | Output drift on built commands: `config check` (28 rows), `status` providers, `auth list`, `insights` costs, `prompt-size` bytes, `plugins list` | Users and scripts parsing output see different answers | M |
| 10 | Tern frontend breadth (2.4k vs about 38k upstream lines), not compared feature by feature | Possibly missing Tern panes (processes, connections, git, usage) | M to L (comparison first: S) |
| 11 | Stale `apps/tui/dist` in the checkout | Source-checkout users run an older UI than the code | S |
| 12 | Fallback-mode typed `/model` fails (`no session ...`) | Model choice before the first turn fails in that mode | S |

## Code-quality problems (by the operator's list)

1. **Reflective capability probing hides missing features.** `src/hermes/slash/dispatch.py:84-86`: the handler
   table names targets as `"module:function"` strings with needed host attributes (`dispatch.py:36-49`), and
   `all(hasattr(host, need) ...)` turns any capability a host lacks into "not in this build". This is why the
   OpenTUI silently lost /status, /queue, /undo and /retry. A typed host protocol per surface would make this a
   type error. The rewrite introduced it.
2. **Cross-surface duplication: three interactive UIs.** `src/hermes/cli/repl/` (prompt_toolkit),
   `apps/tui/src/app/app.ts` + `app/commands.ts` (old UI, its own `LOCAL` command table at `commands.ts:135-221`)
   and `apps/tui/src/run/app.ts` (OpenTUI, its own hard-coded `switch` at `run/app.ts:609-660`). Each keeps a
   separate list of client-side commands. The server's list (`rpc/handlers/slash.py:33`) disagrees with the
   OpenTUI's. This repeats main's habit (REPL plus Ink), and the plan to remove it was not carried out.
3. **String and regex standing in for types.** `apps/tui/src/run/app.ts:667`: `/^\/autoprune(?:\s|$)/i.test(line)`
   decides whether to recheck disk after a command, instead of a typed effect in `CommandResult`. Also
   `run/app.ts:609` dispatches on `line.slice(1).split(/\s+/)` with ad-hoc aliases that collide with the
   registry's (`/q`, `/compact`). The rewrite introduced both.
4. **Untyped args probed deep inside.** `src/hermes/cli/commands/tui/__init__.py:47-70,84-111,136-170` and
   `cli/repl/launch.py:86-125` read `getattr(args, "...", None)` dozens of times on an argparse namespace,
   although `spec.Args` exists to give handlers typed values (`spec.py:54-80`). The root chat path was never
   converted. This is main's habit, leaked in.
5. **"Not built" as a scattered runtime branch.** 73 `raise NotBuilt` sites, including about 30 environment
   conditions inside `doctor` (`commands/doctor/host.py:60-76`, `doctor/config.py:101-716`). Scope is encoded as
   control flow spread through handlers instead of one visible list. It is honest (exit 69, never silent), but
   it is the rewrite's own pattern and makes completeness hard to read.
6. **Swallowed errors on the launch path.** `commands/tui/__init__.py:275-283` (`_runtime_env` returns the
   environment unchanged on `ImportError`/`OSError`/`ValueError`) and `:351-357` (`_node` falls through on any
   pm failure). A broken runtime layout silently changes which node and tools the UI gets. Minor. Rewrite.
7. **Hand-kept dispatch dict inside a table-dispatched CLI.** `src/hermes/cli/commands/cron.py:812-820` maps
   subcommand strings to functions again, beside the command table, and raises NotBuilt for unknown words. This
   is a second registry. Rewrite.
8. **Test hygiene.** `tests/differential/test_cli_slash_vs_main.py`: 7 cases assert `CHECKOUT is not None` and
   fail instead of skipping when `HERMES_MAIN` is unset (verified). The slash comparisons exercise the REPL
   rather than the UI users get, which counts the wrong thing.

## Not checked

- **Main's behaviour for piped `hermes`, `-q` and real model turns.** Running it would call a provider with the
  fixture's (redacted) credentials. I compared code only.
- **The full 82-screen TUI judge and the `requirements` suite** (xterm, Ghostty, tmux, Zellij). Too long for the
  budget. I also did not run `test_cli_repl_vs_main.py` (6 functions, slow).
- **Packaged installs.** I did not check whether they ship a fresh `hermes-terminal.js`.
- **Desktop and gateway slash behaviour beyond the static table.** The gateway numbers come from the static
  handler table only; the gateway audit should confirm them live.
- **Commands that mutate or need network** (`setup`, `model`, `update`, `gateway run`, `kanban` writes, `send`
  to a platform) on the real-home copy. I ran read commands only.
- **The other two homes** (`home-a`, `home-c` with 11 profiles). Only `home-b` was sampled.
- **Leaf-level comparison coverage.** My differential-coverage figures are regex heuristics (85 to 182 of 297
  built leaves); the exact count needs the tests' argv tables parsed.
- **Tern frontend against upstream.** I did not compare the two frontends feature by feature, run Tern in a
  real Tern pane, or check the `prs` companion.
- **Hermes Tern in main's own checkout.** Main does not vendor it; I took upstream `36190fd` as the reference,
  as `PORTING.md` does.

## Open questions for the operator

1. Should `--cli` (the classic prompt) be kept as an alias of the new UI, as the terminal plan proposed, or
   removed? Either way the REPL code should go once gap 1 is closed.
2. Is losing the Ink-only commands (/fortune, /battery, /heapdump, /widgets-reload ...) acceptable? Each needs
   a REASONS.md row if so.
3. Should `/compact` keep main's meaning (compress)? I recommend yes, with density on `/density` as main had it.

## Appendix 1: per-top-level command table

Generated by `scripts/new_tree.py` and `scripts/diffcov.py`; the source is `out/group_table.md`.

| Top-level | Leaves | With handler | Handler has not-built branch | No handler (help only, exit 69) | Mentioned by a comparison test (strict / generous) | Unbuilt leaves |
|---|---:|---:|---:|---:|---|---|
| acp | 1 | 0 | 1 | 0 | 1 / 1 |  |
| approvals | 2 | 2 | 0 | 0 | 0 / 2 |  |
| auth | 10 | 10 | 0 | 0 | 10 / 10 |  |
| backup | 1 | 1 | 0 | 0 | 1 / 1 |  |
| browser | 2 | 0 | 0 | 2 | 0 / 0 | close-profile, export-signins |
| bundles | 5 | 5 | 0 | 0 | 0 / 0 |  |
| chat | 1 | 1 | 0 | 0 | 1 / 1 |  |
| checkpoints | 5 | 5 | 0 | 0 | 0 / 5 |  |
| clipboard | 1 | 0 | 0 | 1 | 0 / 0 | image |
| cloud | 3 | 0 | 0 | 3 | 0 / 0 | list, transfer, undo |
| codex-runtime | 1 | 0 | 0 | 1 | 0 / 0 | migrate |
| completion | 1 | 1 | 0 | 0 | 0 / 0 |  |
| computer-use | 9 | 5 | 0 | 4 | 0 / 0 | screen install, screen start, screen status, screen stop |
| config | 9 | 8 | 1 | 0 | 7 / 9 |  |
| connectors | 5 | 5 | 0 | 0 | 0 / 1 |  |
| console | 1 | 0 | 0 | 1 | 1 / 1 | console |
| cron | 14 | 14 | 0 | 0 | 3 / 12 |  |
| curator | 19 | 19 | 0 | 0 | 1 / 3 |  |
| dashboard | 2 | 2 | 0 | 0 | 0 / 0 |  |
| debug | 2 | 0 | 0 | 2 | 0 / 0 | delete, share |
| desktop | 1 | 0 | 1 | 0 | 1 / 1 |  |
| doctor | 1 | 0 | 1 | 0 | 1 / 1 |  |
| dump | 1 | 1 | 0 | 0 | 1 / 1 |  |
| egress | 9 | 0 | 0 | 9 | 0 / 2 | config, disable, install, reload, restart, setup, start, status, stop |
| fallback | 5 | 5 | 0 | 0 | 0 / 5 |  |
| gateway | 16 | 11 | 0 | 5 | 4 / 7 | enroll, migrate, migrate-legacy, service-status, tickets |
| hooks | 4 | 4 | 0 | 0 | 0 / 4 |  |
| import | 1 | 1 | 0 | 0 | 1 / 1 |  |
| insights | 1 | 1 | 0 | 0 | 1 / 1 |  |
| journey | 3 | 0 | 0 | 3 | 0 / 0 | delete, edit, list |
| kanban | 53 | 53 | 0 | 0 | 2 / 37 |  |
| login | 1 | 1 | 0 | 0 | 1 / 1 |  |
| logout | 1 | 1 | 0 | 0 | 1 / 1 |  |
| logs | 1 | 1 | 0 | 0 | 1 / 1 |  |
| lsp | 6 | 0 | 0 | 6 | 0 / 0 | install, install-all, list, restart, status, which |
| mcp | 10 | 10 | 0 | 0 | 0 / 8 |  |
| memory | 4 | 4 | 0 | 0 | 0 / 2 |  |
| migrate | 8 | 0 | 0 | 8 | 0 / 0 | claude-code, codex, cursor, grok-bot, openbot, openclaw, relay, xai |
| moa | 3 | 0 | 0 | 3 | 0 / 0 | configure, delete, list |
| model | 1 | 1 | 0 | 0 | 1 / 1 |  |
| monitoring | 1 | 0 | 0 | 1 | 0 / 0 | status |
| pairing | 4 | 4 | 0 | 0 | 0 / 0 |  |
| pause | 1 | 1 | 0 | 0 | 1 / 1 |  |
| peer | 7 | 0 | 0 | 7 | 0 / 3 | add, dm, list, remove, run, status, stop |
| pets | 8 | 8 | 0 | 0 | 0 / 0 |  |
| plugins | 21 | 21 | 0 | 0 | 1 / 3 |  |
| portal | 5 | 0 | 0 | 5 | 0 / 0 | info, login, open, status, tools |
| profile | 15 | 11 | 1 | 3 | 10 / 12 | info, install, update |
| project | 11 | 11 | 0 | 0 | 0 / 1 |  |
| prompt-size | 1 | 1 | 0 | 0 | 1 / 1 |  |
| proxy | 3 | 0 | 0 | 3 | 0 / 0 | providers, start, status |
| resume | 1 | 1 | 0 | 0 | 1 / 1 |  |
| secrets | 13 | 0 | 0 | 13 | 0 / 0 | bitwarden disable, bitwarden install, bitwarden setup, bitwarden status, bitwarden sync, bitwarden token, onepassword disable, onepassword remove, onepassword set, onepassword setup, onepassword status, onepassword sync, onepassword token |
| security | 1 | 1 | 0 | 0 | 0 / 0 |  |
| send | 1 | 0 | 0 | 1 | 1 / 1 | send |
| serve | 1 | 0 | 0 | 1 | 0 / 0 | serve |
| sessions | 25 | 12 | 1 | 12 | 9 / 12 | adopt, browse, discard, optimize-storage, recover, refresh-prompts, repair, repair-profiles, repair-prompts, repair-routing, retitle-skills, set-journal-mode |
| setup | 1 | 1 | 0 | 0 | 1 / 1 |  |
| skills | 24 | 23 | 0 | 1 | 5 / 13 | publish |
| skin | 3 | 3 | 0 | 0 | 3 / 3 |  |
| slack | 1 | 1 | 0 | 0 | 1 / 1 |  |
| status | 1 | 1 | 0 | 0 | 1 / 1 |  |
| tools | 4 | 4 | 0 | 0 | 1 / 3 |  |
| uninstall | 1 | 0 | 0 | 1 | 0 / 0 | uninstall |
| update | 1 | 1 | 0 | 0 | 1 / 1 |  |
| usage | 1 | 0 | 0 | 1 | 1 / 1 | usage |
| vault | 5 | 5 | 0 | 0 | 5 / 5 |  |
| verify | 1 | 0 | 0 | 1 | 0 / 0 | verify |
| webapp | 2 | 0 | 0 | 2 | 0 / 0 | password, register |
| webhook | 4 | 4 | 0 | 0 | 4 / 4 |  |
| whatsapp | 1 | 1 | 0 | 0 | 1 / 1 |  |
| whatsapp-cloud | 1 | 1 | 0 | 0 | 0 / 0 |  |
| worktree | 3 | 3 | 0 | 0 | 0 / 3 |  |

## Appendix 2: slash commands by surface

Static, from `scripts/new_slash.py` (handler tables plus each host's attributes). The default-UI column was confirmed live for 32 commands through `scripts/rpc_slash.py`. "local" means the OpenTUI draws it itself (`run/app.ts:609-660`).

| Command (aliases) | Offered on | Default terminal UI (OpenTUI) | Classic REPL (--cli) | Messaging gateway |
|---|---|---|---|---|
| /start | gateway | n/a | n/a | works |
| /new (reset) | all | local | works | works |
| /topic | gateway | n/a | n/a | NOT BUILT |
| /clear | cli | local | works | n/a |
| /redraw | cli | refused (client-drawn, not drawn) | works | n/a |
| /history | cli | server | works | n/a |
| /save | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /retry | all | NOT BUILT | works | NOT BUILT |
| /prompt (compose) | cli | NOT BUILT | NOT BUILT | n/a |
| /undo | all | NOT BUILT | works | NOT BUILT |
| /rewind | cli | NOT BUILT | NOT BUILT | n/a |
| /title | all | server | works | works |
| /handoff | cli | NOT BUILT | NOT BUILT | n/a |
| /branch (fork) | all | server | NOT BUILT | NOT BUILT |
| /worktree | cli | NOT BUILT | NOT BUILT | n/a |
| /compress (compact) | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /rollback | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /backup | cli | NOT BUILT | NOT BUILT | n/a |
| /stop | all | server | works | works |
| /discard | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /pause | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /approve | gateway | n/a | n/a | works |
| /deny | gateway | n/a | n/a | works |
| /bg | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /btw | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /agents (tasks) | all | local | NOT BUILT | NOT BUILT |
| /journey (learning, memory-graph) | cli | NOT BUILT | NOT BUILT | n/a |
| /queue (q) | all | NOT BUILT | works | works |
| /steer (s) | all | server | works | works |
| /goal | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /refine | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /review | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /loop | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /plan | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /moa | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /status | all | NOT BUILT | works | works |
| /context (ctx) | all | NOT BUILT | works | NOT BUILT |
| /whoami | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /profile | all | server | works | works |
| /sethome | gateway | n/a | n/a | works |
| /resume | all | local | works | works |
| /config | cli | NOT BUILT | works | n/a |
| /model | all | local | NOT BUILT | NOT BUILT |
| /personality | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /statusbar (sb) | cli | server | works | n/a |
| /timestamps (ts) | cli | server | works | n/a |
| /diff | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /verbose | cli | server | works | n/a |
| /footer | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /mute | gateway | n/a | n/a | NOT BUILT |
| /yolo | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /approvals | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /reasoning | all | server | works | works |
| /fast | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /skin | cli | refused (client-drawn, not drawn) | works | n/a |
| /voice | all | NOT BUILT | works | works |
| /wake | cli | NOT BUILT | works | n/a |
| /busy | all | server | works | works |
| /autoprune | all | server | works | works |
| /tools | cli | NOT BUILT | NOT BUILT | n/a |
| /mcp | cli | NOT BUILT | NOT BUILT | n/a |
| /toolsets | cli | server | works | n/a |
| /skills | cli | server | works | n/a |
| /memory | all | server | works | works |
| /bundles | all | server | works | works |
| /pet | cli | NOT BUILT | NOT BUILT | n/a |
| /learn | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /init | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /cron | cli | NOT BUILT | NOT BUILT | n/a |
| /suggestions (suggest) | all | server | works | works |
| /blueprint (bp) | all | server | works | works |
| /curator | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /kanban | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /reload | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /browser | cli | NOT BUILT | NOT BUILT | n/a |
| /plugins | cli | NOT BUILT | NOT BUILT | n/a |
| /help | all | server | works | works |
| /palette | cli | NOT BUILT | NOT BUILT | n/a |
| /restart | gateway | n/a | n/a | works |
| /usage | all | NOT BUILT | works | NOT BUILT |
| /login | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /billing | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /insights | all | NOT BUILT | works | NOT BUILT |
| /platforms | all | server | works | works |
| /copy | cli | local | NOT BUILT | n/a |
| /paste | cli | NOT BUILT | NOT BUILT | n/a |
| /image | cli | local | NOT BUILT | n/a |
| /update | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /version (v) | all | NOT BUILT | works | NOT BUILT |
| /debug | all | NOT BUILT | NOT BUILT | NOT BUILT |
| /quit (exit) | cli | local | works | n/a |

## Slash comparison run

Command: `HERMES_MAIN=/home/dev/workspaces/_refs/hermes-baseline .venv/bin/python -m pytest -q -p no:cacheprovider --basetemp=$S/tmp/pt-slash2 tests/differential/test_cli_slash_vs_main.py tests/differential/test_cli_entry_vs_main.py` (through `n.sh`). Result: 14 passed, 1 expected failure (`......x........`). These cases drive the classic REPL, not the default OpenTUI. The release worklist reported `slash-report` and `slash-usage` failing at `00153e5ae5` (`RELEASE.md:24`); both pass in the REPL at this working tree.
