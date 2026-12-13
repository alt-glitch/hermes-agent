# cli-live: the REPL against a real model, and the REPL differential

Helper of the cli lead. Brief: `notes/briefs/fresh/cli-r4-h-live.md`. Worktree `_refs/wt2/cli-live`, branch `rw/cli-live`
(rw/cli merged at start: 506be0125e, conflicts in REASONS.md and core/README.md were both-sides-additive).

## Progress

- [ ] Part 1: `tests/differential/test_cli_repl_vs_main.py` red in 21 of 34 (cli6/repl.txt): load vs code per scenario
- [ ] Part 2: live scenarios 1-9 (`tests/e2e/test_cli_repl_live.py`)

## Part 1 triage (from `_refs/tmp/cli6/repl.txt`)

Per failing scenario, load or code (re-run alone at load ~40, raw pty read back with `_refs/tmp/cli-live/scripts/`):
- status line cwd segment (start-modern, help, unknown-slash, retired-slash, multiline, paste-*, slash-help-skills,
  busy-*): timing. Shown iff `room >= 12` (main `cli_modern_layout._status_line_fragments`); main's session timer read
  `14s` (startup under load) vs ours `2s`: one cell less room. Harness: drop the trimmed cwd and collapse the padding.
- rule title (text-turn*, markdown, tool-call, parallel, busy-*, clarify, ctrl-d-exit, exit-command): timing plus an
  intended difference. main reads the title from state.db on a repaint only, cached 1.5 s
  (`_get_status_bar_session_title`); an idle screen never repaints, so it shows blank/derived/model title by moment.
  Ours repaints when a title is stored. Harness: compare the rule without its title (titles compared in /title etc.).
- blank row before the input rule (text-turn): harness bug, the footer normalization left the gap row `_take_gap` owes.
- tool row `  0.2s` missing (tool-call, parallel): timing (`duration >= 0.1`, the same rule both sides).
- context estimate `~89` vs `~55` (tool-call, parallel, busy-steer, clarify*): intended. main prices its in-memory
  records (`reasoning: None`, `finish_reason` from `build_assistant_message`); ours the rows as sent. REASONS row.
- ctrl-c-streaming, clarify-interrupted (banner rows gone, no "Interrupting agent" line in main): intended. main clears
  the viewport and replays its output after an interrupted turn (`_recover_terminal_after_interrupt`, f3aaba7f85).
  Ours does not need the renderer recovery. Re-run alone: ours flushes the partial line `streamed` as main does (the
  `streamed line 4` in cli6 was load). Harness: frames cropped from the first echo, the notice row dropped.
- busy-interrupt: code. main redirects (`agent.redirect`); fixed ba2ed18bf5 (Host.busy_input -> Session.redirect,
  `↪ Redirected current turn`, the redirect tip). e2e `tests/e2e/test_cli_repl_busy.py` (fails without the fix).

Live spend baseline (OpenRouter /api/v1/key before any call): usage 147.50516516 USD total, daily 1.04896.
Models: openai/gpt-4.1-nano (main), google/gemini-2.5-flash-lite (`/model`). Titles' model upgrade and background
review off in config (no calls a user would not see).

Differential at load ~30 after the harness fixes (`_refs/tmp/cli-live/repl-1.txt`): 33 of 35 pass, approval xpass (its
xfail dropped, 10e6eb6734), secret xfail; busy-steer failed only because my deliberate broken-variant check of
`_context_length` ran while it started (traceback in the recording); re-run alone below.

Commits so far: ba2ed18bf5 (redirect), ebf7a3335b (context window), 99d479f098 (cache-hit segment + harness),
10e6eb6734 (REASONS, approval xfail).

## Part 2: live scenarios (`tests/e2e/test_cli_repl_live.py`, transcripts `_refs/tmp/cli-live/<scenario>/`)

1. markdown: same structure (heading, list, the `python` label line, fenced code shown as plain lines, bold stripped).
   Found: ours showed `/256K` for gpt-4.1-nano, main `/1M`: the REPL used the config-only window. Fixed ebf7a3335b.
   Also main shows `◎ 97.1%` (cache share): built 99d479f098; `● live 28m` (cache warm-until) handed to agent.
2. approval: main's default `approvals.mode: smart` approved `rm -rf ./scratch-live-dir` through its guardian unasked;
   ours always asks (`ToolContext.guardian` never wired by the agent): handed to agent (plans/agent.md "From cli-live").
   Scenario re-run with `approvals.mode: manual` on both.
3. ctrl-c (re-run with a no-tool prompt; the first run the model used `execute_code`, nothing streamed): same. Both
   cut the stream, print `⚡ Interrupted during API call.`, and the next prompt answers. Ours stops within a line of the
   key (main's display ran on ~100 lines). Only difference: ours keeps the `⚡ Interrupting agent...` row, main repaints
   it away (intended, REASONS row; differential normalizes it).
4. busy (default mode): main redirected mid-stream (`↪ Redirected current turn`), as ours does since ba2ed18bf5 (the
   e2e test shows it with a held request). The live run did not catch ours mid-stream: its whole answer had arrived
   before the typed Enter, so the text ran as the next turn (correct for a finished turn). Re-run with a longer,
   tool-free answer was stopped (below).
5. model-switch: handed. `/model` is "not in this build"; `Session` has no route switch (plans/agent.md "From
   cli-live"); main shows `✓ Model switched: ...` and the next turn runs on gemini.
6-9 (compress/undo/usage, paste-200, resize, resume): not run. See "Stopped" below.

Status-line finding on every live screen: main's `● live 28m` / `○ cold` (prompt-cache warm-until) not in ours: handed
to agent (plans/agent.md). main's line then overflows to `…` at 100 columns.

## Stopped (2026-12-11 ~13:55 UTC)

FRESH.md "One terminal front end" and plans/cli.md "From the overall lead (14:50 UTC)": `hermes.cli.repl` is retired
into one new terminal UI owned by the terminal lead; "do not spend effort matching the Python REPL's ... screens to
the original"; the live REPL run is dropped. I stopped the remaining live scenarios mid-batch (busy re-run in
progress, then 6-9) and did not run the differential's end-of-run pass (its last full run: repl-1.txt, all but the
broken-variant artefact pass; busy-steer and busy-interrupt re-run alone: pass).

Live calls: about 45 model requests (stored replies 21 in the kept homes, plus three superseded approval/ctrl-c/busy
runs and the stopped one); spend $0.051 (key usage 147.50516516 -> 147.55606183). No file under `_refs/tmp/cli-live`
holds the key (searched after the stop).

Commits on rw/cli-live: 506be0125e (merge rw/cli), ba2ed18bf5, ebf7a3335b, 99d479f098, 10e6eb6734, 03c23ca4a3,
71e76a4dd0.

For the terminal lead (behaviour worth keeping in the new UI, all seen against a real model): redirect on Enter
while busy; the context gauge on the route's real window; the cache-share segment; Ctrl+C cutting the stream at once
with the partial line kept; smart approval and `/model` (agent side) still missing.
