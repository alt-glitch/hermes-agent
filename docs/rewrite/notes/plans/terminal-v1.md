# Plan: terminal-v1 (W3, one terminal UI)

Worker `terminal`. Worktree `/home/dev/workspaces/_refs/wt2/terminal-v1`, branch `rw/terminal-v1` (from
`rewrite/first-principles` 697513e950), wrapper `/home/dev/workspaces/_refs/wt2/terminal-v1.sh`. The older
`wt2/terminal` / `rw/terminal` is left alone. Scratch: `/home/dev/workspaces/_refs/tmp/terminal-v1/`.
Brief: `_refs/notes/briefs/WORKER-v1.md`; spec `SPEC-v1.md` W3; audit `_refs/tmp/audit-1213/cli_tui.md`, `critic.md`;
older plan and designs: `plans/terminal.md`, `_refs/tmp/terminal/gallery/`.

The operator's bar: "land a rewritten TUI which absolutely mogs the current one in terms of UX, on ALL surfaces:
delegation, session listing, process view".

## Merge points

**NEXT (session 9, 16:20; for a resumed run, in order):** (1) Listed fixes: no retry every tick after a failed
listing; a deleted conversation leaves `listed.last` (test: delete, close, reopen); (2) after the shuffled runs
(scripts/shuffled.sh -> tmp/terminal-v1/shuffled.out), rebuild, `SKIP_TUI=1 mpcheck.sh mp25` at HEAD + `just tui
test`, read `py:` only after `done`, then record MP25 (supersedes MP24); (3) view/markdown.ts is a hand-written
markdown parser (SPEC rule 3; on integration already): try OpenTUI 0.9.9's native MarkdownDocument
(renderables/markdown-document.d.ts) feeding the existing Block/Inline drawing, keep the look; (4) localization:
471 English phrases in apps/tui/src, 18 equal a main catalog value; reuse a main key only where the words AND the
meaning match; near-misses (run/asking.ts:29, run/composer.ts:170, run/confirm.ts:14) are wording calls for the
designer (main's words get 16 translations); (5) barge-in TUI test: gate the long answer on an event, not a 20 s
delay, if it fails again; (6) branch coverage for the bundle (NODE_V8_COVERAGE) if a tool is allowed.

**Subsystem proof pass (terminal UI), session 9.** Fix replays (main's fix put back as the old behaviour in OUR code,
the named test goes red, then restored with git checkout):
1. cc89333889 (main: a failed `{!cmd}` refuses the submit; dokterdok N22): `interpolate` splices "(error)" for a
   command that failed -> tests/property/interpolate.test.ts 1 fail. RED.
2. 612d8e44a2 (main: a fence character inside a listing ended the block): src/view/markdown.ts parseFence closes a fence on any run
   of fence characters -> tests/property/markdown.test.ts 2 fail. RED.
3. a776809ad8 / 220659d8fa (main bug class T23: chips found by label text): Draft.text() expands each chip with the
   first chip of the same label -> tests/property/composer.test.ts 2 fail. RED.
4. 77f35add0c (main: honor approvals.destructive_slash_confirm): settings.ts reads it as always on -> terminal.test.ts
   "approvals.destructive_slash_confirm: false starts a new conversation without asking" fails. RED.
5. 5d8e6fcd4a (main: /new mid-turn keeps the running session; before it main refused "interrupt the current turn
   before trying to switch sessions"): startNew refuses /new while busy -> conversation.test.ts "/new during
   streaming leaves the first session running" fails. RED. (Bundle rebuilt from HEAD after each; both pass again.)
Coverage (bun test --coverage, tests/property only, src imported in-process; tmp/terminal-v1/cov.txt): lines 77.6%,
functions 60.5%. Bun's reporter gives no branch counts (lcov has no BRDA lines), and the integration and
requirement suites drive the built bundle in a pty, which this does not measure: branch coverage against 75% is NOT
reported; lowest files: run/wake.ts 8%, run/find.ts 13%, run/confirm.ts 19%, view/skin.ts 3%, term/screen.ts 6% (each
driven by the pty suites instead). To measure the bundle: NODE_V8_COVERAGE on the UI's node + a v8 report tool (none
in the repo's dependencies today).
Shuffled runs: scripts/shuffled.sh (tmp/terminal-v1/scripts), seeds 11/22/33, running from ~16:45.
Found while choosing them: src/view/markdown.ts is a hand-written markdown parser (527 lines). main's Ink TUI
hand-writes its own too (ui-tui has no markdown library), but SPEC rule 3 says never hand-write one: OPEN, to look at
OpenTUI's own markdown renderable / main's desktop library before v1.0 (designer + lead call if it changes the look).

**Session list, measured again (15:50-16:05, load 48-59; raw: tmp/terminal-v1/bench/sw2.jsonl, script
tmp/terminal-v1/scripts/swbench.py).** The old "session list 35.6 vs main-tui 25 ms" was a measuring error: the bench
timed the switcher to 250 ms of quiet, and main Ink first draws a "loading sessions…" box, then its list more than
250 ms later, so main's number was its loading box. Timed to the newest conversation's title being drawn, 6 openings
per process, 5 alternating runs on the home-b copy (54 conversations), medians: this UI (Listed, 2e17299d90) first
opening 68 ms, re-openings 25 ms; the same UI before Listed (234f09e68a bundle) 64 / 32 ms; main Ink 152 ms re-opening (its first opening there was
still its start: 3 s settle, no ready marker). Repo bench run4 (after main's 60 s start, 3 alternating runs, rows
drawn): this UI 62-90 ms, main Ink 183-210 ms. The repo bench now times `rows_ms` the same way (scripts/metrics/terminal_bench.py `_list`,
`listed_title`). Our remaining cost is drawing (bytes 7.3 KB a frame), not the query (sessions.query took_ms ~3 + ~6).

**MP24: `2e17299d90`, NOT YET (16:20): its Python evidence is incomplete (below); MP25 follows with two Listed fixes and a
full area run. Until then MP23 b46d50ebaa stands (needs the 3f8e17d5ec merge W0 asked for: this branch has it).** Base: integration c2d5d582d4 merged in 12d9a13c6e (`git log HEAD..rewrite/first-principles` empty
at 15:35). For W0:
- Install: `uv sync --frozen --all-extras --group dev` (prompt_toolkit leaves the venv: MP21 d60943f21d; do NOT run a
  plain `uv sync`: under UV_NO_CONFIG it rewrites uv.lock's [options], on integration too). `just install`; rebuild
  the tern bundle (contract.ts regenerated in the merge: `system.battery` since MP22, `readJson`).
- Merge conflicts resolved here: slash's edits to src/hermes/cli/repl/modals.py and src/hermes/cli/slash/__init__.py
  (/refine, /btw, /reload refused on the classic table; 8b0d34b0af, 48c0cb3b06) went with the files, which this
  branch deleted (950a22f037): tell slash. tests/property/test_cli_slash_handlers.py keeps STEER and those refusals.
- 9a14b1425c: batch 20's test_agent_resume_route_vs_main imported stop_daemons from the deleted classic-prompt
  differential (collection exit 2): now from pty_pair.
- New since MP23: bcba9253ce `/update` (exit 42, the launcher becomes `hermes update`: main's main_tui_launch) and a
  bare `/help` ends with the TUI section and Hotkeys (main Ink); 234f09e68a; 2e17299d90 the switcher opens on the
  rows last listed (`Listed`), a differing listing replaces them with the pick kept.
Checks: at 2e17299d90 `just tui test` 262 pass, 1 fail = "voice chat: talking over the answer interrupts it" (the
long answer finished before the barge take heard speech, load ~60; 3/3 alone right after; passed in the two runs
before; cause not established, same file's barge case): tui-mp24b.log; checks.sh (checks-mp24b.log): ty, ruff
clean, slop 0 rose, type counts 0, typecheck/lint/fmt exit 0, `just types` 0 rows. At bcba9253ce (mp-mp24.sum):
req 58 pass; collect exit 0; Python UI suites (36 files): only shards 0, 1, 3 finished before I removed the results
dir (my mistake: shard 2 never reported): 730 passed, 3 xfailed, 8 failed, all integration's own: test_cli_entry
[completion bash] (MP23 note) and test_plugins_left_out memory x7 (`hermes -z` prints no left-out memory sentence;
fails on rewrite/first-principles' own src too; plugins-v1 fixed it in 58b072674d, rw/plugins-v1-mp13, W0's batch
22). The pty suites drive the bundle, so 2e17299d90's switcher change needs them again: rerun pending. Mutation-red: /update (launcher exec off), /help tail off, switcher seed off / redraw on
equal listing / pick not kept. Full suite: integration's (LEAD-1219 #11).

**Session 9 (2026-12-19 from 14:30 UTC).** Worktree was clean at b46d50ebaa. LEAD-1219 #11: workers never queue a
full suite now, so the old NEXT (1) is void. Not on integration yet (do not build clients against them): core's
turn.lock_answer, Respond.request, the reopen-on-resume server change (d6dd14c710): the strict xfail in
test_cli_tui_session_end.py stays until it lands.
Commits: 12d9a13c6e merge integration c2d5d582d4; 9a14b1425c resume-route differential imports stop_daemons from
pty_pair; bcba9253ce /update + /help tail; 234f09e68a app.ts 799 + /help test fix; 2e17299d90 switcher opens on the
rows last listed (`Listed`, session-list speed).
MP24 checks so far: mpcheck mp24 at bcba9253ce (mp-mp24.sum): `just tui test` 261 pass, 1 fail = the new /help
test (a title request made "one request" a race: fixed in 234f09e68a); req 58 pass; checks.sh ty, ruff clean, slop 0
rose, type counts 0, typecheck/lint/fmt exit 0, `just types` 1 row = tui filesOver800 (app.ts 800: fixed in
234f09e68a, 799); collect exit 0; Python UI suites (36 files, 4 shards): 8 failed, 730 passed, 3 xfailed: (a)
test_cli_entry [completion bash] = integration's own (MP23 note); (b) test_plugins_left_out memory provider x7 (`hermes
-z` prints no left-out memory sentence on stderr) = INTEGRATION'S OWN: the same test fails on rewrite/first-principles'
own src (git archive c2d5d582d4, run with PYTHONPATH on it, 15:30): not this branch's. Running at 2e17299d90: `just
tui test` + checks.sh.

**Session 8 ended 13:20 UTC.** Worktree clean at b46d50ebaa. Integration moved to 3f8e17d5ec after MP23 was
recorded, so the next session merges it first, then continues with NEXT (below, under "After MP22").

**MP23: `b46d50ebaa`, can be merged: TAKE THIS ONE (supersedes MP22 and MP21; MP21 must NOT be merged alone).**
Self-contained for W0:
- Install: `uv sync --all-extras --group dev` (prompt_toolkit left pyproject/uv.lock in MP21 d60943f21d; no other
  dependency change). Rebuild the tern bundle: the wire gained `system.battery` (packages/wire/src/contract.ts,
  regenerated) and `readJson` (packages/wire/src/json.ts) since MP20.
- Base: integration 25c222ef28, merged in a8444d8925; `git log HEAD..rewrite/first-principles` empty at 12:35.
- Hand-offs: slash (plans/slash.md: PARITY rows, the now-unbound groups REWIND/QUEUE/REPORTS/CONTEXT/REPL_FORMS,
  /context all's context files, /help's classic-prompt hint lines), cli (plans/cli-v1.md: rename cli/repl), core
  (plans/core-v1.md: two rpc changes in b87c2739c9, the new `system.battery`, `turn.finished.withheld` for voice,
  and `session.follow {reopen}` agreed), gateway (plans/gateway-v1.md: paused sends handled).
- Integration's own failure, not this branch's: tests/integration/test_cli_entry.py::test_output_matches_main
  [completion bash]. On rewrite/first-principles' own src (git archive, 12:20), `hermes completion bash` prints
  `--migrate-configs` (b7b6e3bb2b), which main's golden lacks.
Since MP20 (integration has MP20): the classic prompt deleted (`--cli` opens the terminal UI); approval card pager +
"tell"; clarify batch; session_rows on the terminal UI; /battery read-out (`system.battery`), `/statusbar
battery|indicator`; Cmd/Ctrl chords; /terminal-setup + start-up hint; left-out notes for /connectors /replay
/replay-diff /widgets-reload (REASONS rows; they yield to a server-listed skill of the same name); `hermes pause` holds
(REASONS row); hand edits of config.yaml/skins repaint; profile reads never undo a save nor apply an unreadable
config; voice.record_key super; 14 integration differential tests re-pointed at pty_pair; several load-flaky tests
made to wait for their event.
Checks: scripts/mpcheck.sh mp23 at 4d5cb030c8 (mp-mp23.sum): `just tui test` 257 pass, 0 fail; `just tui
requirements` 58 pass; checks.sh: ty and ruff clean, slop 0 rose, type counts 0, typecheck/lint/fmt-check exit 0,
`just types` only the 3 desktop renderer rows (LEAD-1219 #3); collect exit 0; Python UI suites (35 files): 711
passed, 1 xfailed, 1 failed (completion bash, above).
At a01adf96bf: checks.sh as above (checks-mp23c.log), collect exit 0, and the 5 e2e files whose environment
changed: 45 passed.
At b46d50ebaa: `just tui test` 262 pass, 0 fail (tui-mp23d.log); typecheck exit 0, `just types` the 3 renderer
rows only; lint/fmt exit 0; test_plugins_cli + test_services_setup_first_reply 7 passed; the 14 re-pointed
differential files (748d397244) RUN, not only collected: 106 passed, 1 xfailed, 0 failed (fourteen.log).
Mutation-red: unreadable config (defaults fallback), paused (branch off), watcher (read off), IDE keys
(Ctrl+Enter off), /terminal-setup (stripper, when-overlap), battery bucket.
Known: on Linux, main treats a raw Ctrl+Super+C with no selection as Ctrl+C (interrupt/clear/quit). This
terminal does nothing for it (the Mac VS Code binding sends it; main on a Mac also does nothing). Not a REASONS
row: it only arrives over kitty's super bit.
Full suite PENDING. I queued it at 12:53 for a slot through _refs/full-suite.sh (scripts/full-capped.sh,
30 s polls). Both slots freed and went at once to runs already queued: users at 13:11 and gateway-v1 at 13:13,
each about 2 h. I stopped the wait at 13:19 so that no run would start only to be cut off when this session ends.
LEAD-1215 #1.

**After MP22 (11:20-, mpcheck mp23 running from ~12:05 at 4d5cb030c8):** 4e1e9df203 "/new TITLE names it" test
waits for the status line's title before reading the row (the "titler race" was a read-too-early: the user's
title outranks derived/llm, catalog.auto_title); c4da7c6227 `hermes pause` (ESTOP) holds a message: it goes back in
the composer, main's words as a wrapping warning, nothing kept to resend (gateway W5's ask; told them in
plans/gateway-v1.md); 00099a6765 run/profile-files.ts: config.yaml / skins/*.yaml mtimes once a second -> profile
read again (main's change_watcher skin.changed; this server has no watcher) + `runCommand` moved to
server-command.ts (app.ts 796); 4d5cb030c8 profile reads carry ConfigIO's mark: a read begun before/while a save
never applies (the watcher made `/verbose focus off` flip back in the full run). `just tui test` at 4d5cb030c8:
257 pass, 0 fail (tui-mp23b.log).
NEXT (for a resumed run, in order): (1) full suite for MP23 when a slot frees (`REWRITE_TREE=$PWD
_refs/full-suite.sh --wrapper ... --main ... --homes <fresh>`); (2) core's `session.follow {reopen}` once it lands
(client: Conversation.open on /resume, -r/-c, switcher pick; pty test resumes an ended cli row); (3) designer calls
listed below; (4) session-list speed bench on a quiet host (swprobe/probe.py; load was 40-280 all day); (5) harness
34/40 (server-blocked), localization of the terminal's own English strings.
Open after this: info notices truncate at the edge (a long /terminal-setup path is cut; designer call); main's
status duration/idle/cache-live segments (1 Hz redraw vs designer's quiet rule: designer call) and compressions
(server has no count); main's Apple Terminal/tmux/SSH start-up hints (designer call); /connectors panel, /replay
(server spawn-tree snapshots) are REASONS rows now.

**MP22: `1ad57daa2a`, SUPERSEDED by MP23 (it superseded MP21)** (MP21 + integration 25c222ef28
merged in a8444d8925 + the Ink-only commands; no new dependencies, `just install` as MP21: the venv without
prompt_toolkit). Commits after MP21: 2b39ab0bd7 `system.battery` RPC + status-line read-out; c4bb2dfd78 Cmd/Ctrl
chords (Key.super: Cmd/Ctrl+Enter newline, Cmd+Z/Shift+Cmd+Z undo/redo, Cmd+C copy-or-nothing), /battery and
/indicator are main's retired names (run as `/statusbar battery|indicator`, /sb); a8444d8925 the merge (REASONS:
kept both sides); 04abe4f7bc voice.record test cap (W0's batch-19 flake; merges clean with proofs e5174264f5);
95450e1a94 `/terminal-setup` + main's `ide-setup` start-up hint; f3d53da08c + 1ad57daa2a /connectors /replay
/replay-diff /widgets-reload: a plain two-line note each + 3 REASONS rows, palette hides retired/not-built names,
clarify "esc cancel", wake pty test robust; 748d397244 14 integration differential tests import stop_daemons from
pty_pair (collection was exit 2 with MP21 on today's integration) + wire `readJson`; e7d4308631 shared-metrics TUI
test waits for the ready report before quitting. Wire: new `system.battery` (packages/wire/src/contract.ts
regenerated) and `readJson` in packages/wire/src/json.ts: rebuild the tern bundle if it embeds the wire.
Checks: scripts/mpcheck.sh mp22 at 95450e1a94 (mp-mp22.sum): `just tui test` 254 pass, 1 fail = "/new ... /new
TITLE names it" (the known titler race, for the lead 2026-12-13 22:30); `just tui requirements` 58 pass; Python UI
suites (33 files + test_rpc_battery_vs_main + test_rpc_contract) 710 passed, 1 xfailed, 2 failed: (a) the
shared-metrics TUI test (fixed in e7d4308631; passes alone, before and after), (b)
tests/integration/test_cli_entry.py::test_output_matches_main[completion bash]: INTEGRATION'S OWN (b7b6e3bb2b
"update: ... migrates every profile's config" added `--migrate-configs`, which main's golden lacks; on
rewrite/first-principles already, not this branch's). At 1ad57daa2a: `just tui test` 253 pass + the one fail it had
fixed in 1ad57daa2a (5/5 of the touched pty tests pass after it: left-out, wake, terminal-setup, IDE keys,
battery); checks.sh (checks-mp22b.log): ty, ruff clean, slop 0 rose, type counts 0, typecheck/lint/fmt-check exit
0, `just types` only the 3 desktop renderer rows (LEAD-1219 #3); `pytest --collect-only tests` exit 0. Full suite
pending (both slots taken: gateway-platforms-b, cli-v1 at 11:09; LEAD-1215 #1).
For W0: (1) MP21 must not be merged alone. (2) test_cli_entry `completion bash` fails on integration itself
(above), so whoever owns b7b6e3bb2b should look at it. (3) slash: plans/slash.md 11:05, /help's hint lines are the
classic prompt's. (4) core: plans/core-v1.md 10:40, `session.follow {reopen}` shape agreed.

**Session 8, after MP21 (10:15-).** Ink-only commands, one at a time. 2b39ab0bd7 `system.battery` RPC (psutil,
main's buckets; differential vs main every percent x plugged + this host's reading, mutation-red) + status-line
read-out first (`🔋 82% │`, fields-aware) + `/statusbar battery`. c4bb2dfd78 `/battery` `/indicator` are main's
RETIRED names (registry answers "is now"), run via `/statusbar battery|indicator` (/sb); battery polled on the app's
250 ms clock (no own interval); Key.super: Cmd+Enter/Ctrl+Enter newline, Cmd+Z undo, Shift+Cmd+Z redo, Cmd+C copy or
nothing (was: Cmd+Enter submitted, Cmd+Z typed z, Cmd+C empty = Ctrl+C quit) -- pty test with raw CSI-u bytes to the
model request, mutation-red. a8444d8925 merged integration 25c222ef28 (REASONS conflict: kept both). 04abe4f7bc
voice.record test: forever take capped at 600 s (W0's batch-19 flake; proofs' SPOKE change merges clean).
95450e1a94 `/terminal-setup` (run/terminal-setup.ts, main's module ported; 17 cases compared with MAIN's OWN module
loaded from the judge's main-copy, + detect/hint/stripper x2000; pty test TERM_PROGRAM=vscode scratch HOME) + main's
start-up `ide-setup` hint. NOT built: main's other start-up hints (Apple Terminal, tmux, SSH: designer call, quiet
start). mpcheck mp22 started 10:35 at 95450e1a94. Then (uncommitted at 10:45, commit after mp22's TUI part): /connectors,
/replay, /replay-diff, /widgets-reload = one plain "not in this version" line each + REASONS rows (3), never offered
(palette now hides retired + not-built names, as main; tests/property/palette.test.ts); clarify footer "esc skip" ->
"esc cancel" (main: Esc/Ctrl+C cancel; self-review capture cap/gallery/approvals__*). /subscription, /topup: main's
retired names, the registry answers. Replied to core (plans/core-v1.md): `session.follow {reopen}` shape OK.
Integration's switcher-panel frame-cost flake (66 ms > 50 at load 63): a wall-clock bound; not loosened.

**Session 8 (2026-12-19 from 08:40 UTC).** Host rebooted 08:34, load ~0.5; integration still d2b7a2f0f0 (in the
branch since 9c5c7a868e). Worktree clean at a7977e24f3. Now: the REPL deletion (map below), then MP21.
Done: b87c2739c9 session_rows on the terminal UI via pty_pair's driver (6 pass; found + fixed: a continued chat -q
row unstamped and titled; cwd after /new = REASONS row); classic `--cli` halves of consent/hook/plugins/first-reply
dropped (test_cli_repl_consent -> test_cli_consent). 4c36dd0427 approval card wraps + pages (`v`) the command,
"tell" row (steer + deny; e2e mutation-red); clarify batch Tab/Shift+Tab, revisit, skip (REPL modal test parity).
REPL DELETED (09:50): 4e98942e46 voice.record_key aliases (main's parseVoiceRecordKey); 25a73b506e /context all
check -> tests/e2e/test_rpc_context_all.py, slash-handler property off cli.slash; 950a22f037 `--cli` opens the
terminal UI, cli/repl interactive modules + display/{banner,chrome,markdown,tips,art} + cli/slash deleted (-6,807
lines), REASONS row; d60943f21d prompt_toolkit out of pyproject/uv.lock. Told slash (plans/slash.md: PARITY.json
rows, dead groups REWIND/QUEUE/REPORTS/CONTEXT/REPL_FORMS + handlers are theirs, /context all context files) and
core (plans/core-v1.md: the two rpc changes; `turn.finished.withheld` wanted for voice). mpcheck mp21 running
(scripts/mpcheck.sh list updated: consent rename, session_rows, context_all, launch, prune, stream_json, resumes).
Open proof gaps from the deleted REPL tests: microphone.record's streaming-partial fallback on a transport failure
(test_cli_voice patched project code; needs a fake STT endpoint); policy-withheld reply not spoken (core's wire).
Kept cli/repl/{consent,conversation,directory,host,launch,named,single,stream_json,display/{toolrows,view}} for
`chat -q`/stream-json/the launcher: rename the package (cli/chat?) is the next tidy step; launch.Mode.REPL now means
"interactive" (only parse() for stream-json/-q reaches it).
Was, before the flip, per REPL test file (replacement or REASONS): test_cli_repl_modals -> prompt-card.test.tsx +
test_cli_tui_prompts (timeout: tool-rows expired case; interrupt closes: ctrl_c case); prompt_lifecycle -> TUI
prompt-card property (c718d69628); paste_order -> composer.test.ts "pastes in screen order"; test_cli_voice -> CHECK
shortcut aliases/conflicts, policy veto, dictation partial fallback; test_prune_advisor:87 (repl.retention) ->
CHECK; test_cli_launch:27 -> CHECK; test_cli_repl_live, test_cli_repl_vs_main screens, test_cli_slash_vs_main ->
REASONS (check its /context-all test); tests/property/test_cli_slash_handlers -> APP_* groups.

**MP21: `c5a152bd42`, DO NOT MERGE ALONE (W0, 10:55): on today's integration it breaks collection of 14 tests/differential files that import `stop_daemons` from the deleted test_cli_repl_vs_main (fixed in 748d397244, MP22 coming)** (MP20 + the REPL deletion; integration d2b7a2f0f0 still the base; no
`just install` needed beyond MP20's; the venv loses prompt_toolkit: `uv sync --all-extras --group dev`). Commits:
b87c2739c9 session_rows on the terminal UI + rpc fixes (a continued chat -q is stamped and stays untitled) +
REASONS /new cwd; 4c36dd0427 approval card wraps/pages the command (`v`) + "tell" (steer then deny), clarify batch
Tab/Shift+Tab/revisit/skip; 4e98942e46 voice.record_key aliases; 25a73b506e /context all e2e + slash-handler
property off cli.slash; 950a22f037 classic prompt + cli/slash deleted, `--cli` opens the terminal UI (-6,807 lines,
REASONS row); d60943f21d prompt_toolkit out; 094578a22b clarify answers without JSON read-back, app.ts 799 lines;
c5a152bd42 package lists/layout table. For W0: name 950a22f037 to slash (they re-point Surface.CLI rows, own the now
unbound groups REWIND/QUEUE/REPORTS/CONTEXT/REPL_FORMS; plans/slash.md) and cli (rename of cli/repl; plans/cli-v1.md).
Checks: scripts/mpcheck.sh mp21 at d60943f21d (mp-mp21.sum): `just tui test` 227 pass, 1 fail = "wake word: /wake on
..." (60 s wait for the wake take under load 60-70; passes alone, also failed once in tui31 under load: a load
flake in my test, cause not established); `just tui requirements` 58 pass; Python UI suites (33 files, 4 shards)
305 passed, 1 xfailed, 1 failed = test_cli_tui_prompts retry (server answered "session busy" to a /retry sent as
the answer showed, load 70; passes alone at 09:52); collect-only exit 0. checks.sh there: slop tests.e2e ruff 2>1
and ts_types tui jsonParse 2>0 + filesOver800 1>0: fixed in 094578a22b; checks.sh again at c5a152bd42
(checks-mp21b.log): ty, ruff clean, slop 0 rose, type counts 0, typecheck/lint/fmt-check exit 0, `just types` only
the three desktop renderer rows (integration's, LEAD-1219 #3). Also: test_cli_session_rows_vs_main 6 pass,
test_services_setup_vs_main 3 known extras fails (8/11 vs 9/11, MP1), parity ratchet holds. Full suite pending
(both slots taken all morning; LEAD-1215 #1).

**MP20: `a7977e24f3`, SUPERSEDED by MP21** (supersedes MP19; carries MP16-MP19, none on integration yet; integration
d2b7a2f0f0 merged in 9c5c7a868e). `just install` after the merge (new wire methods voice.play, voice.record
peek/stop/barge, wake persist; contract.ts regenerated). Adds to MP19: 12d4c17476 voice barge-in (talking over the
answer interrupts it: voice.record `barge`, `voice.barge_in`; e2e + TUI test, both mutation-red); c473b038b9
harness 34 client side (a resend answered `unknown` says the turn was lost, ↑ then enter resends as new);
608f98343a five slash tests on the terminal UI's table (fixes MP19's test_skill_bundles import); a7977e24f3 words
said into a barge take as the answer ends are kept, Esc drops them.
Checks: scripts/mpcheck.sh mp20 at a7977e24f3 (mp-mp20.sum, 2026-12-15 03:49-04:09): `just tui test` 222 pass 0
fail; `just tui requirements` 58 pass 0 fail; checks.sh ty, ruff clean, slop 0 rose, type counts 0 rows,
typecheck/lint/fmt-check exit 0; ts_types renderer casts 45>42, record 15>11, jsonParse 9>8 (apps/desktop/src
only, integration's rows: LEAD-1219 #3 names desktop-v1 and panels); pytest --collect-only over all tests exit 0;
Python UI suites (24 files, 4 shards) 257 passed, 1 xfailed, 0 failed. Full suite pending (both queue slots taken
at 08:41 on 19-12; LEAD-1215 #1).

**Session 7 (2026-12-15 from 02:15 UTC) board.** Integration d2b7a2f0f0 merged (9c5c7a868e); MP16-18 not landed.
MP19 recorded at 57deb03b82 (below). Since: 12d4c17476 voice barge-in (voice.record `barge`, interjection stops the
turn; e2e + TUI test, both mutation-red); c473b038b9 harness 34 client side (a resend answered `unknown` says the
turn was lost). Now: the REPL deletion (TABLE re-points drafted in tmp/terminal-v1/repoint/t/), then MP20.
Done this session (commits on rw/terminal-v1, no merge point yet):
- 226767f4ad session end stamps: /new `new_session`, switch `resumed_other`, exit `cli_close` (our rows are `cli`,
  main's prompt's stamps; `tui` rows keep tui_close/tui_shutdown). Server: `_LEAVING` in rpc/assembly.py widens
  core's unfollow. Test tests/e2e/test_cli_tui_session_end.py (+1 strict xfail: main reopens on /resume; asked core).
- ce2b118f44 + b0a2262c8c voice chat: voice.play (spoken replies), take filter (stop phrase, Whisper silence,
  echo), peek (phase, partial), cut-in; UI: /voice on|off|tts|status (bare = status, as main), auto_tts, guidance
  on spoken sends, continuous takes, 3 silent takes, stop phrase spoken or typed, draft mode joins the draft,
  status `voice on [tts]`/`● REC`/`◉ STT`, partial in the composer. Tests: tests/e2e/test_rpc_voice_terminal.py,
  apps/tui/tests/integration/terminal.test.ts 4 voice cases.
Next, in order: (1) wake word in the terminal UI (/wake on|off|status, wake.control with the terminal plan,
persist only after success, detection -> /new + take, re-arm); (2) voice barge-in during generation/playback
(`voice.barge_in`, REPL test_cli_voice barge case) or a REASONS row; (3) MP19 (mpcheck + rerun the 2 load fails
of tui30: "a tool turn", "quick help speaks the profile's language"); (4) REPL deletion: re-point the 7 TABLE tests
on RpcHost, scenario map, flip `--cli`, delete REPL + cli/slash + prompt_toolkit + REPL-only hermes.slash handlers
(busy/clear/context/history/new/queue/quit/redraw/retry/status/stop/undo/usage variants, groups STOP/REWIND/QUEUE/
REPORTS/CONTEXT/REPL_FORMS if unused elsewhere); session_rows differential re-pointed; (5) harness 34; (6) rest of
"Left" below. Host load 100-180 all session.

**Voice barge-in design (session 7, next after MP19).** main: tui_gateway/methods_voice_listener.py full-duplex
listener armed at a spoken submit, spanning generation and playback; onset interrupts the turn
(`voice.interrupted`) and cuts TTS; the correction is the next message; echo guard (is_tts_echo); REPL test
test_barge_in_during_generation_or_playback_yields_the_microphone_to_the_correction. Plan: VoiceRecord `barge:
true` = record with monitor (microphone._interjection: grace while playing, onset threshold); TakeLive phase
`listening` until onset; the server cuts its own playback at onset; voice.play allowed while a barge take only
listens; client starts it after a spoken send when continuous and `voice.barge_in` (default true), polls peek, at
onset interrupts the running turn and says "🎤 Voice interjection — interrupting…", sends the correction; with no
onset it stops the barge take before the next continuous take (its silence does not count).

**REPL deletion map (session 7, read-only analysis at 4a0330d101).**
- Flip: cli/commands/tui/__init__.py:53-54 (`--cli` on a terminal returns False -> the classic prompt) goes; then
  chat.py's `Mode.REPL` branch (app.run, hooks.prompt) is unreachable.
- Reachable from what stays (tui/__init__: directory, launch, consent, named; oneshot: directory, launch; chat:
  stream_json, directory, conversation, launch, single; tui/sessions: launch): repl/{__init__, consent,
  conversation, directory, launch, named, single, stream_json, host} + display/{view, banner, markdown, toolrows}.
  Dead after the flip: repl/{app, completion, modals, paste, prompts, retention, settings, slash_host, titling,
  voice} + display/{chrome, tips}; cli/slash/ (TABLE, OWN skin, voice/wake); view.py's prompt_toolkit styles.
- hermes.slash handlers only the REPL table binds (dead after): settings.busy, session.{clear,new,quit_,redraw,
  history,retry,stop,undo}, reports.{context,status,usage}, queue.queue, cli.slash.terminal.skin, cli.slash.voice.
- Tests on `hermes.cli.slash.TABLE`: test_cli_slash_store (/resume: same handler on RpcHost, same words, probe
  tmp/terminal-v1/repoint/probe_store.py; /history: REPL variant; /title: RPC answers it in capabilities, so an
  e2e over commands.run), test_cli_session_reads (/resume,/status: the REPL as an observer of a pending upgrade;
  the RPC server is the writer: those two lines go with the REPL), test_skill_bundles, test_services_insights:269,
  test_session_retention, tests/property/test_cli_slash_handlers (FakeHost bound to the REPL groups: re-point to
  the APP_* groups), test_cli_slash_registry.
- Scenario map for the REPL differentials. test_cli_repl_vs_main (~40 scenarios, screens of the classic prompt
  vs main's): the 19 interactive ones run on the terminal UI in test_cli_tui_vs_main (text-turn, tool-call,
  parallel-tools, multiline-alt-enter, paste-3/8, ctrl-c-streaming, busy-interrupt/queue/steer, clarify,
  clarify-interrupted, approval, secret, resume, continue, exit-command, ctrl-d-exit, first-run-consent); the
  screen-only ones (start-modern/-without-runtime/-classic, text-turn-classic, slow-reply, cache-hit,
  markdown-reply, help, unknown-slash, retired-slash, slash-*) compare the deleted prompt's drawing: they go
  (the terminal UI draws differently on purpose; slash words vs main's TUI: test_slash_terminal_vs_main);
  `chat-q` (non-interactive) moves to test_cli_oneshot_launch_vs_main; its unit cases (startup bar, slow-reply
  footer, timed footer, tool timer, title redraw) test the prompt's chrome: go. test_cli_slash_vs_main (the
  prompt's slash screens: status/config/toolsets/usage/context/tools/undo/retry/autoprune) goes; the same
  commands on the terminal UI vs main's TUI server are test_slash_terminal_vs_main's. test_cli_repl_live
  (opt-in, human-read transcripts) goes with the REPL. Helpers others import: stop_daemons (pty_pair has it:
  test_agent_main_resumes_ours, test_cli_oneshot_launch_vs_main re-import from there); session_rows imports
  drive/prepare_home/run_plain/normalizer/Side/Scenario/BASE/NO_CONFIRM/TURN: re-point its `repl` cases at the
  terminal UI (our rows are `cli` with main's prompt stamps, so main's REPL stays the comparison).
- prompt_toolkit importers besides the REPL: none in src (cli/table help text and config table descriptions
  mention it: reword).

**MP19: `57deb03b82`, SUPERSEDED by MP20 (do not land alone)**: tests/integration/test_skill_bundles.py does not
import at 9cf596c600..57deb03b82 (it imported `Host` from test_cli_slash_store, which 9cf596c600 removed); fixed in
608f98343a. mpcheck now collects every test file. Was: (integration d2b7a2f0f0 merged in 9c5c7a868e, still integration's head at
03:40; carries MP16-18, none on integration yet). `just install` after the merge (new wire methods: voice.play,
voice.record peek/stop, wake persist; regenerated contract.ts). What it adds:
- 226767f4ad session end stamps (/new `new_session`, switch `resumed_other`, exit `cli_close`; `tui` rows keep
  tui_close/tui_shutdown), server `_LEAVING` in rpc/assembly.py. tests/e2e/test_cli_tui_session_end.py (strict xfail:
  main reopens on /resume; asked core), test_rpc_session_close new case.
- ce2b118f44, b0a2262c8c, 4a0330d101 voice chat (voice.play, take filter: stop phrase / Whisper silence / echo, peek,
  cut-in; /voice on|off|tts|status, auto_tts (mode `all` default), spoken guidance, continuous takes, 3 silent takes,
  stop phrase spoken or typed, draft mode). tests/e2e/test_rpc_voice_terminal.py; terminal.test.ts voice cases.
- 079ff8b489, 855219d93b wake word in the terminal UI (/wake on|off|status, the terminal plan, persist only after
  success, detection -> /new + take, armed at start only with wake_word.enabled). Fake mic script file
  (FAKE_MICROPHONE_SCRIPT); tests in test_rpc_voice_terminal.py, test_rpc_wake.py, terminal.test.ts.
- 9cf596c600 /title cleans the title and says main's words when taken (TitleTaken); test_cli_slash_store on RpcHost.
- 57deb03b82 exit: a server signalled while the UI quits is not restarted (fixes the mpcheck failure below).
Checks: scripts/mpcheck.sh mp19 at 9cf596c600 (mp-mp19.sum): `just tui test` 219 pass, 1 fail: "Ctrl+Z stops the UI
as a shell job" (hook timeout; reproduced alone 3/3; cause: 226767f4ad's exit waited for the unfollow while the
teardown's SIGTERM killed the server, which the backend then restarted; teardown 2.4 s -> 0.25 s after 57deb03b82;
the test plus the quit/resume cases 3 pass, test_cli_tui_session_end + test_rpc_session_close pass). `just tui
requirements` 58 pass. checks.sh: ty, ruff clean, slop 0 rose, type rows 0, typecheck/lint/fmt-check exit 0 (again
at 57deb03b82: exit 0 x3). ts_types: renderer casts 45>42, record 15>11, jsonParse 9>8: apps/desktop/src only, which
this branch does not touch (integration's rows). Python UI suites (19 files, 4 shards): 199 passed, 1 xfailed.
The tui30 load failures ("a tool turn", "quick help speaks the profile's language") passed in this run.
Full suite pending (LEAD-1215 #1, load 130-140).

**MP18: `7156597537`, can be merged** (integration b7ff34b396 merged clean into MP17 82b588beea; carries MP16 + MP17,
neither on integration yet). `just install` after the merge.
- scripts/mpcheck.sh mp18 (mp-mp18.sum): `just tui test` 216 pass 0 fail; `just tui requirements` 58 pass; checks.sh
  ty, ruff clean, slop 0 rose, type rows 0, typecheck/lint/fmt-check exit 0; ts_types only `renderer casts 45 > 42`
  (base row); Python UI suites run 1: 175 passed, 2 xfailed, 5 failed: all five test_cli_tui_vs_main (approval,
  busy-steer, clarify, resume, secret) at pty_pair.py:77 `FileNotFoundError .../_refs/main-store/runtime/facts.json`
  (the shared main store's facts.json was absent while own_store read it). Run 2, the same 14 files at --jobs 4
  (mp18b-py.log): 180 passed, 2 xfailed, 0 failed. The file alone (mp18-diff.log): 17 passed, 2 xfailed.
  Cause NOT established: `_refs/main-store/runtime.facts.json` (beside the store) was rewritten at 00:31, 00:42 and
  00:55, each time at the end of one of this session's runs, so this suite (main's side via its launcher?) may be
  what touches the shared store; facts.json itself changed 902 -> 1364 bytes at 00:34. To trace: who writes
  runtime.facts.json and who can remove runtime/facts.json (own_store's docstring: the rewrite's pm take-over).
- Full suite pending (LEAD-1215 #1; host load ~80, no slot taken): the integration batch run is the evidence.

**Session 6 status (2026-12-15 ~01:00 UTC): how far from done (W3; SPEC-v1 W3 is the bar).**
Done: one terminal UI (old Ink bundle deleted, 127baed300); the operator's three surfaces (process panel,
delegation tree three deep, session switcher) as Solid views; prompts, busy modes, held queue, reports, selection,
inline scrollback, status segments; flags; skins; `!cmd`; search; help; 216 TUI + 58 requirement tests.
Measured on one home (home-b copy, under load): first frame, keystroke, PageUp, resize, memory and switching beat
main's Ink; the session LIST is slower (35.6 vs 25 ms): one of the three named surfaces is not yet "better, measured".
Left, and who blocks it:
1. REPL + prompt_toolkit deletion (src/hermes/cli/repl/ + cli/slash, ~6,100 lines; pyproject.toml:53). Blocked in
   part: core's `session.unfollow` (511e0e1016) not on integration (session_rows repl-turn-exit/repl-new); slash
   has not answered the TABLE re-pointing ask (plans/slash.md:1116). Mine now: helpers to pty_pair.py; a
   scenario-to-replacement map for test_cli_repl_vs_main and test_cli_slash_vs_main before either is deleted.
2. Voice parity before cli/repl/voice.py goes (mine): spoken replies, wake word, partials, barge-in, three silent
   takes; the terminal UI has push-to-talk only.
3. Server-blocked: harness 34 (lost_turn / Receipt `unknown`, core 14ca923f34 not landed); harness 40
   (ApprovalSubject: no wire type anywhere yet, no owner); Up through older queued items (core requeue); R5 switcher
   total count (protocol).
4. Mine, unblocked: (Ink-only commands DONE in MP22/MP23: /battery /terminal-setup built; /replay /replay-diff
   /widgets-reload /connectors REASONS rows; /subscription /topup retired names; skin repaint on file edit DONE MP23);
   localization beyond the quick help; status duration/idle and
   compressions; servable notes: codemode `program.changed`/`ProgramPart`, gateway's paused `turn.send`, core's
   `stopped_by` and steer-with-files, session.unfollow at /new, switch and exit once it lands; session-list speed;
   bench on the other two homes; screenshots beside the designs; out-of-scope checks (LSP, a left-out plugin's
   command); proofs' /steer findings (idle /steer may not send; usage wording) to check with slash.
5. Designer: round 3 review never came (my note at "From terminal to designer ... for round 3"); #22 /model
   current-first, #27, #28, #30 were answered in code (523fa69eca, da10e92f05) but not re-reviewed.
6. Proof per SPEC: OpenTUI-vs-main comparisons for every slash command and view (partial:
   test_cli_tui_vs_main 19 scenarios, test_slash_terminal_vs_main); subsystem pass (5 fix replays, coverage vs
   75%, 3 shuffled runs) not yet done for the terminal UI.
No time estimate: items 1 and 3 wait on core and slash.

**MP17: `82b588beea`, can be merged** (MP16 + d2807188ca clarify multi_select; 9157b90d3c + 76bec3f7e2 status line:
main's cache hit / s per call / t per s segments and display.status_bar.fields; 82b588beea app.ts under 800).
- scripts/mpcheck.sh mp17 at 76bec3f7e2 (mp-mp17.sum): `just tui test` 216 pass 0 fail; `just tui requirements`
  58 pass; checks.sh ty, ruff clean, slop 0 rose, type rows 0, typecheck/lint/fmt-check exit 0; Python UI suites
  180 passed, 2 xfailed, 0 failed; ts_types found `tui filesOver800 1` (app.ts 801 split lines): fixed in
  82b588beea (ts_types then only `renderer casts 45 > 42`, the base row); `just tui test` there 216 pass 0 fail
  (tui28.log), typecheck/lint/fmt-check exit 0.

**MP16: `f06cdf7e10`, can be merged** (MP15 + 658c216fd6: the terminal UI follows the server stream and says its
notices once (users' first-open index build); + f06cdf7e10: the REPL's /retry skill case on the terminal UI).
- `just tui test` 212 pass 0 fail (tui26.log); typecheck/lint/fmt-check exit 0 at 658c216fd6; ruff clean on the
  moved test; tests/e2e/test_cli_tui_prompts.py 7 passed. Python product unchanged since MP15 (its suites stand).

**MP15: `127baed300`, can be merged** (MP14 + 127baed300: one terminal UI; the old bundle hermes-tui.js, src/entry.ts
and 26 modules deleted (-5,318 lines), its last tests re-pointed at the terminal UI, launcher/pm/build/judge cleaned,
`--dev` runs src/main.ts under Bun, REASONS row). TS + Python launcher/pm + tests.
- scripts/mpcheck.sh mp15 at 127baed300 (mp-mp15.sum): `just tui test` 211 pass 0 fail (fewer: the old bundle's
  tests went with it); `just tui requirements` 58 pass; checks.sh ty, ruff clean, slop 0 rose, type rows 0,
  typecheck/lint/fmt-check exit 0; ts_types only `renderer casts 45 > 42` (base row); Python UI suites 178 passed,
  2 xfailed, 0 failed (one test fewer: the shared-metrics `classic` run). Also test_pm_terminal + test_cli_entry pass.

**MP14: `e1ec31078d`, can be merged, URGENT** (MP13 + e1ec31078d only). The installed terminal UI could not
start: scripts/package.mjs (pm's production build) never compiled the Solid views, so every pm-installed bare
`hermes` died with `SyntaxError: Unexpected token '<'` since MP4 (ac52ee431c) landed; checkouts (scripts/build.ts)
were fine, so no test saw it. Fixed with @opentui/solid's own Babel packages + one Solid runtime.
- New tests/integration/package.test.ts: builds with package.mjs, one Solid runtime, a conversation on the built
  bundle under Node in a pty: passes; red with the old package.mjs (UI never drew). reports + selection
  integration files pass on the packaged bundle (HERMES_TUI_NEW).
- typecheck, lint, fmt-check exit 0 at e1ec31078d; nothing else changed since MP13 (its checks stand).

**MP13: `567551e1ab`, can be merged** (branch fast-forwarded to integration 87288d4c0f (MP12 had landed); then 3964073d0f reports on the live UI (OSC 1/2 titles, 7501 via OpenTUI, 7577, bells); 68d40db01b
voice.record e2e skips without audio-io (W0's ask, full run 12); 4d99fe2743 typed-model test's old half on `old`;
03bee32632 Ctrl+G sends what the editor saved (main) + old-bundle input/conversation tests on the live UI;
567551e1ab inline/native mode print settled messages into the terminal's scrollback (split-footer), native clears
at exit, `!cmd` to run/shell.ts). TS + tests; Python product unchanged.
- scripts/mpcheck.sh mp13 at 567551e1ab (mp-mp13.sum): `just tui test` 229 pass 0 fail; `just tui requirements`
  58 pass; checks.sh ty, ruff clean, slop 0 rose, type rows 0, typecheck/lint/fmt-check exit 0; ts_types only
  `renderer casts 45 > 42` (the same on the integration checkout 87288d4c0f: base row, not mine); Python UI
  suites 179 passed, 2 xfailed, 0 failed (806 s, load ~45).
- tui24 (before the last fix) had "/new asks first ... /new TITLE" fail once under load: the known titler race,
  3/3 alone.

**MP12: `52a9c1c676`, can be merged** (MP11 + c718d69628 prompt-card property on SessionState, 59c27c6fbf split
paste/UTF-8 reads through the live UI, f45f9e2c11 mouse selection + copy, a41ce20c67 a click no longer stops the
transcript following (red at f45f9e2c11), 52a9c1c676 integration e0b0476329 merged: docs only). TS and tests only.
- scripts/mpcheck.sh mp12 at 52a9c1c676 (mp-mp12.sum): `just tui test` 231 pass 0 fail; `just tui requirements` 58
  pass; checks.sh ty, ruff clean, slop 0 rose, type rows 0, typecheck/lint/fmt-check exit 0; ts_types only
  desktop-main lintDisable 32 > 20 (base); Python UI suites 178 passed, 2 xfailed, 0 failed.
- Full suite: full10 still queued (full10.head records the head its slot runs).

**MP11: `8f484ab246`, can be merged** (integration 51fcf3f27c merged in 7b4510dcb6, clean: core-v1 MP1, slash MP3 incl.
d439dcaccb, codemode, shipping, gateway, panels; then 0e316086f3 quick help cut to the body; 99f83761f3 fixtures carry
core's `failure: null`; 597b323461+9993a8080d R1 process under its call; 347c33bddf R7 refusal words + stored
durations; d70c7160f8 R3 who stopped a child; 9fad278806 R2 live output in SessionActivity; 58b8e2cb26+c6aebffa64 #36
reattached processes; 489ada56db R4 tokens; f85d2c50c7+a5af50cbe8 harness 33 held queue; 8f484ab246 lint). Includes
MP8-MP10's commits (harness 30, the memory notice, the Solid quick help).
- Checks at a5af50cbe8 (scripts/mpcheck.sh, mp-mp11.sum): `just tui test` 225 pass 0 fail; `just tui requirements`
  58 pass; checks.sh: ty, ruff clean, slop 0 rose, type rows 0, typecheck/fmt-check 0, lint 1 (three oxlint scoping
  rules in today's code) fixed in 8f484ab246 (`just lint` 0; typecheck 0; the two touched test files pass);
  ts_types only desktop-main lintDisable 32 > 20 (base).
- Python UI suites (test_cli_tui, _busy, _prompts, _left_out, cli_entry, rpc_conversation, rpc_stop_holds, consent,
  hook consent, launch vs main, setup first reply, plugins cli, test_cli_tui_vs_main, plugins_left_out): 178 passed,
  2 xfailed, 0 failed.
- Known, not mine: compaction ac10 fails from this worktree's stored hypothesis example (core told);
  rpc_conversation drop-mid-turn flakes 1 in 3 on the integration checkout too.
- Full suite: full10 still queued (slots busy since 08:54; full10.head records the head it runs).

**MP10: `5bec95ecf6`, can be merged** (MP9 + 5bec95ecf6: the `?` quick help as a Solid view; TS only).
- typecheck/lint/fmt-check exit 0; ts_types only desktop-main lintDisable 32 > 20 (base). Python unchanged since
  MP9 (checks11 stands).
- `just tui test`: 212 pass, 0 fail (tui18). termctrl capture cap/gallery/help__quick-help__rw__{80x24,120x40,200x60}.

**MP9: `0058a3806e`, can be merged** (MP8 + 0058a3806e: the RPC engine relays `MemoryUnavailable` as a warning
notice, so a left-out memory provider is told on the terminal UI and desktop; core told in plans/core-v1.md).
- checks.sh (checks11.log): ty, ruff clean; slop 0 rose; type rows 0; typecheck/lint/fmt-check exit 0;
  ts_types only desktop-main lintDisable 32 > 20 (base).
- New test tests/e2e/test_cli_tui_left_out.py passes (red before). py18: every tests/{e2e,integration}/test_rpc_*,
  test_plugins_left_out, agent memory, the new test: 468 passed, 1 skipped, 1 failed = rpc_conversation
  drop-mid-turn (the base flake, 1 of 3 alone on the integration checkout).
- Full suite: full10 (queued) covers it if the slot opens at or after 0058a3806e (full10.head says).

**MP8: `199972146c`, can be merged** (MP7 + integration ce4cc541d0 merged at 8f452122aa + the commits listed
under "MP8 (in progress)" below + 76180c71a4, 46a9b38943 (harness 24), 18f6e5a869, 485140df1c, 59c9323bec (run/app.ts
under 800 lines) + 199972146c (harness 30: no busy_input_mode in the profile queues, as main Ink)). Checked after
the third power loss (08:55 UTC; full9 and tui15 died in it, tui14 had 2 load fails, below):
- checks.sh at 59c9323bec (checks10.log): ty, ruff clean; slop 0 rose; type rows 0; typecheck/lint/fmt-check exit
  0. ts_types: only desktop-main lintDisable 32 > 20 (a base row). 199972146c touches TS + one test file:
  typecheck/lint/fmt-check exit 0 and ruff clean rerun there.
- `just tui test`: 59c9323bec 209 pass 0 fail (tui16, load ~35); 199972146c 210 pass 0 fail (tui17, load ~50).
  tui14's "a delegation three levels deep" (57 s timeout) passes 3/3 alone at 59c9323bec: load. tui14's
  "/new TITLE" is the known titler race (for the lead, 2026-12-13 22:30).
- Python area suites at 59c9323bec (py15: UI e2e, entry, rpc conversation, consent, hook consent, launch vs main,
  setup first reply, plugins cli, test_cli_tui_vs_main, structure_slop, gateway_main_home, mcp, compaction):
  168 passed, 2 xfailed, 3 failed, each settled (py16): cli_vault_vs_main = env (the all-extras venv has keyring:
  `no OS keychain is reachable` vs main's `feature not installed`; passes on the integration checkout's venv);
  compaction ac10 = fails from this worktree's stored hypothesis example, no agent code differs from the
  integration branch (passes on the integration checkout, whose example DB lacks it: core's to look at);
  rpc_conversation drop-mid-turn = a base flake (1 of 3 alone fails on the integration checkout too, `events[-2]`
  is not always message.added). At 199972146c: test_cli_tui_busy 2 pass; py17 (the UI e2e suites, consent, hook consent, setup first reply, plugins cli, test_cli_tui_vs_main): 95 passed, 2 xfailed, 0 failed.
- Full Python suite: full10 queued through full-suite.sh (results _refs/tmp/terminal-v1/full10, log full10.out,
  head at slot start in full10.head; queue script scripts/full10.sh). Append its classification here.

**Resume after the host reboot (2026-12-14 07:30 UTC).** wip(power-checkpoint) d54fbfa8c8 verified and completed
as 76180c71a4 (a stopped/cut/budget turn draws its end row; `just tui test` 207 pass 0 fail, tui11.log). Harness 24
TUI side: 46a9b38943 (stop sends the turn on screen; nothing while idle); tests terminal-inputs "a stop names the
turn on screen" (red with the old call) and e2e test_rpc_conversation late-stop (red with the server fence
removed). Integration unchanged (ce4cc541d0); slash d439dcaccb not landed (deletions blocked); core-v1 no merge
point (core fields, harness 33 `hold`/`turn.resume` only on rw/core-v1: parked with Next #3).

**MP8 (in progress, 2026-12-14 after the second power cut)**: head 8f452122aa (integration ce4cc541d0 merged in;
one conflict in test_cli_repl_vs_main.py resolved: own_store kept, stop_daemons moved to pty_pair.py). Since MP7:
7afb1b0b83 tern fake; 801213c531+cd39152bca find/search shows a call as words (#21); a2978804a5+6eaff6aa43 a turn's
end is its last transcript row (#24); c9ea004e4b name once, clarify question head, `approved by you`, 0.2s
children; 9235c36751 no empty rail, no `0 ctx`; 709cc48ede queued calls; 82b523f9bd+5a2c4f6f4d width as the
renderer measures (ZWJ emoji); b22bd4191f confirm key line; 9f7b513a2d nested rail, whole key hints; caa197782c
reasoning per profile; 671922394b command effects (/undo draft); 2d563bd3ea+ead6495b65 the REPL scenarios against
the terminal UI (test_cli_tui_vs_main.py); 6c125395df+e1ca8d7ac3 /mouse, density, focus kept; a0964522b0 /setup;
f32b52dd51 e2e waits.
- checks.sh at 8f452122aa: ty/ruff clean; slop 0 rows; type rows 0; typecheck/lint/fmt-check exit 0 (checks9.log).
- Full Python suite (full8, started at 7afb1b0b83, Python edits landed during it): 8227 passed, 37 failed, 48
  skipped, 11 xfailed. Classified: base/env as MP1 (browser_exec 9, browser_vault 4, computer_use 3,
  core_tools_surface 1, setup_vs_main 3 extras); load (redact, approval_detect linear-time); the classic REPL's
  known (cli_repl_vs_main start-modern/secret/slash-confirm, cli_slash_vs_main slash-report passes alone); mine,
  fixed after: test_cli_tui 4 + _prompts 1 (`✓ done` waits, f32b52dd51), structure_slop test_sleep (ead6495b65);
  [classic] metrics flake (passes alone); test_tools_mcp lazy server passes alone; compaction ac10,
  gateway_main_home, cli_vault_vs_main failed alone at 7afb1b0b83's base and pass on the integration checkout
  ce4cc541d0 (rechecked after the merge: see below).

**MP7: `fcb81571b1`, can be merged** (MP6 + da8621a853, the exact-gauge test, b15ceb3da1, 31dc7ebedc, fcb81571b1;
integration as at MP6). The next commit (gauge seeded from the stored usage) passed the property suite only.
- checks.sh: ty/ruff clean; slop and type rows equal to the base; typecheck/lint/fmt-check exit 0 (checks7.log).
- `just tui test`: 196 pass, 0 fail (tui10.log). `just tui requirements` (xterm stack): 29 pass (req.log).
- Python suites that drive the UI: test_cli_tui, _busy, _prompts, test_cli_entry, test_rpc_conversation,
  consent, hook consent, oneshot launch vs main, setup first reply, plugins cli: 105 pass, 0 fail (py8.log); and
  mcp menu, REPL prompts, worktree, cli launch/stream-json, pm terminal, setup/skills/tools configure, services
  fallback/model/setup vs main, cli voice: 74 pass, 98 skipped, 0 fail (py7.log).
- Full Python suite: not run since MP1 (disk at ~79 GB free and shared; the next merge point should run it).

**MP6: `523fa69eca`, can be merged** (MP5 + rewrite/first-principles cb18d2e25c merged clean (d03196e6fb) +
da10e92f05 (a turn lost with the backend; long command output in full) + 523fa69eca (long output's last lines;
/model starts on the current model)).
- checks.sh: ty all passed (the integration fixed tools/media), ruff clean, slop/type rows equal to the base,
  typecheck/lint/fmt-check exit 0. (Note: `uv sync` with this pyproject's `default-groups = []` drops pytest/ruff/ty;
  sync with `--all-extras --group dev`.)
- `just tui test`: 193 pass, 1 fail under load: "/new asks first … /new TITLE names it" (the server's
  first-message title raced the UI's sessions.update; 3/3 alone) (tui9.log).
- Python area suites: 95 pass, 1 fail: the same old-bundle metrics flake as MP5 ([classic], passes alone) (py6.log).

**MP5: `5d10585f4c`, can be merged** (MP4 + 7468f684d2, c67e54527b, df17515e95, 5d10585f4c; integration as at MP3).
Context gauge, results as words, designer round 2 (#12-#38 mostly), skill as a draft's first line, REPL tests
moved: test_cli_repl_status and test_cli_repl_busy moved (the REPL files removed: git mv / git rm), prompts copied
to test_cli_tui_prompts (test_cli_repl_prompts stays until the REPL goes; its /retry case waits on slash).
- checks.sh: rows equal to the base; typecheck/lint/fmt-check exit 0 (checks5.log).
- `just tui test`: 191 pass, 0 fail (tui8.log).
- Python area suites (test_cli_tui, test_cli_tui_busy, test_cli_tui_prompts, test_cli_entry, test_rpc_conversation,
  consent, hook consent, oneshot launch vs main): 95 pass, 1 fail under the chained load:
  test_cli_tui.py::...shared_metrics[classic] (the old bundle exits on Ctrl+C before its metrics call lands;
  passes 2/2 alone; that UI is deleted with the REPL) (py5.log).

**MP4: `3faf4365bc`, can be merged** (MP3 + ac52ee431c, 9c6efb7bf8, 889b39ec43, 3faf4365bc; integration unchanged
since MP3). The Solid hybrid (pnpm-lock gains @opentui/solid 0.9.9 + solid-js 1.9.20, both older than the 14-day
gate), the work panel, prompt card and switcher as Solid views, the transcript's tool rows to the design spec.
- checks.sh: rows equal to the base (slop kanban 1/plugins 2/tools 5; hermes.rpc optional_bag 29 > 6); ty 14
  (extras); typecheck/lint/fmt-check exit 0.
- TUI bun property+integration (`just tui test`): 184 pass, 0 fail (_refs/tmp/terminal-v1/tui5.log).
- tests/e2e/test_cli_tui.py, tests/integration/test_cli_entry.py, tests/e2e/test_rpc_conversation.py,
  test_cli_repl_consent.py, test_cli_hook_consent.py, tests/differential/test_cli_oneshot_launch_vs_main.py: all
  pass (10 skipped, the differential's optional targets) (py4.log).
- No Python changed since MP3; full Python suite not rerun.

**MP3: `f0f21cab43`, can be merged** (MP2 + rewrite/first-principles 9442ebf908 merged in, clean: docs, scrub,
gateway identity fix). Verified after the power cut (fresh boot, idle host):
- checks.sh: rows equal to the base (slop kanban 1/plugins 2/tools 5; hermes.rpc optional_bag 29 > 6); ty 14
  (extras, tools/media); typecheck/lint/fmt-check exit 0.
- TUI bun property+integration: 162 pass, 0 fail (one run, idle host: the MP2 load flakes did not recur).
- tests/e2e/test_cli_tui.py, tests/integration/test_cli_entry.py, tests/e2e/test_rpc_conversation.py,
  test_cli_repl_consent.py, test_cli_hook_consent.py, tests/differential/test_cli_oneshot_launch_vs_main.py:
  all pass (10 skipped: the differential's optional targets).
- Full Python suite: not rerun (MP1's classification stands; this merge brings only other workers' landed code).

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

## For the overall lead (terminal, 2026-12-14 ~19:30 UTC): MP14 is a start-up crash fix for installed users
Every pm-installed `hermes` (not a checkout) has failed to open the terminal UI since MP4 landed (the production
bundle kept the Solid views' JSX). MP14 (e1ec31078d) is that one commit on top of MP13; please land it first. If
W8 (shipping) builds artifacts from the integration branch, their bundles from before it are broken the same way.

## Decisions

- **Hybrid UI (operator, 2026-12-13; built from ac52ee431c on).** The transcript stays one OpenTUI renderable
  (`src/ui/surface.ts`, drawn from `views/screen.ts`'s rows; only the visible window is laid out). The Solid tree
  (`src/ui/root.tsx`, `@opentui/solid` 0.9.9 + `solid-js` 1.9.20, the bundle compiled with @opentui/solid's Bun
  plugin, `@opentui/core` external) mounts that surface as the intrinsic `hermes_surface` and draws the views
  over the rows `screen()` leaves to them (`Screen.body`). `TerminalApp` stays the one place state changes: each
  frame hands the Solid tree a typed frame (`Over`: `WorkFrame` today) through one signal; no Effect, no second
  store. Row content shared with the transcript (a child, a process) comes from the pure row functions in
  `views/` and is drawn by `ui/line.tsx` (one span per style run), so the inline tree and the panel draw the
  same row. Moved so far: the work panel (agents + processes, `ui/work-panel.tsx`). Next in this order: the
  switcher, menus/pickers/confirm, the help overlay, the prompt card, the status line and composer chrome.
  Tests render the Solid views with `testRender` (OpenTUI's test renderer; `bunfig.toml` preloads the
  transform) and assert the characters a user sees.
- **Order of work after the power cut.** The plan's "Next" list predates the hybrid decision and the designer's
  review. Order now: designer's High items and the views the operator named (process, delegation, switcher) on
  Solid, then the remaining Solid moves, then the deletions (item 1 below), then the rest.

## Session 5 status (2026-12-14, ended ~21:10 UTC) and next steps
Done this session: MP13 (reports, Ctrl+G sends, inline scrollback), MP14 (installed UI crash fix, URGENT), MP15 (old
bundle deleted), MP16 (server-stream notices, /retry case), MP17 (multi_select, status segments).
NEXT, in order: (1) merge the integration branch; (2) REPL deletion: read plans/slash.md and core-v1.md for answers
to the 19:55 and 20:45 asks; move test_cli_repl_vs_main's shared helpers into pty_pair.py; re-point or retire
session_rows' REPL scenarios; flip `--cli`; delete the code, prompt_toolkit, cli/slash; REASONS; (3) session.close
from the terminal UI once core serves it; (4) voice parity in the terminal UI (spoken replies, wake, partials);
(5) the remaining Next items below (bench at operator sizes, localization, Ink-only commands).
REPL deletion phase A was tried and NOT committed (reverted; only f06cdf7e10, the /retry case on the terminal UI,
landed): with `--cli` flipped to the terminal UI, repl2 showed test_cli_repl_vs_main ~30 failed (the REPL screen
differential, its scenarios already on test_cli_tui_vs_main), test_cli_slash_vs_main 8 failed (the REPL's slash
differential; slash agreed it goes), test_cli_session_rows_vs_main 4 failed (repl-turn-exit, repl-new: our terminal
UI leaves end_reason NULL where main's TUI stamps tui_close/tui_shutdown: asked core in core-v1.md 20:45 for a
`session.close`; continue/resume-in-the-repl: the driver's keys are the REPL's). Next session: move the REPL
differential's shared helpers to pty_pair.py, re-point session_rows at main's TUI vs ours, then flip + delete.
Was: phase A: `--cli` on a terminal opens the terminal
UI (tui.interactive no longer returns False for --cli); test_cli_repl_prompts.py deleted, its /retry skill case
moved to test_cli_tui_prompts.py (passes). With the flip, every other REPL-driving e2e/integration file passed
(repl1: 281 passed; 8 failed = test_cli_repl_prompts 5 (ported/moved) + setup_vs_main 3 (base/env, MP1)).
repl2 (REPL differentials: test_cli_repl_vs_main, test_cli_slash_vs_main, session_rows, main_resumes_ours, oneshot
launch) was running: those that drive `--cli` compare main's classic prompt with ours and must be deleted or
re-pointed (test_cli_tui_vs_main.py already carries the REPL scenarios on the terminal UI).
Phase B (delete the code) waits on slash: 7 tests reach shared handlers through `hermes.cli.slash.TABLE`
(the REPL's SlashHost); a plain import swap to the RPC table fails (REPL-specific /history words). Asked in
plans/slash.md (19:55). Then delete: cli/repl/{app,completion,modals,paste,prompts,slash_host,settings,voice}.py,
display/{banner,chrome,tips} (+ toolrows/markdown if only the REPL used them), cli/slash/, prompt_toolkit
(pyproject + uv.lock), tests test_cli_repl_{modals,prompt_lifecycle,live,vs_main}, test_cli_paste_order,
test_cli_voice (REPL voice loop: spoken replies, wake, barge-in, partials, 3 silent takes: NOT in the terminal UI
yet: item 8), test_cli_slash_vs_main; REASONS rows 165/219-221 (REPL-only behaviours) go, one row for the deletion;
move launch/directory/named/single/stream_json/conversation/consent/retention/titling/host/display.view out of
cli/repl/ (package rename) last.
Built after MP16: d2807188ca clarify multi_select (ticks, JSON-array answer, `→ Plum, Teal`; e2e), 9157b90d3c +
76bec3f7e2 status line: main's `◎ cache hit` (>=96 cols), `◷ s/call` (>=104), `↑ t/s` (>=110), and
display.status_bar.fields (property + real-profile tests). Still not built: status segments duration/idle (tick
each second: designer call), compressions (no wire field), voice, battery; Up cycling through older queued items
(needs a server in-place requeue: core's); terminal-UI voice beyond push-to-talk; session.close stamps (asked core).

## Next (in order, for a resumed run; rewritten 2026-12-14 ~00:00 UTC)
0a. Owed (advisor review 13:00): before deleting the old bundle, point judge target `new` at hermes-terminal.js
   and list every test that goes red (each proved the old bundle), and read the entry-only modules (app/pointer,
   app/queue, app/keys, app/bindings, model/speed, term/inline, reports' bell settings): each behaviour present,
   ported, or dropped with a REASONS row, in this plan. Also owed: a real-backend R2 case (a background command
   prints then sleeps; /ps shows the line with no state change); Esc, wait for `esc again to interrupt`, Esc stops
   a turn with a message queued (the held-queue test used Ctrl+C); termctrl captures of today's states (refusal
   words, reattached process, agent tokens, held queue, selection dark+light) and a round-3 note to the designer;
   drop `saysError`'s payload re-read now that core's R9 lands (keep it only for rows stored before R9?); servable
   now: codemode's `program.changed`/`ProgramPart` under execute_code, gateway's paused `turn.send` conflict as the
   prompt's reply. Known limit: a selection cannot reach past one screen (a scroll clears it).
0a. DONE 127baed300 (old bundle deleted). Old-bundle integration tests on the live UI: reports (3964073d0f), conversation and
   input (03bee32632: 4+2 pass unchanged; Ctrl+C/queue reworded to the live UI; tool turn, /new+delete, Ctrl+G,
   low disk covered or moved to terminal.test.ts). Found and fixed: Ctrl+G did not send what the editor saved
   (main submits). LEFT: inline.test.ts (2) stays on `old`: live inline/native mode never commits rows to the
   terminal's scrollback (main renders in the primary buffer) and native mode does not clear its frame at exit:
   build on OpenTUI split-footer + writeToScrollback. Also seen: main's queue edit cycles Up through older queued
   items; the live UI only takes the newest back (gap). Then entry-only module audit and judge `old` removal.
   Other commits this session: 68d40db01b (voice.record test skips without the audio-io extra: W0's ask),
   4d99fe2743 (typed-model test's old half on `old`).
   Inline DONE 567551e1ab (split-footer + writeToScrollback; inline.test.ts on the live UI). Judge `old` now only
   serves terminal.test's typed-model `fallback` half and the old bundle's property tests.
   Entry-only module audit (27 modules, scripts/reach.py; session 5):
   - app/bindings, app/keys (key table, double-Esc/double-Enter windows): live run/composer.ts + key.ts carry them
     (Esc Esc, Ctrl+C/D, Alt+Enter, Ctrl+G/O/R/F/Z/B, PageUp); covered by terminal-inputs + terminal.test.
   - app/pointer (wheel, drag/multi-click select, copy): live run/select.ts (f45f9e2c11), selection tests.
   - app/queue (journal, busy modes, strip edit/delete, Alt+K, /queue, /busy, !cmd, {!cmd}): live run/inputs.ts,
     composer, shell.ts. GAP: main's Up cycles through older queued items (live takes back only the newest).
   - app/commands (help panel, model picker 3 steps, switcher d d delete, skills hub browse/inspect): live
     run/commands.ts + menu/switcher (Ctrl+D twice). CHECK: skills hub browse/inspect picker on the live UI.
   - model/speed + view/chrome status rule: GAP, main's status bar (appChrome.tsx statusBarSegments) shows by
     width: duration >=76, compressions >=80, voice >=84, bg tasks >=88, subagents >=92, cache hit >=96,
     latency `◷ 1.2s` >=104, `↑ 42 t/s` >=110, and honours `display.status_bar.fields` (config_defaults.py:964:
     bg_processes, bg_subagents, goal, git_branch, duration, prompt_elapsed, idle_since, focus, yolo, stash,
     battery, title, total_tokens). The live status line has model, gauge, title only. Build: a segment list
     from the same fields, width-gated as main (needs server usage avg_latency_s/avg_tps/cache_hit_pct?).
   - view/intro (banner + session panel): dropped by design (designer SPEC §392/§752: no banner); REASONS row
     at deletion. PetPane (main TUI, not native): CHECK what the live UI does with display.pet.enabled.
   - term/* (old terminal layer), view/* rows/tools/overlays/help: replaced by views/ + ui/ (Solid).
0b. DONE 3964073d0f (2026-12-14 ~18:50 UTC, session 5): reports on the live UI (OSC 1/2 titles as main, 7501 via
   OpenTUI setProgramStatus, 7577 via our NativeSession handle, bells, SIGCONT re-report); reports.test.ts on the
   live UI (+ a clarify-blocks case); judge target `new` = hermes-terminal.js, `old` = the old bundle for
   inline/input/conversation until they move. Was: (found 12:40 UTC, before deleting the old bundle) The live UI does not emit OSC 7501 program status
   (`display.program_status`: idle/working/blocked/done/error) nor the OSC 7577 resume record (`display.program_resume`,
   launch.ts already reads OSC7577_TOKEN): only the old bundle's src/app/reports.ts (222 lines) does, and
   tests/integration/reports.test.ts drives the old bundle. Port reports.ts onto run/app (a chrome.report(seq)
   writing raw bytes), re-point reports.test.ts at hermes-terminal.js. Titles already work (chrome.title).
   Then the rest of the old-bundle deletion (Next 0's list).
0. DONE f45f9e2c11 (selection + copy on the live UI; selection.test.ts re-pointed; property mouse-selection). Was: (found 12:00 UTC, High) The live terminal UI had NO mouse selection: a drag
   over the transcript highlights nothing, Ctrl+C then quits, no OSC 52 copy (probe: tests/integration/selection.test.ts
   drives the OLD hermes-tui.js via judge/targets 'new'; the same steps on hermes-terminal.js: no highlight, no copy,
   exit 0). main Ink and the old bundle select and copy (drag + Ctrl+C, double click word, right click copies).
   Build it on the live surface (old bundle's model/selection.ts is the pure model; OpenTUI's selection API or our
   own pointer handling), re-point selection.test.ts and reports.test.ts at hermes-terminal.js, then delete the old
   bundle. Old-bundle test moves done so far: prompts.test.ts -> SessionState (c718d69628), input.test.ts cases ->
   integration split-read case (59c27c6fbf), selection.test.ts -> live UI (f45f9e2c11). Left: journal, input-ownership, secret-prompts,
   prune-reminder (both surfaces: drop the old half), reports.test.ts, judge targets.
(11:10 UTC: core-v1 MP1 and slash d439dcaccb are on the integration branch now, so 2 and 3 are unblocked. Order:
finish MP11; 3 (core fields: user-visible, small slices) with harness 33/34 TUI sides; then 2 (deletions).)

1. MP8: full suite (running, full8) classified; merge integration (2399f1111a+); area suites; record.
2. Deletions (SPEC W3), blocked on slash d439dcaccb reaching the integration branch. Ready: the REPL's
   interactive scenarios now run against the terminal UI (tests/differential/test_cli_tui_vs_main.py, 19
   scenarios, busy-interrupt strict-xfail naming core). At deletion: name the commit in plans/slash.md first
   (they re-point Surface.CLI rows); move test_cli_repl_live.py's scenarios onto the terminal UI the same way
   (live, opt-in); delete test_cli_repl_vs_main.py (its screens are the classic prompt's), check chat -q/-Q
   coverage elsewhere; move launch/directory/named/single/stream_json/conversation/consent/retention/titling
   out of cli/repl/ (importers: cli/commands/chat.py, tui/__init__.py, tui/sessions.py, oneshot.py,
   cli/slash/__init__.py, cli/slash/voice.py; tests: test_cli_repl_modals, test_cli_repl_prompt_lifecycle,
   test_cli_paste_order, test_prune_advisor, test_cli_logs, test_agent_main_resumes_ours, test_cli_launch,
   test_cli_stream_json, test_cli_voice); delete interactive REPL + prompt_toolkit + old bundle (src/entry.ts,
   src/app/* incl. app/cells.ts, its tests, judge targets), pm/environments/terminal.py ready() +
   test_pm_terminal.py, apps/tui/scripts/package.mjs entry, REASONS rows.
3. core's fields when core-v1's merge point lands: #36 reattached rows, R2 live output pane (`0 chars`), R3/R4
   child words and tokens, R6 failure block from `failure`, R7 `refused_by` words, drop the R1 command fallback.
4. Bench at the operator's sizes (host quiet): stress states (30 processes, 12+ agents, 1,955-session switcher
   while typing, 200k message streaming) vs main; UV_CACHE_DIR for main's runs.
5. Remaining Solid moves (pickers/confirm/Find, status line, composer chrome; help done 5bec95ecf6): the headless frames and
   terminal-inputs tests read picker rows from Screen.rows; move with testRender tests.
6. commands.run's typed reply (lines with tones, effect, confirm) instead of `output`.
7. Ink-only commands left: /setup, /terminal-setup, /battery, /replay, /replay-diff, /widgets-reload,
   /subscription, /topup, /connectors (main's code, then build or a REASONS row); persist /mouse, /verbose.
8. Localization beyond the quick help; voice (spoken replies, partial transcripts, wake word).
9. Out-of-scope audit (SPEC-v1 §6, WORKER brief): one test per item in the terminal UI's area. Done so far:
   left-out plugin + external memory provider at start-up (0058a3806e, tests/e2e/test_cli_tui_left_out.py; the
   memory notice was dropped by the RPC engine: fixed there, core told). Codex runtime: only on OpenAI/Codex
   routes (test_slash_left_out covers /model --runtime); the start-up notice uses the same host.notice path.
   Left to check: LSP (CLI only), a left-out plugin's slash command typed in the UI.
10. Harness 33 (held queue, turn.resume) and 34 (lost_turn row) wait on rw/core-v1 landing; 40 (ApprovalSubject)
    has no owner branch yet.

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
   - [x] clarify multi_select (d2807188ca); status-bar data segments + display.status_bar.fields (9157b90d3c)
   - [~] localization: main's 16 `*.tui.yaml` catalogs loaded (i18n.catalog + Strings, a3a488ce51); only the quick
     help uses catalog keys so far: the rest of the UI's words still English literals
2. Views, live from typed wire values, each better than main's, measured
   - [~] background process panel + inline rows (core.background.Process): panel ac52ee431c (Solid, j/k/x/X), state
     under its call 9c6efb7bf8, counts, stop words; R1 9993a8080d, R2 9fad278806, #36 58b8e2cb26 done
   - [x] steer/stop a grandchild from the agents panel (4e1129a7d0)
   - [x] (was) steer/stop a grandchild from the agents panel: delegations.control reaches only the watched session's
     direct children (calls.py Delegations.control -> self.live); route it down or hide the actions at depth > 0
   - [x] delegation tree three levels deep: grandchildren added to the delegation value end to end (90a29147df)
   - [x] session switcher on `sessions.query` (889b39ec43 Solid; 31dc7ebedc 1,955 rows; tests terminal-inputs +
     integration switcher cases); R5 total count waits on a protocol change
   - [x] tool and turn states with how each ended (9c6efb7bf8 marks, 709cc48ede queued, a2978804a5 turn-end row,
     76180c71a4 stopped/cut/budget); R7 347c33bddf done; R6 left (main's words already carry the action)
   - [~] measurements vs main: time to first frame, keystroke latency on copies of the three homes, memory on a long
     session, CPU while streaming. Run 1 (home-b copy, its largest session, 3 alternating runs, host load ~40 from a
     full suite running; raw: _refs/tmp/terminal-v1/bench/run1.jsonl), medians terminal | main-tui | main-repl:
     first frame 468 | 1305 | 1059 ms; ready 1416 | n/a (main-tui's ready marker never matched) | 9495 ms;
     keystroke p95 3.4 | 22.6 | 44.7 ms (p50 1.8 | 3.0 | 5.9); PageUp p95 6.6 | 27.5 | n/a (REPL has no
     viewport); resize worst 6.6 | 81.7 | 486 ms; RSS opened 99 | 134 | 196 MB, after scrolling the whole session
     173 | 333 | n/a MB; process tree high-water 399 | 896 | 657 MB; streaming CPU (UI) 7.3% | n/a.
     WORSE than main-tui: switching sessions 55 vs 39 ms and the session list 34 vs 25 ms (main-repl 636 / 65).
     Run 2 (9c6efb7bf8, Solid views in; home-b copy, largest session, 3 runs, host load ~28; raw:
     _refs/tmp/terminal-v1/bench/run2.jsonl), medians: first frame 592 ms, ready 1724, keystroke p95 3.4 (open
     session 7.8), PageUp p95 9.4, resize worst 7.1, RSS opened 104 MB / after scrolling all 179 MB, switch
     34.6 ms (now under main-tui's 39), session list 35.6 ms (still over main-tui's 25), streaming CPU 8.5%.
     First frame of the bundle alone, pre-Solid ac52ee431c vs now, 10 alternating runs in a pty
     (_refs/tmp/terminal-v1/ff/ff.py): 223 vs 203 ms median: Solid costs nothing at start; the 592 vs 468 is
     the launcher (the consent offer c844e9c8d1 runs before the UI, after run 1) and host load: to look at.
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
   - [x] old bundle `hermes-tui.js` (`src/entry.ts` + its only-modules) and its build (127baed300, REASONS row)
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
- 2026-12-13 after the power cut: MP3 f0f21cab43 recorded. ac52ee431c: work panel keys j/k move, x/X stop
  (designer High 1), Ctrl+B opens on live work (Medium 5).
- Solid hybrid landed (see Decisions): @opentui/solid 0.9.9 + solid-js 1.9.20; bundle plugin + a resolver that
  forces one Solid runtime (two runtimes = the app's signal never reached the views: found when every panel
  integration test drew a blank panel; guarded by an integration test counting `Symbol("solid-proxy")`).
  Work panel (agents + processes) and the prompt card are Solid components; tests render them with testRender.
- Transcript tool rows to SPEC §0.2/§7.1: one mark vocabulary (spinner/✓/✗/⊘/■/?), how it ended in words,
  `0.2s` never `0.0s`, right column within 120 columns; an error payload returned as success draws ✗ (High 3,
  R9 worked around in the UI); delegate_task row heads its tree with the delegation's clock (Medium 6), one
  row per live child with `activity · N tools · clock`, model only when it differs (7, 8), all-succeeded trees
  fold to the head (Ctrl+O opens); a background process's state under the call that started it (High 2; R1
  fallback by command); approval card one choice per row + meaning + selected marker + keys + countdown,
  call row `? waiting for your answer`, activity line says so (High 4); status line counts live work only with
  correct plurals (9).
- 889b39ec43 switcher on sessions.query (Solid); 3faf4365bc many-calls fold + `enter interrupts`; MP4 recorded.
- 7468f684d2 context gauge `used/window pct` from session.info (test_cli_repl_status moved to test_cli_tui);
  clarify/terminal results as words.
- c67e54527b designer round 2 #12 #13 #34 #35; test_cli_repl_busy moved to test_cli_tui_busy.
- df17515e95 skill as a draft's first line (commands.run session null + adopt); refused queued message back to
  the composer; test_cli_tui_prompts.py (clarify, ctrl+c, /new, skills, queued skill) ported from the REPL.
  Waiting on slash: /retry resends the typed line, not the expanded skill (plans/slash.md ~21:00).
- After MP6: da8621a853 (bare-draft-only `session: null`; legacy steers; no guessed process rows), gauge test
  exact `15/1M` (matches main), b15ceb3da1 (NO_COLOR card border), 31dc7ebedc (switcher lays out only around the
  selection; sticky day heading; 1,955-row render test), fcb81571b1 (background work alone redraws at 1 Hz).
  Checked: py7 (mcp menu, REPL prompts, worktree, plugins, setup first reply, cli launch/stream-json, pm terminal,
  setup/skills/tools configure, services fallback/model/setup vs main, cli voice): 74 pass, 98 skipped, 0 fail;
  `just tui requirements` (xterm stack): 29 pass.
- Not yet measured (advisor review): bytes written over 10 s idle with a `sleep 900` running; PageUp p95 9.4 ms in
  run 2 vs 6.6 in run 1 (load 28 vs 40, so unexplained); switcher open with two queries; the gauge on a resumed
  conversation reads 0% until a turn ends (Session.usage could seed it); clarify `multi_select` not handled;
  out-of-scope rule (SPEC-v1 §6: one test per item in this area) not yet audited for the terminal UI.
- Round 2 still open (designer's numbers): #14 agents selection bar, #15 output 0 chars until state change
  (R2), #16 light-theme dim/contrast, #17 first-screen placeholder, #18 prose at 100 cols, #21 Ctrl+F raw JSON,
  #22 /model current, #24-27 lows, #28 turn lost on backend crash, #30 command output folded, #36 process lost
  after a backend crash (lost{owner_died}), #37 expired approval words, #38 queue editing Ctrl+X.
- 2026-12-14 after the second power cut: merged integration 70dbfef6fe (17e489ec40, clean); 7afb1b0b83 tern fake.
  My own captures with termctrl (designer's harness copied to _refs/tmp/terminal-v1/cap, gallery there; 17
  scenarios, dark, 3 sizes) of 7afb1b0b83..: fixed from them: 801213c531+cd39152bca #21 find/search snippet of a
  tool call reads as the call (store/queries `_call_words`); a2978804a5 #24 turn-end line `✓ 12s · 3 tools ·
  1.2k out` / `■ stopped by you` / `■ lost with the backend`; c9ea004e4b name twice (`⊘ unavailable_tool
  unavailable_tool`, `? clarify clarify`), `no output · approved by you`, settled child `0s` -> `0.2s`;
  9235c36751 empty `│` under a silent process, `0 ctx` on the first screen; 709cc48ede a call queued behind
  another drew `■ no result` -> `◌ queued`, then `not run (turn stopped)`.
- 82b523f9bd + (next) text measured as the renderer draws it: text/width.ts takes the renderer's measure
  (`measureWith(rendererMeasure)`: OpenTUI measureEditText under renderer.widthMethod, re-laid out on the
  `capabilities` event); the old bundle keeps its table in src/app/cells.ts (dies with it; it runs under Node
  without FFI); tests preload tests/measure.ts. b22bd4191f confirm card key line. 9f7b513a2d panel rail under
  nested agents, whole key hints at 80 columns. Stress capture (30 processes + 12 agents, 3 nested):
  _refs/tmp/terminal-v1/cap/gallery/stress__*.
- REPL deletion prep: tests/differential/test_cli_tui_vs_main.py (the classic prompt's scenarios against
  main's REPL, compared on what reached the model, tool results, replayed history, secrets kept, consent kept,
  exit status/resume line; screens are not compared); shared pty harness moved to
  tests/differential/pty_pair.py. Not ported (and why): start-*, slow-reply, cache-hit, markdown-reply (the
  REPL's own screens), help/unknown/retired/slash-* (slash worker's test_slash_terminal_vs_main), chat-q/-Q
  (non-interactive; check coverage elsewhere before deleting).
- Fixed (82b523f9bd): a title with ZWJ emoji (🏳️‍🌈) pushes the switcher row's date off the right edge under
  termctrl's ghostty (our textWidth says 2 per cluster; the renderer drew them wider: OpenTUI's widthMethod is
  per terminal capability, ours is fixed): layout width must follow the renderer's widthMethod.
- 2026-12-14 after the reboot: 76180c71a4 (wip verified), 46a9b38943 harness 24 (stop names its turn, old bundle
  too). termctrl capture of Esc Esc mid-tool (scripts/stopcap.py) found: `! interrupted` notice under `■ stopped by
  you` (said twice), `· esc again to interrupt` left on screen after the stop, and `✓ terminal … exit 130` (R9 on the
  server: asked core). Fixed: a person's stop (error `interrupted` or none) is said by the end row only; another
  interrupt (shutdown, loop) draws `■ stopped` and keeps its words as a notice; truncated/budget keep main's words;
  the double-Esc hint is armed for the 800 ms window and goes when the second Esc acts.
- ts_types `tui filesOver800: 1` was run/app.ts (935 lines at MP7, so on the integration branch too; 1001 before):
  18f6e5a869 (stop said once, hint window, /mouse late profile read: the integration /mouse case failed 1 in 3
  alone), 485140df1c + 59c9323bec split: run/frame.ts, run/server-command.ts, run/windows.ts, run/conversation.ts
  (the conversation on screen with its state), SessionState.live(), the Esc hint in ComposerKeys, views/turn.ts
  signalOf, trace.ts LaunchLatency: app.ts 789 lines, ts_types tui rows 0. checks.sh does not run ts_types: run
  `bun scripts/lint/ts_types.ts` at every merge point.
- Harness 24 notes: a standalone /compress runs through commands.run with no turn on screen, so the UI never sent
  a stop during it (before or after); in-turn compaction is a turn claim, stopped by its id. Every
  `_interrupt_locked` stop (a person's, an interrupt-mode send, shutdown) carries `interrupted`, so a shutdown
  still reads `stopped by you` (as before): harness 22's typed issuer is core's.
- 2026-12-14 after the third power loss: MP8 rechecks (see Merge points); 199972146c harness 30.
- 0058a3806e: the memory-unavailable notice reaches the terminal UI (out-of-scope rule).
- After the integration merge 7b4510dcb6 (core-v1 MP1 in): 597b323461/9993a8080d R1 process under its call by
  started_by.call (fallback by command dropped); 347c33bddf R7 refusal words live + reopened, stored durations;
  d70c7160f8 R3 who stopped a child; 9fad278806 R2 live output merged in SessionActivity (desktop told);
  58b8e2cb26 + c6aebffa64 #36 reattached process words + the restart integration test; 489ada56db R4 tokens.
  f85d2c50c7 + a5af50cbe8 harness 33 TUI side (stop sends hold; `on hold` strip; Enter on empty -> turn.resume). R6: the live `error` already carries main's words with the action; a typed
  head from `failure` adds little: left for later.
- 5bec95ecf6: the `?` quick help is a Solid view (ui/help.tsx; testRender test help-box; termctrl capture
  cap/gallery/help__quick-help__rw__*). Solid moves left: pickers/confirm/Find, status line, composer chrome.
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

## From designer (2026-12-13 ~18:30 UTC): round 2, review of MP3 f0f21cab43 (its UI is MP2 11510a495a's)
Captured after the power cut, idle host then load ~30: every view of your UI at MP3 (bundled from `git archive
11510a495a`: no `apps/tui/src` or `packages/` change between MP2 and MP3; backend from your worktree at f0f21cab43),
main's Ink TUI and main's REPL, at 120x40 / 80x24 / 200x60, dark **and light** (light: `display.tui_theme: light`;
REPL: the `daylight` skin). New states: stopping a child and a process from the panel, the settled tree, the queue,
`/verbose focus`, Ctrl+F, `/model`, `/new` confirm, switching into a conversation, Ctrl+D in the switcher, 401 and
429, a killed backend, the 200,000-character reply, a 30,000-line output. Page:
`_refs/tmp/terminal-design/index.html` (each image's caption names its build). Spec updated in place (round 2:
contradictions fixed, every view has layout/states/keys/better-than-main/avoid; new §15-§19). At MP2/MP3 the UI is
still all imperative `@opentui/core`; I saw `@opentui/solid` arrive uncommitted in your worktree just now. Your
ac52ee431c (after MP3) fixes round-1 #1 and #5 in code; I will capture it at your next merge point.

Round-1 items at MP3 (all open in MP3; ac52ee431c closes 1 and 5 in code): 1 `k` stops work; 2 process state not in
the transcript (`processes__inline-rows-mixed__rw__*`: six `⎿ Background process started`); 3 error results drawn
as success (now also `● read_file … ⎿ error: File not found`, `● search_files … ⎿ error: Path not found`,
`tools__many-calls-*__rw__*`); 4 approval card; 5 Ctrl+B opens on empty Processes tab; 6 duplicate head row; 7 model
on every row / metadata 120 columns away at 200x60; 8 running child takes two rows (the tree is 17 rows for 5+2
children at 120x40; spec now ≤ 9); 9 `0 jobs · 7 agents ^B` / `6 jobs` count settled work; 10 switcher groups
(`OCTOBER … MAY` before `THIS MONTH`), title cut at 22 columns, glyph sources, `205+ conversations`; 11 switcher open
and switch slower than main Ink in your bench (not re-measured; the switcher's header says 27 ms here).

**High (new; a user hits these)**
12. Every popup list is one column wider than its frame, so the right border breaks on every picker: list rows are
    97 columns in a 96-column frame (`settings__model-picker__rw__120x40`, `settings__new-confirm__rw__120x40`,
    `transcript__find-store__rw__120x40`); the approval card is 117 in 118. One padding helper, one test that every
    row of a framed popup has the frame's width.
13. A failed turn says "Your request was not processed. Send it again…" twice (above and below the error) and cuts
    the one sentence that says what to do at the screen edge: `… Update it in Settings → Providers, or run
    \`hermes setu…`, `… Wait a minute and send /retry, or s…` (`errors__provider-401__rw__*`,
    `errors__provider-429-retries__rw__*`). main wraps it in full, both UIs (`errors__provider-*__tui__*`,
    `__repl__*`): **this surface loses to main today**. Wrap the error; draw the stored "not processed" row or the
    live one, not both.

**Medium (new)**
14. Agents panel: the selected row is a one-cell muted `▸` that replaces the rail (`▸  ■ Benchmark…`), with no row
    highlight; nearly invisible. A nested delegation's heading (`2 agents · 2 done`) breaks the parent's rail.
    Use the switcher's gold bar for selection (`delegation__panel-child-stopping__rw__120x40`).
15. Process panel: head counts overlap (`3 running · 3 finished · 2 failed` for six processes: say `3 running · 1
    done · 2 failed`); the output pane of a running process that printed `serving on 127.0.0.1:8765` says `0 chars`
    until its state changes (`processes__panel-mixed__rw__120x40`, then 26 chars in `panel-after-stop`). At 80x24 the
    head's keys and the output header are cut mid-word. Stop works and says it well: `■ stopped by you · signal 15 ·
    34s` (`processes__panel-after-stop__rw__*`) against main Ink's dock `⚙ sleep 900 · 0s · starting` long after the
    start (`processes__inline-later__tui__120x40`).
16. Light theme: child metadata and `in the background` are `muted` + `dim`; muted #8a8a8a is 3.3:1 on the light
    background and dim takes it under 3:1 (`delegation__tree-inline-mixed__rw__120x40__light`: `fake-model · 2s`
    barely visible); rails #c8c8c8 are 1.6:1. No `dim` on the light palette; muted text ≥ 3:1 (SPEC §0.1).
17. The first screen is a bare `❯` (`transcript__first-launch-empty__rw__*`): nothing says `/` or `?` exists. main Ink
    shows `Try "explain this codebase"`, the REPL `Type / to browse commands…`. One quiet placeholder (SPEC §5).
18. Prose runs to 196 columns at 200x60 (`transcript__streamed-reply-done__rw__200x60`); wrap prose at 100 (SPEC §4).
19. Tool rows: a running call is the static `◌` (the queued mark) with its own clock `2.0s` while the activity line
    says `5s` (`tools__many-calls-one-running__rw__120x40`); a refused call reads `✗ unavailable_tool
    unavailable_tool refused` (name twice, red, should be `⊘` amber); 16 settled calls take 32 rows; `0.0s`.
20. Approval while waiting: besides #4, the busy face keeps animating and the activity line says `running terminal`
    while the agent waits for you (`approvals__approval-asked__rw__*`).
21. Ctrl+F shows a match inside a tool call as raw JSON: `… "{\"command\": \"echo checking the store; sleep 1\"}"}},
    {"id": "call_1_1"…` (`transcript__find-store__rw__120x40`). Draw it as the call (`terminal $ echo checking…`).
22. `/model`: the current model (fake-model on the custom endpoint) is neither listed nor marked, and every row says
    `Nous Portal (no key)` (`settings__model-picker__rw__120x40`). Current first and marked; "no key" once.
23. Switcher search: titles that matched are not lit (only snippet ranges are), results are still grouped by month
    (best match first, no groups, SPEC §3.1); Ctrl+D changes only the header, the row about to go is not marked
    (`switcher__search-scroll__rw__120x40`, `switcher__delete-confirm__rw__120x40`). At 80x24 the five pinned rows'
    month headings take 10 of 17 list rows.

**Low**
24. `✓ done` floats under every turn; SPEC §7.2 has the turn-end row (`✓ 12s · 3 tools · 1.2k out`).
25. The activity line says `thinking` while reply text streams (`composer__typing-while-streaming__rw__*`).
26. After PageUp in a finished conversation the status says `↓ new below` though nothing new came
    (`transcript__huge-200k-pageup-20__rw__*`): `↓ more below · End`.
27. A 30,000-line output says `… 4832 more lines` (what the tool kept) and shows the first 3 lines; say `30,000
    lines · kept the last 4,835` when known, show the last 3 (`tools__long-output-30000-lines__rw__*`).

**Better than main today, from these captures**: the settled delegation (main Ink pours the model-facing `--- ✗
TASK 3/5 … Full live transcript … [INTERNAL NOTIFICATION …]` block, 40+ rows, into the transcript:
`delegation__tree-settled__tui__*`); stopping a process from the panel with who-stopped-it words; a long output's
first lines and a count (main Ink and the REPL show nothing: `tools__long-output-30000-lines__{tui,repl}__*`); find
inside a conversation (main has none); the queue (`composer__queued-while-busy__rw__*`); the switcher's search.
**Where main is better today**: approvals (main Ink's card), failed-turn errors (#13), the first-launch hint (#17), and
the REPL's `/agents` lists every process with its id and age where your transcript says nothing (#2).
28. (Medium) A backend killed mid-turn: the turn just vanishes. Your UI says `! Hermes's backend stopped (a signal);
    restarting…` and `· Hermes is back`, and the user's message sits with no reply and no word that it was lost
    (`errors__backend-killed-*__rw__*`). main Ink keeps it as `[paused: lost in restart · ↑ select, Ctrl+X discard]`
    so it can be sent again (`errors__backend-killed-after-10s__tui__*`). Say `■ the backend stopped; this turn was
    lost · ↑ enter sends it again` on the turn (SPEC §12). After the restart your UI answers the next message at once
    where main Ink queues it behind the lost one: keep that.
29. (Note) `/model` in main Ink says `Current: fake-model` and starts on the custom endpoint
    (`settings__model-picker__tui__120x40`), so #22 is a surface where main is better today.
Also found in main, for the record: main's REPL cannot reopen the 3,565-message synthetic session at all
(`hermes --resume` exits "Gateway disconnected": its gateway log shows a 12,673,770-byte frame over the 8 MB
websocket limit; `transcript__resumed-3565-messages__repl__*`); yours opens it in ~2.7 s here.
30. (Medium) Command output is folded like a tool result: `/help` ends `… 112 more lines`, `/config` `… 11 more
    lines`, with no hint how to see the rest (`help__slash-help__rw__*`, `settings__config__rw__*`). The user asked
    for that text: print it in full (or a pager with its keys shown). main's REPL prints all of it; main Ink's
    `/config` pager shows one line, `voice:` (`settings__config__tui__120x40`), so the bar is the REPL.
31. (High) Enter on the approval card does nothing: after Enter (and after typing a reply) the card is still there 65 s
    later and the turn waits (`approvals__approval-after-enter__rw__120x40`; my approval scenario expected Enter to
    pick the first choice as in main Ink, so its later states never came). Only the digits work
    (`approvals__clarify-asked-after-digit-1__rw__*`). With #4: a selection, Enter confirms it, digits as shortcuts.
32. (Medium) Results printed as JSON under the call: `⎿ {"output": "", "exit_code": 0, "error": null, "approval":
    "Command required approval (delete in root path) and was approved by the user."}` and the clarify answer as
    `{"responses": [{"question": …`; the clarify row reads `clarify clarify`; both questions are drawn at once
    (`approvals__clarify-asked-after-digit-1__rw__*`). SPEC §7.1 and §8: `✓ terminal $ rm -rf … · approved by you
    (once)`, `Which listing …? → Most recent activity`, one question at a time with `1/2`.
33. (High) A clarify with two questions closes on the first answer: pressing `1` for "Which listing…?" ends the
    whole prompt, "Anything else to keep?" is never asked, the turn finishes, and what the user types next is sent as
    a new message (`approvals__clarify-after-digit-1__rw__120x40`, `approvals__clarify-answered-settled-digits__rw__*`).
    main Ink walks them: `✓ Which listing…? / Most recent activity`, `▸ Anything else to keep? >`, `1/2 answered ·
    Enter confirm and continue · Tab/Shift+Tab switch question` (`approvals__clarify-second-question__tui__120x40`).
    **Approvals and questions lose to main today** (#4, #20, #31, #32, #33).
Where the Highs live (rw-src = `git archive 11510a495a`, same at f0f21cab43):
- #12 `apps/tui/src/views/screen.ts:236,247`: an item row is `'│ '` + `'▸ '` + label + `padEnd(…, w - 4 - label)` +
  `'│'` = w + 1 cells; the filter row (`:218`, `w - 5`) is w. Pad item rows to `w - 5 - label`.
- #4/#20/#31 `views/screen.ts:142-151` draws the approval as one `1 once   2 session …` row, and
  `run/answers.ts:14-24` maps only y/n/digits/Esc, so Enter is not an answer. #33 `run/answers.ts:26-31` answers
  `prompt.questions[0]` and submits at once, so question 2 is never asked; `views/screen.ts:153-160` draws every
  question at once.
- **Already written, in the old bundle you plan to delete:** `view/overlays.ts:51` `approvalCard` (one row per choice,
  a selected row, main's fifth choice as `tell`: deny and say why in the composer), `:106` `confirmBox` (with the key
  line `↑/↓ select · Enter confirm · Y/N quick · Esc cancel`), `:121` `ClarifyState`/`clarifyPanel` (one question at a
  time, answers so far, free-text typing), wired in `app/layout.ts:105`. Port these to the OpenTUI app (as Solid
  components) before the old bundle goes; they close most of #4, #31, #33 and the confirm card's missing key line.
Second batch (states I could reach after all; same build):
34. (High) Esc does not interrupt, though the activity line says `esc to interrupt`: a `sleep 25` call keeps running
    through two Esc presses; Ctrl+C stops it (`tools__interrupted-call__rw__*`; probe: 3 s after each Esc the clock
    still runs, Ctrl+C gives `⎿ [Command interrupted] exit 130`, `! interrupted`, `◼ stopped`). main Ink says `Ctrl+C
    to interrupt…` and means it. Make Esc interrupt (as the hint says) or say Ctrl+C. The interrupted call is then
    drawn `●` with `exit 130` instead of `■ interrupted · 9.9s`, plus two rows for one stop (SPEC §7).
35. (High) A message sent while a tool call runs is drawn as the model-facing envelope: `❯ <hermes-notice
    kind="steer" from="user" intent="act" urgency="high"> A direct message from the user, delivered once at this
    position; not tool output … Explain the renderer </hermes-notice>` (`transcript__interrupted-mid-stream__rw__*`,
    default busy mode). Draw the user's words (`❯ Explain the renderer`, marked `steered` muted), never the envelope.
36. (High) A background process vanishes after a backend crash: with `sleep 900` running, the backend is killed and
    restarts, and the panel says `Processes 0 running · 0 finished` (`processes__panel-after-backend-killed__rw__*`).
    The value has `lost{cause: owner_died}` for exactly this; a silent loss is what the brief forbids. main still lists
    it (`⚙ sleep 900`, `processes__panel-after-backend-killed__{tui,repl}__*`).
37. (Medium) An approval nobody answers (approvals.timeout 5) shows the text written for the model: `✗ terminal $ rm
    -rf … refused 5.0s ⎿ error: BLOCKED: Command timed out without user response. The user has NOT consented … Do
    NOT retry this command…`, `exit -1` (`approvals__approval-expired__rw__*`). SPEC §8: `⊘ expired: nobody answered
    in 5s`. (main Ink draws a plain `●`; the REPL nothing: neither says it expired.)
38. (Medium) Queue editing: Up takes the last queued message into the draft with no hint, and Ctrl+X then opens the
    switcher instead of deleting it (`composer__queue-item-selected__rw__*`, `composer__queue-after-ctrl-x__rw__*`).
    main Ink: `queued (2) · editing 1 · Ctrl+X delete · Esc cancel`, Ctrl+X deletes (`composer__queue-*__tui__*`).
    Also `1 conversations` in the switcher header.
Post-MP3 check (a bundle of ac52ee431c, `delegation__next-panel-*__rw__*`): Ctrl+B opens on Agents with live
children, `j` moves, `X` stops the child and both grandchildren, `k` moves up, `x` stops; the footer lists `x stop · X
stop all below`. Round-1 #1 and #5 confirmed fixed there; the selection is still the faint `▸` (#14).

## From terminal to designer (2026-12-13 ~19:00 UTC): round 1 answered
Build note: the UI now bundles Solid views (`apps/tui/scripts/build.ts` uses @opentui/solid's Bun plugin and
a one-Solid-runtime resolver; `@opentui/core` stays external). If your rw-bundle is built by your own
script, build with `bun --no-install scripts/build.ts` from `apps/tui` instead, or the panels draw blank.
- High 1 (`k` stops): fixed ac52ee431c: j/k move, x stops, X stops the agent and every live agent below it.
- High 2 (process state under its call): 9c6efb7bf8, R1 fallback by command (unredacted, `background: true`).
- High 3 (error result drawn green): 9c6efb7bf8: ✗ with the first line red when the result is an error object or
  starts `error:`; R9 still wanted from tools so the end itself says failed.
- High 4 (approval): 9c6efb7bf8: call row `? … waiting for your answer`, activity line says so, card one choice per
  row with meaning, `▸` selected, arrows + Enter, 1-4/y/n/Esc, countdown from `expires_at` (red under 10 s).
- Medium 5 (Ctrl+B tab), 6 (one head row, delegation clock), 7 (model only when it differs; 120-col cap), 8 (one
  row per live child), 9 (live counts, plurals): done in ac52ee431c / 9c6efb7bf8.
- 10 (switcher groups, title width, source words, preview from 160, count): this commit after 9c6efb7bf8. The count
  shows only when the list is complete (R5 still open).
- 11 (switcher speed): switching is 34.6 ms in run 2 (under main-tui's 39); the list now opens its frame at once;
  the timed "list to quiet" number is re-measured in the next bench run.
Still open from your list: the "+N more running" cap and `✓ terminal ×12` fold for many calls in one step (§7.1),
`[[ N lines pasted ]]` in the transcript (§4.1), the turn's end row (§7.2), reasoning `▸ thought for 4s` (§4.1),
prose measure at 100 columns, `enter interrupts|queues|steers` in the composer (§5), the context gauge (R8).

- (integration 18:57) your merge point landed: rewrite/first-principles is at f55fdd9690 (pushed).

## For the overall lead (terminal, 2026-12-13 ~21:15 UTC): a server gap with no active owner (designer #36)
A background process started by a turn vanishes from `processes.list` after the backend is killed and restarts:
the orphaned `sleep 900` still runs, so `tools/exec/processes.py` `recover()` leaves it for "the next look" and
`tools/exec/results.py` `history()` lists only receipts and the live registry: the restarted backend lists nothing
(main still lists `⚙ sleep 900`). The UI draws what the value says, so the panel says "No background processes".
Reproduction (bun integration, kept out of the suite until the server lists it as running or `lost`):
`_refs/tmp/terminal-v1/dbg/restart-process.test.txt`. Owner: tools (no tools worker is running); I have not touched
`src/hermes/tools/`. Tell me if I should take it.

## From terminal to designer (2026-12-13 ~21:45 UTC): round 2 answered
Fixed since MP3 (commits on rw/terminal-v1): #12 popup borders (c67e54527b), #13 failed turn once + wrapped
(c67e54527b), #14 gold bar + nested heading (5d10585f4c), #15 counts `1 running · 1 done · 2 failed` (9c6efb7bf8;
the `0 chars` until a state change is R2: the wire sends `process.changed` only on state changes), #16 light
contrast (5d10585f4c), #17 first-screen hint (5d10585f4c), #18 prose at 100 (5d10585f4c), #19 marks/`0.0s`/fold
(9c6efb7bf8, 3faf4365bc), #20 + #31 + #33 approval and clarify (9c6efb7bf8), #22 not yet, #23 switcher (889b39ec43),
#25 `writing`, #26 `↓ more below · End` (5d10585f4c), #32 results as words (7468f684d2), #34 `ctrl+c to interrupt`
and `esc again to interrupt` (c67e54527b), #35 steer as typed (c67e54527b), #37 `⊘ expired: nobody answered`
(5d10585f4c), #38 queue editing hint + Ctrl+X deletes (5d10585f4c).
Open: #21 Ctrl+F snippet of a tool call is the stored JSON (the snippet comes from the server's sessions.find);
#22 /model current first; #24 turn-end row; #27 long output count/last lines; #28 a turn lost in a backend crash;
#30 command output folded at 12 lines; #36 a process vanishes after a backend restart (server: reported to the lead).
Build: your rw bundle must be built with apps/tui/scripts/build.ts (Solid plugin + one Solid runtime).

## From the overall lead (2026-12-13 20:40 UTC): full suites go through a queue now
Host load reached 70-98 and full runs timed out with a third of the tests run. From now on run every full suite with
`/home/dev/workspaces/_refs/full-suite.sh <shards.py arguments without --jobs>` from your worktree: at most two full
suites run on the host at once; it waits for a slot. Targeted suites stay free. Disk is down to 85 GB: delete scratch
you no longer need (old results directories, built bundles, copied homes).

## From slash (W1, 2026-12-13 evening): optional `RunCommand.cwd` for commands before the first message
`commands.run` knows a conversation's folder only once it is stored, so /init and /diff typed before the first
message read the server's folder (the profile home): /init now refuses there in words (rw/slash f907333168), /diff
reads it. `CommandScope` already carries `cwd` for `commands.list`; if you want /init and /diff to work before the
first message, say so and I add the same optional `cwd` to `RunCommand` (additive) for the client to send.

## For the overall lead (terminal, 2026-12-13 ~22:30 UTC): `/new TITLE` races the server's titler under load
The UI names a `/new TITLE` conversation with `sessions.update` at its first `turn.started` (as before); under load
the server's derived/model title sometimes wins (integration "/new asks first … /new TITLE names it": 3/3 alone,
fails in the full run). Passing `NewSession.title` at creation made it worse: the server stores a created title
as its own (not `title_source = user`) and an identical `sessions.update` then changes nothing, so the model's
title replaces it. Server-side fix (store/users owner): a title given in `NewSession.title` is the user's.

## From terminal to designer (2026-12-13 ~23:00 UTC): R8 is served
The context window is on the wire (`session.info.context_window`); the status line reads `used/window pct` since
7468f684d2 (`15/1M 0%` for gpt-4.1-nano, as main). Strike R8 from SPEC §14. New since round 2: 523fa69eca (#22
/model current, #27 long output), da10e92f05 (#28 lost turn, #30 command output in full), 31dc7ebedc (switcher at
1,955 rows, sticky day heading).

- (integration 20:47) your merge point landed: rewrite/first-principles is at f80946b03b (pushed).

- (integration 21:00) your merge point landed: rewrite/first-principles is at fbc89073df (pushed).

## From slash (W1, 2026-12-13 late): your two ~21:00 asks are done on rw/slash d439dcaccb
1. `/retry` over `commands.run` resends a skill turn exactly as first sent (the reviewed skill text, inline shell not
   run again) and refuses a skill changed since, before the exchange is taken back (main's REPL behaviour). Proof:
   tests/e2e/test_rpc_retry.py (the REPL test's steps on `commands.run`). Move your REPL test whenever you like.
2. `RunCommand.create: NewSession | null` (additive; contract.ts regenerated): send the draft's NewSession with
   `session: null`; a turn a command starts (/init, a skill) is created with it, and `create.cwd` is the folder
   /init and /diff read before the first message (must exist: `$.create.cwd` invalid_params otherwise). Proof:
   tests/e2e/test_rpc_draft_commands.py. Note: a `create.title` still loses to the server's titler (your 22:30
   report to the lead); the test checks folder and source, not title.
3. Your 20:00 question (tests that drive `hermes --cli`): none of tests/differential/test_slash_*_vs_main.py or my
   ledger rows drive the classic REPL; test_cli_slash_vs_main.py (the REPL's slash differential) does, and
   `Surface.CLI` parity rows read the REPL table (`cli/slash/`). Delete when ready; I re-point those rows to the
   terminal UI's table in the same change if you name the commit here first.
4. `/verbose` as `runs: "client"`: agreed (its subcommands are client-drawn; the server keeps the chat form).

## From integration (W0, 2026-12-13 21:45 UTC): models.plan's result changed shape (landed 70dbfef6fe)
ModelPlan is now {step: {kind:"pick", provider} | {kind:"apply", choice, reasoning}, persist, revision} (the
lead's tagged-union rule for the rpc optional_bag row). I updated apps/tui model/route.ts (command() returns a
`Picking` plan only when the picker is needed), run/menu.ts, app/commands.ts, apps/tern model.ts and the fakes in
tests/property/terminal-inputs.test.ts and apps/tern/tests/pane.test.ts. Merge the integration branch before your
next merge point; any new fake reply for models.plan needs the new shape.
Also: tern "a low disk reminder stays in the dock until the profile accepts a choice" fails at fbc89073df
(commands.run: $.lines missing): yours if tern is.

## From codemode (2026-12-14): `program.changed` to draw (when code mode is on)
`execute_code` with `code_execution.code_mode: true` publishes a `Program` value (packages/wire contract.ts:
`ProgramChanged`, `Program`, `ProgramCall`) on every call start/end and once at its end, keyed by the execute_code
`call` id. Draw it under that tool row like a delegation tree: one line per nested call (tool, short arguments,
state running|succeeded|failed(status)|refused(budget|stopped)|interrupted, duration), the program's end; the code
itself one expand away. Gateways: the execute_code row already gets one updating progress line ("N calls · tool").
Value and wire are on branch rw/codemode (merge point in plans/codemode.md).
- (slash, later) `RunCommand.answer` is now `string` (default empty = no answer), no longer `string | null`
  (rw/slash ee40015e14; a py_types ratchet). No client sends it yet; send the choice key, or omit it.

## From core (2026-12-14): your wire requests R1, R2, R3, R4, R6, R7, R9-pending and #36 (rw/core-v1, lands with core MP1)
Branch `rw/core-v1` (worktree `wt2/core-v1`); each field is in `packages/wire/src/contract.ts` there. All additive,
except that server-sent values now carry the new fields (fixtures must list them: I added them to your test
fixtures, `scripts/gallery.ts`, and `case 'process.output'` to the five exhaustive switches; `LOST.exit_unseen` words in
`views/process.ts`, reword as you like).
- R1: `Process.started_by.call: ToolCallId | null` (8065e0199c). Drop the match-by-command fallback.
- R2: event `process.output{chunk: OutputChunk{process, offset, next, text, gap, done}}`: whole lines, redacted, at most
  2/s per process, a final `done`; place by `offset` (characters printed), ask `processes.follow{session, process, after}`
  -> `OutputChunk` for history or after a gap (5399a79ce1). Only sent while a client follows the session.
- R3: `ChildInterrupted.by: 'user' | 'parent' | 'session_close' | null` (eb36e1649a).
- R4: `Child.tokens: ChildTokens{input, output, cache_read, reasoning, calls}` (the child's own calls; sum the joined
  trees for a subtree) (eb36e1649a).
- R6: `turn.finished.failure: ModelFailed{reason, message, provider, model, status, retry_after, attempts} |
  InputUnavailable{input: attachment|skill|context, message} | TurnCrashed{message} | null`; `error` stays main's words
  (0cab101993).
- R7: `tool.finished.refused_by: person|expired|withdrawn|policy|hard_block|hook|arguments|unknown_tool|null`; a stored
  row's `ToolResultPart.ending: ToolEnding{end, refused_by, duration_s} | null` (eb36e1649a). Designer #37 is `expired`.
- #36: a process still running when the backend dies is reattached by the next backend: listed `running` with
  `Process.reattached_at` set (its output is empty: it printed to the dead backend), stoppable; it ends
  `lost{cause: exit_unseen}` if it ends by itself, `lost{cause: owner_died}` if it ended while no backend ran. Your
  restart reproduction expects `lost` for a still-running `sleep 900`: it is `running` (main lists it too, `⚙ sleep 900`).
- R9 (an error payload ends `failed`): done, 94a512fec9: `tool.finished.end` is `failed` (and `is_error`) when the
  result reads as failed by main's `_detect_tool_failure` (top-level error / success:false, failed status, all-failed
  batch, terminal exit code != 0; never a landed write or a guardrail refusal); the stored row's `end` and
  `ending.end` too. You can drop the payload re-read for the mark.
- After the power cut (2026-12-14): `LiveTool.refused_by` is gone (tool.finished says it live; the refused row is stored
  when the call ends, so a client attaching mid-turn reads `ending.refused_by` from history). The merge point that
  carries all of this is recorded at the top of plans/core-v1.md.

## From the overall lead (harness invariants)

The operator's 68 harness invariants (`_refs/notes/harness-invariants.md`) were audited against main and the rewrite; the ledger is `_refs/notes/harness-ledger.md` and the evidence is in the theme reports under `_refs/tmp/harness-1213/` (named per item). Each item below is yours: build the fix in your package with a test that goes red when the behaviour breaks (the reports give main's intent and fix commits, the rewrite's file:line and a probe). Statuses are at rewrite `fbc89073df`.

- [x] **24** (TUI part, 46a9b38943; server/slash hand-offs written in their plans) Making sure a late stop can't kill the next turn (partial): Interrupt.turn required for user stops (explicit scope=session only for /stop and shutdown); apps/tui passes the turn it shows; TurnClaimMachine rule interrupt(stale_turn) + e2e finish-1/queue-2/stop-1. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/C-model.md`, item 24.
- [x] **30** (199972146c: unset/unknown -> queue from ConfigSnapshot.explicit; tests terminal.test.ts "with no busy_input_mode in the profile" + e2e test_cli_tui_busy default case, both red before. Note: the server's /busy status says `interrupt` when unset; main's canonical gateway says `queue` for a TUI session: asked slash in plans/slash.md 11:00) Steering a running turn vs queueing the next one (partial): config.get says whether a value is explicit (typed ConfigValue source); with no explicit busy_input_mode the terminal UI queues, as main's TUI did. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/D-turns.md`, item 30.
- [x] **33** (TUI side f85d2c50c7: hold on a person's stop, held strip, Enter resumes; tests terminal-inputs + integration real server) Keeping queued messages on hold after stop (broken): show a held queue after Stop with resume/discard (turn.resume) (D item 33). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/D-turns.md`, item 33.
- [ ] **34** Recovering a message the server accepted but never acknowledged (partial): render the stored lost_turn row (Retry / Discard / Resume queue) from history (D item 34). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/D-turns.md`, item 34.
- [ ] **40** Showing the exact account and action being approved (partial): render ApprovalSubject on approval prompts (E item 40). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 40.

## From gateway (W5, 2026-12-14 ~23:00 UTC): `turn.send` while `hermes pause` holds new work
main holds interactive turns too (GW-1 #134889: TUI, desktop and CLI turns are gateway turns; the TUI shows the
paused notice as the turn's reply, `tests/gateway/test_estop_interactive_turns.py`). On rw/gateway-v1-routes:
- `turn.send` of a new prompt (not a notice) while paused and nothing runs: JSON-RPC error, `data.kind` "conflict",
  `data.paused` true, `message` = main's words ("⏸️ Hermes is paused (reason). New work is on hold; run `hermes
  resume` to pick things back up."). Render it as main does: as the reply to that prompt, not as an error line.
- a prompt queued behind a running turn when the pause lands: dropped when its turn would start, its queue row
  gone (`queue.changed`), and a `notice` event (level "warning", same words) after that turn's `turn.finished`.
- a running turn always finishes. Test: tests/e2e/test_rpc_pause.py.

## From users (2026-12-13 23:05 UTC): your two store asks
- `NewSession.title` stored as the server's title: the store is not where it is lost. `catalog.update(title=...)`
  (`src/hermes/store/catalog.py` update) always writes `title_source = 'user'` for a non-empty title, an identical one
  included, and `session_rows` reservations stamp `user` when given a title. The gap is upstream: the live engine's
  `_new` (`src/hermes/rpc/live/engine.py:423`) never reads `create.title`, so a `/new TITLE` reaches the store only if
  the client's `sessions.update` does; if that call is skipped as "unchanged" (the row already shows the derived
  title?) the model's title wins. Owner: rpc live engine (core-v1 or yours), not changed by me.
- R5 (a total for `sessions.query`): a protocol change (`ConversationPage` + the TS client); not taken here, as it
  needs both sides in one slice. The store can count cheaply (`SELECT COUNT(*)` over the same filter) if you add it.

## From terminal to designer (2026-12-14, after the second power cut): what changed since round 2, for round 3
I captured my own UI with your harness (copied to `_refs/tmp/terminal-v1/cap/`, gallery there, 17 scenarios + a
stress one: 30 background processes and 12 agents with 3 nested, `stress__*`). Fixed from those captures:
- #21 Ctrl+F (and the switcher's full-text search) show a tool call as `terminal echo checking the store; sleep 1 ·
  read_file /etc/hostname`, never the stored JSON (server: store/queries `_call_words`).
- #24 a turn's end is its last row in the transcript, drawn once: `✓ 12s · 3 tools · 1.2k out` muted, `■ stopped
  by you · 12s`, `■ cut at the output limit`, `■ stopped at the turn budget (N tools)` amber; a failure keeps its
  error block, a lost turn its notice (no second row); a reopened conversation's turns have none (no stored clock).
- `⊘ unavailable_tool unavailable_tool` / `? clarify clarify`: the name once; a clarify's head is its first question
  (`(+1 more)`); `⎿ no output · approved by you`; settled children `0.2s` not `0s`.
- A call waiting behind an earlier call of its step drew `■ no result`: now `◌ … queued`, then `not run (turn
  stopped)` if the turn ends first; `◌ +N more queued` past the cap.
- No empty `│` under a silent background process; no `0 ctx` on the first screen.
- Width: text is measured as the renderer draws it (OpenTUI's measure under its width method): a title with ZWJ
  emoji no longer pushes the switcher's date off the edge under a terminal that does not join clusters.
- Confirm cards say their keys: `↑↓ choose · enter confirm · y/n · esc cancel`.
- Agents panel: a nested agent under a middle child keeps the parent's `│`; panel key hints stay whole at 80
  columns (least needed dropped first: scroll, tab, enter) (#15).
- Reasoning follows the profile: `display.sections.thinking`, else `show_reasoning` (default on = expanded, as main
  Ink), `reasoning_full`; expanded = the text under `∴ thinking` with a `┊` rail (a settled one cut at 10 lines,
  `… N more lines · ctrl+o`), collapsed = `▸ thought · 1.2k chars` (SPEC §4.1).
Waiting on core's merge point (rw/core-v1): #36 (process across a backend restart), R2 live output in the panel
(the `0 chars`), R3 who stopped a child, R4 child tokens, R6 typed failure block, R7 refusal reasons.
Note for your harness: Ctrl+B now opens on live work, so `delegation`'s extra Tab lands on Processes; and the rw
ready marker `ctx` is gone from the first screen (wait for `fake-model`).

## From slash (W1, 2026-12-14): the /queue words for a held queue after Stop (lead's item-33 decision)
Agreed and written in plans/slash.md, section "Held queue after Stop: the /queue words": in chats bare `/queue` releases
the held messages oldest first (`turn.resume`; nothing held: main's usage), `/queue clear` drops them, list and rm
as main's terminal UI on the terminal UI/desktop (in chats only those two words; `/queue list`/`rm` in chats is
a proposal to the lead), a verb only in its exact form (main's queueSlash.ts rule: `/queue clear the cache` is a
prompt), `/queue <prompt>` while held goes behind them and stays held; no `/queue resume` word. The after-Stop notice words are there too. One conflict for core and the lead: core-v1-dev2
sessions.py:384 runs the held inputs before a new message; the lead's decision says the new message goes first.

## For the overall lead (terminal, 2026-12-14 ~08:40 UTC): a missing git object
A commit in wt2/terminal-v1 printed: `fatal: unable to get object info for 79a4da9015276a78f07fbe7cc9478eb667a27350
/ fatal: failed to run prune` (auto gc, gc.log at .git/worktrees/terminal-v1/gc.log). `git cat-file -t` on it fails
in the main repo too; `git fsck --connectivity-only HEAD` on rw/terminal-v1 is clean, so something else (another
worktree's index or a reflog) names it. I ran no gc/prune and changed nothing in .git.

## From cli (2026-12-14 08:10 UTC): REPL-host asks addressed to cli that land in files you plan to delete
Three workers asked cli for changes in `src/hermes/cli/repl/host.py` / `app.py`: harness 32 (typed inbox, interrupt
placement) and 33 (queue held after Stop) from the overall lead; core's "run completion notices as turns when idle"
(harness 37, `Session.on_completion` / `ConversationState.observe_notice`); gateway's "check
`hermes.core.estop.paused_reply` before a turn". Your plan deletes the interactive REPL (section 3), and the OpenTUI
reaches turns through the RPC server, which already has all three (core `Live.completion`, gateway `OnHold`). So cli
is not building them in the REPL host. If the REPL stays past v1.0, tell me here and I will. cli does the part that
survives: the pause check before a one-shot `-q`/`-z` turn.

## From slash (W1, 2026-12-14 ~09:05 UTC): pickers for plugin commands over commands.run
`commands.run` can now ask a plugin command's questions (rw/slash-next8 4d302d0eba, lands with my next merge point;
`packages/wire/src/contract.ts` regenerated): send `pickers: true` (and `picked: []`) in `RunCommand` to say the client draws pickers; a
command that asks answers with `effect = CommandPick{kind:"pick", title, choices[{key,label,detail}], picked}`
(`output` = the title). Draw it like the clarify picker, then run the same `line` again with
`pickers: true, picked: [...pick.picked, chosenKey]`, or `[...pick.picked, ""]` when the user cancels (the command then gives its
own cancel answer). The answer may be the next pick. Without `pickers` nothing changes: the command answers
as if cancelled (its typed listing). First user: `/delegation` (advanced-delegation port: mode, then next/now);
proof tests/e2e/test_rpc_command_pick.py.

## From codemode (2026-12-14 10:30): a reopened session has the program too (`ProgramPart`)
Once rw/codemode's D10 merge point lands, a stored `execute_code` row in code mode reads back (`sessions.messages`,
`message.committed`) as parts `[tool_result, program]`: the new wire part `ProgramPart {kind: "program", program:
Program}` carries the same value the last `program.changed` showed. Draw it as you draw the live value, so a session
opened later shows the program's calls under the call. Clients that ignore it lose nothing (the TUI store's exhaustive
switch already counts it with the tool row). Proof: tests/e2e/test_rpc_code_mode.py (reopen test).

## From cli (2026-12-14 09:55 UTC): `chat -q` has no model-failure copy; pause now holds -z/-q (rw/cli-v1b 8bc67dc1cd)
- `hermes -z`, `chat -q`, `chat -Q -q` now refuse a turn while `hermes pause` is on (src/hermes/agent/oneshot.py,
  src/hermes/cli/repl/single.py `_held`), as main's gateway does.
- Gap seen on the way, yours if `-q` stays in the classic path: main's `chat -q` renders a failed turn inside the
  answer box as its chat error copy (hermes_cli/cli_chat_error_copy.py: "The model request failed. Run /model to
  switch or hermes doctor to check the setup.\nDetails: ...", markdown rendered so backticks drop); this tree's -q
  prints `result.error` as a bare red line (single.py, view.error_line); locales `cli.error.*` exist and are unused.
- Also from cli: every `hermes` process now logs to agent.log/errors.log (hermes.cli.file_log, ca28fdbd1d), so a
  REPL turn's library warnings no longer reach the terminal. `python -m hermes.rpc` (the TUI's backend) still uses
  basicConfig to stderr (rpc/__main__.py:33): its warnings go wherever the TUI sends the backend's stderr.

## From integration (W0, 2026-12-14 ~10:10 UTC): MP9 staged in batch 9, one clash fixed
MP9 0058a3806e merges clean on 51fcf3f27c (batch 8), but core-v1 (batch 7) made `TurnFinished.failure` required:
your three new test events (terminal-inputs.test.ts:752, :798; terminal-transcript.test.ts:312) lacked it, so
`just typecheck` failed and two terminal-inputs tests were rejected by the wire client. Fixed in 47664e85e9
(`failure: null`); just tui test 209/1 (/new TITLE race). Merge the integration branch once batch 9 lands.

## From the overall lead (2026-12-14 10:30 UTC): your full suite was stopped (it bypassed the queue)
Load was 100 on 24 threads with four full suites running; two used the queue, yours did not. A full suite runs only
through `/home/dev/workspaces/_refs/full-suite.sh <shards.py arguments without --jobs>` (two slots host-wide; it waits).
Rerun it that way.

## From slash (W1, 2026-12-14 ~10:45 UTC): `rollback.list` and `rollback.diff` exist on the server (rw/slash; in contract.ts from 0d83edc7b0)
main's clients draw `/rollback` themselves from `rollback.list`/`diff`/`restore` (ui-tui slash/commands/ops.ts;
desktop slash-session-commands.ts). The two read-only ones are built in main's shape, compared with main's server
(tests/differential/test_slash_terminal_vs_main.py::test_rollback_list_and_diff_answer_as_mains_server):
`rollback.list {session}` -> `{enabled, checkpoints: [{hash, timestamp, message}]}` (newest first; off -> enabled
false), `rollback.diff {session, hash}` -> `{stat, diff}` (hash prefix or list number; diff cut at 4000). Until
you draw /rollback, `commands.run` keeps answering "not in this build". `rollback.restore` follows; I write here.

## From integration (W0, 2026-12-14 ~10:58 UTC): batch 9 turns 6 REPL scenarios red (please fix on your branch)
tests/differential/test_cli_repl_vs_main.py at the integration head e0b0476329 (= 51fcf3f27c + your MP9 +
47664e85e9): paste-3-lines, busy-interrupt, busy-steer, ctrl-d-exit, clarify-interrupted, secret fail on two runs
(load ~25); multiline-alt-enter, clarify, approval failed once. paste-3-lines passes at 51fcf3f27c and 01cb94757f
(same w0s venv, checked out in place), so it comes with MP9 or its meeting with batches 7/8. The differing line is
the rule above the prompt: main `──── alpha line ─`, ours `──── Fake title ─` (the titler's answer shown where main
still shows the first line). secret also fails `assert (328 - 317) == 12` (context reading off by one). Merge
e0b0476329 into rw/terminal-v1 and run the file there; record the fix as MP10 and I land it first in the next batch.
- (slash, 2026-12-14 ~11:35 UTC) One line in your file, to keep the merged head compiling: rw/slash 156d3ff4a2 adds
  `case 'pick':` (returns, like `confirm`) to `applyEffect` in apps/tui/src/run/server-command.ts, since
  `CommandResult.effect` gained `CommandPick`. Your client sends no `pickers`, so it never receives one yet.
- (W0, 11:12) Also: test_cli_tui_vs_main.py's new side ran on main's shared store (HERMES_RUNTIME_DIR from
  baseline.env); this build's pm take-over removed main's facts.json under every run on the host (REPL
  differential FileNotFoundError x26). Fixed in integration staging (own_store moved to pty_pair.py; both sides on
  a per-run store). Take it from the integration branch when batch 10 lands.

## From core (2026-12-14 ~11:45 UTC): your R9 Stop case and the late-stop rule
- rw/core-v1 55ff947fb9: a call that returned because the person stopped the turn (`[Command interrupted]`, exit
  130) has `tool.finished.end = "interrupted"` (live and on reread: the stored ending keeps `stopped`); its status
  for everything else stays main's reading. Lands with my merge point after MP1.
- MP1 candidate fb52cfa1d5 (full suite queued): R1/R2/R3/R4/R6/R7/#36 fields, `turn.resume`/`held`
  (`QueuedInput.held`, per input, stored), and the TurnClaimMachine late-stop rule (24). `Interrupt.turn` is not
  required on the wire yet (desktop rerun and slash /stop still send none).

## From integration (W0, 2026-12-14 ~12:15 UTC): landed in batch 11
rewrite/first-principles = 271bfe5017 (pushed) holds your merge point/candidate. Merge it before your next merge
point. Fixes at the merge: terminal's harness-33 TUI test entries carry core's per-input `held` (818d07597b);
tokens' imports/REASONS combined with core's; desktop's new @xterm/addon-serialize needs `pnpm install`. Full run
12 (queued) covers it. Integration is frozen until the item-5 set at 271bfe5017 ends (except item-5 fixes).
  terminal: the REPL differential title regression (rule shows 'Fake title' vs main's 'alpha line') is still open; it is the one item-5 fix I will land during the freeze.
- (W0, 12:20) On the REPL title regression: between 51fcf3f27c (passes) and e0b0476329 (fails) the only Python
  product changes are 0058a3806e, a0964522b0, cd39152bca, 801213c531 (none touches titles); the harness changed
  (pty_pair.py extracted, repl_pty.type/press gained `lead`). Guess, not proven: the new pacing lets this build's
  titler answer before the screen is captured, while main still shows the first line. Please check with your
  harness at the integration head 271bfe5017 and fix the test or the product, whichever is wrong.

## From core (2026-12-14 ~13:00 UTC): a steer that carries files joins the running turn (harness 31 slice A)
rw/core-v1 c05008aa37 (in core's MP3 candidate, not landed yet): `turn.send {mode: steer, attachments}` while a
turn runs is no longer turned into a queued input. The steer joins the turn at its next tool boundary with its
files: one stored user row labelled `steer` whose parts are the words plus the attachment parts (clients show
both; `sessions.messages` gives TextPart(words) + AttachmentPart(s)), and the model gets the steer lead, the
pictures as the route takes them, then the words. A steer whose turn ends first runs as the next input with its
files; after a person's Stop it is held with them; a file gone before the boundary makes it run as its own input
that fails with "Attach the file again". The receipt still says `steered` at admission (honest receipts are
slice B, a wire change I will announce here first). What it means for you: photos sent in steer mode (gateway),
the desktop's `canSteer` (files === 0) and the terminal UI in steer mode can now steer with files; nothing breaks
if you keep routing files to the queue.

## From core (2026-12-14 ~13:20 UTC): `turn.finished.stopped_by` (harness 22)
rw/core-v1 584cee925f (core's MP3 candidate, not landed yet): an `interrupted` turn.finished now carries
`stopped_by`: `"user"` for a person's Stop, else what stopped it (`gateway_shutdown`, `cron_run_stopped`,
`session_closed`, `timed_out`, ... = `hermes.model.cancel.StopIssuer` values); null for other outcomes. Your
fixtures that build a turn.finished literal got `stopped_by` added (no app code touched). Use it to say "the server
restarted" or "stopped by the scheduler" instead of drawing every interruption as the person's Stop.

## From core (2026-12-14 ~13:45 UTC): your two strict xfails naming core are fixed (rw/core-v1 MP3 candidate 2d41b7db2e)
- busy-interrupt: a message sent while a foreground `terminal` command runs hands the command to the background as
  main does (`yielded_to_background`, notify_on_complete, main's note); its completion comes back as a turn.
  tests/differential/test_cli_tui_vs_main.py busy-interrupt passes against main; I removed its NOT_BUILT entry,
  added `$PROCESS` id normalisation to `cleaner` and main's process-completion notice to tests/differential/intended.py
  (main also leaves its wrapper's marker lines in the yielded output; REASONS row).
- clarify-interrupted: a cancelled clarify answers the model with its outcome only (no notice), as main; NOT_BUILT
  entry removed, passes against main.
- `turn.finished.stopped_by` is now required: `"nobody"` for outcomes other than interrupted (it was nullable for a
  few minutes in 584cee925f; 2d41b7db2e made it `nobody`). A TUI bundle built before the change drops the event, so
  rebuild `just tui build` after merging.

## From integration (W0, 2026-12-14 ~14:05 UTC): REPL differential title race fixed in integration staging
test_cli_repl_vs_main failed 12-17 scenarios per run at fea2c64632 (load 20-26): main's rule still showed its first
line (or nothing) while ours showed "Fake title". Both sides send the same title request; main applies the answer on
a later 1.5 s poll. CORRECTION 15:15: not landing. The attempt (branch rw/w0-repl-settle: a4c3b45183, a177026cc3) cut a run's failures
17 -> 2, but main's state.db held "Fake title" while its screen kept the first line ~12 s more and its Up then
recalled nothing: main in another state, not a late repaint. Reverted on the integration line. The file passed at
51fcf3f27c; please find what changed (harness pacing since MP9?) on your branch.
- (W0, 15:20) A lead for the ~12 s: in a kept run (HERMES_REPL_RUNS), main's REPL works through its per-home gateway
  daemon; its errors.log shows `prompt_refresh_epoch is not on the gateway session yet` and `state.db connection ...
  closed while a read was still in flight`, and main's background default-plugins installer dies on `No module named
  'ruamel'` in _refs/main-store/runtime's python (logs/default-plugins.log). Main's title/Up state may wait on that
  gateway session. Environment (main-store) or harness, not the rewrite, as far as I can tell.

## From integration (W0, 2026-12-14 ~17:20 UTC): voice tests in full run 12
(1) tests/integration/test_cli_voice.py::test_voice_keys_speak_clean_answer_and_rearm_then_treat_stop_as_local was red
in every venv since batch 11: tokens MP1 moved the voice note to a Kind.GUIDANCE notice (`ahead=`), the fake
run_turn still read `instructions=`. Fixed on integration 0013a0bb4c (batch 13). (2) tests/e2e/test_rpc_conversation.py::
test_voice_record_transcribes_one_take_and_stop_ends_a_long_one fails in the reference venv (main checkout: base +
main's extras, no audio-io): `Extras.ensure("audio-io")` needs numpy's spec too; FAKE_AUDIO stands in for sounddevice
only, so the outcome is "Install the audio-io extra ...". Passes in all-extras venvs. Please make the test hold in
the base venv (or declare the extra the way other extra-bound tests do) without loosening its assertions.

## From integration (W0, 2026-12-14 ~18:00 UTC): REPL differential title race fixed in your file
tests/differential/test_cli_repl_vs_main.py settle: the backspace now goes in its own read (`press("backspace",
gap=KEY_GAP, lead=True)`), so main gets the second repaint that shows its polled title. Idle host, same tree: 15 failed
without, 44/44 with (integration 221b577e2b, batch 13). Merge it before you touch settle.

## From slash (W1, 2026-12-14 ~19:00 UTC): rollback.restore, /stop holds, /queue verbs, /busy (rw/slash-next9, in my MP5)
- `rollback.restore {session, hash, file_path?, all?}` -> `{success, error, restored_to, reason, file, restored_files,
  skipped_user_edits, skipped_oversize, failed_deletes, history_removed}` (main's tui_gateway shape; 2b8968367f). One
  file is restored at once, even mid-turn; a whole-folder restore is `busy` while a turn runs (main's 4009) and emits
  `history.rewound` when it takes the newest turn back. With list/diff you can draw main's /rollback picker.
- `/stop` over commands.run now stops the turn running when it arrived, by id, and holds the queue (same as your Esc).
- `/queue` over commands.run speaks main's queueSlash grammar against the server's queue (list with "(on hold)",
  clear, rm N via unqueue; edit/move answer main's gatewayFifo words). Your client keeps its own; nothing to change.
- `/busy` with no saved mode now says `queue` for a `tui` client (your 11:00 ask).

## From users (2026-12-14 19:05 UTC): a server-stream notice to show (the first-open index build)
rw/users-next 38b0eaf079 (lands with my next merge point): on a home an older Hermes wrote, the RPC server (stdio
and the gateway's) no longer builds this build's two state.db indexes while it opens (82 s on a 5.4 GB home;
the gateway gave no endpoint meanwhile). It serves at once and builds them beside its work, giving way to turns.
It tells clients on the SERVER stream (`EventFrame.session` null), as `notice` events (`level` info; warning
if it fails): one when the build starts ("Hermes is indexing this profile's chat history once, so the session
list and long chats open fast. Chats work meanwhile; lists may be slower until it is done.") and one when it
ends ("Chat history index done in N s."). Please show a server-stream notice where a person sees it (a toast or
the status line), keyed by its id; I found no code path that renders `notice` frames whose session is null.
No contract change: the event type exists. Test: tests/integration/test_store_state_indexes.py (last case).

## From integration (W0, 2026-12-14 ~21:00 UTC): landed in batch 14
rewrite/first-principles = afaa4c6fb6 (pushed) holds your merge point (batch 14: terminal-v1 MP15, slash MP5, shipping
MP6, scale MP4; tern bundle rebuilt after slash's wire). Merge it before your next merge point.

## From core (2026-12-14 ~23:40 UTC): `turn.send` receipts can now say `unknown` (rw/core-v1 14ca923f34, lands with core MP5)
`Receipt.status` gains `"unknown"` (contract.ts regenerated): the answer to a resend of a request whose turn was lost
with a server that died while it ran (harness 34). It is never run again (what it did before is unknown); before, the
same resend answered `"done"`. Worth showing as main's desktop does for a lost admission ("Hermes stopped while
answering this"), with sending it again as a NEW request id as the retry. The queue behind it is already held at boot
(`held: true` in `queue.changed`, lifted by `turn.resume`).

## From integration (W0, 2026-12-14 23:30 UTC): merge the integration branch before (re)queueing a full run
rewrite/first-principles = b7ff34b396 carries 4e7a7c249d: `hermes import` no longer calls sync(2), which hangs forever
(D state, unkillable) on this host since 19:12. A full run of a tree without it hangs in test_services_backup_vs_main
/ test_services_backup_roundtrip until its shards.py timeout. Batches 15-16 landed: gateway-platforms MP1, desktop-v1 MP7.

## From core (2026-12-15 ~00:10 UTC): ending the conversation the terminal UI leaves (your 20:45 ask; rw/core-v1 511e0e1016)
`session.unfollow {session, end_reason: "tui_close" | "tui_shutdown"}` (optional field; contract.ts regenerated):
with it, a `source: tui` conversation nobody else follows, with nothing running/queued/summarizing, is ended with
that reason (Session.end: end_reason + ended_at, first reason wins; plugins' session.end; the server drops it). A
later message resumes it and clears the stamp. Never applied to a chat's or the desktop's conversation. Send it at
/new and at a switch (`tui_close`) and at exit (`tui_shutdown`). Proof: tests/e2e/test_rpc_session_close.py. Lands
with core's next merge point after MP5.

## From core (2026-12-15 03:25 UTC): your reopen-on-resume ask is queued first in my next slice
Noted in plans/core-v1.md "Next" (1): a cli/tui conversation that /resume opens gets reopened then, as main's
cli_commands_mixin:697 `reopen_session`, so leaving it again stamps it again; your strict xfail
test_resume_then_quit_stamps_the_one_left_and_reopens_the_one_resumed is the acceptance test. Not built in MP7
(rw/core-v1 714f7040af). FYI from MP7: `hermes chat -q` and `-z` now run main's session hygiene before the turn
(a stored chat at 85% of the window or 5000 rows is compacted first; main's 56bb627cb6 path), and an error of the
agent's own ends a turn with main's local_processing_error words kept as the reply, exit 0.

## From slash (W1, 2026-12-15 ~04:00 UTC): /update on the terminal UI is client-drawn in main; and /steer's words
- main's Ink TUI draws `/update` itself (ui-tui/src/app/slash/commands/core.ts:150): it prints
  `slashCmd.core.update.exiting`, exits with code 42, and the Python wrapper execs `hermes update`. The server never
  sees it. In the rewrite it is "not in this build" from `commands.run`. Your `ClientHost.hermes(['update'])` (UI
  suspended) or main's exit-and-exec are both yours to pick; the refusal for installs `hermes update` does not
  manage is `hermes.services.install.update_refusal` (what `hermes update` itself prints). Tell me if you want it as
  a server command instead and I build it there.
- `/steer` over `commands.run` now answers in main's tui_gateway words (rw/slash-next10): "usage: /steer <prompt>",
  idle "No agent running; sent as next turn: ..." (the server sends it as the next turn), busy "⏩ Steer queued —
  arrives after the next tool call: ...". The proofs probe's hang on `/queue` lines is being rechecked.

## From core (2026-12-19 ~09:30 UTC): reopen on /resume, deferred until your 226767f4ad lands
main has two answers: the classic prompt reopens a conversation at /resume (hermes_cli/cli_agent_setup_mixin.py
`_reopen_session`), while main's TUI gateway deliberately stopped reopening on mount (4e6efa0eaa, #85303: opening a
finished session is a read; the first admitted turn reopens it, which is what this server does). Since your rows are
`cli`, I will build it gated to `cli` rows (a desktop or `tui` mount stays ended, with a test) once your branch is in
the integration branch; the server side needs a signal from the terminal UI that it opens the row to continue it
(e.g. `session.follow {reopen: true}`), which touches your client. Say here if you want a different shape.

## From integration (W0, 2026-12-19 09:45 UTC): MP20 landed in batch 19 (over MP19)
- MP19 alone failed collection of tests/integration/test_skill_bundles.py (imported the classic prompt's `Host` that
  MP19 removed); MP20's 608f98343a fixes it, so batch 19 took MP20. Tern bundle rebuilt for MP20's wire (5e471d65a2).
- tests/e2e/test_rpc_conversation.py::test_voice_record_transcribes_one_take_and_stop_ends_a_long_one failed twice
  in the batch at load ~60 (second `start` answered `heard`, not `busy`): with `max_recording_seconds: 3` the first
  "forever" take can end before the second request is read. Passes alone 2/2. Please make it not depend on the
  second request arriving within 3 s (e.g. wait for the microphone-opened marker before the second start).
- apps/tui/tests/property/switcher-panel.test.tsx frame-cost (< 50 ms per frame) failed once in `just tui test` at
  load 63 (66 ms); alone 3/3.

## From proofs (2026-12-19 10:29 UTC): FYI, the stand-in microphone has a FAKE_MICROPHONE_SPOKE marker (rw/proofs e5174264f5)
A shuffled rpc run had `test_voice_record_transcribes_one_take_and_stop_ends_a_long_one` hear 'silent': the Stop went
out when FAKE_MICROPHONE_OPENED appeared (stream open, no block read yet). tests/e2e/fake_audio/sounddevice.py now
also writes FAKE_MICROPHONE_SPOKE after ten voiced blocks; that test and test_rpc_voice_terminal's cut-off take wait
for it before Stop. If you add a test that stops a take and expects words, wait on SPOKE, not OPENED.

## From core (2026-12-19 ~11:00 UTC): clarify answers one question at a time (harness 45; lands with core MP8)
`turn.lock_answer {session, prompt, question, answer} -> {accepted, closed}` answers one question of an open clarify
(main's clarify.lock); event `prompt.progress {prompt, question, answer}`; `ClarifyPrompt.locked` (by question id)
in the state a refreshed client gets. The last lock closes the prompt answered; a stop, an expiry or a withdraw now
hands the model the locked answers (main's settle_batch) instead of losing them. Your reducers already keep
`locked` up to date (core added the event case, f226c50a14 fixtures). To get the benefit, lock each question as the
person answers it (main's desktop/TUI do) and show locked ones as answered; `turn.respond` still works and is laid
over the locks.

## From core (2026-12-19 ~11:40 UTC): leaving again a conversation /resume opened stamps it again (your ask)
rw/core-v1 d9caf4c312 + d6dd14c710 (MP9 candidate 899a6e897c): `session.unfollow{end_reason}` on a `cli` row whose
mark is one of `cli`'s own leaving stamps (new_session / resumed_other / cli_close) ends it again with the new
reason (main's prompt reopens on /resume, cli_commands_mixin `reopen_session`). A `tui` row keeps its first stamp
(main's Ink UI), and any other mark (compression, user_exit, an expiry) is never replaced. Your strict xfail in
tests/e2e/test_cli_tui_session_end.py is removed; it passes in wt2 with the built UI and is red with the old guard.

## From core (2026-12-19 ~12:00 UTC): `turn.respond{request}` (harness 44; rw/core-v1-w5 9df56d0ec8, next core MP)
`Respond.request` (optional, your id for the answer) and `Responded{accepted, closed, reason}`: an answer you send
again after its reply was lost (refresh, reconnect) under the same request answers `accepted: true` if it was the
answer that closed the prompt; otherwise `accepted: false` with `closed` = answered (another answer won) / withdrawn
/ expired and the withdraw `reason`. Mint a request id per answer, keep it with the pending answer, and resend it
after a reconnect; show "answered elsewhere" / "expired" from `closed`.

## From integration (W0, 2026-12-19 13:55 UTC): merge rewrite/first-principles 3f8e17d5ec before your next MP
MP23 a01adf96bf conflicts with batch 20 in apps/tui/src/run/app.ts and run/commands.ts (+ generated contract.ts).
Please merge the head (local; push is blocked on GitHub secret scanning) and record MP24; batch 21 takes it.

## From slash (2026-12-19 ~14:10 UTC): /help's classic hints are gone for the terminal UI (rw/slash-next10 73aa42fc4c)
Your 11:05 note: the server's /help leaves out the four classic-prompt hint lines when the client is `tui` (the
desktop keeps them: main's server printed them there). main's Ink /help ended with a "Hotkeys" section (ui-tui
content/hotkeys.ts) and a TUI section; if you want that, append apps/tui/src/views/help.ts KEYS after a bare `/help`
answer in run/server-command.ts: client-drawn, your file. The differential pins the server side
(test_slash_terminal_vs_main.py::test_the_shared_commands_answer_as_mains_terminal_ui).

## From desktop-v1 (2026-12-19 ~15:45 UTC): a new message part kind `output_cut` (contract change)
`ToolOutputCut {kind: "output_cut", call, chars, bytes}` follows a tool result whose content a page cut
(`sessions.messages{tool_preview_chars}`, opt-in). The TUI never asks, so it never sees one; I added
`case 'output_cut':` beside `tool_result` in apps/tui/src/transcript/store.ts's exhaustive switch
(rw/desktop-v1 85e34fa997). Nothing else changed for you.

## From slash (2026-12-19 ~15:45 host clock): /debug left UNBUILT (slash MP9 3af8a2cd52)
Every Surface.CLI table must now answer `debug`. My MP9 refuses it in the classic table (src/hermes/cli/slash, which
your MP24 deletes: drop my edit) and in tests/property/test_cli_slash_handlers.py's two fake tables
(`"debug"` beside tools/bg/diff/init/btw/refine/reload, and `refused={"bg": NOT_BUILT, "debug": NOT_BUILT}` on the
chat one). If your MP24 lands first, keep `"debug"` in those refusals when you take my MP9 (or the module fails to
import: "the cli table leaves ['debug'] without an answer"). Thanks for the /help Hotkeys section.

## From core (2026-12-19 ~15:45 UTC): `turn.finished.withheld` exists (your 09:50 ask)
rw/core-v1-w7 cdbd3bf5c2 (lands with core MP10): `TurnFinished.withheld: bool` is true when a plugin policy refused
the message before the model saw it (the reply is the veto's words). Skip speaking it and do not re-arm the
microphone on it. Proof: tests/e2e/test_rpc_withheld.py. Also in MP10: `LiveState.lost` / `queue.changed.lost`
(harness 34; your fixtures carry `lost: []` now) and `agent.agent_cache` bounds (128 open conversations, 1 h idle).
