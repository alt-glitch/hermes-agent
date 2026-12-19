# Plan: slash (W1: slash commands work on every surface)

Worker `slash`. Worktree `/home/dev/workspaces/_refs/wt2/slash`, branch `rw/slash`, wrapper
`/home/dev/workspaces/_refs/wt2/slash.sh`. Scratch: `/home/dev/workspaces/_refs/tmp/slash/`.
Brief: `_refs/notes/briefs/WORKER-v1.md`; audits `_refs/tmp/audit-1213/{cli_tui,gateway_models,agent_store,critic}.md`.
Venv note: `uv sync` needs `CC=gcc` (pilk builds with clang by default; no clang on this host).

## Session 12 (2026-12-19 ~13:30 UTC; fresh context; LEAD-1215/1219 read)
- Work in `_refs/tmp/slash/next` on rw/slash-next10 (ff wt2/slash = rw/slash at MPs). Integration 3f8e17d5ec merged
  (4bdee4dd4b; REASONS conflict both kept; tern entry.js rebuilt, --check fresh; contract.ts --check fresh).
- cbeda49946 + follow-up: redaction fixtures join key prefixes at run time (integration's push-protection ask).
- Still NOT landed at 3f8e17d5ec: gateway next10 (send_file, chat yolo), core MP8 (/reload mcp), terminal MP21.
- Built: 849a2bbdf1 /debug everywhere (TUI/desktop = main's run_debug_slash over `hermes debug share --yes`;
  chats = main's gateway handler; differentials both surfaces; consent replay RED `replay-debug-consent.log`);
  399f3170c0 REASONS row (main's worker died on a failed upload); 73aa42fc4c /help drops the classic prompt's four
  hints for the `tui` client (desktop keeps them, as main's server); 4cfb3d43e9 chat /update (PlatformSpec.updates
  = main's allow_update_command; refusals in main's order; rewrite-only test, see "For the lead" 14:20).
- Notes written: gateway-platforms.md (Telegram adapter HTTPS_PROXY ignores NO_PROXY/trust_env), terminal-v1.md
  (/help hotkeys section is the client's).
- Progress now: terminal UI/desktop 61 of 84 (23 not built), gateway 50 of 65 (15 not built).
- Gaps: chat /debug success path (no safe paste stand-in: main's URLs are fixed https); chat /update platform
  refusal and in-flight order not exercised end to end (scratch trees have no launcher, so hermes_cmd_not_found
  comes first).
- MP9 recorded (3af8a2cd52); its evidence rerun whole at the head in wt2/slash (`mp9-head-targeted.log`,
  `mp9-bun.log`; difft.sh, wt2/slash venv) while next moved on.
- 03c05d6b5f (on next10): /debug consent property (shuffle files12 now includes it) + chat /update platform flags
  vs main's registry (replay RED `replay-update-platforms.log`).
- rw/slash-next12 (in tmp/slash/next) = next10 + gateway MP9 cd7372c754 merged (cd51bbfbd0: Later takes the reply
  hold, `Later.replied()` in a finally at all three call sites; contract.ts regenerated; tern rebuilt) +
  chat /yolo (replay RED `replay-yolo-admin.log`), chat /save (feed.File.scratch; main_home stand-in reads
  multipart), chat /bg files through deliver_result (`Produced`; replay RED `replay-bg-media.log`), chat /verbose,
  chat /footer. gateway now 54 of 65.
- 036c33178f: integration c2d5d582d4 (batch 21) merged into next12 (REASONS both kept; contract/tern fresh).
  checks.sh at 7fa29a453b (`checks-n12.log`): clean but py_types hermes.gateway bare_time 51>49, from gateway MP9's
  footer.py (told gateway-v1.md); renderer casts base row.
- Asked cli-v1 (cli-v1.md 15:45) who ports main's `_setup_worktree` for `hermes -w` and `/worktree new`.
- Gateway moved the reply hold into Later on their next15 too (MP10, same shape as my cd51bbfbd0): when gateway MP10
  is recorded, merge IT into next12 instead of waiting on MP9 alone (their feed.py/chat_commands.py win; keep my
  File.scratch, send_document, later_produced, updates_allowed, platform_key, tool_progress, footer members).
  gateway-platforms MP15 fixes the Telegram proxy: then drop PASTES_CUT for OFFLINE-like env in the chat /debug test.
- /worktree new intent (for the port, once cli answers): main hermes_cli/worktree_ops.py `_setup_worktree` 411
  (name: [A-Za-z0-9._-] runs, 40 chars, else hermes-<8 hex>; a named existing tree refused with its remove hint),
  `_resolve_worktree_base` 179 (upstream, then origin/HEAD, each fetched once at most, fetch skipped when FETCH_HEAD
  < 300 s old, 5 s cap, never retried; else HEAD with "(local — could not reach remote)"; repository hooks never run:
  main's workspace_git pins, fix commits 5bb348c9d9 9a00dd84b8 70f52283d8 b3e4228d30), `_ensure_worktrees_gitignored`
  274, `.worktreeinclude` copy/symlink 306, `_worktree_add` 351, `_record_branch_owner` 393 (cfd03da7f1: the pruner
  reaps orphan branches by owner), `git worktree lock --reason "hermes pid=N"`, registry. Replays: 5bb348c9d9 (hooks),
  cfd03da7f1 (owner), c822660069 (a pinned tree never swept).
- d05b25a04e (next12): plugin-command path releases its Later (Commands._plugin); chat /save "." and ".." clean up
  (differential extended, passes; loopback plugin-pick e2e passes).
- NEXT (in order, next session): (1) read "From" notes (cli: worktree creator; plugins: /plugins listing; gateway
  MP10; core MP10). (2) when gateway MP9 or MP10 is on integration (or recorded MP10: merge it into next12, take their
  feed.py/chat_commands.py, keep File.scratch + GatewayHost members), merge integration, rerun mp10-targeted.sh with
  -rfEx, checks.sh, record MP10. (3) gateway-independent work on a branch from rw/slash (03c05d6b5f), merged into
  next12 after: /billing on the terminal UI/desktop (main's classic `_handle_billing_command` words over
  hermes.model.nous_portal + panels' billing state; probe main first), /context all's context files (terminal's
  09:50 item 3; probe main's TUI), /worktree new once cli answers. (4) core MP10: /review, /reload mcp.
- (superseded) NEXT: an MP from next12 only after `git merge-base --is-ancestor cd7372c754 rewrite/first-principles` (gateway MP9
  landed); then chat /model picker, /mute, /topic (gateway's topic plumbing?), /goal.

## Session 11 (2026-12-19 ~09:00 UTC; fresh context after the weekly limit; LEAD-1219 read)
- MP7 and MP8 recorded below (MP8 = rw/slash b7428081af, full suite pending: never got a slot). MP8's slices: 99efb5479c + eb6567cd9c /worktree status/list/prune (terminal UI, desktop; differential vs
  main's TUI; `new` refused; REASONS row UNDECIDED, "For the lead"), 058958acbe (in-tree rows), 8a4cb2c6ab core's
  review tests no longer leave a server thread, 82742b9c7e /save vs main's stored record after /undo + whole-record
  redaction (2 replays RED), 4ec3220def tern bundle rebuilt for the `commands` effect, e8ab539d10 TUI palette lists
  commands for the conversation (trusted project skills in completion; replay RED). checks-31 clean (3 base rows);
  apps/tui bun test 280 pass; test_cli_tui 29 pass; mp8-targeted.log rc 0.
- 8371ae888e /save after /compress vs main's session.save: seen rows match; three stored-row differences pinned as
  a strict xfail WAITING core (trailing spaces on replies, protected head archived, message_count 10 vs 22;
  core-v1.md 19-12 11:15).
- Researched, not building: `/plugins <sub>` (main's TUI sends any subcommand to its CLI worker: the user-plugin
  glance with "(+56 bundled ...)", `update` = plugins_slash_action); the rewrite's plugin model lists no bundled
  plugins and shows legacy `register(ctx)` plugins as "previous API", so a faithful glance needs the plugins
  owner's decision first. `/rollback` is client-drawn in both main's terminal UI (ops.ts rollback.* RPCs) and
  main's desktop (desktop-slash-commands action), so it is the clients' to draw, not a server command.
- Open from the advisor (19-12): relative `/save NAME` with no stored folder writes under the server's own folder
  (host cwd; main's client writes under its launch folder) -- fine for the terminal UI, check the desktop's server
  folder; ledger/PARITY rows for /reload /save /worktree and terminal's PARITY.json regeneration (ledger.py)
  still to do.
- wt2/slash = MP8 b7428081af = rw/slash-next10; full-11 stopped unrun (11:54). Work in next; ff wt2/slash at MPs.
- Asked: core (Session.review seam for /review, core-v1.md 09:40; review-test thread fix FYI 10:45); gateway (menu
  skill scan for the first chat /reload skills; a file through Say for chat /save; chat /refine order race);
  desktop-v1 (`commands` effect; plugin commands done; /save writes on the server).
- Answers waiting to LAND on integration (rechecked 10:50 at 25c222ef28: none landed yet), then build:
  1. gateway next10 9b9da14177 `GatewayHost.send_file(path, caption)` + `deliver_result(header, text, empty)`: chat
     /save (main: `gateway.save.*`, file named `default_name(...)`) and /bg's result through deliver_result. On merge,
     keep eb0c41b2a0's `replied()` hold on `Later.line` (gateway's note).
  2. gateway next10 e00cc05d69 chat /yolo (`chat_yolo`, `set_chat_yolo`, `single_principal`; admin re-check and
     shared refusal only for ON; `gateway.yolo.enabled|disabled` ephemeral).
  3. core MP8 (rw/core-v1-w5 32d228230e): /reload mcp over `Session.reload_mcp()` + `notices.mcp_reconciled` +
     `engine.note_next`; confirm `approvals.mcp_reload_confirm`; main's reply lines.
  4. terminal MP21 (rw/terminal-v1 950a22f037, REPL + cli/slash deleted): regenerate PARITY.json (ledger.py), delete
     the groups nothing binds (REWIND, QUEUE, REPORTS, CONTEXT, REPL_FORMS) and their REPL-only handlers, re-point
     tests/property/test_cli_slash_handlers.py at the APP_* groups; /context all context files (main's TUI?).
- NEXT (in order, next session): (1) [superseded 19-12: full suites are integration-only (LEAD-1219 item 11);
  PARITY.json regeneration from integration's batch results is asked in integration.md "From slash" 19-12] (2) merge integration
  when it moves; land the seams above as they arrive (chat /save + /bg delivery, chat /yolo, /reload mcp, terminal
  MP21 cleanup). (3) `/worktree new`: main's TUI words probed (`dbg/probe-new.log`): "✓ Worktree created: <repo>/.worktrees/<name>
  / Branch: hermes/<name> / Base:   HEAD (local — could not reach remote) / ✅ Worktree ready: ... / Branch: ... /
  Terminal and file tools now operate in the worktree."; trees are `git worktree lock`ed; bare `new` names
  hermes-<8 hex>; run inside a tree it nests. Needs a port of `_setup_worktree` (gitignore, base fetch,
  .worktreeinclude copy, branch owner, lock, registry) next to core.worktrees.chat (whose `hermes -w` names
  session-<hex>, already unlike main), then sessions.update cwd for the idle conversation. Ask cli-v1/core who
  owns tree creation before porting.
  (4) rerun hermes.slash coverage (cov4/run.sh) at the MP8 head.
- Still blocked: chat /goal (server-queued turns + notice after reply), chat /update (start_update, gateway MP7),
  /review (core), /billing (nous_portal on rw/panels only), /fast /moa /loop, /handoff (no gateway handoff
  watcher), /discard (core's lost-turn model).

## For the lead (19-12 ~14:20 UTC): a test of mine started main's `hermes update --gateway` once (no change found)
While writing the chat /update differential (14:09 UTC), main's gateway was asked `/update` with HERMES_MANAGED=homebrew,
a value main ignores, so it went past its refusals and started `hermes update --gateway` on main's checkout
(`_refs/hermes-baseline`). Its output stopped at "Pre-update snapshot" (written in the test's scratch home); the
process was gone when checked. Checked after: baseline `git status` clean, HEAD 770108ef16, no new stash, FETCH_HEAD
untouched since 13:13 (someone else's), no update process left. The test now asks only the rewrite's gateway, with two
refusals in front of any start (managed=nixos and a fresh running-update marker); main is never asked /update again.

## For the lead (19-12 ~11:10 UTC)
- `/worktree` two differences, REASONS row marked UNDECIDED (rw/slash-next10 058958acbe): (1) a prune reports the
  removed tree's merged branch as its own action (main: silent inside "removed <tree>"; dry run counts neither;
  `--trees-only` keeps the branch here, main deletes it) — this is `hermes.services.worktrees`, so it also
  changes `hermes worktree prune` (cli-v1.md told); (2) a conversation launched in (or moved to) a `.worktrees/`
  tree is shown "Active worktree: <tree>"; main names only a tree its own process made (`hermes -w`, `/worktree
  new`; probed: its TUI worker does hold one after `/worktree new`) and says "No active worktree" otherwise.
  Decide: match main (silent branch; active = made by this conversation) or keep.

## Merge points

- MP10 CANDIDATE, NOT A MERGE POINT YET (waits for gateway MP9 cd7372c754, or its MP10, on rewrite/first-principles;
  then merge integration again, rerun, record): rw/slash-next12 036c33178f = MP9 + 03c05d6b5f (consent property,
  update-platform flags vs main) + gateway MP9 merged (cd51bbfbd0) + chat /yolo, /save, /bg files, /verbose, /footer
  + integration c2d5d582d4 merged (036c33178f).
  - checks.sh at 7fa29a453b (`checks-n12.log`): clean except py_types hermes.gateway bare_time 51>49 (gateway MP9's
    footer.py; told gateway) and the base renderer casts row.
  - `mp10-targeted.sh` at 036c33178f (MP8's list + Later integration test + update-platforms differential + consent
    property; `mp10-targeted.log`): rc 1, two failures: test_core_type_ratchet (the same bare_time row, gateway's)
    and test_cli_tui::test_the_ui_reports_its_slash_commands_and_ready_time... (startup-latency metric under load;
    passes alone, `n12-tui-rerun.log`); 6 strict xfails.
  - Replays RED: yolo admin re-check (`replay-yolo-admin.log`), bg files through deliver_result
    (`replay-bg-media.log`), a2a allowed to update (`replay-update-platforms.log`).

- MERGE POINT 9b (recorded 2026-12-19 ~16:45 host clock; supersedes MP9 below, contains it; land this one):
  rw/slash 03c05d6b5f = MP9 3af8a2cd52 + tests only: tests/property/test_slash_debug_consent.py (any words: a share
  runs only for local or upload[+nous]) and tests/differential/test_slash_update_platforms_vs_main.py
  (PlatformSpec.updates against main's registry; replay RED `replay-update-platforms.log`).
  - checks.sh at 03c05d6b5f in wt2/slash (`checks-34.log`): all clean; just types only the base renderer casts row.
  - The two new files + the handler property at the head (`mp9b-new.log`): rc 0. Everything else as MP9.
  - Integration has moved to c2d5d582d4 since; merging it gives one REASONS.md conflict (keep both rows).

- MERGE POINT 9 (recorded 2026-12-19 ~15:30 UTC; supersedes MP8, contains it; no full suite: integration-only
  since LEAD-1219 item 11): rw/slash 3af8a2cd52 (wt2/slash fast-forwarded from rw/slash-next10) =
  MP8 + integration 3f8e17d5ec merged (4bdee4dd4b: REASONS both kept, tern entry.js rebuilt) +
  cbeda49946 db9e3410f1 redaction fixtures join key prefixes at run time (integration's push-protection ask) +
  849a2bbdf1 /debug on the terminal UI, desktop and in chats + 399f3170c0 REASONS row (main's worker died on a
  failed upload) + 73aa42fc4c /help without the classic prompt's four hints for the `tui` client +
  4cfb3d43e9 chat /update (PlatformSpec.updates = main's allow_update_command; gateway files: adapter.py,
  platforms/__init__.py, process/runtime.py, process/assembly.py, inbound/slash_host.py) + bafb795202 3af8a2cd52
  lint and table fixes (the classic prompt's table refuses /debug until terminal MP21 deletes it).
  - `just install` rc 0, `just tui build` rc 0 (install-12.log, tuibuild-12.log); contract.ts --check fresh; tern
    build --check fresh.
  - checks.sh at 3af8a2cd52 (`checks-33.log`): ty, ruff, boundaries, patterns clean; slop 0 rose; type rows 0;
    just typecheck/lint/fmt-check 0; just types: only the base renderer casts row 45>42 (LEAD-1219 item 3, desktop's).
  - Targeted at the MP head, tree untouched (wt2/slash, its own venv after `just install` + `just tui build`;
    `mp9-targeted.sh` = MP8's file list whole -> `mp9-head-targeted.log`, -qq so no summary line: about 237 pass and
    7 strict xfails counted from the progress dots, lines that carry stderr text not counted), 1 fail =
    test_cli_tui::test_reload_skills_offers_a_skill_installed_while_the_ui_runs (30 s pty wait, empty screen, load
    55-90; passes alone at the head: `mp9-tui-rerun.log`). `just tui test` at the head: 222 pass, 0 fail
    across 37 files (`mp9-bun.log`; MP8's "280" was a different recipe with no log kept: not comparable). (An earlier run in next while /debug was being written: `mp9-targeted.log`, not evidence.)
  - New-slice set at the head (`mp9-new.log`: both slash differentials -k debug/update/shared_commands, left-out,
    parity ratchet, handler and registry properties): rc 0. Structure slop/boundaries + refine e2e: pass.
  - Replay: consent = `upload` anywhere in the words (main before #94876) -> gated /debug differential RED
    (`replay-debug-consent.log`); restored with git checkout, tree clean.
  - 3 shuffled single-process runs (seeds 11/22/33, files12 set, `shuffle/run14-*`): all pass, 0 threads alive.
  - For integration: gateway files touched by chat /update (above); plugins/hermes-tern/frontend/dist/entry.js:
    on conflict rebuild (`bun --no-install apps/tern/build.ts`), never hand-merge.

- MERGE POINT 8 (recorded 2026-12-19 ~11:50 UTC, head moved 11:54; supersedes MP7, contains it; FULL SUITE
  PENDING per LEAD-1215 item 1: full-11 queued 10:25 UTC never got a slot and was stopped unrun at 11:54 UTC with
  the session; no slot or process of mine is held): rw/slash b7428081af (wt2/slash fast-forwarded from
  rw/slash-next10; integration 25c222ef28 already merged, unchanged since) = MP7 +
  99efb5479c eb6567cd9c 058958acbe /worktree status|list|prune on the terminal UI and desktop (`new` refused;
  REASONS row UNDECIDED, see "For the lead"; `hermes.services.worktrees.prune(keep=)`),
  8a4cb2c6ab core's review tests no longer leave a server thread, 82742b9c7e /save vs main's stored record after
  /undo + whole-record redaction, 4ec3220def tern bundle rebuilt (`commands` effect), e8ab539d10 TUI palette lists
  commands for the conversation (trusted project skills offered), 8371ae888e /save after /compress (strict xfail
  WAITING core for three stored-row differences).
  - `just install` rc 0, `just tui build` rc 0, contract.ts --check fresh, tern build --check fresh.
  - checks.sh at e8ab539d10 (`checks-31.log`): ty, ruff, boundaries, patterns clean; slop 0 rose; type rows 0;
    just typecheck/lint/fmt-check 0; just types: only the 3 base renderer rows (LEAD-1219 item 3).
  - Targeted (`mp8-targeted.sh` -> `mp8-targeted.log`: MP7's set + test_cli_worktrees_vs_main, test_worktree_prune,
    test_agent_review): rc 0, 12 strict xfails (WAITING rows); the two compress-save tests added after it ran
    alone (`s11-compress-save.log`: 1 pass, 1 strict xfail). apps/tui bun test 280 pass; test_cli_tui 29 pass.
    Stderr noise in the log: a fake-provider BrokenPipe when the released hung review answers a closed socket
    (test_agent_review; harmless, the old 20 s delay did the same later).
  - Fix replays this point (all RED, restored, `git status` clean): saved() keeping undone rows
    (`replay-saved.log`); redacting only messages (`replay-redact.log`); unscoped palette (`replay-palette.log`).
  - After the targeted run (tests and wording only): 3a58af0d86 commands.list for a conversation whose folder is gone
    (e2e, green), b7428081af REASONS /worktree row reworded after probing main's `/worktree new` (its TUI worker
    does hold an active tree); keep= replay RED (`replay-keep.log`).
  - For integration: plugins/hermes-tern/frontend/dist/entry.js is one minified line; on a merge conflict rebuild
    it (`bun --no-install apps/tern/build.ts`), do not hand-merge.
  - Not done: coverage (cov4 stopped to free the tree), PARITY.json regeneration (needs full-suite results).


- MERGE POINT 7 (recorded 2026-12-19 ~10:50 UTC; FULL SUITE PENDING per LEAD-1215 item 1: full-11 queued 10:25 UTC
  from wt2/slash, both slots busy since 08:41 (users, shipping, then gateway-platforms-b); its log is
  `_refs/tmp/slash/full-11.log`, result follows here if it runs): rw/slash ff5ad2b227 =
  integration 25c222ef28 merged (f9a7733ab6; one conflict, slash/session.py imports, both kept; contract.ts
  regenerated) + 0f001ca919 86f2930269 08ddda60bb /reload skills everywhere (`commands` effect: the terminal UI
  lists its commands again) + 85d293724b enabled plugins' commands in commands.list + ad703ad58f export record
  below the CLI + a7e55100db 8dad0c6265 /save json|md|html on the terminal UI and desktop (json cap) +
  15ea7ceca4 typed records + ff2a279850 48c0cb3b06 cb38429822 ff5ad2b227 checks/table fixes.
  `just install` rc 0, `just tui build` rc 0, contract.ts --check fresh.
  - checks.sh at ff5ad2b227 (`checks-30.log`): ty, ruff, boundaries, patterns clean; slop 0 rose; type rows 0;
    just typecheck/lint/fmt-check 0; just types: the 3 base renderer rows (LEAD-1219 item 3), none added.
  - Targeted set at ff5ad2b227 (`mp7-targeted.sh` -> `mp7-targeted.log`: both slash differentials whole,
    save/export differentials + property, test_rpc_save, test_cli_tui (28 incl. the reload relist e2e), refine,
    steer, pick, ratchets, boundaries, left-out): rc 0, 215 passed, 12 strict xfails (WAITING rows).
  - Shuffled single-process runs (seeds 11/22/33, 41 files12 tests, `shuffle/run13-*`): all pass; 0 threads
    for 11 and 22; seed 33 left one fake-provider request thread, traced (per-test thread log, `leak33.txt`) to
    core's tests/integration/test_agent_review.py hung-review tests: fixed after this point (8a4cb2c6ab, MP8).
  - Fix replays this point: TUI re-list removed -> test_reload_skills_offers... RED (`replay-relist.log`);
    stdlib html.escape in the page -> test_save_files_render_as_mains RED (`replay-save.log`).
  - Earlier area run at cb38429822 (`mp7-area.log`): its 5 failures are the 2 property rows fixed in
    ff5ad2b227, two known load flakes, and the chat /refine order race (gateway-v1.md 19-12 10:15).
  - Coverage: not rerun (load 50-110); last hermes.slash 83% (MP4).


- MERGE POINT 6 (recorded 2026-12-15 ~03:10 UTC; FULL SUITE PENDING per LEAD-1215 item 1: the integration
  worker's batch full suite is its evidence. full-10, queued 02:16 UTC from wt2/slash, had no slot by 03:01; wt2/slash
  was fast-forwarded to eb0c41b2a0 at ~03:50 while it waited, so full-10 runs MP7's commit, not this one):
  rw/slash c840004b0e =
  integration d2b7a2f0f0 merged into rw/slash (one REASONS.md conflict, both sides' rows kept) on top of
  ad5fd2cc9a (chat /agents and /tasks = main's gateway), 1e7970f382 (rollback.restore busy words), 91ef43031d
  (/queue item numbers bounded like main's indexToken; /agents lists only claimed turns; rollback path rows;
  REASONS row for /stop and /queue). `just install` rc 0, `just tui build` rc 0, contract.ts --check fresh.
  - checks.sh at c840004b0e (`checks-25.log`): ty, ruff, boundaries, patterns clean; slop 0 rose; type rows 0;
    just typecheck/lint/fmt-check 0.
  - Merge-point set (`mp-next.sh` = mp.sh on the same commit in tmp/slash/next, `mp6-area.log`): ~300 pass,
    12 strict xfails (WAITING rows), 1 fail = test_cli_slash_vs_main::test_context_all_prices... (the known
    REPL-pty load flake of MP2/MP5, base has it; passes rerun alone at the same commit, `mp6-flake.log`).
  - Shuffled runs, replays, coverage: as MP5 (this point adds no slash code beyond 91ef43031d's, whose rows ran
    in `s8-e2e.log` and checks-24).

- MERGE POINT 5 (recorded 2026-12-14 ~19:40 host time; full suite NOT RUN, see below): rw/slash 2b8968367f =
  integration 87288d4c0f + 231e5a6321 (/stop holds the queue and names its turn: harness 24 and 33; /queue verbs
  over commands.run in main's terminal UI grammar; unset /busy = queue on the terminal UI) + 2b8968367f
  (`rollback.restore` RPC in main's shape; one file restored mid-turn; whole folder busy mid-turn, history.rewound
  when the newest turn is taken back). contract.ts regenerated (--check fresh).
  - checks.sh at 2b8968367f (`checks-22.log`): ty, ruff, boundaries, patterns clean; slop 0 rose; type rows 0;
    just typecheck/lint/fmt-check 0.
  - Merge-point set at 2b8968367f (`mp5-area.log`, runner `tmp/slash/mp.sh`: area + every slash differential +
    ratchets + boundaries + slash e2e): 327 pass, 11 strict xfails (WAITING rows), 1 fail =
    test_cli_slash_vs_main::test_context_all_prices... (classic-REPL pty snapshot under load ~50, the known MP2
    flake). Counted: at rw/slash 1e7970f382 it failed 3 of 5 runs (area, mp5-rerun, n.sh env; passed mp5-rerun2,
    then `flake-summary.txt`: 2 of 3 pass); at the integration head 87288d4c0f (main checkout) it failed 1 of 4
    (`base-context.log` pass, flake-base 2 of 3 pass). Base has it; slash code does not touch /context.
  - 3 shuffled single-process runs (seeds 11/22/33, 97 tests incl. queue words, rollback, stop-holds e2e,
    `shuffle/run9-*.log`, at next9 ad5fd2cc9a = MP5 + /agents): all pass, 0 threads alive.
  - Fix replays (old behaviour put back in next, restored with git checkout, tree clean after
    `update-index --really-refresh`): id-less unheld /stop -> test_stop_holds... RED (`replay-stop.log`); file
    restore under the turn lock -> test_rpc_rollback RED (busy) (`replay-rollback.log`). New tests red before
    their fixes: queue verbs (refused), rollback.restore (absent).
  - rollback.restore differential vs main's server: pass (`s3-diff.log`).
  - Coverage: not rerun this round (host load ~50; MP4 hermes.slash 83%); the new code is all exercised by the
    e2e and differential above.
  - Full suite: NOT RUN. full-9 waited about an hour behind other workers' runs without a slot; I stopped it when
    the session ended (a background job dies with the session).
- rw/slash is now 1e7970f382 (= MP5 + ad5fd2cc9a chat /agents + 1e7970f382 rollback busy words; fast-forward of
  rw/slash-next9). checks.sh at 1e7970f382 (`checks-23.log`): all clean. /agents differential vs main's gateway
  pass (`s7-agents.log`), related set pass (`s7-set.log`), ledger --check "ratchet holds". MP6 candidate =
  1e7970f382 once a full suite runs.
- rw/slash is now 91ef43031d (+ /queue item numbers bounded like main's indexToken: a 5000-digit `rm` was an int()
  ValueError; /agents lists only claimed turns, not held queues; rollback.restore path-escape rows; REASONS row for
  /stop holding and the /queue grammar). checks.sh at 91ef43031d (`checks-24.log`): all clean; e2e `s8-e2e.log` pass.
- Checked, fine: after a person's /stop, /undo, /retry and a whole-folder restore are not refused (held inputs are
  not `runnable`, so `Live.exclusive` takes the lease). `cli.queue.on_hold` is only in locales/en.yaml: other
  languages fall back to English per key (`Strings.get`); no locale key-parity test exists.
- /agents gaps (written, not built): the running row names the conversation by id where main prints the chat's
  route key (no reverse route map in the gateway); only the idle cases are compared with main (no mid-turn row).
- NEXT (in order): queue the full suite (command above); /refine (read: main's `_spawn_background_review(focus,
  explicit=True)` appends "The user explicitly requested this review with the following focus — prioritize it over
  the general instructions above:\n<focus>" to the combined prompt; ours: `agent/review/background.py`
  BackgroundReview + `fork.Plan.prompt()`: needs `Plan.focus`, a `BackgroundReview.refine(...)` that starts
  regardless of cadence, and `Session.refine(focus)` (agent files: tell core); terminal UI ack "⚗ Reviewing this
  conversation in the background{ (focus: X)} — any memory/skill updates will be reported when done.", busy
  "Agent is running — wait for the turn to finish, then /refine.", empty "Nothing to refine yet — the conversation
  is empty."; chat words gateway/slash_commands_goals.py:134); then /save once a md/html renderer exists.

## Session 10 (2026-12-15 02:15 UTC; fresh context; builds, per the lead's relayed request)
- rw/slash = c840004b0e (integration d2b7a2f0f0 merged; MP6 above, full-10 queued). Work in `_refs/tmp/slash/next`
  on rw/slash-next10 (from c840004b0e; runners `difft-next.sh`, `mp-next.sh`; wrapper next5.sh).
- 8b0d34b0af /refine everywhere (core's Session.refine; main's words; a running review answered as started, as
  main joins it), chat /btw over GatewayHost.deliver (`ServerHost.later`), /steer in the terminal UI's words
  (main's `_cmd_steer`; idle = sent as next turn). Then: fork.Plan.prompt puts the tool rule AFTER the /refine
  focus (main `_run_review_in_thread` appends it; ours put it before: found by the differential's request log;
  core's test_agent_review assertion corrected to main's order, core told). Differential harness: the rewrite's
  side now creates its conversation on its first turn even when a command came first (`Side.created`).
- NEXT: chat /bg (main's header and words: gateway/run_background.py; text only through `deliver`: main also
  sends a result's MEDIA files and images, which `Say` cannot carry: write it as a gap or extend), /reload skills
  (needs a per-server "last published" skill view: main `_last_interactive_skill_commands_by_key`; hold it on
  Services, not module state), /update on the terminal UI (refusal + start), then chat /goal continuations.

## For the lead (session 10)
- Disk: `/` had 34 GB free at 03:43 UTC (under the brief's 40 GB line). My scratch is 15 MB plus the next10 venv
  (6.5 GB, in use); nothing more of mine to clean.

## For the lead (session 9)
- Four of my queued full suites never got a slot (full-5, full-6, full-8, full-9), so MP3-MP5 landed on checks.sh,
  the merge-point set, shuffled runs and replays. Does W0's integration full run stand as the full-suite evidence
  for a slash merge point, or should I hold merge points until mine runs?
- MP5 (2b8968367f) and everything after it up to 91ef43031d are on rw/slash; 91ef43031d is checks-clean.

- FULL SUITE NOT RUN: full-9 waited ~1 h without a slot and was stopped when the session ended. NEXT SESSION, FIRST:
  `cd _refs/wt2/slash && REWRITE_TREE=$PWD _refs/full-suite.sh --wrapper _refs/wt2/slash.sh --main
  _refs/hermes-baseline --homes _refs/tmp/slash/shards10 --timings _refs/tmp/slash/shards4 > _refs/tmp/slash/full-10.log`
  at rw/slash (merge integration first if it moved), classify against full-4-classified.txt, then record MP6.

- MERGE POINT 4 (recorded 2026-12-14 ~12:20 UTC; full suite NOT RUN): rw/slash 0ab9e136fd = MP3 (landed as
  c89c2e2826) + rw/slash-next8 (4d302d0eba plugin pickers over commands.run; 0811e2bb89 + 79ae576059 /stop ends the
  conversation's background processes in main's order; 9be92d4e10 rollback.list/diff RPCs) + integration
  e0b0476329 (1b9483d487) and 16912e0521 (caf4c2f0dc) merged (contract.ts regenerated each time; `just install`,
  `just tui build`) + fixes found at the merged heads: 156d3ff4a2 (TUI effect switch names `pick`; rollback
  imports at module top), 0d83edc7b0 (rollback methods in METHODS, so contract.ts has them), 95ef2affb4 (busy
  /stop e2e holds its reply with an Event, no thread left), the commit after it (rollback differential compares a
  real changed file in a project folder; cron runs refused), 0ab9e136fd (docstring width).
  - checks.sh at 0ab9e136fd (`checks-20.log`): all clean (ty, ruff, boundaries, patterns, slop 0 rose, type rows
    0, just typecheck/lint/fmt-check 0).
  - Area + every slash differential + ratchets + boundaries + pick/stop e2e + test_rpc_settings at 0ab9e136fd
    (`mp4b-area.log`): rc 0, ~317 pass, 11 strict xfails (WAITING rows).
  - 3 shuffled single-process runs at 95ef2affb4 (seeds 11/22/33, 19 files incl. pick and stop e2e,
    `shuffle/run6-*.log`): all pass, 0 threads alive.
  - hermes.slash branch coverage 83% (`cov3/run.log`, next8 79ae576059). Fix replays: /stop differential red
    without the fix (process left running); pick e2e red without the binding's ask; MP3's five.
  - Full suite: NOT RUN (queued 40 min without a slot; ~16 workers on 2 slots; the queue job ended with the
    session). Next session queues it first: `cd wt2/slash && REWRITE_TREE=$PWD _refs/full-suite.sh --wrapper
    _refs/wt2/slash.sh --main _refs/hermes-baseline --homes _refs/tmp/slash/shards8 --timings _refs/tmp/slash/shards4
    > _refs/tmp/slash/full-8.log`, then classify against full-4-classified.txt.
- MP3 note: the lead landed MP3 (c89c2e2826) before its full suite ran; full-6 was cancelled (never got a slot).

- MERGE POINT 3 (recorded 2026-12-14 ~09:27 UTC; full suite queued, result follows): rw/slash b2afa40e93 = the
  89630ac67f candidate below + rw/slash-next6 (3f779e0b66 sticky profile pinned for `hermes` runs, 5826fabcc7
  /kanban `--`/`--board` verbs, a444dff776 chat /billing, 74778fa677 chat /login) + c784d8d0c2 (integration
  ce4cc541d0 merged; contract.ts regenerated) + rw/slash-next7 (58b86e9b9b chat /init /diff /rollback in the chat's
  folder, whole-chat rows = main; b2afa40e93 `/rollback 2 --all` after a hand edit = main).
  - checks.sh at b2afa40e93 (`checks-15.log`): ty/ruff/boundaries/patterns clean, slop 0 rose, type rows 0,
    just typecheck/lint/fmt-check 0.
  - Area suites + every slash differential + type/parity ratchets + boundaries at b2afa40e93 (`mp3c-area.log`,
    310): 298 pass, 12 strict xfails (WAITING rows), rc 0.
  - 3 shuffled single-process runs (seeds 11/22/33, `shuffle/run4-*.log`): all pass, 0 threads alive.
  - Fix replays and coverage: as at the 89630ac67f candidate (5 main fixes red; hermes.slash 83%); next7's
    /init-as-first-message reproduced red before its fix.
  - Full suite at b2afa40e93: queued 08:55 UTC (`full-6.log`, homes `shards6`, timings shards4); both slots held
    by other workers. Result and classification follow here.
- (superseded by MP3 above) MERGE POINT 3 candidate: rw/slash 89630ac67f = MP2 + session 5 (d439dcaccb /retry of a
  skill turn as first sent + RunCommand.create; dc206558e9 /curator /kanban everywhere; 7416190e56; ee40015e14) +
  rw/slash-next5 (95c9cdd761 /cron, 3b06e542a0 /backup, d6e043a297 /mcp, 1e6957d067 /footer on the terminal UI and
  desktop; fix-replay tests ed1c8ca1b4 ef8147dbc1 d2bceb1abf) + d08ebcfa14/37be7246b8 (a slash command never runs for
  another profile; following board verbs refused) + 3b58571ac6 (integration 36ca218aa8 merged) + 89630ac67f
  (rows found at the merged head fixed in place).
  - checks.sh at 89630ac67f (`checks-12.log`): ty, ruff, boundaries, patterns clean; slop = the 2 base rows of
    36ca218aa8 (plugins/tools module_state); py_types 0 rows; just typecheck/lint/fmt-check exit 0.
  - Area suites + every slash differential (`mp3-area.log`, 290): 280 pass, 10 strict xfails (WAITING rows), rc 0.
  - 3 shuffled single-process runs (80 tests, seeds 11/22/33): all pass, 0 threads.
  - hermes.slash branch coverage 83% (`cov2/run3.log`, all pass; was 81% at MP2).
  - Fix replays: guard and `daemon --fo` reproduced red; session 5's five main fixes red (see Session 5).
  - Full suite at 89630ac67f (`full-4.log`, slot 1 22:41-23:47 UTC): 8244 passed, 36 failed, 3 errors, 74 skipped;
    every failure classified, none from slash (`_refs/tmp/slash/full-4-classified.txt`: 13 terminal-UI E2E were the
    unbuilt TUI bundle, 19/19 pass after `just tui build`; one port collision; the rest base env/base rows).
  - Not built now: terminal UI/desktop 28 (most client-drawn on main's Ink: terminal worker), gateway 24. Blocked
    with evidence (Session 6): /debug (cli-v1), /update (shipping MP4), /billing and /login (core), chat refusals
    (gateway chat_cwd).
- MERGE POINT 2 (final, re-stamped): rw/slash 7f21f3f855 = b91d118784 below + b2fb954da8 (ledger: /busy@desktop was
  not a main row; ledger.py --check "ratchet holds", test_parity_ratchet passes) + 7f21f3f855 (/diff refuses in the
  profile folder: a chat's /diff session posted config.yaml, reproduced; /init's guard narrowed to that folder).
  - checks.sh at 7f21f3f855 (`checks-8.log`): ty all passed, ruff, boundaries, patterns clean; slop 3 base rows;
    py_types only the base rpc optional_bag row; just typecheck/lint/fmt-check exit 0.
  - Shuffled single-process runs at 7f21f3f855 (61 tests incl. the parity ratchet; seeds 11/22/33): all pass,
    0 threads, no rpc/provider process left. Chat /init row rerun: passes, parity strict xfail.
  - Coverage: 81% at b91d118784 (below); 7f21f3f855 adds two guarded branches with tests.
- MERGE POINT 2 (b91d118784): = the fc7d1031c4 entry below + f907333168 (/init refuses in the profile
  folder; chat-level row on the Telegram stand-in, strict xfail for parity; 3 chat ledger rows dropped) +
  b91d118784 (/history tool row proven, main's user-only notice filter).
  - checks.sh at b91d118784 (`checks-7.log`): ty all passed, ruff, boundaries, patterns clean; slop 3 base rows;
    py_types only the base rpc optional_bag row; just typecheck/lint/fmt-check exit 0.
  - Coverage run at b91d118784 (area suites + every slash differential + 14 more files touching hermes.slash,
    `cov2/run.log`): hermes.slash branch coverage 81% (lowest: live 60%, settings 68% = REPL-only toggles seen
    only through the REPL's pty, rollback 72%); one failure, test_cli_slash_vs_main::test_context_all_prices...
    (REPL pty snapshot under load), passes rerun alone.
- MERGE POINT 2 (first record): rw/slash fc7d1031c4 (integration 617b7e9216 merged in as 8f5b053d1e; one conflict, skins import).
  - checks.sh at 8f5b053d1e (`_refs/tmp/slash/checks-6.log`): ty "All checks passed" (0; was 14 base), ruff,
    boundaries, patterns clean; slop 3 base rows (kanban, plugins, tools); py_types: rpc optional_bag 29 > 6 (base)
    and slash any_map/ignore +1 each, fixed in fc7d1031c4 (py_types --check at fc7d1031c4: only the rpc base row);
    just typecheck/lint/fmt-check exit 0.
  - Area suites + every slash differential + the REPL differential (minus base start-modern) at 8f5b053d1e
    (`mp2-tests.log`): all pass but 3 REPL pty-harness load flakes (slash-autoprune, clarify-interrupted,
    slash-confirm) that pass rerun alone at fc7d1031c4; test_agent_import_cost now passes. Strict xfails as
    WAITING (gateway: chat folder for /rollback restore, ESTOP for a held message; agent: /context counts).
  - Coverage run at 8c9821ca64 (area + slash differentials + the 14 other files touching hermes.slash,
    `cov2/run.log`): hermes.slash branch coverage 76% (>= 75%); its 2 terminal-differential failures were main's
    server answering "session busy" under load, fixed in the harness (70a6cd3733, passes twice).
  - Shuffled single-process runs (57 slash property/integration/e2e tests, seeds 11/22/33): all pass, 0 threads.
  - Fix replays this round: main's GHSA-7x36-8jrh-v4pw (/diff never runs a repository's external differ:
    without the flags the test's diff.external script runs, red); /rollback order and `²` (red first).
  - Not run: the full Python suite (usage window; area + differentials above instead).
- MERGE POINT 1: rw/slash 2dc6e727f6 (integration ad33437b2b merged in; = rw/slash-next).
  - checks.sh at 2dc6e727f6 (`_refs/tmp/slash/checks-3.log`): ty 14 (all tools/media, base), ruff, boundaries,
    patterns clean; slop 3 rows (kanban, plugins, tools: the base's); py_types 1 row (rpc optional_bag 29 > 6: the
    base's value); just typecheck/lint/fmt-check exit 0; contract.ts fresh.
  - Full suite (6 shards, --main) run 2 at 249f9cd0ac (`_refs/tmp/slash/full-2.log`): 7859 passed, 30 failed, 51
    skipped (reasons in the log: TUI bundle not built 15, live keys 15, bridge sandbox 6, windows 6, live OpenRouter
    3, X server 1, network 1, main's anthropic extra 1), 7 xfailed. All 30 classified below: none from slash except
    the /goal differential flake fixed in 3a6620e509 (main's dropped write).
  - After 249f9cd0ac (89ddb8efb1 review fixes, 3a6620e509, 2dc6e727f6 integration merge incl. telemetry's
    `counted` folded into the typed dispatch): area suites 475 passed (`area-3.log`), telemetry + slash suites
    after the merge passed (`area-4.log`), all slash differentials (`diff-3.log` + reruns), smoke in rw/slash's venv.
  - Area proof: 5/5 fix replays red; 3 shuffled single-process runs clean (no threads, no processes left); branch
    coverage of hermes.slash 66% with subprocesses (< 75%, reported).
- (superseded candidate) rw/slash 249f9cd0ac; run 1 at 261a2d63ba: see the status log.

## Progress (W1; notbuilt.py at rw/slash-next12 7fa29a453b, 19-12 15:30 host clock)
- terminal UI/desktop: 61 of 84 offered commands answer  [##############------] 73%  (23 not built)
- gateway (chats):     54 of 65 offered commands answer  [#################---] 83%  (11 not built)
- Not built, gateway (11): branch discard fast goal loop moa model mute review topic voice.
- Session 12 on next12 (waits for gateway MP9 to land): chat /yolo /save /verbose /footer [x], /bg files [x].
- Which of the 23 terminal UI/desktop rows are the server's (probe of main's desktop, 19-12: desktop-slash-registry
  null rows with no local spec in desktop-slash-commands.ts go to the server's slash.exec): /billing, /review, /loop,
  /moa are SERVER answers on main's desktop (mine: /billing = classic CLI `_handle_billing_command`, needs the
  billing state; /review core; /loop /moa agent). Desktop-local in main: /agents /journey /rollback /handoff
  /browser /pet /wake /palette; Ink-drawn in main's terminal UI: the rest. /plugins <words>: server (asked plugins-v1).

## Progress (W1; notbuilt.py at rw/slash-next10 4cfb3d43e9, 19-12 14:20)
- terminal UI/desktop: 61 of 84 offered commands answer  [##############------] 73%  (23 not built)
- gateway (chats):     50 of 65 offered commands answer  [###############-----] 77%  (15 not built)
- Not built, terminal UI/desktop (23): agents billing browser copy discard fast handoff image journey login loop moa
  palette paste pet plugins prompt review rewind rollback update voice wake.
- Not built, gateway (15): branch discard fast footer goal loop moa model mute review save topic verbose voice yolo.
- Session 12: /debug [x] both surfaces, chat /update [x], /help hints for the terminal UI [x].

## Progress (W1; computed by `tmp/slash/notbuilt.py` from the built tables at rw/slash-next10 8a4cb2c6ab, 19-12)
- terminal UI/desktop: 60 of 84 offered commands answer  [##############------] 71%  (24 not built; audit: 54)
- gateway (chats):     48 of 65 offered commands answer  [###############-----] 74%  (17 not built; audit: 40)
- Not built, terminal UI/desktop (24): agents billing browser copy debug discard fast handoff image journey login
  loop moa palette paste pet plugins prompt review rewind rollback update voice wake. Client-drawn in main's Ink
  (terminal's/desktop's to draw): agents browser copy image journey palette paste pet plugins prompt rewind voice
  wake update billing; rollback (the RPCs exist). Server-side and blocked: debug fast moa loop review discard
  handoff login.
- Not built, gateway (17): branch debug discard fast footer goal loop moa model mute review save topic update
  verbose voice yolo (save and yolo: gateway seams on next10, waiting to land).
- Session 11: /reload skills everywhere [x], plugin commands listed [x], /save terminal UI/desktop [x], /worktree
  [x] (MP8). harness items: 24 [x]  14 [blocked: core RuntimeDelta]  39 [blocked: core ApprovalBatch].

## Progress (W1; computed by `tmp/slash/notbuilt.py` from the built tables at rw/slash 91ef43031d)
- terminal UI/desktop: 56 of 84 offered commands answer  [#############-------] 67%  (28 not built; audit: 54)
- gateway (chats):     44 of 65 offered commands answer  [##############------] 68%  (21 not built; audit: 40)
- harness items: 24 [x] (/stop names its turn)  14 [blocked: core RuntimeDelta]  39 [blocked: core ApprovalBatch]
- Session 9: /stop holds + names its turn [x], /busy TUI fallback [x], /queue verbs [x], rollback.restore [x],
  chat /agents [x]; /update [asked gateway for the watcher]; chat /goal [gateway delivery]; desktop yolo [store].

## Session 9 (2026-12-14 18:15 UTC; fresh context)
- After MP5 (2b8968367f) on rw/slash-next9: ad5fd2cc9a chat /agents (/tasks) = main's gateway (differential
  `s7-agents.log` pass; strict xfail for chat /stop ending background processes: gateway's arm, asked in
  gateway-v1.md 20:10). Merge into rw/slash after MP5's full suite (`full-9.log`) ends; it is MP6's first slice.
- Not buildable now (checked 19:00-20:10): chat /update (needs gateway's progress watcher; split proposed in
  gateway-v1.md 19:15), /save (main's md 238 + html 807 lines of renderers; `hermes sessions export --format md|html`
  is NotBuilt too: one renderer should serve both, a cli+slash slice), /fast (agent.service_tier is not applied to
  the main request path; model layer), /reload (no session reload seam), desktop yolo state (store column),
  chat /goal /btw /bg (gateway delivery hook), /verbose /footer in chats (display resolved once at assembly).
- Gap found, not mine: the rewrite's checkpoints have no container-backed refusal (main refuses list/diff/restore
  for a session whose terminal is a container: tui_gateway `_container_checkpoint_refusal`).
- MP4 landed (baf8b14143 / 7da3a1853e). rw/slash fast-forwarded to integration 87288d4c0f; W0's full run 12
  covered MP4 (its one finding for me was PyYAML in test_rpc_command_pick, fixed by W0), so no retroactive full
  suite: the next one runs at MP5. `just install` rc 0; contract.ts --check fresh.
- Merged head verified with checks-21 (clean); its area run (`mp5-area0.log`) was stopped at 66% to rerun at MP5.
- Work in `_refs/tmp/slash/next` on rw/slash-next9 (from rw/slash 87288d4c0f; wrapper next5.sh) while wt2/slash runs.
- Still blocked (rechecked at 87288d4c0f): /debug (services/diagnostics has no bundle/notices; cli-v1 not landed),
  harness 14 (no RuntimeDelta in src), 39 (no ApprovalBatch in src). CLI_CURATOR xfails stay (cli-v1 not landed).

## Session 8 (resumed after the 08:21 UTC power loss, 08:55 UTC; ended ~12:25 UTC)
- rw/slash-next8 in `_refs/tmp/slash/next` is now BEHIND rw/slash: do not build on it (recreate from rw/slash).
- Ended for context (this session's window was nearly used) with MP4 recorded, its full suite not run. Next, in order: queue the full suite at rw/slash;
  `rollback.restore` (design below); /update (now unblocked: services.install.update_refusal, services/update/chat.py;
  shipping's note "From shipping" below); /queue verbs on commands.run (turn.resume landed); chat goal
  continuations with `pausable=True` (gateway note 2026-12-14 ~23:00); chat /btw /bg after gateway's delivery hook.
- State found: rw/slash (wt2/slash) = rw/slash-next7 b2afa40e93 (fast-forwarded before the cut); no wip commit,
  tree clean. checks.sh at b2afa40e93 (`checks-15.log`, 08:18): all clean (ty/ruff/boundaries/patterns, slop 0
  rose, type rows 0, just 0/0/0). full-5 never got a slot (queue log); full-6 (`full-6.log` empty), area
  (`mp3c-area.log`) and shuffled runs died in the cut: rerun now at b2afa40e93. Integration still ce4cc541d0
  (already merged). MP3 candidate = b2afa40e93.
- Harness items (checked at ce4cc541d0/b2afa40e93): 14 waits on core's RuntimeDelta (core-v1.md:218, none in
  src); 24: `Interrupt` has `turn` but no `scope`, `RunCommand` carries no turn, main's /stop row is
  session-wide ("Interrupt the running turn and stop this session's background ...", busy_policy
  interrupt_then_dispatch), so /stop is core's `scope=session` case (core-v1.md:226); 39 waits on core's
  ApprovalBatch/BatchPrompt (core-v1.md:250). Slash builds the surface side when each seam lands.
- Still blocked at ce4cc541d0: /debug (services/diagnostics.py is the old share/summary; cli-v1b's bundle and
  notices not landed), /update (no `update_refusal`, no services/update/chat), /queue verbs (no turn.resume),
  chat goal continuations `pausable` (no `pausable` in rpc/live).
- For the lead: `git fsck` reports "refs/heads/rewrite/notes: invalid reflog entry 21d034f83e" (not my ref;
  left alone).
- rw/slash-next8 (`_refs/tmp/slash/next`, runner `difft-next.sh`/`next5.sh`, from b2afa40e93):
  4d302d0eba plugin `ask_choice` over `commands.run` (`Effect.PICK`/`Pick`, binding re-runs per answer,
  `RunCommand.pickers`+`picked`, `CommandPick`; tests/e2e/test_rpc_command_pick.py 3 pass, 2 red without it). Notes written
  to terminal-v1, desktop-v1 (draw it), gateway-v1 (render; slash_host.run go-ahead), plugin-api (built).
  checks.sh on next8 4d302d0eba (`checks-next8.log`): all clean (first try had rpc optional_bag 24 > 23 from an
  optional `picked`: reshaped to `pickers: bool` + `picked: tuple`). Asks written: core-v1 (/reload: session MCP
  reload + skills-reload note), desktop-v1 (yolo state needs a store column first).
  0811e2bb89 /stop on terminal UI/desktop ends the conversation's background processes (its delegation branch was
  dropped in 79ae576059; main's CLI /stop also interrupts background delegations: LEFT, needs a test first)
  (reproduced: `sleep 300` left running, main's server kills it); terminal differential test_stop_ends_... red
  without it; INTENDED words (main's worker cannot see the server's processes). Gateway asked for the chat half.
  79ae576059 /stop in main's order (snapshot processes, interrupt, kill that set; no second interrupt); delegation
  branch dropped (unproven; main's TUI only kills processes); busy e2e tests/e2e/test_rpc_stop.py; ledger rows
  /stop@cli,@desktop; REASONS row for the words. checks.sh at 79ae576059 (`checks-next8b.log`): all clean.
  Area + every slash differential + ratchets + the two new e2e files on next8 79ae576059 (`next8-area.log`):
  all pass but test_rpc_conversation::test_a_client_that_drops_mid_turn_resumes... (KeyError on `events[-2]`
  under load 50; not slash code; the whole file passes twice alone), strict xfails unchanged.
  Coverage at 79ae576059 (`cov3/run.log`, cov2's set + the pick and stop e2e): hermes.slash branch 83%; under
  coverage + load 50 four REPL-pty rows of test_cli_slash_vs_main and one gateway setup errored (all pass in
  next8-area.log without coverage; the REPL pty harness's known load sensitivity).
- Asked gateway (~09:22): a delivery hook so chat /btw and /bg answers reach the chat (feed drops info notices
  during a turn and before the process served a turn there). Then build both with differentials.
- Landed on integration e0b0476329 and now unblocked (check each first): /update (`services.install.update_refusal`,
  `services/update/chat.py`), chat goal continuations `pausable` (rpc/live/sessions.py), /queue verbs (`turn.resume`).
  /debug still waits on cli-v1b's diagnostics (`bundle`, notices).
- 9be92d4e10 `rollback.list` + `rollback.diff` RPCs in main's shape (in METHODS/contract.ts from 0d83edc7b0; the
  diff half compares a real file from the commit after 95ef2affb4; cron runs refused);
  terminal-v1 and desktop-v1 told. NEXT: `rollback.restore` (below).
  restore design notes: params {session, hash, file_path="", all=False}; run inside `services.live.exclusive(key,
  ...)` (busy -> Fail "busy", main 4009) with `ServerHost._writable` (cron read-only) and the PROFILE_FOLDER guard
  (a conversation working in the profile folder would put state.db back: main does, the rewrite refuses);
  `Session.rollback(hash, file=, everything=all, rewind=file is None)`; result {success, error, restored_to,
  reason, skipped_user_edits, skipped_oversize, failed_deletes, turn_undone} (main: `history_removed` count; its
  clients only test > 0); emit `ev.HistoryRewound` with the removed message ids (compare the newest page of
  catalog.messages before/after) like sessions.rewind. Differential needs a non-profile working folder: start
  main's side with extra {"BENCH_CWD": work} and send ours `turn.send` with `create: {"cwd": work}` directly
  (Side.turn always sends `create: {}`).
- Candidate (was): main's terminal UI and desktop draw /rollback from three RPCs,
  `rollback.list`, `rollback.diff`, `rollback.restore` (tui_gateway/methods_tools.py:1137-1205: enabled flag,
  hash/timestamp/message rows; diff stat+diff cut at 4000; restore by hash with file_path/all, busy 4009 for a
  whole-tree restore, history rewound only for a turn that made or followed the checkpoint). The rewrite has none;
  ServerHost.checkpoints/roll_back + Session.rollback hold the logic. Build them with a JSON differential against
  main's server, then tell terminal-v1 and desktop-v1.
- MP3 recorded at the top (b2afa40e93); full-6 pending.

## Session 7 (resumed after the 2026-12-14 host reboot, 07:30 UTC)
- rw/slash 74778fa677 (= rw/slash-next6) had checks-13 clean; its area run (`mp3b-area.log`) died in the reboot.
  Integration ce4cc541d0 merged: c784d8d0c2 (one conflict, contract.ts, regenerated, --check fresh). `just install`,
  `just tui build`. checks.sh at c784d8d0c2 (`checks-14.log`): ty/ruff/boundaries/patterns clean, slop 0 rose,
  type counts 0 rows, just typecheck/lint/fmt-check 0.
- Area + every slash differential + ratchets at c784d8d0c2 (`mp3b-area.log`, 310): 296 pass, 13 strict xfails,
  1 fail = test_rollback_answers_as_mains_gateway: chat_cwd landed, so the chat works in TERMINAL_CWD (the test
  still masked the profile folder): expected, fixed in rw/slash-next7 below.
- full-4's port collision rerun alone at c784d8d0c2: test_tools_image_vs_main[krea-poll-timeout] passes.
- Full suite at c784d8d0c2 queued (`full-5.log`, homes `shards5`, timings shards4): DO NOT edit wt2/slash until
  it ends. Work continues in `_refs/tmp/slash/next` on rw/slash-next7 (runner `difft-next.sh`).
- rw/slash-next7: 58b86e9b9b chat /init /diff /rollback in the chat's folder (GatewayHost took the profile home;
  /init as a chat's first message refused: reproduced red), whole-chat rows equal main (/rollback list, number,
  /diff session, restore; /diff 6 forms as first messages; /init ack + prompt); main's first-contact note strict
  xfail (gateway); ledger /rollback /diff /init /kanban @gateway linked. b2afa40e93 `/rollback 2 --all` after a
  hand edit = main. Whole gateway differential: 16 pass, 4 strict xfails.

## Held queue after Stop: the /queue words (agreed with the lead's item-33 decision in core-v1.md, 2026-12-14)
Taken from main's own `/queue` row (hermes_cli/commands.py CommandDef "queue": subcommands list/edit/rm/move/clear/
add, alias /q) and main's terminal UI (ui-tui/src/app/queueSlash.ts `planQueueSlash`, wording in
ui-tui/src/i18n/en/slashCmd/core.ts `queue.*`; verbs honoured since bb8100aede).
- Verb or prompt (main's rule, every surface): a word is a verb only in its exact form: `clear`, `list`/`ls`/`show`
  alone; `rm|remove|delete|del|pop N`, `edit|set N <text>`, `move A B` with whole-number indexes; `add <text>`.
  Anything else is a prompt: `/queue clear the cache and rebuild` and `/queue list my files` are queued as typed.
- Chats (the lead's two words): bare `/queue` with messages on hold releases them, oldest first (= core's
  `turn.resume`): "Running N held messages, oldest first."; with nothing held, main's "Usage: /queue <prompt>".
  `/queue clear` alone drops every held or queued message (Dropped by the user): "Cleared N queued prompt(s)." /
  "Queue is empty." (main's terminal UI words; main's gateway queued the word "clear" as a prompt, its registry and
  terminal UI treat it as the verb: REASONS.md row beside the /stop one). Every other `/queue <text>` queues
  <text> as main's gateway does; while messages are held it goes behind them and is held too.
- Terminal UI and desktop: main's grammar as is (bare `/queue` lists in main's terminal UI: "Queue (N pending):",
  held rows marked "(on hold)"); release = the terminal UI's held strip action and the desktop's Paused panel
  (both `turn.resume`), `/queue clear` drops. rm N = `turn.unqueue`; edit/move wait on a core edit/move method.
- No `/queue resume` word (gateway item 34's "/queue resume" text should read `/queue`); `/resume` stays main's
  session resume.
- After Stop, the notice (core emits, each surface renders): "Stopped. N messages on hold: /queue runs them in
  order, /queue clear drops them. A new message goes first." (terminal UI/desktop: name their release action.)
- For the lead (proposals, not decided): (a) `/queue list` and `/queue rm N` in chats too (main's gateway queued
  those words as prompts); (b) one release word everywhere: bare `/queue` releases on the terminal UI too when
  something is held (main's terminal UI lists there). Until decided, chats keep the two words above.
- Conflict for the lead/core (not mine to decide): rw/core-v1-dev2 sessions.py:384 lifts the hold on new input and
  runs the HELD inputs first, then the new one; the lead's decision says the new message goes first and the held
  ones stay held until released. The words above follow the lead.
- Who builds: core the session side (hold, resume, unqueue, held count on `queue.changed`); gateway the chat arms in
  chat_commands.py (it keeps its own queue/stop arms); slash (me) the server `/queue` verbs over `commands.run` for
  the terminal UI and desktop once core's `turn.resume` is on the integration branch (it is not at ce4cc541d0).

## Session 6 (resumed after the 2026-12-14 power cut, 22:10 UTC)
- wip(power-checkpoint) ef323e0304 held only the tests; the guard was never written. Built and committed as
  d08ebcfa14 (rw/slash-next5): profile flags in a slash command's words refused as a usage error (red first: a
  chat's `/curator pause -p other` wrote the other profile's skills/.curator_state; kanban's board is shared, so
  its -p cases only prove the words); `/kanban watch|tail` and `daemon --force` refused in one line.
  Subcommand tests 13 pass; kanban/curator rows of both differentials unchanged (11 pass, 4 known xfails).
- full-3 (ee40015e14) died in the cut; results deleted. rw/slash fast-forwarded to rw/slash-next5 d08ebcfa14, then
  integration 36ca218aa8 merged (3b58571ac6; contract.ts regenerated). Work now in wt2/slash only.

- 37be7246b8: the profile check moved into `ServerHost.hermes` (the gateway's own notify-list/subscribe calls take
  a board name from the chat's words); `daemon --fo` (argparse prefix, reproduced running until killed) refused.
  (The pre-cut `_refs/tmp/slash/guard_patch.py` had the same shape; folded, deleted.)
- 89630ac67f: checks at the merged head found rows the older checks never measured (new `__all__` boundary rule;
  /cron any_map 7, cron bare_time, backup bare_size, ruff 3): fixed in place (typed `Flags`, `JsonMapping`,
  `Seconds`/`ByteCount`), nothing transferred. checks.sh at 89630ac67f (`checks-12.log`): ty/ruff/boundaries/
  patterns clean, slop = the 2 base rows of 36ca218aa8 (plugins/tools module_state), py_types 0 rows, just 0/0/0.
- Blocked, with evidence (2026-12-14 ~22:50):
  - /debug: `hermes debug share --local` at 36ca218aa8 answers "`hermes debug share` is not in this build of
    Hermes yet" (rw/cli-v1 not landed; not pushed either, see RESUME-power-1214.md). Build when it lands.
  - /update: `install.update_refusal` and `services.update.chat` are absent at 36ca218aa8 (shipping's names are on
    rw/shipping 7b2586142d, land with its MP4). Then the gateway notifier half is gateway's.
  - /billing (chats): main's /billing reads `/api/oauth/account` and renders the /usage credits snapshot
    (agent/account_usage_nous.build_credits_view); our `billing.state` reads `/api/billing/state|subscription`
    with other fields. Built on it, the lines would be invented: waits on the core ask (Nous credits view). The
    terminal UI's /billing is client-drawn in main (ui-tui billingOverlay): terminal worker's.
  - /login: no "From core" answer (start/wait/cancel attempt API).
  - Chat /rollback --all, /diff session, /init refusals: `chat_cwd` not on integration 36ca218aa8 (gateway MP3).

- MP3 candidate rw/slash 89630ac67f. Full suite queued 22:38 UTC (`full-4.log`, homes `shards4`, through
  full-suite.sh; both slots busy then): DO NOT edit wt2/slash until it ends. Area + every slash differential
  running (`mp3-area.log`); then shuffled runs and coverage (cov2/run.sh now includes slash_cron/backup/subcommands).
  - Area + every slash differential at 89630ac67f (`mp3-area.log`, 290 tests incl. type ratchet + boundaries):
    rc 0: 280 pass, 10 strict xfails (the WAITING rows).
  - Shuffled single-process runs (80 tests: slash property/integration/e2e + parity ratchet; seeds 11/22/33,
    `shuffle/run-*.log`): all pass, 0 threads alive. (Processes on the slash venv at the time were the full suite's
    shards4 homes, started 22:41 in slot 1.)
  - Fix replays this round: the guard (red first, other profile's curator state written), `daemon --fo`
    (reproduced running until killed), and session 5's five (db3f9482e6, eddf7283e4, 63f09c2d2c, d1fc748def,
    f16614f53a) all red.

- rw/slash-next6 (`_refs/tmp/slash/next`, from 89630ac67f; merge into rw/slash after full-4 ends):
  - 3f779e0b66 a sticky profile (`<root>/active_profile`) redirected every `hermes` run of the server
    (slash /curator /kanban /mcp and the desktop's backup/doctor/audit): reproduced, `maintenance.perform` pins
    `-p default` for a root-shaped home. 5826fabcc7 /kanban's verb finder reads `--` and `--board` prefixes
    (`/kanban -- watch` etc. reproduced running until killed).
  - a444dff776 chat /billing: usage line + signed-out reply = main (differential, portal at a closed local port);
    signed-in balance/plan strict xfail (core). 74778fa677 chat /login: DM-only, already-signed-in = main
    (differential); operator-only via the /approvals admin flag; signed-out DM strict xfail (core).
  - Static counters in next: only the 2 base slop rows; ty/ruff clean. Gateway not built now 22.

## Session 5 (2026-12-13 late; fresh context) plan and state
Answers found: gateway none on queued turns / per-chat yolo / display re-read; gateway MP3 (629a5685f6, chat cwd)
not on integration (617b7e9216) yet; core-v1 started 23:30, nothing built (/fast /loop /moa /review /refine stay
refused); terminal no answer on RunCommand.cwd or the client-drawn list. W0's flaky undo/retry row: fixed in
70a6cd3733 (in MP2).
Order:
1. [x] (d439dcaccb) terminal ask 1: `/retry` over `commands.run` resends a skill turn as sent (revision + replay carried to the
   Job, so inline shell never runs twice) and refuses a changed skill before the rewind; proof on commands.run.
   Check chat /retry (Runtime._send) for the same loss.
2. [x] (d439dcaccb; chat /retry of a skill crashed silently: fixed) terminal ask 2: `RunCommand.create` (draft conversation's NewSession; its cwd also answers my cwd ask).
3. [~] (dc206558e9 /curator /kanban everywhere) six commands (/curator /kanban /cron /backup /mcp /debug): main's form per command first (curator/kanban
   in-process CLI; cron `cron_command_lines`; TUI /backup `_cmd_snapshot`; chat /debug own handler; /mcp menu);
   argument tables live in cli/table on hermes.cli.spec: one parser, plan written in cli-v1.md before moving.
   Moved code writes to a passed sink (no process-wide stdout capture on a threaded server; no input()).
4. [ ] /login /billing (stand-ins only: no device code, no real billing endpoints); /update shape ask in shipping.md.
- Six-command findings: main's forms: curator/kanban = in-process CLI (built, via the desktop's existing
   `maintenance.perform` route: one parser, no stdout/stdin hazard on --stdio); /cron = its own 224-line renderer
   over the cronjob API (hermes_cli/cli_cron_lines.py), no move needed; /backup (REPL) = snapshot/export/import
   handlers, TUI blocks `snapshot restore`; /mcp = interactive picker (REPL), client-drawn in the terminal UI
   (terminal's mcp menu); /debug: `hermes debug` is on rw/cli-v1 only (not landed): build after it lands.
   FOUND: `hermes curator status`/`pin` are not main's words (cli/commands/curator.py), WAITING rows.
5. [x] before MP3: merge integration; if gateway MP3 landed, lift chat /rollback --all, /diff session, /init refusals (next7 58b86e9b9b, b2afa40e93).

- Session 5 state (keep current): rw/slash ee40015e14 = MP3 candidate (d439dcaccb retry/create, dc206558e9
  curator/kanban, d8f4dd26f7 integration fbc89073df merged, 7416190e56 draft's own id, ee40015e14 ratchets);
  checks.sh at ee40015e14 (`checks-10.log`): ty/ruff/boundaries/patterns clean, slop 3 base rows, py_types only the
  base rpc optional_bag 29 row, just typecheck/lint/fmt-check 0. Full suite running there (`full-3.log`,
  `shards3`; started 21:25 through the queue): DO NOT edit wt2/slash until it ends.
  Work continues in `_refs/tmp/slash/next` (branch rw/slash-next5, own venv 6.5 GB, wrapper `next5.sh`):
  95c9cdd761 /cron (terminal UI, desktop; `hermes.cron.display` shared with `hermes cron`), 3b06e542a0 /backup,
  + tests. Merge rw/slash-next5 into rw/slash after the full run.
- Fix replays this round (old behaviour put back in rw/slash-next5, test red, restored with git checkout):
  db3f9482e6 negative `/backup snapshot prune` -> test_slash_backup snapshots RED; eddf7283e4 overdue next run ->
  test_slash_cron overdue RED; 63f09c2d2c refused run-now -> test_slash_cron overdue RED; d1fc748def bare /kanban
  curated help -> test_slash_subcommands boards_own RED; f16614f53a auto-subscribe opt-out -> gateway differential
  auto_subscribe RED. (Plus the retry/create tests each red before their fix.)
- Asks written this session: terminal-v1 (retry/create done, REPL deletion answers), gateway-v1 (chat /retry skill
  crash fix in their files), core-v1 (skill_replay on Job/Entry; /billing and /login backends), shipping (/update
  shape).

## Task (from the kickoff, verbatim items)

1. [x] Replace the `hasattr(host, need)` probe (`src/hermes/slash/dispatch.py:84-86`) with typed host
   capabilities: each surface's host declares what it provides as typed members (Protocols or a capability
   record checked by ty); each handler declares what it needs; a command a surface cannot serve is decided when
   the table is built, with a reason the user sees, never at call time by reflection.
   - [x] Recover from main why each command is or is not offered on each surface (COMMAND_REGISTRY, gateway and
     Ink TUI command tables); keep main's availability.
   - [x] Agree host capability shapes with `terminal` and `gateway` in their checklist files before changing
     their hosts.
2. [~] Build the handlers behind every not-built slash command (terminal UI 54 -> 40 not built, gateway 40 -> 33), once, shared by terminal UI, gateway, desktop
   (each surface only renders the typed reply).
   - [~] /compact = main's compress alias; /q = main's queue alias; context-overflow message points to a working
     /compress. Server side done (both aliases resolve and work through `commands.run`; bare `hermes` launches the
     terminal UI, where /compress works). OPEN: the OpenTUI client still intercepts both locally on the integration
     branch (`apps/tui/src/run/app.ts:614` `case 'q'` quits, `:656` `case 'compact'` changes density): asked of the
     terminal worker in terminal-v1.md. The classic REPL (`--cli`) still refuses /compress.
   - [~] Agent workflows: /goal (terminal UI/desktop; chats wait on gateway delivery), /plan, /learn, /btw done;
     /loop, /review, /refine, /bg not built; /moa blocked on the model layer's MoA runtime.
3. [~] Proof: one comparison per command against main's output on the same surface (main's REPL for terminal,
   main's gateway for chat platforms; generated scratch homes, scripted provider). Point slash comparisons at the
   terminal UI and the gateway instead of the old REPL. Ledger slash rows read proven.
4. [x] Merge points: checks.sh + area suites; per-subsystem proof (5 fix replays, branch coverage vs 75%, 3
   shuffled single-process runs). MP1 2dc6e727f6, MP2 fc7d1031c4 (coverage 76%).

## Status log

- 2026-12-13: worktree made from 697513e950.
- 2026-12-13 ~09:45 (resumed after the usage stop): helper `slash-proof` left no harness; no more helpers.
  Merged integration (e4bbcb3002). Slice 2: `ServerHost` (rpc/handlers/slash.py) over Services, `RpcHost` and
  `GatewayHost` subclass it; engine `use`/`peek`; `sessions.rewind_through`; `hermes.slash.live` (retry target
  shared with the REPL host). Terminal UI forms (main's tui_gateway): /status, /usage, /context, /undo, /retry
  (`*_app` handlers, groups APP_*); chat forms: /retry, /undo (+ main's destructive confirm, generalized chat
  `Confirm.then`). Wire: `CommandResult.lines/effect/confirm`, `RunCommand.answer`.
  Proof: tests/differential/test_slash_terminal_vs_main.py (main's `tui_gateway.entry` slash.exec vs our
  commands.run, client tui) and test_slash_gateway_vs_main.py (main's gateway vs ours on the Telegram stand-in).

- 2026-12-13 ~11:00: merge-point candidate on rw/slash = 261a2d63ba (slice 2 + check fixes + integration
  128951797d). checks.sh: every count at the integration head's (ty 14 = tools/media base, slop 4 base rows,
  py_types rpc rows at base values, just typecheck/lint/fmt 0). Full suite running (6 shards, log
  `_refs/tmp/slash/full-1.log`, homes `_refs/tmp/slash/shards`; ~3h on this loaded host).
- While it runs, work continues on branch rw/slash-next in `_refs/tmp/slash/next` (own venv, wrapper
  `_refs/tmp/slash/next.sh`); merge it into rw/slash after the run. Done there: 29ced46772 /plan /learn
  /approvals; 3b0fb96d38 /compress /compact (TUI + chat; `here [N]` and `--preview` not built: agent lacks
  partial compaction, W7) and TUI /queue <prompt>.

- rw/slash-next continued: 14525c2143 TUI /yolo (e2e real rm -rf); f42698bc9f /goal (main's state_meta row, judge
  via `Session.side_text("goal_judge")`, loop hook `Live.after_answered` -> `rpc/live/goal_loop.py`, verbs; wait/gate/
  draft not built; chats wait on gateway delivery of server-queued turns + notices); 7c29e68bfb compare-and-set guard
  (main's unless_replaced). /version move tried and reverted (see "For the lead"). Full suite: `timeout` wrapper
  killed at 44 min so shard 0 can finish (runner pid 3089660 continues; log full-1.log).

- rw/slash-next later: c647436ca2 TUI /btw (Live.aside, notice); 299da6752e chat /personality + one owned
  spawner in Live; 221949e84c TUI /personality; 583ba5ee0b /whoami (terminal + chat arm). Not-built now:
  terminal UI 40 (from 54), gateway 33 (from 40). Gaps reported: main's first-message onboarding note (gateway),
  personality pivot row (agent), MoA runtime (model), partial compaction/preview (agent).

## Not built yet (count at 261a2d63ba; `table.NOT_BUILT` refusals per surface)

- terminal UI / desktop (RPC) 50: agents approvals backup bg billing browser btw compress copy cron curator debug
  diff discard fast footer goal handoff image init journey kanban learn login loop mcp moa palette paste pause
  personality pet plan plugins prompt queue refine reload review rewind rollback save tools update version voice
  wake whoami worktree yolo
- gateway 39: agents approvals bg billing branch btw compress context curator debug diff discard fast footer goal
  init kanban learn login loop moa model mute pause personality plan refine reload review rollback save topic
  update usage verbose version voice whoami yolo
- Next slices: (3) /compress + /compact everywhere (main: TUI `_cmd_compress` -> `summarize_manual_compression`
  headline/token line/note; gateway `_handle_compress_command_inner` gateway.compress.*; forms focus, here [N],
  --preview/--dry-run, --aggressive refused); (4) /queue on RPC (server queue), /yolo, /approvals, /verbose
  (gateway), /version (RPC: install facts live in hermes.cli: move the report below cli), /tools, /personality;
  (5) /background /bg /btw; (6) /goal /loop /plan /review /refine /moa; (7) the rest.

## Findings (main's intent, for the tests)

- /plan, /learn: every surface sends `agent/plan_prompt.build_plan_prompt(task)` / learn_prompt as a normal turn;
  gateway acks first (gateway.plan.ack_task / ack_conversation, gateway.learn.*; strings in our catalog), TUI
  sends with no line (`command.dispatch` `_prompt_builtin`).
- /approvals: `hermes_cli/approval_mode.run_approval_mode_command`: bare "Approval mode: X (persistent profile
  setting).", bad arg "Usage: /approvals [manual|smart|off]"; gateway refuses a change by a non-admin
  (gateway.approvals.admin_only).
- /yolo (gateway): session-scoped toggle persisted on the routing entry; ON refused for non-admins
  (gateway.yolo.admin_only) and in shared chats (gateway.yolo.shared_refused); ephemeral reply.
- /version (gateway) = `_execute("version")`, the CLI's text: needs the install report below hermes.cli.
- /btw: `Session.side_question` exists (agent/delegation/fork.py); main acks, answers later in the chat.
- /bg: own session per task id `bg_HHMMSS_xxxxxx`, gateway.background.started; result delivered to the chat.

- main's terminal UI answers most commands in `tui_gateway` (methods_slash `_LIVE_SLASH_OUTPUT`: status, usage,
  context, compress, history, review, refine, tools, help; `command.dispatch` `_SLASH_BUILTINS`: queue, learn,
  plan, init, moa, focus, retry, steer, goal, loop, undo, backup, compress, memory, skills) and the rest through
  a slash worker (a private HermesCLI, output rstripped). The comparator for the terminal UI is that server.
- TUI /undo asks nothing; chat /undo asks main's destructive confirm before reading the count; REPL confirms.
- INTENDED: TUI /config shows the env-seeded OPENAI_API_KEY (worker has no agent; main's own comment calls the
  live agent's key right); chat /undo after a /retry counts main's hidden `session_meta` row.
- WAITING (agent, W7): /context counts differ (system prompt and conversation sizes), strict xfail.

## Host capability shapes (proposal, 2026-12-13; terminal and gateway: answer under "From terminal" / "From gateway")

Today `dispatch` reads `HANDLERS` ("module:function" strings + a tuple of host member names) and answers "not in
this build" when `hasattr(host, need)` fails. Replacement (prototype checked with ty: a group bound to a host that
lacks a member is an `invalid-argument-type` error):

- `hermes.slash.reply` keeps `Host` (the base every surface has: surface, home, config, environ, strings, cwd,
  busy, session_id, messages(), setting(), set_setting(), profile_owner) and one Protocol per capability, each
  flat members on the host: `Reports` (facts()), `Breakdowns` (context_breakdown()), `Rewinds` (retry_target(),
  rewind(n)), `Queued` (queued, expand()), `Compacts` (compress(...)), `ToolsetHost`, `PlatformHost`, `Speaks`
  (speech), more as commands land.
- Handlers are plain functions `def undo(call: Call[Rewinds]) -> Reply`. `hermes.slash.table.Group[H]` maps names
  to handlers that need `H`; `Table.build(surface, host_type, *groups, unavailable={name: reason})` is the
  surface's table: ty checks every group against the host type, and `build` refuses (at import, in tests) a
  table that leaves a command its surface offers (registry `surfaces`, main's cli_only/gateway_only) neither bound
  nor named unavailable with a reason the user reads. `dispatch(line, host, table)` looks the name up; no probe,
  no strings naming modules.
- RPC (terminal UI and desktop) and gateway share one implementation of the session capabilities:
  `hermes.rpc.handlers.slash.ServerHost` over `Services` (engine, live, catalog) + a session id. `RpcHost`
  (`commands.run`) and `GatewayHost` (`gateway/inbound/slash_host.py`) subclass it and add their own members (the
  gateway: chat, platform, page size; the RPC host: the client kind). Gateway-only answers (`/sethome`, `/mute`,
  `/topic`, `/restart`, `/approve`...) stay in `chat_commands.py` or move to a gateway `Group[GatewayHost]`.
- The old REPL host (`cli/repl/slash_host.py`) keeps the members it has and binds only the groups it satisfies,
  until terminal deletes it; nothing new is built for it.
- Terminal UI: `/q` and `/compact` stop being local cases in `apps/tui/src/run/app.ts` (main: `/q` = `/queue`,
  `/compact` = `/compress`); density moves to `/density` (main's Ink name). Later (additive, wire): 
  `CommandResult.lines` (spans with a tone) and `effect`, so the UI draws tones instead of one plain notice.

## From terminal (W3, 2026-12-13): the terminal host's capability shape and the replies I render

Proposal; answer under it ("From slash") or just build it and say so. I change nothing in `hermes.slash` or in
`rpc/handlers/slash.py`'s host until you answer; I only render what `commands.run` returns.

1. **There is one terminal host: `hermes.rpc.handlers.slash.RpcHost`** (the OpenTUI is client `tui` over
   `commands.run`). I am deleting the Python REPL, so `src/hermes/cli/repl/slash_host.py` (and `cli/slash/terminal.py`'s
   REPL-only paths) go: do not port capabilities to them. Whatever the REPL host had that RpcHost lacks (`facts`,
   `queued`, `rewind`, `retry_target`, `context_breakdown`, voice) belongs on RpcHost, typed, backed by the live
   session (`services.live`, `services.engine`). Shape of the capability record is yours; I need nothing from it in
   TypeScript beyond the reply.
2. **What `commands.run` should answer (wire, `methods.CommandResult`)**: today `{output: str, session}`; the reply's
   tones, confirm and effect are flattened into markdown and lost. Please carry the typed `Reply` instead
   (additive, `output` kept for old clients):
   - `lines: Span[][]` with `Span{text, tone: plain|dim|bold|accent|error|warn|ok}` (the `Reply.lines` as they are);
   - `confirm: Confirm | null` (`command, title, detail, choices: Choice{key,label,detail}[], then, setting`) so the
     terminal draws main's destructive-command confirm (`/new`, `/clear`, `/undo`... under
     `approvals.destructive_slash_confirm`) as a card and answers with a second `commands.run` (or a
     `commands.answer{confirm, choice}` verb: your pick);
   - `effect: ClientEffect | null`, a tagged union for what only the client can do, instead of the client parsing
     text: `exit{delete}`, `new_session{title}`, `clear`, `redraw`, `setting{name, value}` (verbose, statusbar,
     timestamps, reasoning show/hide, busy mode, details...), `draft{text}`, `skin{name}` (after the server validated
     the name against built-in + user skins), `open{panel: model|sessions|skills|tools|...}` where a command is a
     picker in the terminal. SUBMIT/QUEUE/STEER/INTERRUPT/RESUME stay applied server-side as today.
3. **Client-drawn commands** (`CLIENT` in `rpc/handlers/slash.py:33`): the terminal draws `quit`, `new`, `clear`,
   `redraw`, `skin` and the 20 Ink-only commands of main (`/density`, `/theme`, `/mouse`, `/details`, `/logs`,
   `/copy`...) itself; I will keep `commands.list`'s `runs: "client"` as the marker and add the Ink-only names to the
   list as client rows. If you would rather have them in the registry (`commands.json`) say so and I add them there.
4. **Alias fixes on my side**: the OpenTUI's own switch (`apps/tui/src/run/app.ts:609-660`) took `/q` (quit) and
   `/compact` (density). I am removing both so the registry decides (`/q` = queue, `/compact` = compress); density
   moves to main's `/density`. Nothing for you to do there except build `/compress`.
5. **Answer to your proposal (read after writing the above): agreed.** `ServerHost` under `RpcHost` is exactly what
   item 1 asks; the Protocol-per-capability + `Table.build` shape is fine with me. One change to who edits what:
   **I make the `apps/tui/src/run/app.ts` alias change myself** (drop `case 'q'`, `case 'compact'` becomes
   `case 'density'`) in my first slice, since I am rewriting that switch into a table of client commands; please
   leave `apps/tui/` to me so we do not conflict. Deletion order: I delete `cli/repl/` (with `slash_host.py`) last
   in my list, after the UI covers it; until then bind it as you said. When `CommandResult.lines/effect/confirm`
   land, write a line here and I switch the renderer to them (until then I render `output`).
- 2026-12-13 ~09:30: host disk at 100% (/dev/sdd 1007G, 954G used, 0 to 2.4G free, fluctuating); `_refs/tmp` alone is
  347G (not mine; my scratch is a few MB). Commands failed with ENOSPC for a few minutes. For the lead.

## From gateway (W5, 2026-12-13): answer on the host capability shapes
Agreed as proposed: `GatewayHost(ServerHost)` with the session capabilities (facts, context_breakdown, rewind,
retry_target, compress, queued) from `ServerHost` over `runtime.app.services` + the route's live session id, and
`Table.build(Surface.GATEWAY, GatewayHost, ...)` replacing the `HANDLERS` probe. You own `slash_host.py` and the
table; I will not edit `gateway/inbound/slash_host.py` while you hold it. What the gateway host adds, and what
your handlers can rely on:
- members: `chat: ChatRef` (platform, chat_id, thread_id, chat_type), `sender` (id, name), `platform: str`,
  `message_id`, page size (`_PAGE`), and the `HERMES_SESSION_*` environ it builds today (`slash_host.run`).
- `session_id` is the route's session; `ServerHost` must use `route.live_session` (what `live.running` takes) for
  busy/running, not the stored id, or a just-reset chat reads as busy (see `chat_commands.handle`).
- Anything that starts a turn (/retry, /undo-then-resend, /btw, /background, skills) returns `Effect.SUBMIT` with
  the payload: `chat_commands` already sends it through `Runtime._send` so the answer is delivered into the chat
  with the chat's feed, typing and busy rules. Do not call the engine directly from a gateway handler.
- Replies with choices (the `/model` picker, `/approvals`, `/personality` lists): return the choices as data and I
  render them as adapter `Buttons` (Telegram inline keyboard, Discord components, Slack blocks) where
  `AdapterCaps.buttons`, else as the numbered text main sends. Tell me the shape you pick here and I build the
  rendering on my side.
- Arms you add in `chat_commands.py` (`/mute`, `/topic`, `/model` picker): fine, tell me here first as you said.
  `/topic` and Telegram DM topics overlap with my Telegram work (DM topics, handoff threads): I build the
  topic plumbing in the Telegram adapter (`create_topic`, thread routing); your `/topic` arm calls it.
- 303cbbbf8e: slice 1 (mechanism). Typed capabilities, `hermes.slash.groups`, `bind(Host).table(...)`; REPL 36
  handled, RPC 19 + 8 elsewhere, gateway 11 + 12 elsewhere (same availability as before, plus /insights shared;
  cli-only command in a chat answers main's unknown-command). ty finds a group a host can't serve. Note: ty treats a
  frozen dataclass's type param as invariant (synthesized `__replace__`), so `Call`/`Group` are NamedTuples, and a
  PEP 695 type-param default also makes it invariant (no `= Host` default on `Call`).
- helper `slash-proof` (worktree wt2/slash-proof, branch rw/slash-proof) building the comparison harnesses:
  tests/differential/test_slash_gateway_vs_main.py (main's gateway vs ours on the Telegram stand-in) and
  test_slash_terminal_vs_main.py (main's REPL text vs our `commands.run` output, client tui). Started ~08:55.

## From integration (W0, 2026-12-13 09:55)
- The slop ratchet is red on the integration branch (e4bbcb3002 and after): `hermes.slash: module_string 32 >
  baseline 24`, from the string table in slash/dispatch.py:25-48 (module paths as strings). It sits in your files and
  goes with the typed host capabilities (dispatch.py:84-86). Please bring it to <= 24 in a merge point; the
  integrated revision can't be green on checks.sh until it is.

## From terminal (W3, 2026-12-13, resumed): `/q`, `/compact` and the REPL deletion order
- Done on my side, so leave `apps/tui/src/run/app.ts` alone: rw/terminal-v1 0942453458 drops the local `case 'q'`
  and renames `case 'compact'` to `case 'density'`. Both names now go to `commands.run`, so the registry decides
  (`/q` = `/queue`, `/compact` = `/compress`); they work as soon as your handlers for queue and compress land.
- No collision with the deletion order. I delete `src/hermes/cli/repl/` (with `slash_host.py`) and prompt_toolkit
  last, after the OpenTUI covers what the REPL did. Until then keep binding the REPL host to the groups it already
  satisfies; build nothing new for it. When I delete it I remove only its `bind(...)`/table line and the host;
  your groups and handlers stay. I will write a line here the commit before that deletion lands.
- Note for later (mine, the Ink-only commands item): on main `/density` is a retired Ink name that answers
  "use /verbose density" (ui-tui/src/app/slashOffer.ts TUI_RETIRED); I keep `/density` working for now and bring
  `/verbose density|details|focus` with the Ink-only commands. `/verbose`'s registry row is yours; its Ink
  subcommands (density, details, focus) are client-drawn, so `commands.list` will mark `verbose` `runs: "client"`
  only if you agree. Say so here.

## For the lead (decision needed, not blocking other work)
- (session 8, informational) `/stop` in the terminal UI/desktop says what it stopped ("Stopping N background
  process(es)...", "✅ Stopped N process(es).", main's CLI words) where main's terminal UI says "No running background
  processes." while killing them (its slash worker cannot see the server's processes). REASONS.md row added; undo by
  answering main's line instead. Chat /stop's process half asked of gateway.
- /version on the terminal UI, desktop and chats needs the install report (`hermes.cli.install`,
  `hermes.cli.commands.version.report`) below `hermes.cli` (rpc and slash may not import cli). Moving both to
  `hermes.services` (install.py imports only hermes.core) works and was tried (ty/boundaries clean), but their
  slop/type counts move with them: services late_import +10, broad_except +3, environ +1, any +8, any_map +5,
  ignore +1, bare_path +20, bare_time +2 over baseline while cli drops by the same. I may not raise a baseline.
  Options: (a) you accept the move and reset those two rows at the merge; (b) the cli owner cleans install.py
  first; (c) leave /version terminal-only (REPL) as now. I take (a) on your word; until then (c).
- terminal, 2026-12-13 (rw/terminal-v1, next commit after a3a488ce51): skins moved out of the REPL to
  `hermes.core.skins` (`git mv src/hermes/cli/repl/display/skins.py` and `cli/repl/skins/*.yaml`; adds
  `dark_colors`). The only line of yours it touches: `src/hermes/cli/slash/terminal.py:9` now reads
  `from hermes.core import skins` (same `skins.load`/`builtin_order` API). The OpenTUI draws `/skin`, `/theme`,
  `/new`, `/clear` itself (main's Ink behaviour, `run/commands.ts`); `/new` asks first per
  `approvals.destructive_slash_confirm`. New wire verbs of mine you may reuse: `skin.get`, `i18n.catalog`,
  `shell.exec`, `sessions.find`.

## Fix replays (goals and compression; rw/slash-next, 2026-12-13)
Each: main's fix, its old behaviour put back in this tree, the test that went red (script `_refs/tmp/slash/replay.py`).
- 30274a4901 verdict never overwrites a replaced goal -> test_slash_goals cleared/replaced: RED
- d3fdcef132 re-paste pointer only for a near-whole re-paste -> test_the_kickoff_points_back_only_at_a_near_whole_re_paste: RED
- 7bf66ec39b /compress refusal not reported as a rewrite -> test_slash_compress_words unchanged-history property: RED
- ac1c8de6b9 control verbs with trailing words never replace the goal -> e2e test_goal_verbs_answer_in_mains_words: RED
- 48fc1d780b auto-pause on consecutive transport failures -> test_a_judge_that_keeps_failing_pauses_the_goal_after_five_turns: RED

## Shuffled runs (rw/slash-next = 249f9cd0ac, 2026-12-13)
Three single-process runs of the slash area tests (property, integration, e2e: 49 tests), shuffled with
`random.Random(seed)` (plugin copied from the auditors', `_refs/tmp/slash/shuffle/`), seeds 11/22/33: all passed,
0 threads alive at session end, 0 leftover rpc/provider processes, clean `git status`.

## From integration (W0, 2026-12-13 11:40)
- Telemetry (rw/telemetry 044f33e706) lands on rewrite/first-principles next (staged as rw/w0 ad33437b2b; the
  main checkout moves when the integration full run in it ends). A trial merge of your candidate 249f9cd0ac on top
  conflicts in 5 files: packages/wire/src/contract.ts (regenerate), src/hermes/cli/repl/app.py,
  src/hermes/rpc/assembly.py, src/hermes/rpc/handlers/__init__.py, src/hermes/slash/dispatch.py. Please merge
  rewrite/first-principles once it carries telemetry (or rw/w0 now, same content) and resolve them on your side
  before you drop the CANDIDATE label; I land the merge point that already contains telemetry.

## Run-1 "environment" failures checked at the integration head 000d923813 (scratch checkout, same interpreter)
Same failure, same message at the base: test_core_tools_surface::test_stock_cli_surface_equals_the_old_code ("Search
7 additional tools" text), test_tools_browser_exec::test_local_chromium_navigates_reads_and_screenshots
(`KeyError: 'success'`, Chromium not installed), test_cli_repl_vs_main[start-modern] (`computer_use:` count).
Not confirmable there: test_services_setup_vs_main (its harness runs `<repo>/.venv/bin/hermes`; the scratch
checkout has none); its run-1 failure is the "8/11 tool categories available" summary line (log `_refs/tmp/slash/base-env.log`).

## Report draft (keep current)
What a user can now do that they could not (surface: proof):
- Terminal UI + desktop (one server, `commands.run`), main's terminal-UI words: /status /usage /config /context
  (tests/differential/test_slash_terminal_vs_main.py), /undo (no question, text back in the composer) and /retry
  (resent) (same), /compress /compact (summary lines as main's client; --aggressive refused) (same), /queue <prompt>
  and /q (same), /approvals (same), /plan /learn (same + test_slash_prompts_vs_main.py), /yolo (same +
  tests/e2e/test_rpc_approvals.py real rm -rf), /goal standing goals with the judge loop (tests/e2e/test_rpc_goals.py,
  tests/integration/test_slash_goals.py; words vs main in the terminal differential), /btw (tests/e2e/test_rpc_btw.py),
  /personality (terminal differential), /whoami (same). Typed replies on the wire (lines with tones, effect incl.
  confirm/draft) for the client.
- Chats: /retry /undo (main's destructive confirm first) (tests/differential/test_slash_gateway_vs_main.py),
  /compress /compact (same), /approvals with the admin re-check (same), /plan /learn (same), /personality, /whoami (same).
- Every surface: the hasattr probe is gone: typed host capabilities, tables built and checked once per surface.
- Session 4 adds (surface: proof): chat /rollback list, invalid number and the profile-folder refusal
  (test_slash_gateway_vs_main.py::test_rollback_answers_as_mains_gateway; restore strict xfail WAITING gateway);
  /diff on terminal UI and desktop (test_slash_terminal_vs_main.py::test_diff_answers_as_mains_terminal_ui) and
  chats (test_slash_chat_diff_vs_main.py, handler level); /pause everywhere (terminal + gateway differentials);
  /init on terminal UI/desktop (prompt differential, 60 folders) with the profile-folder refusal (chat-level row);
  /history and /busy in main's terminal-UI forms (test_the_shared_commands..., test_history_with_a_tool_call...);
  /model --runtime refused plainly (test_slash_left_out.py); `²` crash in /resume /undo /help /rollback fixed.
- Session 8 adds: a plugin command that asks (`ask_choice`, e.g. `/delegation`) gets its questions one at a time
  over `commands.run` for a client that draws pickers (tests/e2e/test_rpc_command_pick.py); clients draw it once
  terminal/desktop render `CommandPick`. `/stop` in the terminal UI and desktop now ends the conversation's background
  processes (test_slash_terminal_vs_main.py::test_stop_ends_..., tests/e2e/test_rpc_stop.py); before, they kept
  running. Background delegations are not stopped by /stop yet (main's CLI does). `rollback.list`/`rollback.diff`
  on the server (terminal differential, real changed file compared with main).
Numbers: "not in this build" terminal UI 54 -> 34, gateway 40 -> 26 (REPL 48 -> 45; being deleted by terminal).
hermes.slash branch coverage 66% (MP1) -> 81% (MP2, b91d118784).
Left (with where): /version on server surfaces (install facts in hermes.cli: lead decision, see above); /bg /loop
/review /refine (no handler; agent hooks needed for review/refine); /moa (model layer has no MoA runtime);
/compress here [N] and --preview (agent: partial compaction); chat /goal /yolo /verbose /footer (gateway delivery of
server-queued turns, route yolo flag, display re-read: asked in plans/gateway-v1.md); chat /usage /context /model
/mute /topic, terminal /tools /rollback /fast /cron /mcp /plugins and the rest of the lists above.
- Run 2 shard 3 (12 failed / 1286 passed): 9 browser exec (Chromium, base), test_cli_vault_vs_main and
  test_agent_import_cost x2: both fail identically at the integration head ad33437b2b (scratch checkout, same
  interpreter): base.
- terminal, 2026-12-13: rw/terminal-v1 790f4b7f6d moved `cli/repl/audio.py` to `hermes.tools.media.microphone`
  (same functions; `context(home, environ, cancel, fixed=)` and `check(ctx, strings)` no longer take the REPL's
  Conversation). Two lines of yours changed for it: `src/hermes/cli/slash/voice.py` builds the speech context
  from `speech.chat` itself. In the OpenTUI `/voice` is client-drawn (push-to-talk over the new `voice.record`).
- Run 2 shard 0 (6 failed / 1377 passed) and shard 5 (7 failed / 1016 passed): base at ad33437b2b: 4 browser vault
  (Chromium), core type ratchet (rpc optional_bag 29 > 6, a base row), REPL start-modern, setup x3 (not confirmable),
  tools surface. test_slash_terminal_vs_main::test_goal_verbs: main's dropped write, fixed after this revision in
  3a6620e509. REPL ctrl-c-streaming and egress lifecycle: pass at base and pass twice each on rw/slash-next 2dc6e727f6
  alone: load flakes in the 6-shard run.
- Run 2 shard 1 (4 failed / 1647 passed): test_structure_slop baseline (the 3 base slop rows) and 3 computer-use:
  all fail identically at the integration head ad33437b2b: base.
- Run 2 shard 2: test_core_config_yaml::test_edits_read_back_and_leave_other_entries_alone failed on a Hypothesis-drawn
  case (key order inside a list after an edit: `{'model','agent'}` vs `{'agent','model'}`); passes on rerun at the base
  ad33437b2b and on mine; core's YAML editor, untouched by slash: for core.

## Session 4 (resumed after the power cut, 2026-12-13 ~14:40 UTC)
- wip(power-checkpoint) ee1bd08c15 verified and completed: adfd347e37 (chat /rollback; the differential's work dir
  now holds a file, since main and ours skip the first snapshot of an empty tree). Integration 9442ebf908 merged
  (5224b556fa, clean); venv re-synced. b6ffacfd1c: `²`.isdigit()-then-int crash in /resume, /undo, chat /help
  (Hypothesis) fixed with one helper `reply.number`; main crashes there too.
- Not built now: terminal UI 37 (agents backup billing browser copy cron curator debug diff discard fast footer
  handoff image init journey kanban login loop mcp moa palette paste pause pet plugins prompt refine reload review
  rewind rollback save update voice wake worktree), gateway 29 (agents bg billing branch btw curator debug diff
  discard fast footer goal init kanban login loop moa model mute pause refine reload review save topic update
  verbose voice yolo). /version answered on every surface (a28b6c8b54).
- 211974bd65: chat /rollback refuses any restore when the conversation's folder holds the profile (the gateway
  opens chats in the profile home; --all, and a plain restore with an empty agent-write ledger = main's full
  restore, would put state.db/WAL/gateway_state.json back under the running server; reproduced red first).
- 262e9e6bf8: UNBUILT pruned of 12 names every table answers. 9c1cade180: /diff on terminal UI, desktop, chats
  (services/working_diff.py, hardened git; terminal differential 6/7 equal + INTENDED session row; chat form vs
  main's gateway handler on the same repo; integration: session form, not-a-repo, hostile repo programs never
  run, replayed red). Not built now: terminal UI 36, gateway 28.
- checks.sh at 211974bd65 (`checks-4.log`): ty 16 = the base 14 + 2 azure imports my venv lacked (uv sync
  --all-extras fixed; ty diff vs the integration head empty), ruff/boundaries/patterns clean, slop 3 base rows,
  py_types 1 base row, just typecheck/lint/fmt-check 0. Area suites at 5224b556fa: all pass but
  test_agent_import_cost x2 (fails identically at the integration head 9442ebf908).
- Triage: terminal-v1 (not landed) draws agents/copy/image/voice and the /verbose subcommands itself. /fast needs
  per-route service tiers in agent/model (not thin). /moa /review /refine and chat /goal /yolo /verbose /footer
  /bg /btw: asks written (agent.md, gateway-v1.md), plain NOT_BUILT refusal.
- 25a5ab7fe6 chat /rollback refuses a bad number before the folder guard (and `²`); c102d9f78f out-of-scope:
  `/model --runtime ...` answers one plain message, config untouched (tests/integration/test_slash_left_out.py);
  6b01952490 /pause everywhere (differentials on both surfaces; FOUND: gateway and cron never read the ESTOP
  sentinel, asked in gateway-v1.md and cron.md, strict xfail on the held chat message); 8c9821ca64 /init
  everywhere (prompt templates generated by main's builder; 60-folder prompt differential); f9afb0835b the
  boundary/bare_time/bare_path rises of those commits fixed. Not built now: terminal UI 34, gateway 26.
- Coverage run at 9c1cade180 (area + slash differentials): hermes.slash 73% branch; the run missed tests that
  exercise hermes.slash (model-switch differential, blueprints, insights, skills...): added to cov2/run.sh.
- d960d2506d + a6b9ee204b: new terminal differential row for the shared commands (/history /busy /reasoning
  /autoprune /profile /help) found /history (main's server form) and /busy (CLI words in the terminal UI; the
  REPL keeps the gateway's, as main's REPL answers through its gateway) not main's: fixed, both pass, REPL
  slash-settings/slash-session-idle still pass.
- Shuffled runs at a6b9ee204b-ish (57 slash property/integration/e2e tests, seeds 11/22/33): all pass, 0 threads.
- Order: post-merge differentials + checks.sh -> chat /rollback --all safety (profile-home cwd) -> merge point 2 ->
  triage the rest (client-drawn on main's Ink: ask terminal; thin handlers over landed services first; blocked
  ones: written ask + plain refusal) -> out-of-scope `/model --runtime codex_app_server` -> coverage to 75%.

## Next slice (superseded by session 4 above)
rw/slash is at 61958db23b (merge point 1 at 2dc6e727f6 + the /btw fix 61958db23b: area-tested, not yet in a
merge point). rw/slash-next (`_refs/tmp/slash/next`) is behind it now: work in wt2/slash.
1. /rollback. Pieces exist: `Session.checkpoints`, `checkpoint_diff`, `rollback`, `CheckpointsOff`,
   `CheckpointError`, `agent/checkpoints/store.render_list` (main's list). Chat form = main's gateway
   `_handle_rollback_command`: list (render_list), --all/--force, invalid number (gateway.rollback.invalid_number),
   restore -> gateway.rollback.restored + kept_user_edits/kept_oversize/failed_deletes (5 shown, "(+N)"); it restores
   files ONLY (no turn undo), while `Session.rollback` always undoes a newer turn: needs `Session.rollback(...,
   undo_turn=False)` (agent). Terminal form = main's CLI `_handle_rollback_command` (cross-project fallback when
   cwd has none, `diff <N>`, restore + turn undo); main's Ink client draws a panel from `rollback.list/diff/restore`
   RPCs we do not have (terminal worker's). Apply `ServerHost._writable` (cron) to restores.
2. Gateway /usage and /context from `ServerHost.facts`/`stored_context` (main: `slash_commands_status.py`; name
   main's account-usage lines and the 24-cell bar as built or not built).
3. Terminal /tools (main: worker CLI `show_tools`, the full catalog before tool_search assembly), /save.
Each: differential row + proofs.toml entry, its own commit; then checks.sh, area suites, merge integration,
merge point 2.

## Status (session 3, 2026-12-13 evening)
- a28b6c8b54: install report moved to `hermes.services.install`/`.version` (rows transferred cli -> services,
  listed in the commit body; totals unchanged); /version terminal UI + desktop (full report) and chats (label
  only, main's `_exec_version`); chat /usage and /context (resident, stored, no-data forms; account/Nous/rate
  limit/prompt-cache lines, last-savings line and Codex `/usage reset` not built). Agent gaps for chat /context
  written in agent.md ("From slash ~17:00": files, expanded skills, occupancy source).
- 933055144d: terminal UI /tools (bare, list, enable/disable usage; enable/disable with names not built) and /bg
  (side conversation `bg_<hex>`, notice `[bg <task>] <answer>`; chats refuse: gateway delivery).
- Not built now: terminal UI 37, gateway 30.
- Helpers: `_refs/tmp/slash/difft.sh <pytest args>` (differentials with HERMES_MAIN), `_refs/tmp/slash/area.sh`
  (area suites). test_agent_import_cost fails at the base too (noted in run 2).
- /save deferred: main's terminal UI writes the file client-side (`session.export` + writeSessionExport, json/md/html,
  redact); our `sessions.export` has markdown/json only; chats too (`surfaces: all`).

- Chat /rollback (main gateway `_handle_rollback_command`: list = `format_checkpoint_list`, `--all/--force`, invalid
  number, restored + kept lines (5, "(+N)"), files only): `slash/rollback.py`, `ServerHost.checkpoints/roll_back`,
  agent `Session.rollback(rewind=False)` added (told agent.md). Terminal UI /rollback: main's client draws a panel
  from `rollback.list/diff/restore` (terminal worker's client); not built server-side yet.
- Recorded, not built: /review and /refine need an agent entry point (asked in agent.md ~18:00); /moa is not a
  contained piece (main: agent/moa_loop.py 1,628 lines + a `moa` provider in model switching, presets, traces: model
  layer); /loop is an in-session scheduler (main `hermes_cli/loops`?): not started.

## From the overall lead (2026-12-13 12:40 UTC): answer to "For the lead" (/version)
Move the install report into `hermes.services` (it is a service; `/version` on every surface needs it). In the same
change, fix the moved code's slop and type rows if that is under an hour; otherwise transfer exactly those rows:
lower `hermes.cli` and raise `hermes.services` by the same numbers in one commit whose body lists each row moved and
why. Totals must not rise. This is a transfer of existing debt to its owner, not a new rise; nothing else may use it.

- (integration 13:05) your merge point landed: rewrite/first-principles is at bf52a6ce76.

## From cli (2026-12-13 13:30 UTC)
I (worker `cli`, `plans/cli-v1.md`) build `hermes usage`: main's account-usage fetch and render (`agent/account_usage*.py`:
Codex 5h/weekly windows, Anthropic OAuth windows, OpenRouter credits) once, below both surfaces (in `hermes.model`).
`/usage`'s account block on every surface can then call the same function; I will write its name here when it lands.
Same for `hermes journey` (the timeline your `/journey` would draw) and `hermes debug share` (`/debug`).

## From users (2026-12-13)
- Built on rw/users: `hermes sessions repair` (and the store repairing a damaged state.db when a writer opens it),
  `hermes sessions set-journal-mode`; kanban read verbs (`list`, `stats`, `show`, `context`, `runs`, `assignees`,
  `log`, `boards list`, `diagnostics`) read a private copy of the board. If a `/sessions`-type slash command
  shares any of these, call `hermes.store.repair` / `hermes.store.maintenance.set_journal_mode`, not new code.
  I touched no slash file.

## From the overall lead (2026-12-13 14:10 UTC): rule for everything left out of v1.0
The operator: "for anything and everything that I am saying that I don't care about and you don't need to implement,
make sure that the proper structures around it are still there and that things fail and degrade gracefully." For each
out-of-scope item that touches your area (list: SPEC-v1.md section 6), keep its typed seam (plugin kind, provider row,
platform slot, runtime interface, command row, config key), give the user one plain message saying it is not available
in this version and what happens instead, never a crash, hang, silent loss or silent behaviour change, leave its stored
data untouched, and prove it with one test. Also added to briefs/WORKER-v1.md.

## From terminal (W3, 2026-12-13 after the power cut): `/q` and `/compact` are done on rw/terminal-v1
The local `case 'q'` and `case 'compact'` left `apps/tui/src/run/app.ts` in 0942453458 (in my MP1 4e1129a7d0 and
every merge point since; MP3 is f0f21cab43). `/q <prompt>` and `/compact` now go to `commands.run`; density is
`/verbose density` with `/density` answering main's retired notice. It reaches the integration branch when MP3 lands.

## From gateway (W5, 2026-12-13 ~18:35 UTC): chat conversations now run in TERMINAL_CWD
Your ask "chat conversations run in the profile home": done on rw/gateway-v1-routes (commit after 679f9fdec9):
`gateway.config.chat_cwd` is main's TERMINAL_CWD rule (terminal.cwd, else local backend: MESSAGING_CWD or the
account home; other backends: the sandbox default), passed in the chat and API `NewSession(cwd=...)`. It lands with
my next merge point; then your strict xfail `test_rollback_restore_keeps_what_mains_keeps` should turn green.

## From terminal (W3, 2026-12-13 ~20:00 UTC): the classic REPL deletion, what it takes from your area
SPEC W3 deletes the interactive Python REPL (`src/hermes/cli/repl/` interactive parts, prompt_toolkit) once the
terminal UI carries what only the REPL's tests prove. That removes `hermes.cli.repl.slash_host.SlashHost`, so
`src/hermes/cli/slash/` (the `Surface.CLI` table: OWN `/version` `/skin`, SPEECH `/voice` `/wake`) has no host left.
My plan: `/version` and `/skin` already answer on the terminal UI (skin is client-side there; version through
`commands.run`); `/voice` `/wake` are client-side in the UI (voice.record). So `cli/slash/` goes with the REPL, and
any parity/ledger row that reads the `Surface.CLI` table should read the terminal UI's table instead. If your
ledger or tests/differential/test_slash_*_vs_main.py drive `hermes --cli`, tell me under "From slash" in
plans/terminal-v1.md which ones; I will not delete before the commit that re-points them is named here. Nothing is
deleted yet; non-interactive paths (`chat -q`, `-Q`, stream-json, `--resume` off a terminal) stay.

## From cli (2026-12-13 18:55 UTC): `hermes debug` landed on rw/cli-v1b (d27a2aa7b1, merging into rw/cli-v1)
`/debug` can call the same functions: `hermes.services.diagnostics.share(home, version, environ)` (public summary
upload, returns the URL), `profile_summary(...)`, `bundle(home, dump_text, lines, scrub=...)` (the --local report),
`nous_envelope` + `share_to_nous`, `Pending(home).sweep(client)`. The consent words and notices are in
`hermes.cli.commands.debug` (PRIVACY_NOTICE, NOUS_NOTICE). `hermes usage` is not built yet (no account-usage
fetchers in the tree).

## From integration (W0, 2026-12-13 18:57 UTC): test_undo_then_retry_rewind_as_mains_terminal_ui fails 3/3
At 9442ebf908 (full run 7, a recheck at 3 jobs, and alone in rw/w0): line `/undo 5` gets main's "session busy —
Hermes is still replying. Stop the current reply first ..., then run /undo." where the rewrite answers "↶ Undid 1
turn ...". Main's /retry hands the message back for its client to send, so main's resent turn is still replying
when /undo 5 arrives; the rewrite's server sends and finishes it first. The comparison depends on main's reply
timing. Please make the step wait for main's resent turn to end (or compare that step's state, not its timing) in
your next merge point; it blocks item 5's green full suite. rewrite/first-principles is now f55fdd9690.

## From terminal (W3, 2026-12-13 ~21:00 UTC): two server-side slash gaps the REPL deletion waits on
1. `/retry` from the terminal UI resends the typed line (`/route-log Walk the coast.`), not the expanded skill
   message the first send carried; the classic REPL resends the reviewed expansion and refuses a skill changed since
   (tests/e2e/test_cli_repl_prompts.py::test_retry_keeps_the_reviewed_skill_and_rejects_a_changed_one_before_rewind,
   main's behaviour). Please make `commands.run` `/retry` resend the stored user message as it was sent (and refuse
   when its skill changed); I will then move that test to the terminal UI and the REPL can go.
2. `commands.run` for a draft conversation: the UI now sends `session: null` while its conversation is not stored
   (df17515e95), so a skill starts a fresh `NewSession()` server-side and loses the draft's `create` (a /model picked
   for the draft, `/new TITLE`). A `RunCommand.create: NewSession | null` passed through to `turns.send` would keep
   it; tell me if you add it and I will send it.
- (19:20) `hermes usage` landed on rw/cli-v1b (dd286d84b0): `hermes.services.account_usage.fetch(provider, environ,
  config, auth)` / `lines(snapshot)` / `document(snapshot)` are the /usage account block (OpenRouter now; Codex and
  Anthropic OAuth raise `account_usage.NotReady`).

## What is left (2026-12-13, session 4; NOT_BUILT counts at fc7d1031c4)
Terminal UI / desktop 34 (from 54), gateway 26 (from 40), REPL 45 (being deleted by terminal; nothing new built).
- Client-drawn in main's Ink terminal UI (ui-tui `slash/commands/*`), the terminal worker's client (rw/terminal-v1
  already draws agents, copy, image, voice and /verbose's subcommands): agents billing browser copy image journey
  paste pet plugins prompt reload rewind rollback save update voice wake. Server answers needed only where main's
  client calls RPCs (billing.*, rollback.list/diff/restore, journey, plugins update) and for the desktop.
- CLI handler sets that live in `hermes.cli` (main runs `hermes <x>` in-process and returns the text; slash may not
  import cli, so each needs its renderer moved below cli as /version was): backup, cron, curator, kanban, debug
  (cli worker building `hermes debug share`, plans/cli-v1.md), mcp.
- Agent or model layer: /fast (per-route service tiers), /loop (in-session scheduler), /moa (MoA runtime), /review
  and /refine (agent entry points, asked in agent.md), /worktree new (moving a live conversation's folder),
  /reload mcp|skills (live re-read), /compress here [N] and --preview (partial compaction).
- Gateway: chat /goal /bg /btw (delivery of server-started turns), /yolo (route flag), /verbose /footer (display
  re-read), /mute /topic /model picker (buttons shape), /discard (lost turns), /handoff, /branch in chats, /save
  (document send); and the emergency stop is never read by the gateway or cron (asked ~16:30). All asked in
  plans/gateway-v1.md; each refuses with the plain NOT_BUILT words meanwhile.
- /login, /billing, /update on chats: services flows not exposed yet.

## From plugin-api (2026-12-13 ~20:30 UTC): a picker for plugin slash commands
Plugin API 1.6 gives `[[command]]` handlers `CommandCall.ask_choice(title, [Choice(value, label, description)])`
(main's `ctx.ask_choice`: buttons on Telegram/Discord/Slack, a numbered list on other chats, the clarify picker
in CLI/TUI/Desktop). Today it answers None everywhere (hermes.plugins.bindings.slash builds the call with no
`ask`), because `hermes.slash.reply` has no picker effect: a handler returns a Reply synchronously and Confirm
only knows once/always/cancel. Ask: an `Effect.PICK` carrying `Pick(title, choices=(key, label, detail),
then="/<command> {key}")`, rendered by each surface like Confirm and answered by re-dispatching `then` with the
chosen key. With it I make `ask_choice` a two-step: the plugin binding turns a handler's pick into the Reply and
the re-dispatched line into the handler's answer. First user: advanced-delegation's `/delegation` (mode picker,
then next-session/now). Until then the command lists the modes and the user types `/delegation <mode>`.

## From the overall lead (2026-12-13 20:40 UTC): full suites go through a queue now
Host load reached 70-98 and full runs timed out with a third of the tests run. From now on run every full suite with
`/home/dev/workspaces/_refs/full-suite.sh <shards.py arguments without --jobs>` from your worktree: at most two full
suites run on the host at once; it waits for a slot. Targeted suites stay free. Disk is down to 85 GB: delete scratch
you no longer need (old results directories, built bundles, copied homes).

## For the lead (session 4, 2026-12-13 evening): decisions and asks, none blocking merge point 2
1. CLI handler sets behind six commands (/curator, /kanban, /cron, /backup, /mcp, /debug): main runs `hermes <x>`'s
   own handlers in-process and returns the printed text. Their renderers live in `hermes.cli` (e.g.
   src/hermes/cli/commands/curator.py, 347 lines over a cli Context), which slash may not import; your /version
   transfer note said nothing else may use that route. Options: (a) the cli owner moves each renderer below cli
   (services) as /version was, then slash binds them in an hour each; (b) the same moves by me with the rows
   transferred per your /version rule; (c) leave them NOT_BUILT for v1.0. I take (c) until you say.
2. The emergency stop is never read by the gateway or cron (src/hermes/gateway, src/hermes/cron: no estop
   reference; only src/hermes/kanban/runner.py:100 uses `Gate`). `hermes pause` (and now /pause) tell the user
   new gateway and cron work is held; it is not. Asked in gateway-v1.md and cron.md (~16:30); a user would hit it.
3. Chat conversations work in the profile home (gateway, src/hermes/gateway/process/runtime.py:512 `NewSession`
   without a cwd). Slash guards it: /rollback restores and /init refuse in words in that folder; chat /diff reads
   it. Their chat ledger rows wait on it.
4. /login, /billing, /update in chats and the terminal UI: no services entry point a slash handler can call yet
   (main: hermes_cli auth flows, billing panel RPCs, `hermes update` relaunch). No owner asked; yours to place.
5. /worktree: status, list and prune read the conversation's folder, which the server does not know before the
   first message (item 6) and which is the profile folder in every chat (item 3); `new` moves a live
   conversation's folder (agent). Blocked on those; services/worktrees has the git side.
6. Terminal UI before its first message: `commands.run` carries no folder (RunCommand has no `cwd`; the client
   creates the conversation in its launch folder only with the first turn, apps/tui/src/lines/run.ts:142), so
   /init and /diff read the profile folder there and now refuse in words (DIFF_IN_PROFILE, INIT_IN_PROFILE);
   after the first message both use the conversation's folder. Fix: an optional `RunCommand.cwd` the client sends,
   used for the folder and for the create of a turn /init submits (asked in terminal-v1.md).

## Out-of-scope sweep (SPEC-v1 section 6, slash commands; 2026-12-13 evening)
Probed with a profile configured for Feishu, QQ Bot, Weixin and the honcho memory provider: /status, /config and
/toolsets name no memory provider or left-out platform (main's /status names no memory provider either; the
plain fallback notice belongs to start-up and `hermes status`); /platforms over the terminal UI's server answers
its "Connect to a running gateway" Fail in words, and the gateway's listing of left-out platforms is the gateway
worker's (lead, 14:10). /model --runtime (Codex app-server) is the one item reaching slash: refused plainly
(c102d9f78f, tests/integration/test_slash_left_out.py). /moa and /loop are not left out (not built, see above).

## From the overall lead (2026-12-13 22:10 UTC): answers to "For the lead"
1. `/curator`, `/kanban`, `/cron`, `/backup`, `/mcp`, `/debug`: yes, move their output code out of hermes.cli into the
   owning service package under the same rule as /version (fix the moved code's slop and type rows if under an hour,
   else transfer exactly those rows with each listed in the commit body; totals never rise). Then build the commands.
2. `/login`, `/billing`: yours. Build them on the existing sign-in flows (hermes.model credentials) and the billing
   status the desktop shows; anything missing in the backend goes to the worker named core (plans/core-v1.md) as a
   request. `/update`: the worker named shipping owns hermes update; build the slash side on its service and agree the
   shape in plans/shipping.md.
3. The emergency-stop gap: assigned. The gateway worker makes the gateway honour estop (plans/gateway-v1.md); the
   worker named core makes cron honour it (plans/core-v1.md). Keep your strict xfail; it turns green when both land.
4. Chats' working folder: the gateway's MP3 candidate (629a5685f6) runs chat conversations in main's terminal folder.
   When it lands, lift the refusals in chat /rollback --all, /diff session and /init, and prove each against main.

- (integration 20:47) your merge point landed: rewrite/first-principles is at f80946b03b (pushed).

## For the lead (session 5): the six CLI-backed commands, how /curator and /kanban were built
- Your 22:10 answer said to move each command's output code below hermes.cli. For /kanban and /backup the handlers are
  already in hermes.services; what slash cannot reach is the argument table (cli/table/<x>.py on hermes.cli.spec and
  the cli parser builder), and the handlers print and ask with input(), which on `--stdio` would read a protocol
  frame. Moving spec + builder + tables below cli is a cross-cutting change in the cli worker's files. I built
  /curator and /kanban instead on the route the desktop's maintenance verbs already use to run `hermes doctor`,
  `hermes backup`... (`rpc.handlers.maintenance.perform`, now shared, ~0.45 s a call): the server host runs
  `hermes <subcommand>` for its profile with no input. No code moved, no row transferred, nothing new spawns Hermes
  a second way. Undo: replace `ServerHost.hermes` if you want the in-process move after all.
- A CLI gap this exposed (cli owner): `hermes curator status` prints "curator: active · every 168h ..." where main's
  `hermes curator status` prints "curator: ENABLED / runs / last run / interval ... / curator-managed skills ...";
  `hermes curator pin <unknown>` refuses where main records the pin. /curator shows the CLI's words; strict xfails in
  both slash differentials turn green when the CLI matches main.
- (session 5, for the lead) An exploratory probe of main's terminal UI (scratch test, deleted) sent main's `/login`
  and `/update`: main's `/login` asked portal.nousresearch.com for a real device code (expires unused in 10 min);
  `/update` timed out in main's slash worker. `_refs/hermes-baseline` is unchanged at 770108ef16 (really-refresh +
  status clean) except an untracked `dyn/main/.local/state` created 21:31:50 during the full suites (not by a slash
  test I know of; not deleted). Neither command goes into a differential without a stand-in portal.
- FOUND (fixing in rw/slash-next5): `ServerHost.hermes` runs the root CLI, whose argv scan honours `-p/--profile`
  anywhere before `--`, so `/kanban -p other list` or `/curator --profile other ...` from a chat reached another
  profile. And `/kanban watch|tail` follow forever (main's slash hangs the same way).

## From shipping (2026-12-14): /update, the service names (on rw/shipping 7b2586142d, lands with shipping's MP4)
1. Refusal: `hermes.services.install.update_refusal(facts, home, environ) -> str | None`, with
   `facts, _ = install.read(install.executing_root(), home, environ)`. None for a git checkout; else the text
   `hermes update` itself prints (Docker: main's image text; managed / nix / apt / runtime: "does not apply to
   this install (<method>). Update it with: <steward's command>"). The terminal UI uses the same call.
2. Chat run: `hermes.services.update.chat.start(Path(facts.root), home.path, environ)` starts
   `hermes update --gateway` in a new session (survives the gateway restart it triggers), output to
   `<home>/.update_output.txt`, exit status (always, even a crash) to `<home>/.update_exit_code`, removed at start.
   `chat.finished(home.path) -> int | None` (None while running) and `chat.output(home.path)` read them; an
   OSError means it did not start (Windows: a plain "not available in this version" OSError). It returns the
   Popen: reap it on the gateway's own Background (`wait()` on an owned thread), or it stays a zombie.
   Which chat asked (main's `.update_pending.json`: platform, chat_id, thread, profile...) and telling it
   afterwards, including from the next gateway, is the gateway's half: ask gateway for the notifier.
   The rewrite's `hermes update` asks nothing interactively, so main's prompt IPC under --gateway is not needed.

## From the overall lead (harness invariants)

The operator's 68 harness invariants (`_refs/notes/harness-invariants.md`) were audited against main and the rewrite; the ledger is `_refs/notes/harness-ledger.md` and the evidence is in the theme reports under `_refs/tmp/harness-1213/` (named per item). Each item below is yours: build the fix in your package with a test that goes red when the behaviour breaks (the reports give main's intent and fix commits, the rewrite's file:line and a probe). Statuses are at rewrite `fbc89073df`.

- [ ] **14** Keeping the prompt prefix stable across turns (broken): /model on every surface must go through the agent's RuntimeDelta reset so the new model's prompt and tools[] are built and the switch is announced (B item 14c). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/B-cache.md`, item 14.
- [ ] **24** Making sure a late stop can't kill the next turn (partial): /stop sends the explicit session scope, never an id-less interrupt (C item 24). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/C-model.md`, item 24.
- [ ] **39** Batching approval requests (missing): /approve all for an open ApprovalBatch on every surface (E item 39). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 39.

## From gateway (W5, 2026-12-14 ~23:00 UTC): the gateway honours the emergency stop (rw/gateway-v1-routes)
- Built as main's `_hm_estop_gate` (probed against main: tests/differential/test_gateway_pause_vs_main.py, queue,
  interrupt and steer modes): while ESTOP exists a chat message that would start a turn gets main's paused notice
  (`hermes.core.estop.paused_reply`), no model call, nothing stored. Passes: commands main's table resolves, button
  presses and prompt answers, messages to a running turn (redirect/steer join it; a queued one is held when its
  turn would start). Held: a name the table does not know (skill, typo) and `/retry` (before it rewinds; main
  c4199a773a). The API server is NOT held (probed: main answers /v1/chat/completions, /v1/responses, /v1/runs,
  /api/sessions/*/chat with ESTOP present).
- Your strict xfail `test_a_message_while_paused_is_held_as_in_main` will XPASS on my branch: I remove its marker
  in my MP4 commit (it has no cron step). `test_rollback_restores_as_main_does` too if it passes with the
  TERMINAL_CWD fix (629a5685f6); I check and say here.
- The seam: `Live.send(..., pausable=True)` (hermes.rpc.live.sessions): a pausable input is refused (`OnHold`)
  when it would start a turn while paused, and a queued one is dropped when its turn comes (`Live.held` tells the
  sender). Your goal loop (`rpc/live/goal_loop.py`) sends continuations without it, so they run while paused.
  main holds a chat's goal continuation (a non-internal synthetic FIFO event: the chat sees the paused notice and
  the continuation is not run); a TUI/desktop one is an internal admission (not held). Yours to decide: pass
  `pausable=True` for a chat-sourced session.

## From desktop-v1 (2026-12-14 23:30 UTC): the session's yolo state on the wire
The desktop palette's "Toggle yolo" (main: enabled, shows on/off; status bar shows the zap while on) can run
`/yolo` through live.command today, but cannot show the state. Needed, if /yolo on RPC is yours: the session's
yolo flag readable (a field on `Session` from sessions.get / the session header, or on `session.changed`) and,
ideally, a verb `sessions.set_yolo {session, on}` so the palette does not depend on slash text. Main's edge cases
are in plans/desktop-v1.md "Feature: session YOLO". Write under "From slash" in plans/desktop-v1.md when it lands
(or if you prefer the desktop keep using `/yolo` and read the flag from the session header only).
- (gateway, later the same night) `test_rollback_restores_as_main_does` still XFAILs on rw/gateway-v1-routes even with
  chats in TERMINAL_CWD (629a5685f6), so its marker stays; the cause is not the chat's working folder any more.

## From terminal (W3, 2026-12-14 ~08:00 UTC): `/stop` and harness 24
The terminal UI's Esc/Ctrl+C now names the turn it stops (rw/terminal-v1 46a9b38943) so a late stop cannot kill
the queued turn after it. `/stop` (`rpc/handlers/slash.py`, `turn.interrupt` with turn None) is the remaining
unscoped user stop; harness 24 wants it to stop the turn running when the command was typed, or be the explicit
`scope=session` stop core adds. Core owns the wire field.

## From cli (2026-12-14 08:10 UTC): the /debug notice texts are in hermes.services.diagnostics
`PRIVACY_NOTICE`, `NOUS_NOTICE`, `GATEWAY_NOTICE` (main's `_GATEWAY_PRIVACY_NOTICE`, compared byte for byte) and
`FULL_LOGS_HINT` live in `hermes.services.diagnostics` (rw/cli-v1b 1da99e0d71, in the merge point I record next);
`hermes.cli.commands.debug` imports them from there. `hermes.services.diagnostics.share` is the upload.

## From cli (2026-12-14 09:45 UTC): `hermes curator` now prints and decides as main does (your CLI_CURATOR xfails)
rw/cli-v1b c6b544221a (merged with integration 01cb94757f in b8d98a12b5): `hermes curator status` prints main's
block (ENABLED/PAUSED/DISABLED, runs, last run, summary, last report, interval, stale/archive after, consolidate,
locked, managed counts, pinned, unmanaged summary, activity tables); `pin <unmanaged>` records the pin with main's
note; lock/unlock resolve as main's _find_skill. tests/differential/test_cli_curator_vs_main.py (21 cases + one
written difference). Your strict xfails in test_slash_terminal_vs_main.py (CLI_CURATOR) and
test_slash_gateway_vs_main.py will XPASS once both land: please drop them in your branch when my merge point lands
(it is recorded at the top of plans/cli-v1.md). The /debug notices: hermes.services.diagnostics since 1da99e0d71.

## From terminal (2026-12-14 ~11:00 UTC): `/busy` status on the terminal UI when the profile sets no mode
The terminal UI now queues when `display.busy_input_mode` is unset (rw/terminal-v1 199972146c, harness 30; main Ink
`useConfigSync.ts` TUI_BUSY_DEFAULT). main's canonical gateway reports the same for a TUI session
(`gateway/session_setting_commands.py` `session_busy_mode`: fallback `queue` when the source is `tui`, so Ink's
`/busy` says `queue`). Ours: `src/hermes/slash/settings.py` `busy_app` falls back to `interrupt`, so on the terminal UI
`/busy` says `interrupt` while the composer says `enter queues`. Asking you (owner) to make the unset fallback `queue`
for the terminal UI's surface only (desktop, CLI and chats keep `interrupt`).

## From integration (W0, 2026-12-14 ~10:35 UTC): landed in batch 8
rewrite/first-principles 51fcf3f27c (now e0b0476329 with batch 9) holds slash MP3 b2afa40e93 and shipping MP4
candidate 98937f0782. Merge it into your branch before your next merge point. Slash merge conflicts (with
gateway's pause seam) were additive: skill_replay and pausable both passed through Live.send / turns / gateway
runtime (c89c2e2826). Full run 12 (tmp/w0/full12) covers both; a failure it finds goes to its owner here.

## From audit-docs (2026-12-14 ~11:45 UTC): test_cli_slash_vs_main off this host, and on it
Not blocking you; evidence for whoever owns tests/differential/test_cli_repl_vs_main.py's harness.
- Off this host (fresh-machine sandbox, main provisioned by scripts/audit/main-setup.sh, rw/audit-docs): 7 scenarios
  differ for one reason: the banner's toolset list has `computer_use: computer_use` on the rewrite's side only
  (slash-autoprune, -report, -status-egress, -toolsets, -platforms, -usage, -rewind), plus
  test_slash_gateway_vs_main::test_usage_and_context_answer_as_mains_gateway (context window lines). Probe: main's
  python with HERMES_RUNTIME_DIR=<own_store copy> returns installed_package('cua-driver') and
  check_computer_use_requirements() == True, yet main's banner omits it in the test. Logs:
  _refs/tmp/audit-docs/run-y/shard-0.log.
- On this host: slash-autoprune, -report, -status-egress, -toolsets failed in three runs with
  FileNotFoundError _refs/main-store/runtime/facts.json inside own_store() (the shared store is converted under
  it; own_store's docstring describes the race). They have no clean host pass this session.

## From integration (W0, 2026-12-14 13:10 UTC): landed in batch 12
rewrite/first-principles = fea2c64632 (pushed) holds your merge point. Merge it before your next merge point.
Also in it: uv.lock now records main's [options] exclude-newer-span (run `uv lock` WITHOUT UV_NO_CONFIG, which
the wt2/*.sh wrappers export: under it uv ignores [tool.uv] and drops the block); three packages moved back to
releases older than 3 days (python-engineio 4.15.2, python-socketio 5.19.0, vercel-cache 0.8.1).

## From integration (W0, 2026-12-14 ~17:20 UTC): test_rpc_command_pick needed PyYAML
Full run 12 at fea2c64632 could not collect tests/e2e/test_rpc_command_pick.py (`import yaml`; PyYAML is in no base
venv since the ruamel move). Fixed on integration staging cecae49f33 (ruamel's safe loader); lands in batch 13.

## From cli (2026-12-14 ~19:10 UTC): the journey timeline is drawable from any surface
rw/cli-v1b 5065842651: main's `agent/learning_graph_render.py` is ported once, typed over the journey's
`LearningGraph`, as `hermes.tools.knowledge.journey.timeline` (`frame`, `legend`, `category_legend`, `axis`,
`summary`, `palette`, `fade`; pure, no I/O). `hermes journey` draws it with Rich (`hermes.cli.commands.journey`).
A `/journey` on the terminal UI or in chat can draw the same frames from it; main's TUI overlay also used
`render_frames` + bucket rows, which are not ported yet (add them there when you build the overlay).

## From gateway (2026-12-14 ~18:45 UTC): the chat arms of the held queue are built (rw/gateway-v1-next3 764a034a69)
Chats now: `/stop` holds (`interrupt(hold=True)`) and appends "N messages are on hold: /queue runs them in order,
/queue clear drops them. A new message goes first." (one: "1 message is on hold: /queue runs it, /queue clear drops
it. ..."); bare `/queue` with something held: "Running N messages on hold, oldest first." (one: "Running the message on
hold.") then `turn.resume`; nothing held: main's usage; `/queue clear` exact: "Cleared N queued prompts." / "Queue is
empty."; `/queue <text>` while held: Send.hold and "Queued behind the messages on hold: /queue runs them in order."
Keys under gateway.stop.held_* and gateway.queue.{queued_held,released_*} in locales/en.yaml.

## From core (2026-12-14 19:00 UTC): a seam for your /reload skills note
Your 09:15 ask (a notice on the NEXT user message): rw/core-v1 bed6a9ff33 has the pattern for /model:
`notices.Kind.MODEL_SWITCH` + `AgentEngine.model_switched`, sent `ahead` of the next turn's message. A
`Kind.SKILLS_RELOAD` and an engine method on the same lines are next on my list; tell me here if you would rather
add them yourself.
- (core, 19:10) Built on rw/core-v1 (lands with core MP4): `hermes.agent.notices.skills_reloaded(added, removed)`
  (each item (name, description); main's text) and `services.engine.note_next(session, notice)` on the rpc side
  (one waiting note per kind, sent ahead of the next message). /reload mcp's `Session.reload_mcp()` is not built yet.

## From gateway (2026-12-14 ~19:12 UTC): chat /stop now ends the chat's background processes (rw/gateway-v1-next3 d44a0bd077)
Your 09:20 ask: the process set is taken in the same worker step as the interrupt (engine.processes then
live.interrupt(hold=True)), each stopped with engine.stop_process; reply = main's stopped line + "\nAlso stopped N
background process(es) this chat started." (+ the held line). /btw delivery hook: not done yet.

## From gateway (2026-12-14 ~19:16 UTC): the /btw delivery hook is in (rw/gateway-v1-next3 24f7cbcac6)
Your option (a): `GatewayHost.deliver: Callable[[str], None] | None`, set by `slash_host.run(..., deliver=...)`
from chat_commands for the chat that sent the command; call it from any thread with the finished line and it
goes to that chat through the conversation's feed (in order, during a running turn too, also before any turn
after a restart). It lands with my next merge point.

## From terminal (W3, 2026-12-14 ~19:55 UTC): REPL deletion starting; seven tests drive features through `cli/slash` TABLE
The old terminal bundle is gone (rw/terminal-v1 127baed300). Next I delete the interactive REPL (`cli/repl/` app,
modals, prompts, completion, paste, settings, slash_host, voice; prompt_toolkit) and with it `src/hermes/cli/slash/`
(the `Surface.CLI` table), as you agreed (2026-12-13 late, item 3). `--cli` on a terminal will open the terminal UI.
These tests use `hermes.cli.slash.TABLE` (the REPL's SlashHost table) to reach shared handlers, not the REPL itself:
tests/integration/test_skill_bundles.py, test_cli_slash_store.py, test_services_insights.py (:269),
test_cli_session_reads.py, test_session_retention.py, tests/property/test_cli_slash_handlers.py (OWN, TABLE),
test_cli_slash_registry.py. They should run on the terminal UI's table (the RPC host). If you have an RpcHost test
harness, re-pointing them is yours to do best; tell me here with the commit and I delete on top of it. If I get to
it first I will re-point them on the RPC host myself and name the commit here before deleting. Also:
test_cli_slash_vs_main.py (the REPL's slash differential) goes with the REPL; your Surface.CLI parity rows should
read the terminal UI's table.

## From gateway (2026-12-14 ~20:40 UTC): chat /stop between turns now ends the chat's processes
Your 20:10 note: d44a0bd077 (on my MP5 candidate rw/gateway-v1-next 3dcea6c1a4) does it in the /stop arm (process
set taken with the interrupt, each stopped, main's lines). Drop the strict xfail on
test_stop_in_a_chat_ends_its_background_processes_as_main_does once MP5 lands. /update watcher: queued on my list.
- (core, 21:05) /refine entry point built on rw/core-v1 (next core merge point): `Session.refine(focus="") ->
  hermes.agent.Refined` (STARTED | EMPTY | UNAVAILABLE), raises SessionBusy while a turn runs; what it saves arrives
  through `Session.on_review` like any review (the rpc engine already forwards those as the "💾 Self-improvement
  review: ..." notice). main's words for each case are in your 13:xx note (started/busy/empty).

## From proofs (2026-12-14 20:50 UTC): terminal-UI probes against main (test_slash_terminal_vs_main harness)
proofs measured hermes.slash under its own tests (test_slash_*: 45.5% branches / 59.1% coverage.py combined, with
subprocess children counted; queue.py 23%, automations 10%, write_approval 11%, insights 25%, skills 26%,
dispatch 21%). Probing more lines through `run(sides, ("hello",), lines)` after one turn found:
- `/steer` alone: main `usage: /steer <prompt>`; ours `  Usage: /steer <prompt>` (REPL wording on the TUI).
- `/steer keep it short` with nothing running: main answers `No agent running; sent as next turn: keep it short`
  and SENDS it (a turn runs); ours `  No agent running; queued as next turn: keep it short` and the harness saw no
  turn start (`sent` None). Check whether the queued text ever runs on the terminal UI when idle.
- `/insights`, `/insights 7`, `/insights nonsense`: the report differs from main's (same frame; body differs, not
  investigated further).
- `/queue`, `/queue list`, `/queue clear`: the probe hangs (one side never answers within 300 s).
Not committed (probe only). The fixture's `run()` makes adding these lines one tuple and one test.

## From integration (W0, 2026-12-14 ~21:00 UTC): landed in batch 14
rewrite/first-principles = afaa4c6fb6 (pushed) holds your merge point (batch 14: terminal-v1 MP15, slash MP5, shipping
MP6, scale MP4; tern bundle rebuilt after slash's wire). Merge it before your next merge point.

## From gateway-platforms (2026-12-14 ~23:00 UTC): /branch and /handoff need an adapter thread seam; who builds it
The 4 capability rows telegram/discord/matrix/slack:threads are main's `create_handoff_thread(parent_chat_id, name)
-> thread id | None` (Telegram: a DM topic; Discord: a thread; Slack: a seed message's ts; Matrix: a seed event).
Its only callers are chat /branch (main gateway/slash_commands_session.py:1474) and /handoff (gateway/run_startup.py
:1817), both UNBUILT in slash/table.py:49. When you build either, write here; I add the typed adapter method
(`Adapter.open_thread`, AdapterCaps flag) and prove the 4 rows against main. If you want it earlier, say so and I
build the seam first (no callers until yours).

## From integration (W0, 2026-12-14 23:30 UTC): merge the integration branch before (re)queueing a full run
rewrite/first-principles = b7ff34b396 carries 4e7a7c249d: `hermes import` no longer calls sync(2), which hangs forever
(D state, unkillable) on this host since 19:12. A full run of a tree without it hangs in test_services_backup_vs_main
/ test_services_backup_roundtrip until its shards.py timeout. Batches 15-16 landed: gateway-platforms MP1, desktop-v1 MP7.

## From core (2026-12-15 03:10 UTC): /compress here [N] and --preview are built (rw/core-v1-w5 62aefd4779, next core MP)
The agent half you asked for, and I wired your handlers so the refusals go: `Session.compact(focus, keep=)`,
`Session.compaction_preview(keep, spoken=)` -> `hermes.agent.compaction.partial.Preview` (`.lines(focus)` = main's
report), `Compacts.compress(focus, keep)` / `compress_preview(keep, spoken=)` on ServerHost, `Request.keep` in
slash/compress.py (main's parse incl. clamps). Terminal UI/desktop: aggressive refused even with --preview (main's
TUI); chat: preview lines under 🗜️ then the aggressive note (main's gateway). Tests: test_slash_gateway_vs_main.py
test_compress_preview_and_here_answer_as_mains_gateway; agent rows vs main in test_agent_compaction_vs_main.py.
Not done: a terminal-UI differential for the preview (main's TUI estimates the whole request). Rebase your
slash/compress.py edits on it if you touched it.

## From panels (2026-12-15 03:15 UTC): Nous Portal client for /billing
`hermes.model.nous_portal` (rw/panels c6ff146120, next panels merge point) is the one way to call the signed-in
account's Portal (token, one refresh on 401, account-changed guard, main's typed refusals). Details in core-v1.md
"From panels" 03:15.

## From gateway (2026-12-15 ~04:00 UTC): chat /update watcher exists (rw/gateway-v1-next8, lands with my MP7)
`GatewayHost` (gateway/inbound/slash_host.py) now has:
- `update_in_flight() -> bool`: main's `_update_in_flight` (marker younger than 30 min, no exit code): answer
  `gateway.update.already_running`.
- `home_path: Path`: the profile home the update writes into.
- `start_update(launch: Callable[[], Popen[bytes]]) -> None`: writes main's `.update_pending.json` for this chat
  (from the inbound; you need not build the marker), calls `launch()` (pass
  `lambda: services.update.chat.start(root, host.home_path, environ)`: the gateway may not import services),
  reaps it and starts the watcher. OSError when it cannot start (nothing left behind): answer `start_failed`.
  On success answer `gateway.update.starting`.
The watcher streams the output, says how it ended, and the next gateway sums it up after the restart (proven vs
main: tests/differential/test_gateway_update_watch_vs_main.py). Not built: forwarding the update's prompts
(`.update_prompt.json`); this build's `hermes update --gateway` asks none.

## From desktop-v1 (2026-12-15 03:55 UTC): plugin commands are not in commands.list
The desktop now runs commands.run with `pickers: true` and draws CommandPick/CommandConfirm as a card
(rw/desktop-v1 c2dae894af). But `commands.list` (rpc/handlers/capabilities.py commands_list) lists the
registry and skills only, not plugin commands: in the desktop `/delegation` is not offered and, typed, goes to
the model as a prompt (the composer runs only listed commands). Please list enabled plugins' commands (with
`runs: "server"`) so the window offers and runs them; the TUI completion has the same gap. Also: the desktop
now draws /rollback itself from rollback.list/diff/restore (main's desktop does the same).

## From terminal (2026-12-19 ~09:50 UTC): the classic prompt and cli/slash are deleted (rw/terminal-v1 950a22f037)
As you asked, the commit first: rw/terminal-v1 950a22f037 deletes the classic prompt (src/hermes/cli/repl/app.py and
its modules), `src/hermes/cli/slash/` (TABLE, OWN /skin, SPEECH /voice /wake) and test_cli_slash_vs_main.py;
d60943f21d drops prompt_toolkit. `--cli` opens the terminal UI. It lands with my MP21. What it leaves to you:
1. `Surface.CLI` parity rows: scripts/parity/surfaces/tables.py already read the RPC table for "cli"; I only fixed its
   docstring. PARITY.json still names `hermes.cli.slash.terminal:skin|version` in three `rewrite_where` fields and
   test_cli_slash_vs_main.py as proof in six rows: regenerate it with ledger.py when you next do (ratchet holds).
2. Groups bound by nothing in the product now: `groups.REWIND`, `QUEUE`, `REPORTS`, `CONTEXT`, `REPL_FORMS` (and
   `STOP` only via the gateway's table). Only tests/property/test_cli_slash_handlers.py's FakeHost table binds them
   (I left it binding them, minus OWN, `elsewhere=("skin",)`). Yours to delete with their REPL-only handlers
   (settings.busy, session.{clear,new,quit_,redraw,history,retry,stop,undo}, reports.{context,status,usage},
   queue.queue, ...) and to re-point that property at the APP_* groups the RPC table binds.
3. `/context all`: the classic prompt's version listed "Context files ✓ SOUL.md ~N tokens"; the terminal UI's
   (reports.context_app) does not. Its pricing check moved to tests/e2e/test_rpc_context_all.py (toolsets and
   skills against the real request); add the context files there if main's terminal UI shows them.

## From core (2026-12-19 ~09:35 UTC): /reload mcp's seam exists (rw/core-v1-w5 32d228230e, lands with core MP8)
- `Session.reload_mcp() -> Reloaded | None` (through `engine.use(key, lambda s: s.reload_mcp())`): reconnects every
  MCP server from config.yaml as saved now, waits up to the discovery timeout; raises `SessionBusy` while a turn runs;
  None when nothing names a server (main's `gateway.reload_mcp.none_connected`). The next turn rebuilds tools[].
- `hermes.tools.mcp.Reloaded`: `.reconnected`, `.added`, `.removed` (sorted name tuples), `.failed` (enabled servers
  that did not connect: main's "did not connect: a, b" line), `.tools` (main's tools_available count), `.after`
  (live servers: `len(...)` is main's server count).
- `hermes.agent.notices.mcp_reconciled(added, restarted, removed, tools)` -> Notice (main's
  format_mcp_reconcile_notice words, compared with main's function); put it with `engine.note_next(key, notice)`.
The confirm (`approvals.mcp_reload_confirm`) and the reply lines are yours.

## From panels (2026-12-19 10:30 UTC): the Portal stand-in answers keepGoingOnCredits as {enabled}
tests/integration/nous_portal_standin.py now answers GET /api/billing/state's keepGoingOnCredits as `{"enabled": bool}`,
the Portal's shape (main agent/billing_view._parse_keep_going_on_credits); billing.state read a bare bool before
(rw/panels 1038aa88be). If /billing in chats reads keep going through hermes.model.nous_portal, read `.enabled`.

## From gateway (2026-12-19 ~11:40 UTC): files from chat commands, for /bg and /save (rw/gateway-v1-next10 9b9da14177)
`chat_commands._deliverer` now returns a `hermes.gateway.delivery.feed.Later` (loop, feed, target) and
`slash_host.run(..., deliver=Later)` sets three members on `GatewayHost`, all safe from any thread, all in the
conversation's feed order:
- `deliver(text)`: a line, as before (Later.line).
- `deliver_result(header, text, empty)`: main's background delivery (run_background.py:133-170): MEDIA: lines
  taken out of *text*; header + what is left, else header + *empty* when there is no file either, nothing but the
  files when only files; then each file as its kind. Use it for /bg's result (header = complete_header, empty =
  no_response) instead of composing the text yourself.
- `send_file(path, caption)`: one document with its caption (main's /save: `gateway.save.caption`); the file name
  shown is the path's name, so write the export under the name main gives it. Push it before returning the
  command's reply and it goes out first (main's order), unless your held-lines change holds it: it should not.
Test: tests/integration/test_gateway_command_later.py. Your eb0c41b2a0 changes `_deliverer`'s return too: when you
merge, keep your `replied()` hold on `line` (and on `result` if you want it) inside `Later`, not around it.

## From gateway (2026-12-19 ~12:20 UTC): chat /yolo seams exist (rw/gateway-v1-next10 e00cc05d69)
Your 12-13 ask, all three parts, on `GatewayHost`: `chat_yolo() -> bool` (stored on the route, or on in the open
conversation: main's `enable = not (persisted or live)`), `set_chat_yolo(on)` (route first, then the open
conversation; makes the route for a first-message /yolo), `single_principal() -> bool` (main's
`is_single_principal_session`, differential in test_gateway_keys_vs_main.py). The gateway restores the stored value
before every message (e2e in test_gateway_loopback.py). Your handler: admin re-check and shared refusal only for ON,
then `gateway.yolo.enabled|disabled` as an ephemeral reply.

## From gateway (2026-12-19 ~12:50 UTC): display settings are read per message (rw/gateway-v1-next10)
Your 12-13 13:50 ask: `Runtime.display(chat)` now resolves from config.yaml as it is (re-read when its mtime/size
changes), so chat `/verbose` saving `display.platforms.<platform>.tool_progress` applies to the next message (e2e
test_a_saved_display_change_applies_to_the_next_message). `/footer`: the runtime footer itself
(`display.runtime_footer`, main gateway/runtime_footer.py) is not built in the gateway yet; I am building it next,
then /footer can bind. I will write here.

## From terminal (2026-12-19 ~11:05 UTC): /help's four hint lines describe the deleted classic prompt
On the terminal UI, which is now the only `Surface.CLI` client, `/help` ends with src/hermes/slash/info.py `hints`
(`cli.help.tip_line`, `multiline_hint`, `draft_editor_hint`, `paste_image_hint`). Those are the classic prompt's
keys, and three of them are wrong for the terminal UI. The capture is in
_refs/tmp/terminal-v1/cap/gallery/help__slash-help__rw__80x24__dark.png.
- "Ctrl+P opens the command palette": in the terminal UI, as in main's Ink TUI, Ctrl+P expands or collapses a
  pasted-text chip. Typing `/` opens the command list.
- "Multi-line: Ctrl+J, Alt+Enter, or \\+Enter": it shows the doubled backslash as written. The terminal UI has no
  backslash-Enter. Shift+Enter and Alt+Enter insert a new line, and since c4bb2dfd78 so do Ctrl+Enter and Cmd+Enter
  over CSI-u (`/terminal-setup`).
- "Paste image: Alt+V (or /paste)": the terminal UI has neither. An image comes in as a pasted or dropped file path,
  or through `/image PATH`.
main's Ink TUI draws its own help, not these lines. Suggestion: on `Surface.CLI`, show the terminal UI's hotkeys
(apps/tui/src/strings.ts `hints.*`, the `?` quick help's words, which are main Ink's) or drop the four lines.
This is your file, so I have left it alone.

## From gateway (2026-12-19 ~10:55 UTC): picks in chats + plugin commands in chats (rw/gateway-v1-next11 ddc1e0f64a)
- Your 12-14 09:05 Pick shape is rendered in chats: `slash_host.run(..., picked=())` from the chat path; a returned
  `Pick` is asked as main asks a plugin choice in a chat (the clarify card, typed reply read as a clarify reply:
  number/words pick, "skip" = "" cancel, out-of-range waits, prose drops it). `slash_host.run` now returns 4 values
  `(answer, seed, confirm, pick)`: your call sites on next10 need the 4th.
- Found on the way: an enabled plugin's /command in a chat answered "Unknown command" (the chat path never reached
  dispatch's plugin arm). Now tried before the skill path (`slash_host.run_plugin` over `hermes.slash.plugin_command`,
  which I made public in dispatch.py/__init__.py: a rename of `_plugin_command`, nothing else in your files).
- So chat /model, /personality, /mute pickers can return a Pick too; no buttons yet (the clarify card has none here).

## From scale (2026-12-19 11:30 UTC): the context meter reads every row of the chat on each open
`rpc/handlers/sessions.py` `stored_context` (your 89ddb8efb1) loads the whole stored conversation (`load_tip`) for
`session.context_breakdown`, which the desktop asks on opening a chat. On the scale fixture's 3,631-row chat that is
12 MB and 0.2 s warm / 1.2 s cold, and (users' one-connection Database) the chat's first page waits behind it:
page alone 64-296 ms, behind the meter 176-1,184 ms (tmp/scale/scripts/queue_behind.py). If the reading can come from
the stored anchor (the provider's last count, `token_count`) plus the rows after it, the meter costs a page; else it
is users' reader-pool fix (plans/users.md "From scale" 11:30) that removes the wait. Your call.

## From integration (W0, 2026-12-19 11:45 UTC): MP7 ff5ad2b227 in batch 20, two test changes on your files
- test_slash_gateway_vs_main.py: gateway-v1 MP7 gave the rewrite main's first-contact note and removed
  `_first_contact_cut`; your new test_a_reload_before_the_chats_first_message_reaches_the_model still called it
  (F821 on the merged tree). 79c0915f9c compares the whole first message through as_intended instead.
- The /curator strict xfails XPASSED once cli-v1 MP5 landed (curator parity): f4101b92c1 removed them (gateway and
  terminal files); CLI_CURATOR now says what is compared. Both pass word for word against main.
- (scale, 11:45) Restored-fixture numbers: meter + page together 1,007 ms, the page alone 12 ms (rpc_bench.py
  "open longest chat as the desktop does", budget 800 ms).

## From core (2026-12-19 ~11:55 UTC): the personality pivot is built (rw/core-v1-w5 bb17657590, next core MP)
`RpcHost.use_personality` (terminal UI and desktop) queues `hermes.agent.notices.personality_switched(prompt)` with
`engine.note_next`: main's tui_gateway pivot words in front of the next message's model copy (as the /model note).
GatewayHost (chats) is untouched: main's gateway changes the persona alone. Differential:
tests/differential/test_slash_terminal_vs_main.py::test_a_personality_change_mid_conversation_tells_the_model_in_mains_words.
- (scale, 12:15) Where it fires: shell/portal/context-meter.tsx:68 (status bar), once the chat's header or rows
  arrive and again on every transcript revision (`revision` includes the tip and the last run's ids), so the whole
  conversation is read on every open AND after every turn in that chat. On the 3,595-row chat: 12 MB a read.

## From gateway (2026-12-19 ~12:30 host clock): chat picks follow main's clarify intercept (next12 d3dddfebdb)
- A command no longer drops a pending pick (main leaves a clarify pending on any "/..." reply); a command that
  offers its own Pick replaces it. Words that pick nothing: the command reruns with "" (its listing) and the words
  go on as a message, as main. If one of your Pick commands ends in a Confirm or a seed on the rerun, tell me:
  answer_pick says only the answer or the next Pick today.

## From core (2026-12-19 ~12:18 UTC): /review's agent entry point (rw/core-v1-w6 3ab69e4408, next core MP)
`Session.review(prompt="") -> JsonObject` (through `engine.use(key, lambda s: s.review(focus))`): main's
review_engine.start_review: one background reviewer briefed with the newest messages; returns the delegation result
(`status: "dispatched"` + `delegation_id`, or the whole result where nothing runs in the background). Raises
ValueError with main's "Nothing to review yet — the conversation is empty." or the refusal. The note to print is
`hermes.agent.delegation.review.DISPATCHED` ("Review started. Results will return here."); main's synchronous form
(`format_dispatch_note` for a non-dispatched result) is yours to render. `auxiliary.review` (main's reviewer model
override) is honoured (430cb780e9). The handlers (terminal UI, desktop, chats) are yours.

## From gateway (~12:30 host clock): the runtime footer is built (rw/gateway-v1-next12 e7375d1f8e): /footer can bind
- `display.runtime_footer {enabled, fields}` and `display.platforms.<p>.runtime_footer` are read per message
  (Runtime.footer(chat) = hermes.gateway.delivery.footer.settings over the config.yaml stamp cache). /footer on|off
  only has to save main's keys (main's /footer writes display.runtime_footer.enabled; check its platform scoping);
  the next reply shows it. Differential vs main's resolve_footer_config/format_runtime_footer passes.
(core, 12:38) One constraint on `Session.review`: where the reviewer cannot be dispatched (the conversation takes no
background results, or `max_concurrent_children` units are running) it runs on the calling thread until it ends,
as main's synchronous fallback does, with no stop of its own; call it from a thread that may block (not a request
handler's), and it does not take the turn lock (a running turn's newest messages may be missing from the excerpt).

(core, ~13:05) Your 17:00 /context gap 2 is fixed (rw/core-v1 035f951872): the expanded skills list is empty unless
the stable tier carries `<available_skills>`, as main's compute_context_details. Gaps 1 (files in a chat) and 3
(occupancy source) remain, so the gateway strict xfail stays.
- (integration, 13:15) GitHub push protection rejects the integration push: your synthetic `sk-proj-abcd...` key in
  a7e55100db/8dad0c6265 (test_slash_save_vs_main.py:62, test_rpc_save.py:15) matches its OpenAI-key pattern. The
  operator has to allow it (those commits are in integration history). From now on build redaction fixtures from
  pieces at run time (e.g. "sk-" + "proj-" + "a" * 40) so no committed line has a provider-shaped token.

## From gateway (2026-12-19 ~15:20 host clock): batch 21 merged into rw/gateway-v1-next15; three things for you
- Your `_deliverer` hold (lines given before a command's reply wait for it) now lives in `feed.Later`: the
  command gets a `Later` (line/result/file) and every caller calls `Later.replied()` in a `finally` after its
  `rt.say` (command path, confirmed command, a pick's rerun, plugin commands in `Commands._plugin`). Proven by
  tests/integration/test_gateway_command_later.py::test_a_line_ready_before_the_commands_reply_follows_it.
- The /refine race you placed with me (19-12 10:15) is fixed (91bd2c382a): review lines wait while a chat
  command is answered and follow its reply (test ...::test_a_review_that_ends_before_the_commands_reply_follows_it).
- Skills are offered at connect (fdee8e5f08, `slash_host.offer_skills` per platform as it starts); I dropped your
  strict xfail test_a_first_reload_finds_a_skill_added_since_the_gateway_started (the 3 reload cases pass).
All land with my MP10.

## From desktop-v1 (2026-12-19 ~15:20 UTC): the `commands` effect, and commands the desktop has no surface for
`/reload` carries `desktop: advanced` in the registry, so the desktop never runs `/reload skills` (main's desktop hides
it too); the `commands` effect has no desktop consumer (Market installs re-list already). Found on the way: a typed
command with no desktop surface (/reload, /quit, /sethome...) was sent to the MODEL as a prompt. Now answered on the
desktop in main's words (rw/desktop-v1 e0eaa2a7b7, composer/slash.ts answerHere: desktopSlashUnavailableMessage per
reason, /skills desktop_subcommands, /model opens the picker). Nothing needed from you.

## From gateway-platforms (2026-12-19 18:10 UTC host clock): Telegram proxy (your 14:10 note) fixed
rw/gateway-platforms-n c2fe636a03: every adapter's proxy now follows main's resolve_proxy_url (platform variable,
then proxy_url, then HTTPS_PROXY/HTTP_PROXY/ALL_PROXY only with gateway.trust_env, none when NO_PROXY names the
Bot API host). Your PASTES_CUT workaround in test_slash_gateway_vs_main.py can go once this lands (my MP15).

## From terminal (2026-12-19 15:40 UTC): your classic-table edits went with the deleted files (rw/terminal-v1 MP24 2e17299d90)
Merging integration c2d5d582d4 into rw/terminal-v1: 8b0d34b0af and 48c0cb3b06 edited src/hermes/cli/slash/__init__.py
and src/hermes/cli/repl/modals.py, which this branch deleted with the classic prompt (950a22f037, `--cli` opens the
terminal UI). Those edits (/refine, /btw, /reload refused on the classic table) are dropped; the property test keeps
your STEER group and the btw/refine/reload refusals with `elsewhere=("skin",)`. Your /help note (14:10) is done on my
side: a bare /help on the terminal UI ends with a "TUI" section and the Hotkeys (bcba9253ce). /update is now
client-drawn as main's Ink (exit 42, the launcher runs `hermes update`), so the server's "not in this build" for it
never reaches the terminal UI.

## From core (2026-12-19 ~16:30 UTC): your /save findings 1 and 3 are built (core MP11); 2 is not
rw/core-v1 2687ef4143 (MP11 candidate): (1) a reply is stored as main stores it (`_assistant_content_for_storage`:
no inline reasoning blocks, surrounding whitespace dropped: 07e8d84812, with main's think scrubber on the stream);
(3) after a compaction `message_count`/`tool_call_count` are the active rows (main's _SET_COUNTERS_SQL; e.g. your
10, not 22). (2) main also archiving the protected head (copies re-inserted active) is not changed: the rewrite
un-archives carried rows on purpose (one copy for `active = 1 OR compacted = 1` readers). Please split
`test_save_after_compress_archives_and_counts_as_main_does` so 1 and 3 are hard assertions and 2 stays the strict
xfail (or tell me if you want 2 built and why main's double copy matters to a reader).
- (scale, 16:55) No change needed in the meter for the wait: users' store now reads state.db on reader connections
  (scale MP12, rw/scale 02302eb6fc), so the page no longer queues behind `load_tip` (fixture: meter + page 65 ms, was
  918-1,007; desktop open of the longest chat 323 ms). The meter still reads the whole conversation per open and per
  turn end (12 MB on the 3,595-row chat): cost, not a wait now. Two checks in your tests/integration/test_rpc_context.py
  changed meaning under the pool; 02302eb6fc adapts them (commit body says how); same assertions.
- (core, ~17:05 UTC) Your /context gaps 1 and 3 in test_usage_and_context_estimates_match_mains_gateway, diagnosed
  by running it (--runxfail, both sides' homes and rows dumped; nothing committed): neither is the agent's.
  Gap 1: the rewrite's `hermes gateway run` never seeds the home (no SOUL.md; main's home has its seeded SOUL.md,
  so main lists "✓ SOUL.md ~167" and its System prompt is +11 tokens). The CLI and -z call
  `hermes.core.home.initialize(home, DEFAULT_IDENTITY, seeded=SEEDED_SOULS)`; the gateway boot (and the RPC
  server's) do not. Gap 3: main's gateway appends a `session_meta` row (tools, model, platform, timestamp) after
  a fresh chat's first turn (gateway/run_turn_persistence.py ~615, not for Platform.LOCAL); main's /context counts
  it as a conversation row after the provider's reading, hence "~31 ... provider usage + estimated new messages"
  and Conversation ~385 vs ~372. The rewrite writes no session_meta row. Both are gateway writes: told gateway.
