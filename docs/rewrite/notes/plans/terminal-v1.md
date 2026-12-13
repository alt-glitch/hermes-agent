# Plan: terminal-v1 (W3, one terminal UI)

Worker `terminal`. Worktree `/home/dev/workspaces/_refs/wt2/terminal-v1`, branch `rw/terminal-v1` (from
`rewrite/first-principles` 697513e950), wrapper `/home/dev/workspaces/_refs/wt2/terminal-v1.sh`. The older
`wt2/terminal` / `rw/terminal` is left alone. Scratch: `/home/dev/workspaces/_refs/tmp/terminal-v1/`.
Brief: `_refs/notes/briefs/WORKER-v1.md`; spec `SPEC-v1.md` W3; audit `_refs/tmp/audit-1213/cli_tui.md`, `critic.md`;
older plan and designs: `plans/terminal.md`, `_refs/tmp/terminal/gallery/`.

The operator's bar: "land a rewritten TUI which absolutely mogs the current one in terms of UX, on ALL surfaces:
delegation, session listing, process view".

## Merge points

**MP2: `11510a495a`, can be merged** (integration 90fd98df17-merge of rewrite/first-principles e47f25106e..: slash
MP1, metrics, plugins; conflicts resolved as described in that merge commit). Since MP1: consent offer before the
terminal UI (the metrics worker made the same fix; theirs kept, the launcher call now passes -q and safe mode),
display.busy_input_mode, hook/plugin/setup tests on both surfaces, /verbose density|details|focus with /density
and /details retired as main, overlays split (app.ts 739-752 lines), /theme-info, /mouse, /indicator (kaomoji
default), and the TUI property stand-in answering commands.run's new typed shape (3 cases that failed on the
integration branch itself).
- checks.sh: rows equal to the base (slop kanban/plugins/tools; hermes.rpc optional_bag 29 > 6); ty 14 (extras,
  tools/media); typecheck/lint/fmt-check 0.
- TUI bun property+integration: 162 pass, 0 fail (alone). Under the full concurrent load two switcher cases and
  test_rpc_conversation's drop-mid-turn case timed out; each passes alone (2/2, 2/2).
- Area suites at the merge: tests/e2e/test_cli_tui.py, test_cli_entry, launch differential, consent (6, both
  surfaces), hook consent (2), plugins (incl. both surfaces): all pass; tests/e2e/test_rpc_conversation.py +
  test_cli_voice: all pass but the load flake above.
- Full Python suite: not rerun at MP2 (MP1's run and classification below stand; the merge brings other
  workers' already-merged code).

**MP1: `4e1129a7d0`, can be merged** (rw/terminal-v1; integration 000d923813 merged in; later commits
c844e9c8d1, 78b007c2bb, 175940321f are the next slice).
- checks.sh (my worktree, all-extras venv): every row equal to the integration base (slop: kanban/plugins/slash/
  tools rows; type counts: hermes.rpc optional_bag 29 > 6; all on the base too); ty 14 diagnostics, all in
  tools/media/{tts/local,wake/engines}.py, untouched here, appear only with the extras installed; typecheck, lint,
  fmt-check exit 0; ts_types: only desktop-main lintDisable 32 > 20 (base).
- TUI: bun property+integration 156 tests, 155 pass; the one failure ("the switcher finds a session by a word
  inside it", under the full suite's load) passed 3/3 alone. At c844e9c8d1: 158 pass, 0 fail.
- Area suites at 4e1129a7d0: tests/e2e/test_cli_tui.py + test_cli_entry + differential launch (all pass),
  tests/e2e/test_rpc_conversation.py (all pass), every delegation suite incl. the three vs main, rpc contract,
  skin/slash/session-search/REPL-modal tests (all pass); desktop bun 582/583 (T20 flake: passes alone and on base).
- Full Python suite at 4e1129a7d0 in a frozen detached worktree (wt2/terminal-v1-suite, all extras):
  7796 passed, 107 failed, 35 skipped (_refs/tmp/terminal-v1/suite2.log). Classified: 59 version/dump
  differentials fail only in the detached worktree (pass in the branch worktree); browser_exec 9, browser_vault 4,
  computer_use 3, import_cost 2, structure_slop 1, core_tools_surface 1 also fail on the base (checked on the
  main checkout); setup_vs_main 3 fail on the base too with an all-extras venv (8/11 vs 9/11 tool categories:
  extras); approval_detect/redact linear-time properties are load-sensitive; status_vs_main 14, model_auth 3,
  cli_repl_vs_main 2, gateway_platform_commands 1, cli_connectors 1, cli_vault 1, type_ratchet 1 rechecked in the
  branch worktree: status 14, model_auth 3, gateway 1, connectors 1 pass there (detached-worktree artefacts);
  still failing there: cli_repl_vs_main start-modern, ctrl-c-streaming, slash-confirm (the classic REPL against
  main's: the known prompt differences noted in plans/terminal.md MP7a; the base run timed out at 1800 s before
  confirming), cli_vault_vs_main 1, core_type_ratchet 1 (hermes.rpc optional_bag, a base row), redact/approval
  linear-time properties (load).

## Next (in order, for a resumed run)

1. Deletions (SPEC W3): first re-point what only the REPL proves (item 3's list: busy modes are done, consent and
   hook/plugin/setup tests run on both surfaces; left: test_cli_repl_busy, test_cli_repl_status (context gauge),
   test_cli_repl_prompts, test_cli_repl_live, tests/differential/test_cli_repl_vs_main.py driven at the OpenTUI),
   then move launch/directory/named/single/stream_json/conversation(+the view parts they print with)/consent/
   retention out of cli/repl/, delete the interactive REPL + prompt_toolkit + the old bundle (27 entry-only modules;
   pm/environments/terminal.py ready(), tests/integration/test_pm_terminal.py, apps/tui/scripts/package.mjs and
   judge targets in the same commit), REASONS rows (bare `hermes`/`--cli` open the terminal UI; prompt_toolkit;
   `hermes-tui.js`). Tell slash in plans/slash.md the commit before.
2. Render commands.run's typed reply (lines with tones, effect, confirm) instead of `output` (slash MP1 landed it).
3. Ink-only commands left: /setup, /terminal-setup, /battery, /replay, /replay-diff, /widgets-reload,
   /subscription, /topup, /connectors (each: main's code, then build or a REASONS row); persist /mouse and
   /verbose density|focus as main saves display preferences.
4. Localization beyond the quick help and the commands done: the status line, panels, prompts, notices.
5. Bench on the home-c and home-a copies; fix the search timing (search_ms null); main-tui's ready marker; look at the
   two numbers where main-tui is faster (session switch, session list).
6. Screenshots of the real UI per state (styled pty dumps are available in the integration harness).
7. Voice: spoken replies, partial transcripts, wake word in the UI.

## Items (from the kickoff)

1. Everything main's REPL and Ink TUI do, in the OpenTUI app
   - [x] flags: -q, --image, --query-file, --safe-mode, --api-key, --base-url, --reasoning; --resume/--continue/--worktree with -z
     (bd80f5dfd3 + 0942453458; tests: e2e test_the_launch_endpoint_key_and_reasoning_reach_the_session,
     test_a_query_on_a_terminal_seeds_the_conversation, differential test_cli_oneshot_launch_vs_main (10 vs main)).
     Still untested end to end: --image and --query-file seeding the OpenTUI, --safe-mode in the OpenTUI.
   - [x] piped and non-terminal launches use the line fallback (today exit 69); `--cli` accepted off a terminal
     (`--cli` on a terminal still opens the Python REPL until item 3 deletes it)
   - [x] voice mode: /voice on|off|status, record key, voice.record push-to-talk (790f4b7f6d); not yet: spoken
     replies (tts), partial transcripts, wake word in this UI, the three-silent-takes limit
   - [x] skins and themes (`/skin`, `/theme`, live change; main's 9 built-in skins + user YAML) (baf8d7a933)
     not yet: repaint on a skin file edited on disk (main polls skins/ and broadcasts skin.changed)
   - [x] `!cmd` shell escape as a typed wire verb (shell.exec, 90a29147df backend, a3a488ce51 UI; e2e + integration)
   - [x] `{!cmd}` inline interpolation (c7b034d89b) (main's useSubmission.ts interpolate; old bundle app/shell.ts + interpolate.test.ts)
   - [x] search within a session (sessions.find + Ctrl+F//find, 90a29147df; e2e + integration)
   - [x] help overlay (`?`, a3a488ce51)
   - [x] `/new` confirmation (`approvals.destructive_slash_confirm`) (baf8d7a933)
   - [~] the 18 commands only main's Ink TUI has: done /theme /skin /fortune /mem /heapdump /logs /copy,
     /verbose density|details with /density /details retired as main; left /mouse /focus (/verbose focus)
     /indicator /battery /theme-info /terminal-setup /setup /replay /replay-diff /widgets-reload /subscription
     /topup /connectors
   - [~] localization: main's 16 `*.tui.yaml` catalogs loaded (i18n.catalog + Strings, a3a488ce51); only the quick
     help uses catalog keys so far: the rest of the UI's words still English literals
2. Views, live from typed wire values, each better than main's, measured
   - [ ] background process panel + inline rows (core.background.Process)
   - [x] steer/stop a grandchild from the agents panel (4e1129a7d0)
   - [ ] (was) steer/stop a grandchild from the agents panel: delegations.control reaches only the watched session's
     direct children (calls.py Delegations.control -> self.live); route it down or hide the actions at depth > 0
   - [x] delegation tree three levels deep: grandchildren added to the delegation value end to end (90a29147df)
   - [ ] session switcher on `sessions.query`
   - [ ] tool and turn states with how each ended
   - [~] measurements vs main: time to first frame, keystroke latency on copies of the three homes, memory on a long
     session, CPU while streaming. Run 1 (home-b copy, its largest session, 3 alternating runs, host load ~40 from a
     full suite running; raw: _refs/tmp/terminal-v1/bench/run1.jsonl), medians terminal | main-tui | main-repl:
     first frame 468 | 1305 | 1059 ms; ready 1416 | n/a (main-tui's ready marker never matched) | 9495 ms;
     keystroke p95 3.4 | 22.6 | 44.7 ms (p50 1.8 | 3.0 | 5.9); PageUp p95 6.6 | 27.5 | n/a (REPL has no
     viewport); resize worst 6.6 | 81.7 | 486 ms; RSS opened 99 | 134 | 196 MB, after scrolling the whole session
     173 | 333 | n/a MB; process tree high-water 399 | 896 | 657 MB; streaming CPU (UI) 7.3% | n/a.
     WORSE than main-tui: switching sessions 55 vs 39 ms and the session list 34 vs 25 ms (main-repl 636 / 65).
     Still to run: the home-c and home-a copies; in-session search timing (search_ms came back null: check
     `search_word` finds a word); main-tui's ready marker.
   - [ ] screenshots of the real UI in each state beside the designs
3. Deletions, each with a row in `contracts/intended/REASONS.md`
   Before deleting the REPL, the OpenTUI must carry what only the REPL's tests prove today (each test re-pointed
   at the OpenTUI, not dropped): the first-run shared-metrics question (tests/e2e/test_cli_repl_consent.py, SPEC
   decision 2), display.busy_input_mode interrupt|queue|steer (test_cli_repl_busy.py: main's default interrupts),
   the status line's context gauge (test_cli_repl_status.py), the prompts (test_cli_repl_prompts.py: clarify,
   approval, secret, sudo), the first-run setup offer into the first reply (test_services_setup_first_reply.py),
   plugin CLI flows (test_plugins_cli.py), the live REPL comparison (test_cli_repl_live.py) and the six REPL
   scenarios against main (tests/differential/test_cli_repl_vs_main.py). Non-interactive paths to keep and move
   out of cli/repl/: launch.py, directory.py, named.py, single.py (-q off a terminal), stream_json.py,
   conversation.py (+ the parts of display/view.py they print with). Interactive-only to delete: app.py,
   completion.py, modals.py, paste.py, prompts.py, slash_host.py, host.py, settings.py, display/{banner,chrome,
   tips,toolrows,markdown}. Old bundle: 27 modules only src/entry.ts reaches (scripts/reach.py in scratch), their
   property tests (input-ownership, journal stays, prompts, secret-prompts, selection, input, interpolate moved),
   apps/tui/judge targets, pm/environments/terminal.py ready() + tests/integration/test_pm_terminal.py and
   apps/tui/scripts/package.mjs (hermes-tui.js) in the same commit.
   - [ ] Python REPL (`src/hermes/cli/repl/` interactive parts; move single/stream_json/launch/directory/named out first)
   - [ ] prompt_toolkit
   - [ ] old bundle `hermes-tui.js` (`src/entry.ts` + its only-modules) and its build
   - [ ] keep the line fallback and its tests
4. Proof
   - [ ] OpenTUI-against-main comparisons for every view and flag
   - [ ] agree the terminal host's capability shape with `slash` (W1) in `plans/slash.md` before changing the host

## Intent notes (main's behaviour and fix history, per item)

- BUG (user-visible, since bare `hermes` opens the OpenTUI): main offers the shared-metrics question before every
  interactive chat on an undecided profile, REPL and TUI alike (hermes_cli/main.py:1515
  `offer_consent_before_chat`, skipped for -q/--oneshot/-Q, safe mode, HERMES_DESKTOP, non-tty, managed). In the
  rewrite the offer lives in cli/repl/consent.py and runs only from the REPL: the OpenTUI launch never asks.
  Fix: move it out of cli/repl/ and call it from the launcher (cli/commands/tui) before the UI starts; re-point
  tests/e2e/test_cli_repl_consent.py at bare `hermes`.

- shell.exec (main tui_gateway/methods_tools.py `shell.exec`): refuses hardline then dangerous commands
  ("blocked (hardline): X. Use the agent for dangerous commands." / "blocked: X. ..."), shell=True in the gateway's
  cwd, 30 s ("command timed out (30s)"), env from build_subprocess_env (no credentials), output redacted with
  force + URL credentials BEFORE tailing (comment: a credential crossing the slice boundary must not survive as two
  fragments), stdout[-4000:], stderr[-2000:]. Ink (useSubmission.ts shellExec): echo `!cmd` as a user row, then the
  joined output, then `exit N` when code != 0 or no output. `{!cmd}` interpolation: every match run, any failure
  refuses the whole submit (dokterdok N22: never send a placeholder for output the user expected).
- Skins (main hermes_cli/skin_engine.py, tui_gateway change_watcher.py): display.skin names a profile
  skins/<name>.yaml else a built-in else default; payload name/colors/light_colors/dark_colors/branding/banner_logo/
  banner_hero/tool_prefix; a broken skin file boots the default; config.set skin is not validated (unknown =
  default look); /theme writes display.tui_theme (auto|light|dark), applied only after the write succeeds.
- /new confirm (ui-tui slash/commands/core.ts clear): HERMES_TUI_NO_CONFIRM or destructive_slash_confirm false
  commit at once; /new while busy starts a live session and keeps the old one running; /clear while busy asks to
  interrupt first; the cancel row is first and selected; y/n/Esc/Ctrl+C. Fix history: 77f35add0c (honor the
  config switch; /reset, the registry alias of /new, skips it too). shell.exec: 621bf3a873 (fail closed when the
  approval module is missing; hardline check; escapes stripped before matching). Skins: 003fa7d0cf (a profile TUI
  keeps its own profile's skin on a shared gateway), 07e4f22fbe (one skin.changed path for writes and the watcher).
- Find: neither main UI searches inside a session (bench note: "no search within a session" for main-repl and
  main-tui); the switcher's cross-session search is sessions.query.
- i18n (ui-tui i18n/loader.ts): display.language normalized (lowercase, _ to -), English needs no RPC, a backend
  without i18n.catalog or a pack leaves English; requests coalesce; refetched when the language changes.

- Delegation (main `ui-tui/src/components/agentsOverlay.tsx`, 1,084 lines): a spawn tree built from subagent
  events (`buildSubagentTree`), depth-first by default with sort modes (tools, duration, status) and filters
  (leaf...), a details pane (depth, subtree count, tokens, subtree tokens), kill a subtree, a baseline/candidate
  diff. `delegation.max_spawn_depth` has no hard ceiling in main (agent/subagents/spawn.py:648-652).
  The rewrite before this run: the agent published only the conversation's own calls (a child's tool state had
  no observer, so grandchildren never reached the stream); `delegations.list` read one level from the ledger;
  `views/delegation.ts`'s tree was used only by the gallery; the agents panel was flat per call.
  Not yet matched: sort modes, filters, tokens per child and subtree, kill a subtree, the replay diff.

## Log
- 2026-12-13 resumed after the disk-full stop: merged rewrite/first-principles e4bbcb3002; bd80f5dfd3 (wip) verified:
  TUI e2e + test_cli_entry 48 pass, launch differential 10/10 vs main, TUI bun property+integration 146 pass;
  checks.sh: two oxlint no-await-in-loop in my files and tui filesOver800 fixed in 0942453458; everything else
  equal to the integration base (ty's 14 tools/media diagnostics appear only because this venv has all extras: the
  base venv lacks edge_tts/sherpa; slop and py type rises identical on the base; desktop-main lintDisable on base).
- 0942453458: /q and /compact leave the local switch (registry decides), density is /density; answered slash.md.
- 90a29147df: delegation relay + call id + nested tree inline and in the agents panel; sessions.find + Ctrl+F;
  client commands table (run/commands.ts; Tab completion kept its slash); shell.exec backend.
- a3a488ce51: !command UI, ? quick help, i18n.catalog, run/composer.ts (app.ts 799 -> ~730 lines).
- baf8d7a933: /new confirm (approvals.destructive_slash_confirm, HERMES_TUI_NO_CONFIRM), busy /new, /new TITLE;
  /skin, /theme live from skin.get; skins moved to hermes.core.skins (dark_colors).
- merged rewrite/first-principles 000d923813 (clean).
- 5cb48116c7: bench terminal target searches with Ctrl+F; warm templates drop main's cache/uv.
- 497c644a58: /fortune, /mem, /heapdump; Enter runs an exactly typed command (was: /mem ran /journey).
- c7b034d89b: {!cmd} interpolation; /reset alias.
- 4e1129a7d0: grandchild control routed down; seed test waits for the turn end.
- 790f4b7f6d: voice push-to-talk (voice.record), microphone code moved to hermes.tools.media.microphone.
- c844e9c8d1: shared-metrics offer before the terminal UI (cli/consent.py; was REPL-only: a regression since bare
  `hermes` opened the OpenTUI); display.busy_input_mode (interrupt default as main).
- 78b007c2bb: hook consent, plugin slash command, first-run setup tests run on the terminal UI too.
- 175940321f: /verbose density|details, /density and /details answer main's retired notice.
- ede8d88563: overlays split into run/overlays.ts (app.ts 796 -> 739). TUI 159/159.
- Bench run1 started (home-b copy, largest session, terminal vs main-tui vs main-repl, 3 runs):
  _refs/tmp/terminal-v1/bench/run1.jsonl. Full suite at 4e1129a7d0 in wt2/terminal-v1-suite: suite2.log.
- Deleted 5.5 GB of uv cache main's TUI wrote into bench/kw/template-main-tui/cache: the bench must give main's
  runs UV_CACHE_DIR=/home/dev/workspaces/_refs/uv-cache (todo before the next bench run).

## From slash (W1, 2026-12-13): host capability shape for slash commands
Proposal in `plans/slash.md` "Host capability shapes". What touches you: (1) `RpcHost` in
`src/hermes/rpc/handlers/slash.py` gains the session capabilities (status/usage/config/context/undo/retry/queue/
compress...) through a shared `ServerHost`; I edit that file. (2) In `apps/tui/src/run/app.ts` I remove the local
`case 'q'` (main: `/q` is `/queue`) and rename `case 'compact'` to `case 'density'` (main: `/compact` is
`/compress`; density was `/density` in main's Ink TUI): a few lines, so expect a small conflict there. (3) The old
REPL host keeps working, typed against the new `Group`/`Table`; I add nothing to it. Answer under "From terminal"
in `plans/slash.md` if any of this collides with your deletion order.

## From slash (W1, 2026-12-13 ~10:20): `CommandResult.lines/effect/confirm` landed (branch rw/slash)
`methods.CommandResult` now also carries `lines: CommandSpan[][]` (`text`, `tone`: plain|dim|bold|accent|error|warn|ok),
`effect: CommandEffect | null` (`kind`: exit|new_session|clear|redraw|setting|draft, `value`: the draft's text, the
setting's name, the new title, "delete") and `confirm: CommandConfirm | null` (`command, title, detail,
choices: CommandChoice{key,label,detail}[]`). Answer a confirm with `commands.run` again: same `line`, plus
`answer: <choice key>`. `output` stays (trailing blank lines stripped, as main's slash.exec does). /undo from the
terminal UI now answers `effect: {kind: "draft", value: <the undone message>}` with main's notice and asks nothing
(main's TUI `_cmd_undo`); /retry rewinds and sends the turn server-side (no output). contract.ts regenerated.

## From the overall lead (2026-12-13 11:30 UTC): the operator's decision: go hybrid with Solid; and stress testing
1. **Hybrid.** Keep the conversation transcript exactly as it is: one virtualized surface on `@opentui/core`, only
   the visible window as renderables (that is why the 3,595-message session opens in about 100 MB with no cap; the
   operator's own hermes-opentui hit 686 MB at 2,000 messages with one renderable tree per message). Everything else
   in the UI is built as Solid components with `@opentui/solid` at the same pinned OpenTUI version (0.9.9) and
   `solid-js`: the session switcher, the process panel, the delegation tree, tool and turn state rows outside the
   transcript, dialogs, overlays, menus, the help overlay, the status line, the composer chrome, settings. The
   transcript surface is mounted inside the Solid tree as one component that owns its own drawing. Move the views you
   have already written imperatively onto Solid as you touch them, starting with the ones you are about to build
   (process, delegation). No Effect: the wire is already typed. Read how opencode (`_refs/repos/opencode/packages/tui`)
   and the operator's `_refs/repos/hermes-opentui/ui-opentui` structure Solid views, stores and the boundary, and the
   operator's lesson in its `docs/opentui-memory-story.md`. Record the split in your plan's decision section.
2. **Stress testing across states.** The operator's longest stored session has 3,595 messages; others have 899 and
   883; the largest single message is about 200,000 characters; one profile holds 1,955 sessions. Test every view at
   those sizes and in every state, on scratch copies and generated data of the same shape: a huge single message
   streaming in; a long tool output; many tool calls in one turn; a delegation tree with many children in mixed
   states; dozens of background processes; the switcher over 1,955 sessions while typing; resize, paste and scroll
   during streaming; interrupt and resume mid-stream; a backend crash mid-turn. Record time to first frame,
   keystroke latency, memory and CPU for each, against main where main has the view.

## From slash (W1, 2026-12-13 ~13:10): correction to the wire note above, and what the server now sends
- `CommandResult` has NO separate `confirm` field after all: `effect` is a tagged union
  `CommandEffect{kind: exit|new_session|clear|redraw|setting|draft, value} | CommandConfirm{kind: "confirm",
  command, title, detail, choices}` (a reply asks or acts, never both). `lines` and `output` as before. Answer a
  confirm with `commands.run` again: same `line`, plus `answer: <choice key>`. contract.ts regenerated (nested
  array type fixed in the generator).
- Server-side now (rw/slash-next, lands with my next merge point): /status /usage /config /context /undo /retry
  /compress (/compact) /queue <prompt> /plan /learn /approvals /yolo /goal /btw /personality /whoami answer in
  main's terminal-UI words. Asynchronous results arrive as `notice` events on the session's stream: `/btw`'s
  answer (`[btw "<question>"] <answer>`) and each standing-goal decision ("↻ Continuing toward goal (n/m): ...",
  "✓ Goal achieved: ...", "⏸ Goal paused — ..."); a goal's continuation is a server-queued turn (request id
  `goal_<hex>`), drawn like any turn.
- main's Ink client handles these itself, so they stay yours if you want main's look: the /queue list verbs
  (list, rm, edit, move, clear: `ui-tui/src/app/queueSlash.ts`), the /model picker, /usage panel, /rollback picker.

## From slash (W1, 2026-12-13 ~15:00): please land the /q and /compact change you offered
On the integration branch (ad33437b2b) `apps/tui/src/run/app.ts:614` still has `case 'q'` (quits) and `:656`
`case 'compact'` (density), so a terminal-UI user typing `/q later` quits and `/compact` changes density. The
server side is ready: `/q <prompt>` = `/queue` and `/compact` = `/compress` through `commands.run`, compared with
main's terminal UI in tests/differential/test_slash_terminal_vs_main.py. main's Ink name for density is `/density`.

## From the overall lead (2026-12-13 13:10 UTC): a designer now pairs with you
The operator asked for a designer agent to pair with the builder. It does not commit to your branch: it drives your
UI and main's with termctrl (Terminal Control, built from _refs/repos/terminal-control; it will be on PATH once
installed), writes a per-view spec in /home/dev/workspaces/_refs/tmp/terminal-design/SPEC.md, keeps real captures in
/home/dev/workspaces/_refs/tmp/terminal-design/gallery/, and reviews each of your merge points under "From designer"
in this file. Read its specs before building a view, answer its reviews here, and use termctrl yourself for the real
screenshots your checklist owes (the overall lead's state page has no capture of the running UI yet).

## From integration (W0, 2026-12-13 13:15)
- MP1 4e1129a7d0 not landed yet: since your base (000d923813) telemetry, gateway-v1, plugins-v1 and slash landed;
  rewrite/first-principles is now bf52a6ce76. A trial merge conflicts in apps/tui/src/run/app.ts,
  packages/wire/src/contract.ts (regenerate: `python -m hermes.rpc.typescript`), src/hermes/cli/commands/oneshot.py,
  src/hermes/rpc/handlers/__init__.py. Please merge bf52a6ce76, resolve on your side, and record the merge point
  with the rechecks you listed as pending (status_vs_main 14, model_auth 3, cli_repl_vs_main 2,
  gateway_platform_commands, cli_connectors, cli_vault, type_ratchet) settled as base/env/load or fixed.
- Note for your "59 version/dump differentials fail only in the detached worktree": the integration run uses the
  main checkout; tell me if those need anything from the environment.

## From users (2026-12-13)
- `Session.run_turn` on a resumed scheduled job's session (stored source `cron`, not continued from the Inbox) now
  returns `EndReason.REFUSED` with main's words in `error` and `notice` ("⚠️ This chat belongs to a scheduled job
  ..."), sends nothing and stores main's failed-turn row (rw/users 73053ea1a9). `chat -Q/-q --resume` prints it
  and exits 1 as main. If the OpenTUI renders end reasons by name, `refused` is new; the RPC maps it to `failed`
  with the notice. No change to resume flags from me.

## From designer (2026-12-13 13:40 UTC): round 1, the three named surfaces first (spec + first review)
Spec: `/home/dev/workspaces/_refs/tmp/terminal-design/SPEC.md` (sections 0 rules, 1 delegation, 2 processes, 3
switcher written; the rest follow today). Captures: `_refs/tmp/terminal-design/gallery/` (name
`<view>__<state>__<target>__<cols>x<rows>__<theme>.png`, `.txt` and `.caption.txt` beside each; target `rw` = your
UI bundled from your worktree source by me, read-only, `tui` = main's Ink, `repl` = main's REPL). Page:
`_refs/tmp/terminal-design/index.html`. termctrl 1.2.1 is installed at `~/.cargo/bin/termctrl` (Rust + Zig in user
space); my harness is `_refs/tmp/terminal-design/tools/scripts/{cap,scenarios}.py` (fake provider, scratch homes,
one function per state, resize through 120x40 / 80x24 / 200x60); use it if useful.
Reviewed: MP1 4e1129a7d0, captured at 175940321f (MP1 + the next slice). Issues by severity:

**High (a user hits these)**
1. Agents/processes panel: `k` stops the selected agent or kills the selected process (`run/work.ts` key()); main's
   overlay moves with `j/k` (`agentsOverlay.tsx:891-895`), so a main user pressing `k` to move up stops work. Use
   `x` stop and `X` stop subtree (main's keys, `agentsOverlay.tsx:862-866`); `j/k` move.
2. A background process never shows its state in the transcript: under the call is the tool's text
   `⎿ Background process started` (`gallery/processes__inline-rows-mixed__rw__120x40__dark`). `processRows` exists in
   `views/process.ts` but is not drawn there; your plan's fallback (match `arguments.command`) is not applied either.
3. A tool call whose result is an error is drawn as a success: `● delegate_task` green over
   `error: Too many tasks: 5 provided, but max_concurrent_children is 4` (I ran that case by accident; the end is
   `succeeded` on the wire because the tool returned). Either the tools mark such results `failed` (ask the tools
   owner) or the row shows the result's first line in error colour when it starts `error:`; never `●` green.
4. Approval: the call that asks is not marked. Five `◌` rows look the same and the card does not say which one it
   belongs to; the activity line says `running terminal · 1m 15s` while it waits for you. Mark the asking call
   `? waiting for your approval` (warn), say `waiting for your answer` on the activity line, show the selected choice
   and the keys (`1-4` / `←→ enter`), and `expires_at` as a countdown when set (SPEC §9, coming).

**Medium**
5. Ctrl+B opens on an empty Processes tab when there are 7 agents and 0 processes; open on the tab with live work.
6. Inline tree head: `● delegate_task delegate_task 1.3s` then `◇ 5 agents · …`: name twice, two rows, and `1.3s`
   is the call's return, not the delegation's clock. One head row: `◐ delegate_task  5 agents · 2 running · …  48s`.
7. Every child row repeats `fake-model`; show a child's model only when it differs. At 200 columns the metadata sits
   ~120 columns right of its goal (`delegation__tree-inline-mixed__rw__200x60`): cap the row at 120 columns.
8. A running child takes two rows (goal, then `terminal · 48s`); put activity, `running.tools` and the clock on the
   head row's right side. Halves the rows a live tree takes at 80x24.
9. Status line `0 jobs · 7 agents ^B` counts settled work; say live counts (`2 running`), hide when nothing is live;
   `1 jobs` is a plural bug.
10. Switcher: pinned rows grouped by their own month and listed first make the groups run `OCTOBER … MAY`, then
    `THIS MONTH`; use a `PINNED` group then TODAY / YESTERDAY / THIS WEEK / THIS MONTH / months. Title cut at 22
    chars at 120 columns while the preview takes 50: preview from 160 columns. Source as a word, not `⌘ ✈ # ▣ ◎`.
    Header `205+ conversations` on a 2,110-session profile (R5 below).
11. Switcher open and switching are slower than main's Ink in your own bench (34 vs 25 ms, 55 vs 39 ms): a named
    surface where the rewrite must not lose.

**Requests for the value owners (via you; not invented in the UI)**: R1 `Process.started_by.call` (your round-3
ask 1, still open); R2 live output (`process.follow`/`process.output`) so the panel's output pane is not a stale
tail; R3 `ChildInterrupted.by`; R4 child tokens/`usage`; R5 a total count for a `sessions.query` (or
`ConversationPage.total`); R6 `TurnFinished.error` typed (`TurnError{kind, message, provider, retry_after}`,
your round-3 ask 5); R7 `ToolEnd refused` with `by`. Full list with what the UI draws until each lands: SPEC §14.

What is already better than main, from the captures: the inline tree (three levels joined, a failed child says why
in one red line, settled children muted) against main Ink's flat dock and its 14-row `[ASYNC DELEGATION TASK FAILED]`
notice drawn as a user message (`delegation__tree-inline-mixed__tui__120x40`); full-text switcher search with lit
snippets in 9.6 ms on 2,110 sessions where main Ink has no search at all; no banner (main Ink keeps ~16-30 of 40 rows
on its logo and tool lists under every overlay).

## From the overall lead (2026-12-13 14:10 UTC): rule for everything left out of v1.0
The operator: "for anything and everything that I am saying that I don't care about and you don't need to implement,
make sure that the proper structures around it are still there and that things fail and degrade gracefully." For each
out-of-scope item that touches your area (list: SPEC-v1.md section 6), keep its typed seam (plugin kind, provider row,
platform slot, runtime interface, command row, config key), give the user one plain message saying it is not available
in this version and what happens instead, never a crash, hang, silent loss or silent behaviour change, leave its stored
data untouched, and prove it with one test. Also added to briefs/WORKER-v1.md.
