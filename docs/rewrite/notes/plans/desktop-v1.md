# W4 desktop-v1: Portal at parity (worker checklist and memory)

Worktree `/home/dev/workspaces/_refs/wt2/desktop-v1`, branch `rw/desktop-v1` from `rewrite/first-principles`.
Wrapper `/home/dev/workspaces/_refs/wt2/desktop-v1.sh`. Scratch `/home/dev/workspaces/_refs/tmp/desktop-v1/`.
Gallery `/home/dev/workspaces/_refs/tmp/desktop-v1/gallery/`.

## Session 2026-12-19 14:30 (MP9 landed in integration 4e34891d0c)
MP10 = 011f9b3fdf RECORDED 16:50 under Merge points (R1 no-surface commands, R2 tool previews, R3 webhooks, R4 clamp+copy).
Fast-forwarded rw/desktop-v1 to integration c2d5d582d4 (uv sync + just install). just types: no row over
(casts 37/42, record 7/11, jsonParse 6/8). Load ~50, disk 122 GB free. Wire check: `commands` effect IN
(slash-next10 landed); lock_answer, Respond.request, client.activity NOT on the wire yet.
- [x] R1 (changed) `/reload` is NOT a desktop command (registry `desktop: advanced`, main hides it), so the
      `commands` effect has no desktop consumer; Market installs already re-list. FOUND instead: a typed command
      with no desktop surface went to the MODEL as a prompt. e0eaa2a7b7 composer/slash.ts answerHere (main's
      desktopSlashUnavailableMessage words per reason, /skills desktop_subcommands, /model opens the picker);
      slash-commands.e2e "no desktop surface" red on the old build / green (ns-red, ns2). Told slash.
- [x] R2 tool-output previews: a7ef235dad (rpc + store: hermes/store/tool_preview.py one decision for RPC and
      REST, sessions.messages tool_preview_chars, ToolResultPart.cut, sessions.message; differential vs main's SQL
      17 rows equal; replays red: cc4a603d89, e804151c38, d4a4fa996a, 42c5b3d389 (differential), f41f44189a
      (rpc e2e); REST differential 68/0 with HERMES_MAIN) + 8fc192df08 (desktop: pages ask 2048, preview bar +
      Show all, reduce: whole replaces preview, never the reverse (eb71d3299b analog, property red x2);
      work-lines.tsx split out of thread.tsx; tool-output-preview.e2e green).
      Not done: Copy of a tool output (the rewrite's tool line has no Copy; main's 45c865966f n/a), main's
      512k paint cap for an expanded row (EXPANDED_TOOL_RENDER_CHARS), TUI pages (terminal's).
      HERMES_BASELINE for differentials: tmp/desktop-v1/baseline.cmd; REST diff also needs HERMES_MAIN.
      85e34fa997: checks.sh showed 3 py type rows over (ToolResultPart optional bag, ToolRow, bare uid) +
      boundaries: the cut is now a ToolOutputCut PART beside the result; checks.sh ALL CLEAN after
      (checks-mp10b.log). mp10a E2E batch void (Python edited under it); mp10b running at 85e34fa997.
- LESSON (15:16): `git stash` in a worktree shares the stash LIST with every worker: with nothing to stash,
  `git stash pop` applied rw/plugins-v1's WIP stash into my tree (one conflicted file). Restored with git
  (reset+checkout of that file), their stash entry untouched. NEVER use git stash here; compare against
  the main checkout instead.
- [x] R3 Webhooks page at parity: 186e2a8ba6 rpc webhooks.list/create/delete/set_enabled (Enable stays
      config.set + gateway.restart) + main's page (list/search/row menu/detail/create dialog/secret once).
      differential vs main's _webhook_route_summary equal (red with the enabled rule changed); rpc e2e;
      renderer webhooks.e2e 2/0 (wh1); judge routes-portal 11/15 structure-equal, webhooks 0.001 %.
      Then (uncommitted at 16:10): the store module moved hermes/services/webhooks -> hermes/store/
      webhook_routes.py (rpc may not import services: boundaries); told services.
      0dc5874ac9 committed. mp10c E2E (webhooks slash-commands tool-output-preview pages menus completion
      navigation conversation thread-reader) running at 0dc5874ac9's build.
- [x] R4 011f9b3fdf a tool line paints main's bounded slice (20k, clampForDisplay, #52273
      cbe5c5689f; 512k once expanded) and has Copy (whole output; a preview is read whole first, a failed
      read shows Copy failed, main 45c865966f). tool-output-preview.e2e extended (clamp live, Copy -> whole
      clipboard, Show all -> no clamp note). E2E pending after mp10c.

## Session 2026-12-19 08:40 (restart after the weekly limit; host rebooted, load ~0.5, disk 235 GB free)
Integration still d2b7a2f0f0 (nothing landed since). Worktree clean at 9fc2e5188e.
- [x] LEAD-1219 item 3 (renderer casts 45 > 42): 4685156a24 drafts.ts + keymap.ts parse with s.* schemas.
      just types: casts 37, record 11, jsonParse 7: no row over baseline (panels' rows are offset, not fixed;
      baseline not lowered). New palette.prop binding-table property, red with the per-entry check dropped.
      Renderer property 423/0.
- [x] MP8 = 193b80814a recorded under Merge points (12:50): E2E batches, checks.sh, menus fix, notices.
      mp8a (08:45) stopped: host load 65-70 after the reboot (every worker restarted), 3 of 3 tests timed out
      (menus "create projects", split worker link, delegation hover). Rerun when load < 35.
- [x] harness 34 desktop: b5c338f869 Receipt `unknown` -> record kept as lost (not admitted, not working),
      queue panel row "Turn lost during restart" + Retry (NEW request id, no create) + Discard (resumes the held
      queue, main 5d6be48ee1). composer-recovery.test.ts new case, red with the branch removed. Property 424/0.
      GAP told core (core-v1.md From desktop-v1 09:30): after a crash the reopened chat reads the stored user row
      and retires the record by it, so `unknown` is rarely seen; the loss needs a wire signal from history.
- [x] long paste -> .txt (desktop-host 02:54): 3e8b7ac408 + test commit. composer/large-paste.ts (main's
      threshold 3,000, name, isPastedContent, size label), editor onLargePaste, attachments.pasteText (upload via
      attachments.put; > 48 MiB wire cap: main's toast, dropped), tile "Pasted content (3.2 KB)", bubble
      "Pasted content". large-paste.prop 2/0; large-paste.e2e lp2 green. Not done: main keeps a paste inline in a
      messaging-platform chat (gateway refuses file.attach there); the rewrite has no such refusal: check.
      FOUND (core's, told 10:00): the model never sees any non-image upload (engine._pictures images only;
      prompt_context refuses home paths); main inlines attachments/ and composer-pastes/ @file refs.
- [x] failed-turn card (desktop-host 02:58): 215b6400bf conversation/failure.ts (main's server descriptor from
      the typed failure + main's window rules), failure-card.tsx/.css (main's markup and CSS), actions bound
      (Retry, Keys, Providers, model picker via ChatTab.models, model settings, /compress, new chat, edit
      prompt, continue, provider page, guides, Nous billing). Differential src/tests/differential/
      failure-card.test.ts vs main's Python + TS: 555 cases 0 differ, red with qwen-oauth moved. flows.e2e
      "a failed turn" extended (title, actions, severity, Keys, Retry): E2E PENDING. Left: Open logs /
      Hermes folder / Send diagnostics (host channel shell.openProfileFolder on rw/desktop-host, not landed),
      scheduled Retry-at-reset (a plain Retry labelled with the time), stored failed turns read from a page
      have no typed failure (generic copy).
- [x] 5e3e1fbb83 no Retry-at-reset button (it retried at once under that label); 40d11817e4 a reply cut at the
      output cap (outcome truncated) draws main's cut-off card with Continue (flows.e2e case, PENDING).
- [x] fa5a9e41c6 a failed turn drew TWO cards (stored failed_turn row + live end:<turn> extra; pre-existing):
      view.ts hides the live end behind its stored row, which takes the live verdict. flows fc4 2/0.
- mp8b (09:00-09:40, load 50-70, 15 files at 3e8b7ac408's build): 128/5. 2 = flows failure/cut-off cases run
      against a dist built before them (fixed since, fc4 2/0); bots "group file download rechecks viewer
      access" (bots' file, check alone); menus 2 below. No Electron/ssh-standin left behind after the batch
      (30b4c7f474 holds for the renderer set too).
- [x] menus whole-file failures FOUND and fixed (f4c1c26ff7): a running chat's live mark
      (.portal-chat-row-mark) kept position:absolute from the old Chats rows; in main's slot (> span: 100%) it
      was sized to the agent card and spun over the rows, so ~half the time the pointer over a running chat hit
      the mark (no worker details on hover; the launch chat's menu missed). Bisects (P9, P1, harness) were
      noise from the spinner's phase. Hover test now pauses the spin at 8 phases x 3 points: red 12/24 before.
      Pair 3/3, menus whole file 32/0 twice (mnfix, mnfix2).
- [x] bots "group file download rechecks viewer access" alone 1/0, bots whole file 14/0 at head.
- [x] connections.test.ts leak test (329aa8d03c): waited for Chromium's GPU helper (it starts late and rewrites
      its argv as one string); 9/0; red with the group kill reverted to main-pid only.
- [x] shared repo: a corrupt packed blob (golden flow-settings-portal/session.png) repaired additively with a
      verified loose copy; told integration (fsck is theirs).
- [x] server-stream notice: 0706202510 (follow the home's server stream from window start; toast `notice`
      frames with session null keyed by id; server-notices.test.ts red both ways). Told users the gap below. GAP for users: the index build's STARTED notice is
      emitted during assembly, before any client follows, and a new follower gets a Reset (no log): it is never
      seen; only DONE reaches a window when the build outlasts the launch.
- [x] type-to-focus 392cd645c4 (main composer-focus-keys.ts + use-keybinds 657): runs before keepForControl
      for chords bound to nothing but the composer's own keys or composer.focus ('/' types itself); gates
      ported (text field, page placement, OVERLAY incl. Radix popper = worker details, terminal, Space/Enter on
      an activating control). type-to-focus.e2e 1/0; red with the overlay gate (q/x) and the Space gate.
- [x] paste-to-focus c56863064d (main 34e4ca14e8): pasteIntoComposer hands the clipboard on as the composer's
      paste (its own rules: long paste -> .txt, text; files/images by the same path but NOT yet tested from the
      chrome: add a ClipboardItem PNG case). E2E red on the build without it (ttf3), green with (ptf1).
      ttf3 at 392cd645c4: type-to-focus menus sidebar-search chat-tabs slash-commands hold palette completion
      61 pass + the paste case red as expected. main's clarifyCardOwnsKey has nothing to yield to here: the
      rewrite's clarify card is a form (inputs, no window-level 1..N / A.. shortcuts).
- [ ] flows "scroll up a little" UNDECIDED: head 12/14 (fails at load 130-240), integration's app code 7/7 (load
      150-240). Symptom (reader dragged 1792 px to the end after the turn) is what P4 74be2f715e changed. Next:
      CDP Emulation.setCPUThrottlingRate 6-10 around the wheel step, both arms with at.sh; a head-only failure
      under throttle is a regression to fix before the next merge point.
      13:15: renderer throttled at head (rate 8: 4/4 pass, rate 25: 3/3 pass): NOT reproduced; the failures
      need the whole host loaded (server pace too). Still undecided; next idea: delay the fake model's chunks
      unevenly (chunk_delay jitter) instead of throttling the renderer.
- [x] MP9 = 5eda1d5b1b recorded (judge working-row captures closer to main than MP7). NEXT: the scroll item
      (jittered chunk delays); link-paste url chips wait on core @url expansion; Open logs / Hermes folder wait on
      desktop-host shell.openProfileFolder; palette Toggle yolo waits on slash; harness 40/44/50 wait on wire.
- [ ] renderer E2E helper leak (integration 03:35; 30b4c7f474 likely fixes: verify after a batch),
      server-stream notice (users MP12 not landed).

## Session 2026-12-15 02:15 (build: PageUp/PageDown, search row cost, history-reader mutant, follower sample)
MP7 landed (integration b7ff34b396); rw/desktop-v1 fast-forwarded to integration d2b7a2f0f0 (no lockfile change).
Host load ~100, disk 54 GB free.
- [x] P1 PageUp/PageDown page the focused chat (main 2d047b6bf9 + f7bc26e40e + 957a7c20cd + 30d8f534f1). Main's
      behaviours: bare PgUp/PgDn are global binds (conversation.scrollPageUp/Down) routed to the FOCUSED chat only
      (split/kept-alive threads stay put); exactly one clientHeight; PageDown at the live end is a no-op that keeps
      the follow (the clamped write sends no scroll to take hold again); otherwise stopScroll first; PageUp at the
      top edge reads the older page like an upward wheel notch; an editable target keeps the keys (text navigation
      keys, 957a7c20cd) and the composer swallows them (#49978 layout break); an open overflowing worker popover
      owns them (30d8f534f1; rewrite worker-details.tsx preventDefaults first); repeats page too (main does not
      skip key repeat). Rewrite today: the binds are declared (settings/keymap.ts:72-73), RUNS has no entry, and
      keepForControl leaves bare keys to any focused control.
      BUILT: d2697da202 (thread-reader.e2e: 2 tests, real CDP keys) + 9de58c143b (commands/actions.ts
      pageThread + declinable Run; commands.tsx PAGES_ITSELF + repeats; panes/tabs.ts ChatTab.page;
      conversation/thread-paging.ts; timeline.tsx history.page; composer/editor.tsx swallows). typecheck,
      lint 0; renderer property 421/0. E2E: thread-reader green in s4a (4 tests); red with 9de58c143b reverted
      (tr-red: both new tests fail, 03:58).
- [~] P2 S3 rest: a6c7684a1c SessionMenu's Rename/Confirm dialogs mount only while open (no exit animation;
      main keeps one closed rename dialog per row). measureElement per mounted row is main's own
      (windowed-rows.tsx measures the same way): left as parity. E2E menus pending; search probe pending.
- [x] P3 bd24056564 history-reader.prop: second property asks one reader about (runs, stored) mixed across
      steps; red with the stored check dropped, red with the runs check dropped, green at head. (20,000 hostile
      deliveries never change stored alone where historyBefore could change: page merges give new runs.)
- [~] P5 leak (old NEXT 1): 30b4c7f474 harness App and renderer World spawn Electron detached and kill the
      group; connections.test.ts "an app killed while it holds an SSH forward leaves no process" (E2E pending).
- [x] P6 prefs lock (integration 01:05): 5bdeaf2208 main/shared-file.ts sync take+sign, break a lock whose
      owner pid is dead or unsigned for 1 s; connections-store.test.ts 2 new tests red/green; host 660/0.
      desktop-host told (plans/desktop-host.md "From desktop-v1").
- [x] P7 FIXED 2bed7ad0c8 (contain-intrinsic-size auto on every .reply-live block): probe red in s4a (block at
      the top moved 341 px), green cv1/cv2. Was: probe da2863068f flows "a reader a little short of a streaming end sees nothing
      above them move" (tall code blocks; anchor sampled per frame). Run first; candidate fix if red:
      contain-intrinsic-size auto on every .reply-live block so a block leaving the last four keeps its size.
- [x] P8 harness 60 (2b): adf690dc06 browser/forwards.ts: page.location keeps the asked address, only the
      webview gets the forwarded one; browser-address.prop red/green.
- [~] P9 sidebar section scroller (old NEXT 3): 6af00dc066 agents scroll in div.portal-section-scroll
      [data-slot=sidebar-scroll] (main's FadeScroll); content column clipped; windowed rows / chat limits /
      reveal measure it; menus.e2e asserts heading + New chat stay put. E2E (menus, sidebar-search,
      session-order, pinned, agent-controls, chat-tabs, bots) + judge PENDING.
- [~] P10 (03:50 finding: the desktop is never asked to confirm /undo, the server skips the gate for desktop
      clients as main's desktop never asked; commands.list has no plugin commands, so /delegation goes to the
      model: told slash. The card is in place for when either arrives; its E2E dropped.) 9fc2e5188e
      slash-commands.e2e: /undo prefill red (draft dropped) / green; /rollback list+usage green. Was: P10 slash questions: c2dae894af LiveSession.question/answer (commands.run pickers, confirm answer,
      picked), CommandQuestionCard, CommandOutcome (draft -> composer, main's /undo prefill). Was: /undo printed
      the question and nothing answered it. E2E command-question.e2e PENDING. Renderer property 422/0.
- [~] P11 /rollback: b9f8222c8f conversation/rollback.ts (main's grammar and texts), LiveSession.say;
      command-question.e2e /rollback test PENDING.
- [x] P12 02fa22734c World.requests drops the half-written last line (w0 b18 completion "@ picks a file":
      JSON Parse error: Unterminated string).
- [ ] harness 34 desktop (found 02:50): Receipt.status 'unknown' (core MP5, a Retry of a send whose turn was
      lost with the server) is admitted as if accepted (live.ts deliver -> admit), so sending() keeps the
      chat "working" forever. main: the entry shows in the queue panel as lost ("Turn lost during restart",
      queueLostNote, + Discard; queue-panel.tsx serverStatus 'unknown') and the FIFO pauses. Build: refuse the
      drawn row, settle the recovery entry refused (its retry = a NEW request id), a lost row in the queue
      panel with Discard; E2E needs a server killed mid-turn.
- checks.sh at da2863068f (02:38): ALL CLEAN (ty, ruff, boundaries, patterns, slop 0 rose, types 0 over, just
  typecheck/lint/fmt-check 0): tmp/desktop-v1/checks-s3.log.
- Deferred: server-stream notice toast (users' index-build notice): no server-stream notice exists at the
  integration head yet (users MP12 not landed); conversations.ts follows the server stream only once a chat
  of that profile opens, so the home profile must be followed from start. Build when users lands.
- [~] P4 flows "a reply streamed at the end is followed in every drawn frame": a ResizeObserver made after
      the follower's samples every frame the content resizes (after layout, before paint); the reader may be
      behind by what that frame added, never more (< 8 px). Uncommitted until run; mutant: .reply-live rule on
      every block (85b364bfd3 reverted) should go red.

## Session 2026-12-14 18:20 (lead's task: scale findings first)
Merged integration 87288d4c0f at d45fd090e0 (just install, uv sync). Items, in order:
- [ ] S1 thread bounded after scroll-back: scale desk3 counted 6,626 `.thread-scroll *` after 75 pages (main caps
      at TRANSCRIPT_WINDOW_BUDGET 1,200 weight units + content-visibility on non-tail turns). Reproduce with
      scripts/bench/scale/desktop.ts on a scratch copy (tmp/desktop-v1/scale/fx-run from fx-pristine = scale's fx-3000b).
      RESULT at d45fd090e0 (s1, full bench, load 27-47): scroll back 73 pages 29.4 s, 256 thread elements, 1,529 nodes,
      heap 41 MB; probe p1 DIAG: 6 turns mounted at scrollTop 0 (scrollHeight 732k, paddings stand for the rest).
      Bounded already; desk3's 6,626 came from a renderer older than the windowing (or not rebuilt). Cherry-picked
      scale's bench text fix 40b184ad4e (s1 used the degenerate text: failed_turn again).
      S2 finding: after scroll-back a person who sends stays in history (main's run-start snap needs < 64 px from
      the end; the rewrite the same), so the reply streams below the window and is never mounted: the bench's
      textContent probe waits 900 s (= desk4's exit 124). Renderer meanwhile: worst stall 219 ms, 1 long task.
      Probe now clicks .thread-jump-bottom after Enter (a person going down to watch): p2.
- [x] S1 test: 5fc5d08fa1 thread-scale.e2e (300 turns read back page by page, then a 35k reply watched at
      the end: <= 30 turns, < 1,500 elements); red with the range widened to every turn (50 turns), green 2/2.
- [x] S2 renderer stall after a 200k-character reply. 867a7b1539 bench: watch the reply at the end (jump
      button) with a per-run end marker. 6bc3fca692: paging/nextPage walked every message id per stream event
      (live.ts twice per frame + timeline historyBefore per change): 5.5 s + 1.9 s of a 200k reply; now by
      runs/stored identity (historyBeforeReader); rail tick titles read the prompt's first 4,096 chars (412 ms).
      Bench (unminified, load ~58): 200k reply after scroll-back 15.8-18.5 s / 51 long tasks 6.5 s ->
      5.2 s / 13 long tasks 1.9 s; the longest (1.0 s) is mounting the fixture's own 200k message at the end.
- [~] S3 (NOT shown improved end to end: s3 keys 895/847/574/458 vs desk3 337-811 at a different load; only the
      renderer's busy time fell) sidebar search keystroke latency 337-811 ms at scale (desk3 "zq12" a key at a time). 295576d600: chat
      limits not measured while searching / for row-only mutations (318 ms forced layout over 4 keys), query
      through useDeferredValue. Renderer busy over 4 keys 4.4 -> 2.8 s; per-key settle still 0.8-1.2 s at load
      58: echo 30-260 ms (q probe), the rest debounce 200 ms (= main) + backend search (~65 ms SQL per profile,
      2 profiles) + results render. Left: measureElement per mounted result row (~190 ms/4 keys), per-row
      closed Radix dialogs (SessionMenu: RenameDialog + ConfirmDialog mounted per row, ~40-90 ms).
      E2E s3a (sidebar-search menus session-window thread-scale history-reminder page-find) 42/0; renderer
      property 396/0.
- [x] S4 scale bench reruns s1/s2/s3 (numbers under MP7); scale told under "From desktop-v1" in scale.md.
- [~] NEXT 1 (whole-file flows windowing flake). Cause found in use-stick-to-bottom 1.1.6 (main's library):
      handleScroll checks an upward scroll 1 ms later and ignores it while `resizeDifference` is set; a
      script `scrollTop = 0` mounts turns the windowed list then measures (content resizes in the same
      frame), so the escape is dropped and the next resize takes the reader back to the end (allPrompts saw
      2 prompts; scrollTop 20 -> Question 57). A wheel turn up escapes synchronously (handleWheel; main adds
      the same in list.tsx onWheel "before a same-frame content resize can ... re-pin"). The tests now
      scroll as a reader (readTo/upFirst: a wheel turn first, not within 64 px of the top where the wheel
      reads a page) and wait for the end in a drawn frame (an eval between a redraw and the next frame sees
      the end grown before the follower moves). Runs: fl1..
      GAP found real and FIXED ba49c4234f: Home after a click in the text was pulled back to the end (real
      CDP keys, thread-reader.e2e red 4/4); now stopScroll on upward keys aimed at the thread and on a press
      on its scrollbar (green 5/5). Not yet: main's global PageUp/PageDown keybinds that page the focused
      thread by one viewport (store/thread-scroll.ts onThreadPageScrollRequest; list-session-scroll.test.tsx
      "pages the requested conversation by exactly one viewport"): a parity item to check.
      s3b (flows conversation queue references): 61/3: the two flows flakes above + workspace "closing a
      window ... unsaved file edits" (imported via references; selector missing under load 50): rerun alone.

NEXT after MP7 (20:30):
1. Leak (W0's 12:25 note, reproduced): main7 (app + connections + browser main-process E2E) left two orphaned
   Electron helper pairs (gpu-process + NetworkService) and two tests/e2e/fixture/ssh-standin.ts bun processes,
   reparented to systemd --user; reaped by hand at 20:28. Find the SSH-remote test whose teardown skips them.
2. main's global PageUp/PageDown paging of the focused thread (store/thread-scroll.ts onThreadPageScrollRequest):
   the rewrite declares the binds (settings/keymap.ts:72-73 conversation.scrollPageUp/Down) and nothing handles
   them; with the composer focused PageUp does nothing to the thread. When built, it must stopScroll first.
3. S3 rest: measureElement per mounted search row, per-row closed Radix dialogs in SessionMenu.
4. Streaming containment (old NEXT 2), harness 60 gap (2b), sidebar section scroller (3), waiting wire items (4, 5).
5. Not run for MP7: the full renderer E2E set; the follower-in-a-drawn-frame assertion is a waitFor (flows), not
   a sampled maximum.

## Merge points (newest first)

- MP10 = 011f9b3fdf (rw/desktop-v1; 2026-12-19 16:50; contains MP9 5eda1d5b1b, landed). Integration
  c2d5d582d4 (fast-forwarded at session start; unchanged since). Adds:
  e0eaa2a7b7 a typed command with no desktop surface (/reload, /quit, /sethome..., /skills <other>) answers
  in main's words instead of going to the model; /model opens the picker.
  a7ef235dad + 85e34fa997 rpc: sessions.messages{tool_preview_chars} (main's cut, one module
  hermes/store/tool_preview.py for RPC and REST, + main's turn rules), ToolOutputCut part,
  sessions.message reads a row whole. 8fc192df08 desktop pages ask 2048; preview bar + Show all; a whole
  row replaces a preview, never the reverse. 011f9b3fdf tool line paints main's 20k slice (512k expanded)
  + Copy (whole; a preview read first; Copy failed).
  186e2a8ba6 + 0dc5874ac9 Webhooks page at parity: rpc webhooks.list/create/delete/set_enabled + main's
  page; the subscription store moved hermes/services/webhooks -> hermes/store/webhook_routes.py.
  Contract change: new part kind `output_cut` (TUI switch handles it), new methods sessions.message and
  webhooks.*; TUI fixtures untouched otherwise.
  Checks at 011f9b3fdf: checks.sh ALL CLEAN (tmp/desktop-v1/checks-mp10.log: ty, ruff, boundaries,
  patterns, slop 0 rose, py types 0 over, just typecheck/lint/fmt-check 0, just types 0 over). Renderer
  property 453/0; desktop host property+integration 692/0; TUI property 145/0.
  Python targeted: tests/differential/test_tool_previews_vs_main.py 2/0 (17 rows equal main's SQL),
  test_webhooks_vs_main.py 1/0, REST differential test_gateway_api_sessions_vs_main + cli_session_rows
  68/0 (HERMES_MAIN), tests/e2e/test_rpc_history.py, test_rpc_webhooks.py, test_rpc_contract.py, every
  test file naming webhook (all pass; the run's interpreter then aborted at shutdown on a daemon thread
  writing stderr: host/test-infra, not a failure). Replays red: cc4a603d89, e804151c38, d4a4fa996a,
  42c5b3d389 (differential), f41f44189a (rpc e2e), eb71d3299b analog (tool-preview.prop red x2),
  webhooks enabled rule (differential).
  E2E renderer: mp10c (webhooks slash-commands tool-output-preview pages menus completion navigation
  conversation thread-reader) 82/1, the 1 = the then-new tool-output-preview test against the build
  before 011f9b3fdf (red arm); tp5 tool-output-preview 2/0 at 011f9b3fdf; mp10b (flows conversation
  thread-reader slash-commands completion queue approval type-to-focus tool-output-preview large-paste
  composer-recovery thread-scale) 59/2 at 85e34fa997: the preview test's reload race (fixed, tp3 green)
  and flows "followed in every drawn frame" (passes alone, fr1; load-sensitive P4, load ~57).
  Judge routes-portal 11/15 structure-equal (as MP7), webhooks 0.001 %. Full suite: integration's.

- MP9 = 5eda1d5b1b (rw/desktop-v1; 2026-12-19 13:20; supersedes MP8 193b80814a, which it contains).
  Integration 25c222ef28 unchanged (already merged). Adds: 392cd645c4 type-to-focus (a printable key on the chat's
  chrome writes into the composer; '/' types itself; main composer-focus-keys.ts gates), c56863064d paste-to-focus
  (main 34e4ca14e8: text, long paste -> file, image), 89e5a4e535 two more owners (overlay surface, held remote
  screen), 5eda1d5b1b image case. Checks: checks.sh ALL CLEAN at c56863064d (checks-mp9.log); at 5eda1d5b1b just
  typecheck/lint/fmt-check 0 and just types 0 over. Renderer property 427/0. E2E: type-to-focus 3/0 twice
  (img4, img5; paste case red on the build without it, overlay and Space gates red by mutation); mp9a at
  89e5a4e535's build, 18 files (type-to-focus approval thread-reader media-embed first-splash starmap artifacts
  pages page-find navigation quick-entry flows conversation queue large-paste session-terminal terminal-keys
  references): 115/2 -- flows "an older page read in by the wheel" (known flake since afaa4c6fb6: 2 of 6 alone
  then; 1 of 2 alone now) and workspace "closing a window ... unsaved file edits" (2 of 2 alone); ttf3 at
  392cd645c4: menus sidebar-search chat-tabs slash-commands hold palette completion 61 pass.
  Judge (judge/mp9-rows.log, 11 captures of flow-send / flow-approval / flow-switch-session portal) vs MP7:
  every working-row capture closer to main or equal (sent 0.792 -> 0.746 %, reasoning 0.995 -> 0.949,
  tool-running 1.048 -> 1.001, streaming 1.197 -> 1.151, approval-card 2.252 -> 1.372, approved 0.849 -> 0.800;
  composer-filled, done, result, switch-session unchanged); structure-equal 1 as at MP7.
  Open: flows "scroll up a little" UNDECIDED (see the session list). Python: integration's.

- MP8 = 193b80814a (rw/desktop-v1; 2026-12-19 12:50). Contains integration 25c222ef28 (merged at cfeab28272:
  clean, no lockfile change) + desktop commits since MP7 2a72e5aefe:
  12-15: P1 PageUp/PageDown page the focused chat (d2697da202, 9de58c143b), P2 session-menu dialogs mount only
  while open (a6c7684a1c), P3 history-reader property (bd24056564), P4 follower sampled per frame (74be2f715e),
  P5 E2E apps take their helpers with them (30b4c7f474 + 329aa8d03c), P6 prefs lock broken when its holder is
  gone (5bdeaf2208), P7 streaming block keeps its drawn height (2bed7ad0c8 + da2863068f), P8 forwarded
  localhost keeps its address (adf690dc06), P9 agents scroll under a fixed heading (6af00dc066), P10/P11 slash
  questions answered from a card + /rollback (c2dae894af 258f00a872 b9f8222c8f 9fc2e5188e), 02fa22734c.
  12-19: LEAD-1219 item 3 renderer casts 45 -> 37 (4685156a24 drafts/keymap parse with s.*; 193b80814a);
  harness 34 Receipt `unknown` = lost (b5c338f869); long paste -> .txt attachment (3e8b7ac408 + test); main's
  failed-turn card (215b6400bf, 5e3e1fbb83, 40d11817e4 cut-off card + Continue, fa5a9e41c6 one card per failed
  turn); f4c1c26ff7 a running chat's mark spun over the agent's rows (hover/menus missed; menus 30/2 -> 32/0);
  0706202510 server-stream notices (users' index build) toasted from window start.
  Checks: checks.sh ALL CLEAN at f4c1c26ff7 (tmp/desktop-v1/checks-mp8d.log: ty, ruff, boundaries, patterns,
  slop 0 rose, py types 0, just typecheck/lint/fmt-check 0, just types 0 over) and at 193b80814a just
  typecheck/lint/fmt-check 0, just types 0 over (renderer casts 37/42). Renderer property 427/0; desktop host
  property+integration 665/0 (cfeab28272); differential failure-card 1/0 (555 cases vs main; red with
  qwen-oauth moved). E2E at this code (load 50-240): menus 32/0 twice; bots 14/0; flows sidebar-search
  session-order pinned agent-controls chat-tabs hold references 117/1 (mp8d); large-paste composer-recovery
  conversation slash-commands thread-reader queue 11/0 (mp8c); conversation session-order sidebar-search 4/0
  after 0706202510; main-process connections 9/0. No Electron/ssh-standin left after any batch.
  Open (not blocking, load-sensitive): flows "scroll up a little while a reply streams and stay there" failed
  2 of 8 at head (scrollTop moved 1792 px after the turn ended), 0 of 7 at integration's app code in the same
  hour (load 150-240): suspects P4 74be2f715e, P7 2bed7ad0c8, fa5a9e41c6; rerun both arms when load < 40.
  Python: integration's (25c222ef28); its full suite is the evidence ("full suite pending" per LEAD-1215).
  Judge: see MP9 (the row-mark change moved the working-row captures closer to main).


- MP7 CANDIDATE 2a72e5aefe (rw/desktop-v1; 2026-12-14 20:25; first recorded at beffc922e2, then two commits). Supersedes the held MP6 (d102fd3ba0 and its
  candidates are contained). = d45fd090e0 (merge of integration 87288d4c0f, clean; just install, uv sync) +
  ea1ca5224e (scale's bench text fix, cherry-picked 40b184ad4e) + 5fc5d08fa1 thread-scale.e2e (bounded thread
  after scroll-back; red with every turn mounted) + 867a7b1539 bench: watch the long reply at the end, per-run
  end marker + 6bc3fca692 perf: no per-delta walk of every message id (paging/historyBefore by runs/stored
  identity; rail titles read 4,096 chars) + 295576d600 perf: sidebar search (no chat-limit measure while
  searching or for row-only mutations; useDeferredValue) + beffc922e2 flows scrolls as a reader (the MP6 hold:
  library drops a script scroll during a resize; see S-list). No Python change except the integration merge.
  Checks at beffc922e2's tree: checks.sh ALL CLEAN (ty, ruff, boundaries, patterns, slop 0 rose, types 0 over,
  just typecheck/lint/fmt-check 0; tmp/desktop-v1/checks-s.log). Renderer property 396/0. E2E (renderer, host
  load 45-60): flows whole file 33/0 three times (fl1, fl2, fl3; was 1 fail in 5 of 6 runs), s3a
  (sidebar-search menus session-window thread-scale history-reminder page-find) 42/0, s3b conversation queue
  references 61/3 = the two flows flakes fixed since + workspace "closing a window ... unsaved file edits",
  which passes in workspace alone 27/0 (ws2). thread-scale red/green (ts1red, ts1, ts2). Main-process E2E: see
  main7 below. Scale bench (scripts/bench/scale/desktop.ts,
  fx-3000b copy, minified renderer; s2 = d45fd090e0+bench fix at load ~57 / s3 = beffc922e2 at load ~45): search keys
  1236, 989, 662, 722 / 895, 847, 574, 458 ms; open longest 1.7 / 1.1 s; scroll back 72 pages 29.5 / 23.9 s,
  256 / 256 thread elements; 200k reply after scroll-back 15.8 s, stall 627 ms / 4.0 s, stall 392 ms; click
  around 5.2 / 2.6 s. (scale's desk3 at c6378cf345: keys 337-811, 6,626 elements, reply failed.)
  Python full suite: the integration's (Python tree = 87288d4c0f).
  Then ba49c4234f (Home/PageUp/ArrowUp/Shift+Space aimed at the thread and a press on its scrollbar let go of the
  follow before the scroll lands: conversation/reader-takeover.ts; thread-reader.e2e with real CDP wheel/keys:
  red 4/4 before (Home pulled back to the end), green 5/5 after) + 2a72e5aefe (history-reader.prop: the reader =
  historyBefore after every hostile step; bites with the runs check dropped; survives with only the stored check
  dropped, noted). At 2a72e5aefe: desktop host property+integration 634/0, renderer property 397/0.
  At 2a72e5aefe (20:05-20:25, load 37-45): checks.sh ALL CLEAN again (checks-s2.log); main-process E2E app +
  connections + browser 195/1 (main7), the failure "round trip: window.openBrowser" = no reply to
  Runtime.evaluate, passes alone 1/1; bots 14/0 (bots7); s7 (flows thread-scale thread-reader conversation
  sidebar-search) 36/0; flows whole file at head 33/0 twice more (fl4, fl5: 3 of 3 at head with s7); judge mp7 141 captures, match 6, structure-equal 46 (= mp6h), routes-portal 11/15,
  3 flow-shell-portal captures missing (old item). Search probe q3 at head: echo 23-85 ms, settle 396-775 ms
  per key. Not run: the full renderer E2E set (75 files). Main checked (item 2): a reader in history who sends stays there
  (shouldSnapOnRunStart; requestScrollToBottom only from the jump button and server requests).

- MP6 candidate (head moved): 50fcbbd9fa = c18cd1e44a (merge of integration 51fcf3f27c, clean; just install,
  typecheck, lint, fmt-check 0 after) + 50fcbbd9fa harness 33 desktop part (Stop sends hold; transcript mirrors
  `held`; queue panel "N Queued — paused" + Resume -> turn.resume). At 50fcbbd9fa: renderer property 389/0; queue
  E2E 4/4 (hold2), the hold test red without the flag (hold-red). Python changes only from integration: the full
  suite result is integration's. Stress mp6.json (3 pairs at 1e6b83a6ab's judge build, load 30-95; main / new):
  list 1.9-2.4 / 0.9-1.7 s; open 0.53-0.78 / 0.25 s; thread wheel main 117 px slow 6-9 (stops at the top of what it
  drew: not equal work) / new 47.7k px slow 16-30, busy 0-0.18 s; sidebar wheel 24.0k px both, busy 4.2-5.2 s / 0-0.1
  s, slow 60 / 32-39; 200k-char stream 7.0-8.7 s off screen (main onScreen false), busy 14-19 s, slow 45-54 / 8.9-10.2
  s on screen, busy 18-19 s, slow 85-98; nodes 4.8k / 1.3k; heap 113 / 34 MB. Streaming was about 1.2x main's
  wall time: ba8e727883 (content-visibility on a streaming reply's blocks) brings it to 8.7-9.3 s / busy 12.5-13.4 s
  against main 8.0-9.8 s / 16.8-20.7 s (main off screen), slow frames ~50 % of frames in both (small seed, 2 pairs).
  85b364bfd3 keeps the last four blocks laid out (the follower trailed the end by a line otherwise); re-measured
  9.1-9.8 s / busy 13.7-14.2 s vs main 8.2-8.8 s / 17.6-17.9 s. E2E at 85b364bfd3: mp6e (flows conversation
  markdown-table page-find) 34/1, the failure "older page read in by the wheel" passes alone 3/3 (older-1..3);
  the streaming-scroll tests fail one at a time in whole-file runs under load with or without the change (mp6base
  failed "scroll up while a reply streams" at base) and pass alone (sc-1, sc-2).
- MP6 head now: d102fd3ba0 = f84f4a03ca (merge of integration e0b0476329; no apps/desktop or packages/wire change)
  + 2462aa7beb/01acbd6db4 (a forwarded page's own 127.0.0.1:<local> address is never forwarded again; property red
  without) + d102fd3ba0 (Stop before turn.started names the receipt's turn; queue E2E 3/3 lateR, the same test
  failed 2/3 naming no turn before). Checks at f84f4a03ca: checks.sh all clean (ty, ruff, boundaries, patterns, slop
  0 rose, type counts 0 over, just typecheck/lint/fmt-check 0; checks-mp6.log). At head: statics 0, renderer
  property 389/0, workspace E2E 27/0 (ws1; mp6c's workspace failure does not reproduce), main-process connections +
  browser 15/0 (conn2).
  KNOWN FLAKE, windowing (decide before landing): whole-file flows runs fail one windowing/streaming-scroll test
  each, pre- and post-merge and with the perf commits off: "older page read in by the wheel keeps the reader in
  place" (reader at Question 57, expected 38) failed in mp6e, flows-off-1, flows-off-2, flows-pre (pre-merge
  1e6b83a6ab: 4 fails incl. "page through the transcript"); "scroll up (a little) while a reply streams" failed in
  mp6c, mp6d, mp6base. All pass alone (older-1..3, sc-1..2, and under CPU throttle 4x/8x: thr-4, thr-8); mp6a passed
  the whole file once. Not reproduced alone: suspect a slow history page under host load (the backend, not the
  renderer CPU) arriving while the list anchors. Next item.
  Untested: a streaming reply's block that leaves the last four while the reader is scrolled away has no remembered
  size (placeholder 1.5rem) and .thread-scroll has overflow-anchor:none: possible jump when scrolling back during a
  stream.
  E2E mp6f at d102fd3ba0 (rewind approval references completion terminal-reconnect sidebar-search session-order
  pinned chat-tabs markdown-table history-reminder session-window artifacts desktop-tools gateways hud
  session-import voice conversation page-find; flows' tests run again through imports): 158/1, the failure flows
  "context meter ... keeps earlier messages after compaction" (0 of 16 earlier messages found) passes alone 2/2
  (ctx-1..2) and failed in flows-pre too: same whole-file windowing flake family as above.
  Judge mp6h at d102fd3ba0: 141 captures, match 6, structure-equal 46 (MP5 44, mp6b 45).
  Stress mp6h.json at d102fd3ba0 (operator sizes, 3 pairs, load 20-25; main / new): list 1.84-1.87 / 0.83-0.96 s;
  open 0.52-1.60 / 0.20-0.26 s; thread wheel main 117 px slow 7-8 (stops at the top of what it drew) / 47.7k px slow
  12-19, busy 0-0.11 s; sidebar wheel 24.0k px both, busy 3.3-5.1 / 0 s, slow 59-61 / 21-30; 200k-char stream
  7.0-8.8 s off screen, busy 13.9-18.8 s, slow 39-50 of 107 / 6.0-7.8 s on screen, busy 6.2-8.5 s, slow 85-94 of
  206-219 (same share); heap 113 / 34 MB; nodes 4.8k / 1.3k. Before windowing (full2.json): new stream 160 s,
  135k nodes, thread scroll 90 of 122 slow.
  => MP6 CANDIDATE d102fd3ba0 was HELD on whole-file flows; superseded by MP7 (flows 3 of 3: fl1-fl3).
- (earlier) MP6 candidate: 1e6b83a6ab (rw/desktop-v1; contained integration ce4cc541d0).
  Desktop-only (no Python change since MP5's docstring; contract --check not needed: no wire change). Slices:
  transcript windowing on @tanstack/react-virtual (562ca71844..d3f482a9a3: turns windowed, newest first, anchorTo end,
  disclosures beside the list, old tool output to its end state, streaming at main's pace 8643dd4ee6), terminal
  scrollback restore 648bc36d15, GFM proof ba71a1f4a5, sidebar wheel fix affdef1637, stress harness 5852d45d44,
  harness 24 late Stop a39d741b19 + 1e6b83a6ab, harness 60 loopback reach 42d0eedd3c 9dfcab786e 6df73ad92f.
  Checks at 6df73ad92f+: just typecheck / lint / fmt-check exit 0; desktop host property+integration 626/0 (was 603);
  renderer E2E mp6a (18 files: flows conversation page-find rewind approval queue references completion
  terminal-reconnect menus sidebar-search session-order pinned chat-tabs workspace markdown-table history-reminder
  session-window) 128/2: the late-Stop test (old build, red as designed) and menus "create projects" (load; menus
  whole file 32/0 at HEAD, menus2); queue late-Stop 3/3 (late9) and red without the fix; menus "largest stored
  history" wheel red/green (side1red/side1); main-process connections 8/0 (conn1), reach test red with forwarding off
  (conn-red); loopback-reach property 1/0, two mutants red. Judge mp6b: 141 captures, match 6, structure-equal 45
  (MP5 44). Stress: see below (mp6.json, 3 pairs, host load 60-100).

- MP5 candidate (small): 7dc0bb248e = integration fbc89073df + 2415345a37 (inline svg: no <style>, no outside href;
  REASONS row) + f46128f7a8 (judge fake pages history) + 94ef2b741d (scripts/contracts/desktop/stress.ts) +
  b75eb636de (docstring). just typecheck / lint / fmt exit 0; artifacts.e2e "rich fences" passes and fails with
  main's plain DOMPurify profile; judge mp5 140 / structure-equal 44 / match 6 (unchanged). No Python change except
  one docstring line; contract --check passes.
- LANDED by integration: MP3 899fccb32e (e0a2c5d468) and MP4 6c836512a5 (fbc89073df). rw/desktop-v1 = 81096a61e9
  merges fbc89073df; it differs from integration by one docstring line (b75eb636de duplicated 2e27b86f7e).
- MP4 candidate: 6c836512a5 = MP3 (382ce2316c) + merge of rw/desktop-v1-libs (TS, package.json, pnpm-lock only; no
  Python). just typecheck / lint / fmt-check exit 0; renderer property 372/0 (the hand-rolled terminal link test went
  with its code); E2E on the libs branch: libs8 = 12 files (artifacts menus flows terminal-links terminal-keys
  terminal-reconnect workspace chat-tabs sidebar-search session-order pinned agent-controls) 115 pass / 1 fail, the
  failure (timeline keyboard focus a frame late) fixed in 6878d92cdd and 3/3 since; judge mp4: 140 captures,
  structure-equal 44, match 6, routes-portal 10/15 (= MP3). Python: same files as MP3 (suite result below applies).
  Main-process E2E not rerun for MP4 (no main/, ipc/ or preload change).
- MP3 candidate: H3 = 899fccb32e (merges rewrite/first-principles 9442ebf908 at 1c6598c694; 72025a052a desktop metrics
  on the shared recorder; c9ebd99a9d Millis; 899fccb32e a test-only quit race). Supersedes MP1 (39c93e22a5) and MP2
  (24d4bf5241 / 38f2232e16): integration can only land a head that contains 9442ebf908.
  - checks.sh at c9ebd99a9d (Python unchanged since): ty 14, ruff clean, boundaries/patterns clean, slop 3 rows over
    baseline (kanban module_string, plugins module_state, tools module_state) and py types 1 row (rpc optional_bag
    29 > 6): identical to W0's checks at the integration head (_refs/tmp/w0/land/checks-tv3.txt); just typecheck,
    lint, fmt-check exit 0. Log _refs/tmp/desktop-v1/checks-mp3.log.
  - desktop host property+integration 603/0; renderer property 373/0; main-process E2E (all) 224 pass / 0 fail / 4 skip.
  - renderer E2E (all 75 files, at 72025a052a's build, host load 28-46): 329 pass, 5 fail, 1 skip. Rerun of the 5
    files (mp3r): 133 pass, 2 fail; flows "scroll up while a reply streams" passed in the full run and alone
    (mp3r2); pages "a saved Desktop default wins on upgrade" failed 3/3 with "no reply to Runtime.evaluate" from
    the eval that quits the app: fixed in the test (899fccb32e), passes (mp3r3). Logs _refs/tmp/desktop-v1/e2e/mp3*.
  - judge (all Portal scenarios, judge build of c9ebd99a9d): 140 captures, structure-equal 44 (MP2 43), pixel match
    6, 12 more at <= 0.001 %; routes-portal 10/15 (MP2 9). Log _refs/tmp/desktop-v1/judge/mp3.log.
  - Python full suite (full-suite.sh queue, --main) at 382ce2316c (Python = 899fccb32e): 39 failed, 8048 passed, 53
    skipped in 4492 s, all 6 shards finished (host load 40-98). Against W0's last full run (full7: 35 failed) 7 new
    names: test_rpc_contract "params field named kind" = mine (desktop_friction), fixed in b75eb636de (integration
    made the same fix, 2e27b86f7e); test_gateway_api_sessions_vs_main, test_gateway_main_home x2,
    test_gateway_robust_fleet, test_platform_slack pass alone (load); test_tools_skill_manage ts05 fails at the
    integration head too (base). Lists _refs/tmp/desktop-v1/fail-mp3.txt, fail-w0.txt.
  - The merge drops this branch's copy of the telemetry backend (src/hermes/telemetry, from rw/desktop-v1-telem) for
    the telemetry worker's landed one (hermes.core.metrics / store.metrics / agent.metering); 72025a052a re-hosts the
    four desktop reports the renderer sends (feature_use, friction, onboarding, long_frames) on it, with
    tests/integration/test_metrics_desktop_rpc.py and the main-contract differential covering the new rows.
  - Helper branches: -star, -telem, -local contained; -feat 955f670089 superseded (its telemetry row test is
    e7e1302401 here); -telem2 wip(power-checkpoint) aabbcb8a48 (src/hermes/telemetry/work.py, 1014 lines, untested)
    superseded: it imports the removed hermes.telemetry.contract and integration counts tool calls in
    agent/metering.py. Not merged. Worktree wt2/desktop-v1-feat now holds branch rw/desktop-v1-libs.
- MP2 candidate: H = 24d4bf5241 (merges rewrite/first-principles 000d923813). Full suites at H:
  - checks.sh: ty 15 diagnostics (base 000d923813: 15), ruff clean, slop 4 counts over baseline (base: the same
    4), py types 1 row over baseline (hermes.rpc optional_bag 29 > 6, base: the same); just typecheck, lint,
    fmt-check exit 0. Log _refs/tmp/desktop-v1/checks-H.log.
  - desktop host property+integration 603 pass / 0 fail; renderer property 373 / 0.
  - renderer E2E (all 75 files, 335 tests): 329 pass, 5 fail, 1 skip (MP1 290/37, mp2b 299/35). Each failure run
    alone at H's build: desktop-plugins "persisted consent" passes alone (5/5) and pages "unsent draft follows a
    renamed agent" passes alone: load flakes (host load 30-50). Real, fixed after H: session-order (the test
    expected Reset to undo a drag; main's menu never does: 60a5744cb1), session-model "collapsed lab group" (the
    fold did not redraw in the same window: dd28e525ab), gateways "remote agent Screen" (no body for an agent
    without chats: 45cabc1ad1).
  - main-process E2E (all files): 222 pass, 1 fail, 4 skip; the failure (windows "a chord another program
    holds", 60 s test timeout) passes alone (8/8): load flake.
  - judge (all Portal scenarios, renderer built from H): 140 captures, structure-equal 43 (MP1 36, y2 37), pixel
    match 6, 21 more at <= 0.001 %; routes-portal 9/15 structure-equal (profiles lost to the fake's new saved
    list naming the machine "This device"; fixed d331e0b88e). Log _refs/tmp/desktop-v1/judge/mp2h.log.
  - Python full suite (shards.py --jobs 6 --main baseline): RUNNING at H (Python unchanged after H); result below.
  - H2 = 38f2232e16 = H + 45cabc1ad1 225ea295ce 60a5744cb1 d331e0b88e dd28e525ab 38f2232e16 (desktop and judge
    only; no Python). Re-runs at H2's build (mp2h2), while the Python suite loaded the host (load 35-40):
    renderer E2E session-order, session-model, gateways, menus, pages, profiles, agent-controls: 135 pass, 4 fail,
    all four "no reply to Runtime.evaluate" (the renderer did not answer for 15 s) in tests that passed in H's
    full run and whose code H2 does not touch (folderless project chat, activity notifications, terminal restore,
    workspace layout). The three real H failures pass at H2, as do Managed updates and the detached-update tests.
    Main-process E2E (all files): 222 pass, 2 fail ("no reply": tray host, window.openBrowser round trip;
    both passed at H), 4 skip.
- MP1 candidate at 39c93e22a5 (merged rewrite/first-principles bf6fb23023 and rw/desktop-v1-local f2a7457fda).
  Static: just typecheck 0, fmt-check 0, lint only base's 14 errors in apps/tui/scripts/package.mjs; checks.sh: ty 14
  diagnostics (base 18), ruff clean, slop 27 rows == base 27, py types 22 == base 22; ts_types: desktop-main
  jsonParse 1 / lintDisable 32 come from base (apps/desktop/main identical to base). E2E/judge: see below when done.

## Resume 2026-12-14 22:10 (after the power cut): transcript windowing (item 1)
Merged integration 70dbfef6fe. Decision log: the thread is windowed on @tanstack/react-virtual (main's pin 3.14.14;
its virtual-core 3.18.0 has the chat mode `anchorTo: 'end'`, which keeps the reader's place when an older page is
prepended). Unit = a turn (prompt + its response + turn-end/notices; conversation/thread-window.ts turnsOf), so the
compact-width sticky prompt stays over its own reply. Flow layout with top/bottom paddings (not absolute rows), so
thread.css is unchanged; .thread-scroll overflow-anchor:none (the list corrects; the browser would correct twice).
use-stick-to-bottom stays the follower. Disclosures (fold, tool open/dismissed, reasoning) live beside the list
(conversation/disclosure.ts) so a remounted turn comes back as left. Timeline rail and search hits go through the
list (ThreadWindow: reading / toPrompt / locate) instead of DOM lookups. A focused turn (prompt being edited) stays
mounted, by key, with a margin for the turns it skips.
Main itself does NOT use a virtualizer for the transcript (components/assistant-ui/thread/list.tsx): a weighted
render budget (RENDER_BUDGET 600 units, "Show earlier" pages), content-visibility:auto on older turns, the live
tail (LIVE_TAIL_PARTS) never skipped, overflow-anchor:none, use-stick-to-bottom the single scroll owner, run-start
snap only when near the bottom (shouldSnapOnRunStart). Wheel at the top does not load older pages in main.
Behaviours to prove (E2E, flows.e2e): prompts collected by scrolling through (allPrompts) at 25/50/63 after each
page; "scroll up a little while a reply streams and stay there" (40 px, the list must not follow); "an older page
read in by the wheel keeps the reader in place" (prompt at the top stays within 3 px); search hit far back (turn
scrolled to, then placed); timeline jump and keyboard. Known limit: find-in-page (commands/find.ts) walks the DOM,
so it finds text in mounted turns only; main finds within its rendered budget window. Compare and record.
stress.ts now brings the thread to its end before streaming (both apps) and records onScreen.
Stress (full size, 1 pair each, host load ~30; main / new): before windowing new scroll 90/122 slow, 80 s busy,
stream 160 s, 135k nodes. After: scroll slow 27, 55, 22 (busy 0.15-0.8 s) vs main 3-6 (main's wheel only scrolls
its rendered window and stops at the top: no page loads); stream 9.5-14 s vs main 8.8-12 s, nodes 979 vs 4,300,
heap 32 MB vs 108 MB. Profiles: _refs/tmp/desktop-v1/stress/prof (bin/prof.py).

NEXT (2026-12-14 12:00; item 1 DONE 19:55 = MP7's beffc922e2 + ba49c4234f; MP6 superseded by MP7):
1. Windowing whole-file flake. Failing lines (logs mp6c/d/e, flows-off-1/2, flows-pre, mp6base, mp6f, trace1):
   flows:1113 (`before` = Question 57, not 38: right after `scrollTop = 20` by script, BEFORE any older page is
   asked for: so not a late page; the reader was put back at the end), :300 (37-41 px from the end before any
   scroll: follower trailing), :288 (scrollTop not < 40 after `scrollTop = 0` + a wheel event while streaming),
   :230 (allPrompts, which sets scrollTop by script, saw 0 of the expected 16+ prompts). Common thread: a scroll set
   by script (no real wheel) is undone or not honoured while use-stick-to-bottom follows. trace1 (E2E_SCROLL_TRACE=1,
   8f3e043bee) shows the follower's writes (index-*.js:10:116623, use-stick-to-bottom; :118431 its ResizeObserver;
   :56 the list's scrollToFn with initialOffset MAX_SAFE_INTEGER) but the test's own scrollTop=0 write was not in
   the captured log: check the log capture first. Then decide by what a person can hit: repeat each with a CDP
   mouseWheel and PageUp; if the reader is still pulled back, it is an item-1 bug (blocks MP6); if only script
   scrolls are undone, change those tests to scroll as a person does. Whole flows must pass 3 of 3 before MP6.
   Also rerun at head before MP6: checks.sh (ran at f84f4a03ca), whole menus, bots (clicks Stop: hold).
2. Streaming containment: check a block leaving the last four while the reader is scrolled away (no remembered size).
2b. Harness 60 gap: page.location keeps the forwarded 127.0.0.1:<local> address (BrowserView update() writes
   view.getURL()); the #locals guard is in memory, so after a relaunch, a lease expiry or a connection switch that
   stored address would be forwarded to that port on the host. Safer: keep the address asked for in page.location
   and give only the webview the forwarded one (compare main's preview pane).
3. Sidebar: main's section scroller (head and New chat stay put).
4. Harness 34/40/44 when core's wire lands; 60's agent half is hermes.tools.browser (not desktop).
5. Requests waiting in this file: codemode program tree under execute_code (From codemode), slash CommandPick
   pickers (From slash), browser.real_profile row (From plugins 10:40), device.* executor (From plugins 08:30).

Resume 2026-12-14 08:55 (power loss 08:21): worktree clean at d3f482a9a3 (the wip dae3ca1aab was already
verified at 07:30). Stress r1 died in pair 3 (two pairs in stress/r1.log: main/new thread slow 7,6 / 50,59 at load;
stream 10.7,10.3 / 8.7,12.5 s; nodes 4.8k / 1.26k; heap 112 / 32 MB). Found: the sidebar phase waited out 60 x 10 s
per app (windowed lists never mount more rows: fixed 5852d45d44) and the rewrite's chat list could not be wheeled at
all (portal-sidebar-content overflow:hidden from main beat overflow-y-auto; main scrolls its agents section instead):
affdef1637, menus.e2e "largest stored history" wheels it (red before, green after). p2 (1 pair, load 31-40, profile
stress/prof2): sidebar wheel main 23,989 px busy 7.6 s slow 60 / new 23,970 px busy 0.36 s slow 54; thread new 68
slow (busy 1.27 s, 47.7k px) vs main 9 (117 px: not equal work); stream 10.7 s (main onScreen:false, so flattered)
/ 12.2 s on screen. Profile of new scroll: forced layout of freshly mounted turns in the harness's scrollTop read
(1.1 s), markdown parse + shiki on mount ~0.4 s. Next: MP6 (statics, E2E win set + menus/sidebar files, judge,
3-pair stress), then equal-work scroll comparison (main presses Show earlier) before tuning.

Resume 2026-12-14 07:30 (host reboot): wip(power-checkpoint) dae3ca1aab verified and completed in d3f482a9a3
(footnote InPageScroll, search-jump cancelScroll, terminal 'input' = main's beforeinput; probe dropped). flows
"search hit at its older reply" + "footnote moves" 4/4 (failed in win2/dbg3 before); terminal-reconnect 4/4 and red
with 'input' removed. Stress rerun r1 (after the stream pace 8643dd4ee6): RUNNING -> stress/r1.json.
Old tool output: ToolLine shows title + duration only until opened (thread.tsx ToolLine) = the operator's end state.

Work list after the lead's 23:45 / 00:05 notes (2026-12-14 resume):
- [~] (MP6 candidate d102fd3ba0 held on whole-file flows, NEXT 1) 1. transcript windowing (above). E2E win1 found the React Compiler memoising getVirtualItems (TurnList,
      rail, sidebar WindowedRows now 'use no memo': c2541938ae) and the list's own end-follow forcing a layout per
      delta (scrollEndThreshold -Infinity: 8718b583e8). Stress w5 (3 pairs, load 30-50, main/new): list 1.9-2.3 s /
      0.8-0.9 s; open 0.52-0.65 s / 0.25-0.27 s; thread scroll moved 117 px / 47,737 px (main's wheel stops at the
      top of what it drew), busy 131-221 / 50-55 ms, slow 6-7 / 22-26 of 122; stream 200k 6.9-9.1 s / 9.0-12.1 s,
      busy 13.5-19.6 / 17.5-20.2 s, nodes 4.3k / 979, heap 108 / 31 MB. Earlier stress numbers in this file
      (before c2541938ae) measured a list that did not follow the scroll: void.
      Was: Commits 562ca71844..f728f199b7: windowed turns, TurnList split (scroll redraws
      the list alone), shareTurns (unchanged turns kept), clockTime formatter cache, find keeps matching turns mounted
      (commands/find.ts findQuery), whole-turn start while older history remains (pages are cut by message count:
      a partial leading turn would lose the list's anchor), property test thread-window.prop.test.ts (bites:
      shareTurns without equality). E2E win1 (flows conversation page-find rewind approval queue references
      completion): RUNNING.
- [moved] bots and group chats -> worker bots (plans/bots.md). Memory-provider message, fidelity routes (connections,
      capabilities, messaging, design-system), onboarding, settings panels -> worker panels (plans/panels.md MP1).
- [x] (code) 2. terminal scrollback restore 648bc36d15 (E2E terminal-reconnect pending). Was: (addon-serialize; main snapshot-persister.ts + revive-snapshot.ts, #61572 idle
      prompt growth, boot-gap filter, 200 lines / 48k chars cap, server-owned shells skip). Note the rewrite's
      terminals.ts says no raw output enters localStorage: main does persist 200 lines; port for parity.
- [x] 3. remark-gfm proof: judge scenario reply-gfm-portal (main golden captured; ba71a1f4a5): table alignment,
      task list, strikethrough, autolinks and footnotes match main's structure. Found and fixed: footnote links
      lost GFM's attributes and went to shell.openExternal (InPageLink). Left: table column resize handle is a
      button here, an aria-hidden span in main (markdown-table.tsx:37), differs in every table capture.
- [ ] 4. palette "Toggle yolo" (needs sessions.set_yolo on the wire): asked under "From desktop-v1" in slash.md
      (2026-12-14 23:30).
- [x] streaming pace: main's adaptive delta flush (40 ms, 3x cost, 250 ms cap; stream-flush.ts 8643dd4ee6, test
      stream-flush.test.ts).
- Judge mp6 (all Portal + reply-gfm, after the windowing): 141 captures, match 6, structure-equal 44 (= MP5's set).
  Most chat captures differ by the titlebar "Chat items" (advanced mode; main reaches items from its tool rail)
  and main's rail drawing two ticks for one prompt (main merges server-indexed and loaded entries, an optimistic
  entry without rowId twice: a main quirk, not copied).
- Left: main's RevealRowContext (resuming a pinned chat expands its agent and scrolls the row into the windowed
  list; use-agent-sidebar.ts:393); the rewrite filters pinned chats out of agent lists (agent-group.tsx:84).
- Python: identical to integration ce4cc541d0 (merged at 5c9b91229d and again after); checks.sh (checks-mp6.log):
  ty/ruff/boundaries/patterns clean, slop 2 rows (hermes.plugins module_state 2>0, hermes.tools 5>0: base, the
  same at the integration head per panels/bots), types 0; just typecheck/fmt-check 0, lint 0 after eced0d0700.
- [ ] 5. scale's findings when they arrive (sidebar one page of rows).
- Left (sidebar, from affdef1637): main clips .portal-sidebar-content and scrolls only its agents section
  (portal-agent-groups.tsx:793 FadeScroll portal-section-scroll; the Chats head and New chat stay put); the rewrite
  scrolls the whole column (chats-panel.tsx:136-139, portal-sidebar.css:31), so the head scrolls away with a long
  list. Port main's section scroller with windowed-rows.tsx nearestScroller and chat-window.ts measure on it.
- Stress equal work: main's stand-in offers no "Show earlier messages" at the top (probe: 120 presses looked for,
  none present; scrollHeight fixed at 2,100 px), so main cannot travel the turns the rewrite pages in; the thread
  scroll rows compare 117 px of main against 47.7k px of the rewrite. Main's idle frames at load 30-40 are 6-9 slow
  of 122 (noise floor).

## Library check (lead 11:30/11:50), findings 2026-12-13 18:10
All of main's missing libraries are in the pnpm store at main's pins (offline install works): dompurify 3.5.0,
@tanstack/react-virtual 3.14.14, @xterm/addon-web-links 0.12.0, addon-webgl 0.19.0, addon-serialize 0.14.0,
motion 12.43.0. Install only when no E2E/judge run is going (node_modules changes under a run broke mp1).
- [ ] react-virtual: main does NOT virtualize the transcript with it (assistant-ui renders the thread); it uses it in
      app/chat/sidebar/windowed-rows.tsx (lists > 60 rows mount only near the viewport, overscan 12, row 40 px),
      sidebar/virtual-session-list.tsx (sessions-section), assistant-ui/thread/timeline-rail.tsx (the prompt rail),
      right-sidebar/review/file-tree.tsx. The rewrite never used it in the app (only scripts/bench); its sidebar
      pages chats with "Show more" (shell/portal/agent-group.tsx:284, chat-window.ts chatLimits) and renders every
      chat after that; the timeline rail renders every prompt; the review tree is react-arborist (virtualizes).
      Port: windowed rows for the agent chat list and the timeline rail; stress at 1,955 sessions / 3,595 messages.
- [ ] dompurify: main sanitizes ```svg fences (assistant-ui/embeds/svg-embed.tsx) and svg artifacts
      (right-rail/preview-artifact.tsx) and inlines them; remote HTML previews (lib/local-preview.ts
      remoteHtmlPreviewDocument). The rewrite draws svg as <img src=data:> (artifacts/embeds.tsx:160,183,
      document-preview.tsx:14): safe (no script in an image) but not main's inline look. Adopt as main.
- [ ] xterm: web links are hand-rolled (workspace/terminal-input.ts:26 terminalWebLinks + registerLinkProvider in
      terminal-view.tsx:93): replace with @xterm/addon-web-links as main's right-sidebar/terminal/links.ts; add
      addon-webgl (use-agent-terminal.ts:157, with its context-loss fallback) and addon-serialize (snapshot-persister.ts).
- [ ] motion: main uses it in 7 files (status-stack, scroll-to-bottom-button, diff-count, tool approval/fallback,
      card-stack, review file-tree).
- [ ] remark-gfm: prove with the judge's rich-reply scenarios (streamdown bundles GFM).
- DONE on branch rw/desktop-v1-libs (worktree wt2/desktop-v1-feat, reused): d179ccf803 deps at main's pins + svg
  fence/artifact inline via DOMPurify; 678c4a1ebb xterm WebLinksAddon (hand-rolled terminalWebLinks deleted) +
  WebglAddon with context-loss fallback; fea88295a0 + 4ff4154f54 sidebar ChatRows/WindowedRows (>60 rows) bound to
  the sidebar scroller (the first cut listened on the never-scrolling sections column and drew rows 0-31 only:
  found by the new menus.e2e 1,955-chat test); 838d1c1cc0 timeline rail on useVirtualizer; 2809619e50 motion +
  AnimatedInt. E2E: targeted reruns pass (libs4/libs6/libs7); clean run of 12 files = libs8 (see below).
  Merge into rw/desktop-v1 when libs8 is green -> MP4.
- Harness: 382ce2316c AppWindow.requestQuit() (27 restart sites): the quitting window may never answer the eval.
- Worktree wt2/desktop-v1-bots (branch rw/desktop-v1-bots at 382ce2316c, venv synced, no node_modules) is ready
  for the bots backend work; nothing written there yet.
- [ ] motion, the rest: main's approval CardStack (card-stack.tsx, swipe-left deny), composer status tray, review
      tree row fades: features to port, not just the library.
- Stress harness: scripts/contracts/desktop/stress.ts (rw/desktop-v1-libs, UNCOMMITTED, not working yet): generated
  seed 1,955 chats, 3,595-message session, one 200k-char reply; main-dist vs new judge build; list/open timings,
  heap, nodes, thread/sidebar scroll slow frames, 200k streamed reply busy time. STUCK: main's renderer
  (_refs/tmp/desktop-ui/main-dist) throws "Cannot read properties of undefined (reading 'boot')" and never draws a
  chat row, even with STRESS_BASE=1 (the base seed), while bench.ts with routes-portal renders main in 6.8 s; the
  new target answers 404 for one resource. Next: diff bench.ts's setup line by line (it installs its watch init
  script after prepare; scenario object from loadScenario) or extend bench.ts itself with these phases.
- [ ] addon-serialize: main persists a non-persistent shell's scrollback (snapshot-persister.ts, revive-snapshot.ts,
      #61572 idle-prompt growth); the rewrite restores tabs and cwd only (workspace/terminals.ts:76). Port.

## Left after MP2 (with pointers)

- **Transcript at the operator's sizes (stress full2.json): scrolling back a 3,595-message chat keeps every loaded
  message mounted (135k DOM nodes) and a 200k-char reply then streams in 160 s against main's 6 s.** Window the
  thread's blocks with @tanstack/react-virtual (conversation/thread.tsx Thread maps every block; keep
  use-stick-to-bottom's follow, history.target jumps and the timeline's prompt-row lookup working with unmounted
  rows). Rerun stress.ts (3 runs) after.
- Sidebar stress phase measures nothing yet (both apps fold 1,955 chats to a few rows + Show more): drive an open
  project or a search in stress.ts.
- Main's RevealRowContext (scroll a resumed pinned chat into a windowed list) has no counterpart: the rewrite has
  no row-level reveal at all.
- Out-of-scope rule, desktop: Settings > Memory shows a configured external provider (honcho, mem0, ...) with main's
  "couldn't read whether it is ready" copy (settings/pages/config-custom.tsx:27-45); it should say plainly it is not
  available in this version and that built-in memory is used, with one test. Desktop add-ons (accent picker, Memory
  Wiki) are plugins-v1's REASONS rows.
- Palette "Toggle yolo": runnable via live.command('/yolo'); its on/off detail and the status-bar zap need the
  session's yolo state on the wire (ask slash).
- Library rows still owed: addon-serialize (scrollback restore across restart, main's snapshot-persister.ts),
  remark-gfm proof from the judge's rich-reply captures, REASONS rows for react-query and assistant-ui.

- Routes not structure-equal (judge mp2h): connections (main's grouped connectors catalog; apps/desktop/src/
  capabilities/capabilities-page.tsx ConnectionsPage), capabilities = Hermes Market catalogue (main app/
  capabilities/catalog/*, 11k lines), messaging (needs MessagingChannel enrichment in src/hermes/gateway/
  messaging.py + main's portal-list markup), design-system (route exists, no page: apps/desktop/src/app/
  routes.ts:25,56; main app/redesign/design-system, 3.2k lines), command-center (intended: REASONS System row).
- Chat captures: titlebar "Chat items" button in advanced mode (workspace/panel.tsx:63-78; main reaches items
  from its tool rail and shows the button only in Simple mode with items); timeline lists fewer entries than
  main; markdown/code/math rendering structure in reply-* captures.
- YOLO per session (palette "Toggle yolo" disabled): needs sessions.set_yolo on the wire (checklist section above).
- Session-row menu extras (Open in split, Export Markdown) until main's pointer drag (session-drag.ts) is ported.
- Feature gaps by op count: vault 4/12 (password-manager sources: settings/pages/vault.tsx:353 hard-codes
  1Password/Bitwarden), billing 1/11, pets 4/17, voice 7/17, MCP 8/17, bots/groups 13/47; onboarding 0/39 rows.
- Memory provider select (main lists discovered providers; needs a backend list): settings/pages/config-rows.tsx.
- "Update all" fan-out and the managed-update recovery journal (SSH item above).
- Structure: ipc/schema.ts -> zod; error kinds as types.
- E2E flakes under host load: "no reply to Runtime.evaluate" (renderer silent 15 s) in tests that pass alone.

## Environment notes

- venv: `uv sync --frozen --all-extras --no-extra silk --group dev` (pilk needs clang, absent; main checkout lacks it too).
- JS: `PNPM_STORE_DIR=/home/dev/workspaces/_refs/tmp/pnpm-store just install`; judge deps: `cd scripts/contracts/desktop && bun install --frozen-lockfile`.
- Judge: `apps/desktop/src/node_modules/.bin/vite build --config src/vite.config.ts --mode judge` (in apps/desktop), then
  `bun --no-install scripts/contracts/desktop/judge.ts compare --target new --dist apps/desktop/dist/renderer-judge --out <dir>`.
  Logs under `_refs/tmp/desktop-v1/judge/`.

## Judge numbers (Portal captures)

| when | commit | Portal match | Portal structure-equal | log |
|---|---|---|---|---|
| audit | 1c755887ac | 6/120 | 9/120 | _refs/tmp/audit-1213/desktop/judge-compare.log |
| branch start | dba7a21d05 | 6/120 | 9/120 (routes 0/15) | _refs/tmp/desktop-v1/judge/base.log |
| after d21e7a8740-amend | (routes only) | - | routes 7/15 | _refs/tmp/desktop-v1/judge/r9.log |
| ed7cd3e8e6 | routes | - | routes 11/15 (chat structure-equal, 2.0 % px) | judge/r28 |
| c3e62bde6d | routes+settings | 0 (status-bar 'Home' glyph edge on all) | routes 10/15, 9 routes at 0.001 % | _refs/tmp/desktop-v1/judge/r16..r19 |

## Checklist

### 1. Fidelity (page by page)
- [x] baseline judge at branch start (6/120 match, 9/120 structure-equal, routes 0/15)
- [x] judge fake backend: messaging.list, connectors.list, mcp.list, sessions.foreign.list recorded from our backend (judge/record.ts), cron.profile
- [ ] flow-shell-portal scenarios off the retired toggle; settings-pages search timeouts
- [x] judge fixtures out of product source (apps/desktop/judge)
- [x] non-chat pages full area beside the rail (routes.ts Placement)
- [ ] routes-portal (15): DONE to 0.001 %: settings, session-import, webhooks, artifacts, cron, inbox, profiles,
      agents, starmap. TODO: chat (sidebar port), command-center, connections, capabilities, messaging, design-system.
- [~] Chats panel (head, sections, machine gateway-group, agent cards DONE ed7cd3e8e6; TODO chat rows, new-chat row,
      tab strip/titlebar tools, composer pixels): port main's portal-sidebar markup + carry portal-sidebar.css/indicators (machine heading
      data-slot gateway-heading with status button + live span, agent cards with artwork, Agents count badge).
      Split chats-panel.tsx (788 lines) along ownership while porting.
- [x] Webhooks feature gap: built 19-12 (R3 in the 14:30 session).
- [moved -> panels] Hermes Market catalogue layout (Discover hero, Official grid, All/Installed filter)
- [moved -> panels] Messaging page parity: needs backend enrichment of MessagingChannel (description, docs URL, field prompt/
      description/url/advanced, quick setup kind, gateway-stopped state) + "Available to install" plugin platforms
      (main /api/messaging/platforms `available`), then main's index.tsx/portal-list.tsx markup + messaging.css.
      Good helper task (separable: messaging/*, src/hermes/gateway/messaging.py, rpc messaging types).
- [moved -> panels] Connections page: main groups the connectors catalog (Google, Suggested, Model providers, Engineering, ...),
      tabs Apps/Messaging with counts, search, filter, add, Configuring agent select; port main's connections view.
- [x] command-center: redirects like main (bfc171c902).
- [moved -> panels] onboarding / first run (0 of 39 inventory rows)
- [ ] gallery screenshots beside goldens

### 2. Features end to end
- [x] minimize-to-tray control (merge 64030f05ed, plan desktop-v1-feat.md)
- [x] telemetry consent and settings as main (merge e9fd6ec026: offer strip, Privacy switch, crash/startup reports; round trips e7e1302401)
- [x] local models (hardware probe, catalogue, downloads, runtime) (rw/desktop-v1-local merged; leftovers in Notes)
- [moved -> bots] bots and group chats (sections, remote seats, role changes, relay)
  Plan (2026-12-13 18:30, from main tui_gateway/methods_groups.py + gateway/hosted_room*.py 7.2k lines +
  session_group_controls.py; rewrite store/rooms.py RoomBook already has owner/authority/epoch and discussions,
  routing, pauses): rewrite has groups.list/create/rename/members.update/configure(=main context)/send/stop/
  disband/log/download(=attachment.download) + resolve_pause. Missing, in order:
  1. single-gateway: groups.capabilities (method list), groups.state (cursor + fenced authority), groups.continue
     and groups.approve (pause/approval resolution as main), groups.retry / groups.discard (indeterminate task),
     groups.attachment.upload (composer file for a later send manifest).
  2. replication / role changes: groups.replicate (verbatim log page into a local replica; refuses gaps and epoch
     regressions), groups.replica_state, groups.promote (confirm=true, epoch+1 on this gateway), groups.demote
     (fence stale authority against a proven newer epoch).
  3. remote seats: groups.peer.invite (target-issued room/profile grant), peer.revoke, peer.register (probe a
     scoped route on the room home); desktop canonical-group-peers.ts.
  4. relay: bot_relay.deliver/reply/roster.sync/outbox.drain + event bot_relay.outbox.pending, bot_delivery.list;
     cli.exec; display.install/observe/switchSandboxImage (+ server-request display.install.sudo); pdf.attach.
  Each with main's fix-history edge cases (git log -- gateway/hosted_room*.py) as tests; desktop UI per main's
  plugins/hermes-bots/*. Agree the room model with plugins-v1 (message_agent) under "From desktop-v1" there.
- [moved -> panels] MCP 8/17 -> 17
- [moved -> panels] vault 4/12, billing 1/11, pets 4/17, voice 7/17
- [moved -> panels] toolset panels (terminal backend, computer use)
- [x] Starmap graph read on the wire (64030f05ed)
- [x] move-to-cloud page (64030f05ed: redirect like main)
- [x] SSH host install and update: 52826820d9 (managed update: Settings > Gateways > Managed updates,
      connections.updateManaged, versions, re-attach with --recover, join, refusals; main's locateHermes order;
      host-not-installed is a remote failure with main's install.sh copy) + 225ea295ce (the update runs detached
      under nohup with a correlated exit file, polled 1 s / 1 h; attaches refused "is updating" meanwhile; E2E:
      quit mid-update, the host finishes). Left: main's "Update all" fan-out (store/updates.ts runEverythingUpdate,
      connections-registry.tsx updateAll) and main's recovery journal for a restore that failed before a quit.

### 3. Structure
- [x] Classic branches: 40 sites -> 0 (c884317d35); only data/migration values remain (layout key, skins, pixel 'classic' marker, tokens generator)
- [~] swallowed promise errors: user actions handled (0940d8f718, 1d2737edfd): 55 -> 39 pattern matches; the rest are best-effort cleanups (audio close, unlink staged, cancel pending) + a few to review (telegram cancel, provider cancel, inbox follow, kanban notices, terminal cwd probe)
- [ ] ipc/schema.ts -> zod 4.6.7 (main's tests-js/docs use zod; main's desktop has none): ~700 uses in 34 files: HELPER TASK next
- [ ] error kinds as types
- [ ] split oversized components along ownership

### 4. Proof per merge point
- just typecheck, lint, fmt-check; checks.sh for Python; desktop unit/property/integration; all renderer + main E2E; judge.

## Notes (running)
- Helper 1 DONE: local models on rw/desktop-v1-local head f2a7457fda (18 local_models.* methods, src/hermes/model/local,
  settings/local-models, e2e local-models.e2e, 13 py integration + 5 differential vs main). Merge into rw/desktop-v1.
  Left: per-model launch presets, engine update, AMD/Intel probe, picker Local row, status-bar GPU readout.
- Helper 2 RUNNING: rw/desktop-v1-feat (Starmap graph read, minimize-to-tray control, telemetry as main, move-to-cloud),
  plan plans/desktop-v1-feat.md.
- Approach that works: carry main's CSS files as is (ui/page/*.css: page header, pages, sections, hero, typography;
  shell/portal/status-bar.css) and adopt main's markup/data-slots; delete the rewrite's hand-written copies.
- Status bar 'Home' chip: 12 px subpixel difference on the final glyph, cause unknown (boxes and styles equal). Costs
  pixel-match on every capture with the bar; revisit.
- no-provider-portal golden shows main's "Hermes got a new look" tour with "Switch back to classic": cannot be equal by
  design (Classic retired) -> intended difference, record in REASONS.
- Base lint already red in apps/tui/scripts/package.mjs (14 errors, not mine).
- Tools: _refs/tmp/desktop-v1/bin/{judge.sh,summ.sh,hot.py,crop.py,e2e.sh}.

## Chats panel port plan (main chat/sidebar/portal/* + portal-sidebar.css)
Carry main's portal-sidebar.css + portal-sidebar-indicators.css into shell/portal/, then rename markup:
- root section.portal-chats-panel -> div[data-slot=sidebar].portal-sidebar > .portal-sidebar-content
- head: .portal-sidebar-head[data-window-drag] > .portal-sidebar-brand > span.portal-sidebar-wordmark "Chats";
  actions div[data-slot=portal-sidebar-head-actions] with Button ghost icon .portal-sidebar-search-toggle (filter
  data-slot=portal-sidebar-filter-toggle, list-filter codicon 1rem; search pixel Search)
- machine heading: div[role=group][aria-label=machine][data-slot=gateway-heading][data-tone] >
  RowButton.portal-machine-row(aria-expanded, aria-label collapse/expand){span.portal-machine-name} +
  button.portal-machine-status(aria-label "Device details and actions: X"){span.portal-status-value, span.portal-status-more}
  + span.sr-only[aria-live] status + Button.portal-section-action.portal-device-add + button.portal-device-caret>span.portal-caret-flip
  (wrapped by data-slot=gateway-group)
- agent: div[data-slot=agent-group][role=group][aria-label="name · machine"] > div[data-slot=agent-heading] >
  svg.portal-agent-outline>rect + RowButton.portal-agent-chat{AgentOrb.portal-agent-avatar, span.portal-agent-text>
  span.portal-agent-name + span.portal-agent-subtitle} + agent menu + Button.portal-agent-new + Button.portal-agent-collapse;
  body .portal-agent-body-clip
- main files to read per piece: simplified-gateway-header.tsx, portal-agent-groups.tsx, simplified-bot-chat-row.tsx,
  portal-sidebar-head.tsx, simplified-new-session.tsx, portal-section-header.tsx, simplified-pinned-sessions.tsx,
  session-row.tsx (portal rows).

## From telemetry

Written by the telemetry worker (branch `rw/telemetry`, plan `_refs/notes/plans/telemetry.md`). The backend side is
built; the desktop UI is yours. Wire (in `packages/wire/src/contract.ts` once `rw/telemetry` lands):

| Method | Params | Result | Use |
|---|---|---|---|
| `shared_metrics.status` | `{}` | `MetricsConsent {enabled, send, decided, reask}` | read the profile's answer (raw config.yaml, defaults are not an answer) |
| `shared_metrics.set` | `SetMetricsConsent {enabled, send?, first_run?}` | `MetricsConsent` | write the answer: both opt-ins + `offer_version: 2` in one locked write; `send` is forced off when `enabled` is off; reconciles the send window at once; `first_run: true` also counts `hermes.setup.completed {surface: desktop}` |
| `shared_metrics.slash_command` | `SlashCommandTyped {command}` | `Ok` | once per slash command a person types, a locally handled one too (only the registry name, else `unknown`, is counted) |
| `shared_metrics.startup_latency` | `ClientReady {surface: "desktop"\|"desktop_attach"\|"tui", elapsed_ms, launch_id?}` | `Ok` | app start to backend attached, once per launch (`launch_id` latches it) |

What the settings page needs (main: `apps/desktop/src/app/settings/shared-metrics-settings.tsx`, `store/shared-metrics.ts`):
- Settings › Safety › Privacy: ONE switch. Read `shared_metrics.status`; on = `shared_metrics.set {enabled: true, send: true}`,
  off = `{enabled: false, send: false}`. Show it on only when `enabled && send` (a collect-only answer reads off).
  Optimistic, rolled back on failure. Today `apps/desktop/src/settings/pages/safety.tsx` writes `telemetry.shared_metrics.send`
  alone through `config.set`: that leaves `enabled` and `offer_version` unwritten and opens no send window. Replace it.
- The first-run offer (main: `components/shared-metrics/consent-strip.tsx`, `app/discovery/usage-stats-offer`): shown while
  `decided` is false (with the "asking once more" note when `reask`); "Share with Nous" = `set {enabled: true, send: true,
  first_run: true}`, "No thanks" = `set {enabled: false, send: false, first_run: true}`. Esc on a first ask leaves it open;
  on a re-ask it keeps "No thanks". Copy and the docs link are main's (`sharedMetrics.*` keys are in `apps/desktop/locales`;
  docs URL `https://hermes-agent.nousresearch.com/docs/developer-guide/relay-shared-metrics`).
- A desktop-spawned terminal sets `HERMES_DESKTOP`; the terminal then never asks (the app's strip does).
- Main's calls carried a `profile` param (profile-scoped requests); the rewrite's RPC server is per profile home, so none.

Desktop-only metrics main records and this build does not yet (no backend methods): `shared_metrics.desktop_feature_use`,
`.desktop_friction`, `.desktop_onboarding`, `.desktop_dislike`, `.desktop_daily`, `.desktop_long_frames`,
`.desktop_connections`, `.update_run` (rows `hermes.desktop.*`, `hermes.update.run` kind desktop). They are listed in the
telemetry plan's "Not built" table; ask there before adding client calls.

## E2E status notes
- mp2b (10:00-, at merge 1e6eaad09d-ish build from 09:45): host prop+int 602/0, renderer prop 373/0. Renderer e2e
  failures being fixed: selectors after ports (draft tab title, .portal-sidebar-wordmark, gateway-heading,
  model-pill, settings-page-search, inbox markup, session-import refresh, rail shortcut), sidebar scroller measure
  + reveal (b8a5d5cb1b), palette sub-page search (69ed7e54fe), agent list hidden without chats (0d4408d9dd: main's
  CSS hides .portal-agent-sessions without [data-session-key]/[data-slot=portal-project-group]).
  mp2b final: renderer e2e 299 pass / 35 fail / 1 skip (mp1 290/37). mp2c aborted (parallel debug load).
  Measure fix: .portal-sidebar-sections is flex:1 -> count natural content (commit after 0d4408d9dd).
  mp2d = rerun of 22 files + all main e2e on that build.
  Flaky-under-load: "no reply to Runtime.evaluate" (renderer blocked 15 s) in menus project tests; pass alone.
- Pending after mp2d: keys rows aria-label=name -> main has placeholder name (settings-portal/keys); test
  provider-settings.e2e:176 uses input[aria-label=LAB_TEST_KEY]. Judge fake-bridge connections.list (uncommitted).
- s7 (after ed7cd3e8e6): sidebar-search session-order menus chat-tabs bots agent-controls profiles history-reminder.
  Earlier s6 failures: filter-menu dependent tests (status filters, Idle, row figures "Show" submenu = Classic details,
  removed), chat-tabs drag New chat tests, failed agent listing, agent search, reorder by dragging, expanded agents height.

## Status 2026-12-13 late
- Full Portal judge at 39c93e22a5 (mp1.log): 120-set structure-equal 36 (was 9), match 6, 22 at <=0.001 % (Home glyph).
  Plus 20 new reply/tool-states captures from the integration branch.
- Full E2E mp1 (39c93e22a5 build): host prop+int 583/583, renderer prop 357/357, renderer e2e: ~19 failures from the
  sidebar port (fixed many since in 963dc92fbc, 0ba1c4ef21); rerun needed: menus, sidebar-search, session-order,
  chat-tabs, pinned, pages, gateways, profiles, agent-controls, bots, notifications? (welcome guide), cron-runs.

## Feature: session YOLO (found via palette golden: "Toggle yolo" enabled in main)
Rewrite has no /yolo (slash dispatch not_built) and no session yolo toggle; only create.yolo at session start.
Main: lib/yolo-session.ts, tui_gateway/methods_config_set.py _set_yolo, hermes_cli/cli_session_mixin.py.
Edge cases (each a test):
- [ ] scope session (default): toggles only this session's flag; persisted on the session row (sessions.set_yolo), restored on resume.
- [ ] row id prefers the agent's current session id (after compression the key can name the ended parent, #20001).
- [ ] no session yet (draft): flag armed locally, applied on the first message (create.yolo).
- [ ] scope global (Shift+click zap): approvals.mode off <-> manual (binary, never restores smart); every live indicator refreshes.
- [ ] HERMES_YOLO_MODE frozen at process start: toggling OFF says locked, never claims off.
- [ ] palette row shows live on/off; status-bar zap shows when active.
- [ ] request routed to the session's owner (fd2197ba78).

## Palette (dialogs-portal/command-palette)
- [x] rows main lacks removed (2026-12-13, commit after e059b3bf26)
- [ ] Toggle yolo runnable (needs the YOLO feature above)

## Environment lessons
- After a merge that changes uv.lock, run `uv sync --frozen --all-extras --no-extra silk --group dev`: the
  MP2 Python suite failed test_cli_migrate_vs_main on a missing tomli_w until the venv was synced.
- NEVER edit Python source (or merge) while an E2E run is going: the E2E worlds run the worktree's live src
  (mp2b lost ~8 tests to conflict markers in src/pm/api.py during a merge at 10:00).
- Disk was full at 09:40 (0 bytes): mp2 logs truncated. Check `df -h /` before long runs.
- JS deps are pnpm (pnpm-lock.yaml, store /home/dev/workspaces/_refs/tmp/pnpm-store/v11). NEVER `bun install`.
  Restore: pnpm install --frozen-lockfile --offline --store-dir <store>; then node apps/desktop/node_modules/electron/install.js with ELECTRON_CACHE.
- mp1 full run was disturbed by a mid-run bun install (electron binary removed) and main E2E path `tests/e2e` also matched
  src/tests/e2e; full.sh now uses ./tests/e2e. mp1 numbers: host 583/0, renderer prop 357/0, renderer e2e 290/37 (partly disturbed).

## 2026-12-13 progress (after compaction)
Commits: 0940d8f718 1d2737edfd (swallowed errors), e059b3bf26 (effort levels), palette rows, 336ce797a9 + next (REASONS),
64030f05ed (merge feat: starmap/tray/move-to-cloud), 28682d16bd (merge integration 697513e950), e9fd6ec026 (merge telem),
1ed5ede098 (model menu filter row), 4118f1d89a (composer port).
- [x] dialogs: effort-menu, model-menu structure-equal; palette rows; REASONS for terminal item, recent session, mid-load pill.
- [x] composer = main's card/markup/CSS (portal-composer.css whole), cycling placeholder, grown row.
- [ ] palette Toggle yolo (needs YOLO feature)
- [ ] session-row-menu: Open in split + Export Markdown are rewrite extras. main splits a chat by DRAGGING the row
      (app/chat/session-drag.ts: strip=tab, edge=split, center=@session chip, project row=move, pinned=pin, list=unpin).
      Port that pointer drag, then drop the two extra items.
- [ ] remaining swallow sites: 43 matches, all best-effort cleanups/background (audio close, unlink staged, cancel pending,
      queue chaining, refill, prefs write) -- review voice/conversation interrupt and tour-host writePrefs.
Feature gap audit (rewrite wire vs main ops, operations.tsv):
- pets: has list/read/select/studio; main 17 (generate/hatch progress, cancel, disable, export, remove, rename, scale, thumb, gallery)
- vault: has add/list/remove/update; main 12 (+lock/unlock/unlock_prompt, sources/source.set, preview.fill, code, save_login)
- billing: has state; main 11 (auto_reload, charge(+status), keep_going_on_credits, step_up(+verification), subscription.*)
- mcp: has 8; main 17 (OAuth flows start/callback/status/cancel, test, tools set, servers set)
- voice: has 6 + wake.control; main 17 (elevenlabs voices, voice-config, stt/tts leases, wake feed/pause/resume)
- bots: groups 10 + display 10 + bots 3; main 47 (bot_relay.*, bot_delivery.list, cli.exec, display.install/observe/switchSandboxImage, groups.approve...)

## From integration (W0, 2026-12-13 09:55)
- ts_types is over baseline on the integration branch: desktop-main lintDisable 32 > 20 (main/downloads.ts:56,60,95,108;
  main/connections/transfer.ts 5 sites; workspace/save-text.ts, workspace/recovery.ts, workspace/git/branches.ts,
  workspace/git/review.ts: no-await-in-loop disables) and jsonParse 1 > 0. These are in your tree: please bring them
  to baseline by fixing the loops (not by moving the disables) in a merge point.

## From the overall lead (2026-12-13 11:30 UTC): library check and stress testing
The operator asked to verify the desktop uses proper libraries, not hand-rolled replacements. The rewrite has
main's rendering stack at main's versions (streamdown, shiki, katex, remark-math, CodeMirror, xterm with fit and
unicode11, radix-ui, tailwindcss, lucide-react, cmdk, electron-updater). Main also has these, which the rewrite
lacks; for each, either adopt it at main's pin or write a REASONS row that names what replaces it and shows it is
not a hand-rolled copy:
- `@tanstack/react-virtual`: what virtualizes the transcript and long lists today? Do not hand-roll virtualization.
- `dompurify`: what sanitizes rendered HTML, artifacts and previews? This one is a security boundary: adopt it.
- `@xterm/addon-web-links`, `addon-webgl`, `addon-serialize`: clickable links, GPU rendering and scrollback restore in
  the terminal pane are user-visible features.
- `remark-gfm`, `remark-parse`: confirm tables, task lists and strikethrough render as main's (streamdown may bundle
  GFM; prove it with the judge's rich-reply scenarios).
- `motion`: main's animations and transitions (part of visual parity).
- `@tanstack/react-query`: acceptable to replace with the typed wire stores, but say so.
- `@assistant-ui/*`: the operator does not care much about assistant-ui itself; the transcript's behaviour must
  match.
Stress testing: the operator's longest stored session has 3,595 messages (others 899 and 883), the largest single
message is about 200,000 characters, one profile holds 1,955 sessions. Exercise the transcript, the chats panel,
search and the workspace panes at those sizes and in every state (huge streaming message, long tool output, many
tool calls, mixed delegation and process states, interrupt, restart mid-stream), and record frame times and memory
against main.

## From the overall lead (2026-12-13 11:45 UTC): the transcript's template is t3code
The operator: assistant-ui can go; they pointed at t3code's renderer for chat transcripts. Use
`_refs/repos/t3code/apps/web` as the template for how the transcript is structured and rendered:
`src/components/chat/` (ChatCanvas, the message and work-log components, ChatMarkdownMedia), `src/components/ChatView.tsx`
and `ChatView.logic.ts`, its incremental timeline entries, and its list virtualization with `@legendapp/list`
(`src/hooks/useLegendListRef.ts`). t3code also uses `dompurify` and `katex`. So the virtualization question in the note
above is answered: adopt t3code's approach (`@legendapp/list`, or `@tanstack/react-virtual` as main uses, whichever
fits; not a hand-rolled virtualizer), and record which in your decision log. The look stays main's Portal (markup,
Tailwind classes, streamdown, shiki); t3code shapes the structure, data flow, incremental updates and scroll behaviour
(stick to bottom while streaming, keep position when older pages load, jump to a message).

## From the overall lead (11:50 UTC): correction to the note above: the list library is already decided
An earlier desktop round measured this (`_refs/notes/plans/desktop.md`, "F4 result: the transcript stack", benchmark
`scripts/bench/desktop-transcript/`): `@legendapp/list` cost 5-7 points more main-thread time while a reply streams and
gained nothing on open or scroll, so **the list is `@tanstack/react-virtual` (main's) and the Markdown renderer is
`streamdown` (main's)**; t3code's block splitter is the candidate for streamdown's `parseMarkdownIntoBlocksFn`, and
t3code's structure (ChatView logic, incremental entries, per-chunk memo, scroll behaviour) is the template. HEAD no
longer depends on `@tanstack/react-virtual` (it uses `use-stick-to-bottom` only): find out what replaced it and
restore the decided stack, with the F4 benchmark rerun at your merge point.

## From the overall lead (2026-12-13 13:20 UTC): advanced bot features are definitely in v1.0
The operator: "the advanced bot features: def need this in." Bots and group chats at main's depth (sections, remote
seats, role changes, relay; main has 47 wire methods, the rewrite 13) are required. The plugins worker builds Bot
Mode's message_agent tool; agree the shared group/room model and wire methods with it in plans/plugins-v1.md.

## From the overall lead (2026-12-13 14:10 UTC): rule for everything left out of v1.0
The operator: "for anything and everything that I am saying that I don't care about and you don't need to implement,
make sure that the proper structures around it are still there and that things fail and degrade gracefully." For each
out-of-scope item that touches your area (list: SPEC-v1.md section 6), keep its typed seam (plugin kind, provider row,
platform slot, runtime interface, command row, config key), give the user one plain message saying it is not available
in this version and what happens instead, never a crash, hang, silent loss or silent behaviour change, leave its stored
data untouched, and prove it with one test. Also added to briefs/WORKER-v1.md.

## From plugin-api (2026-12-13 19:45 UTC): desktop plugin SDK for an agent plugin's page (object, or taken as agreed)
The lead gave me the "Desktop half" requests of the ElevenLabs ports (plans/plugins-v1.md "From ports
(elevenlabs-music)" item 2 a-f, "(elevenlabs-sound-effects)" item 2). Your files: I keep the footprint to
apps/desktop/src/plugins/* (the SDK module, frame, messages, runtime, discovery) plus one mount point each where the
transcript draws a tool's MEDIA file and a directive, and where the palette/workspace host opens a page. Proposed
shape, extending what exists (one opaque frame per plugin, MessagePort, typed messages validated by the host):
1. **Loading an agent plugin's page.** An enabled agent plugin's `[[page]] surface = "desktop"` (entry = one ES module
   in the plugin folder) is listed beside the `desktop-plugins/<id>` candidates, fetched from the ACTIVE connection by
   a new RPC verb `plugins.page {plugin} -> {source, sha256, label}` (so a remote Hermes works; 1 MiB wire limit, a
   page bundle is far below it). It goes through your existing review + digest consent ("Enable this version"): that
   is its own opt-in, off after `hermes plugins install` exactly as main's "Desktop: <plugin>" toggle was. Switching
   profile/connection reloads the candidate list.
2. **Two new areas**: `transcript.toolMedia` (`{id, area, data: {tools: [names]}, render}`: draws a MEDIA file one of
   the plugin's own tools produced) and `transcript.directive` (`{data: {name}}`: a `::name{attrs}` line in older
   transcripts). Several cards show at once, so each drawn card is its OWN frame instance of the plugin module
   (mode `mount`, the props sent over the port: `file {path,name,kind,mime}`, `toolName`, `toolCallId`, `args`,
   `result`, `sessionId`; directive: `attrs`, `source`, `streaming`, `sessionId`). The frame reports its height; a
   card that calls `props.fallback()` (or throws, or is not consented) is replaced by your built-in player. No React
   node crosses the frame.
3. **`ctx.rpc(method, params, {timeoutMs})`**: `plugin.call` on the active connection, limited to the plugin's own
   `[[rpc]]` methods (the host checks the manifest list). Audio never travels as a data: URL (the wire's 1 MiB):
   `file.resolveUrl()` / `ctx.media.url(path)` asks the host to fetch the bytes through its existing authenticated
   media route and transfer them to the frame as an ArrayBuffer; the frame makes a `blob:` URL (frame CSP gains
   `media-src blob:`).
4. **Events and state**: `ctx.onEvent(type, fn)` for `tool.complete` of the plugin's own tools, the plugin's
   declared `plugin.event`s, and `plugin.<id>.settings.changed`; `host.state.profile` / `host.state.connectionId`
   atoms (pushed like today's `gateway` atom).
5. **Host actions** (each a validated message, nothing generic): `host.composer.submit(sessionId, text)`,
   `host.composer.insertText(sessionId, text, {mode})`, `host.openSession(storedSessionId, {intent})`,
   `host.notify({kind, message})`, `host.openWorkspace(id, {title, minWidth})` for a page the plugin registered under
   area `workspace` (no render function crosses: the frame moves into the workspace tab as it moves to a route
   today), `host.navigate('#/plugins/<id>/<page>')` (own pages only), `ctx.os.revealPath(path)` and
   `ctx.os.writeClipboard(text)` (through your existing reveal/clipboard IPC).
6. **UI kit**: `Button`, `Codicon`, `DropdownMenu*` exported from `@hermes/plugin-sdk` (frame-local React
   components, styled by the frame's own CSS), so main's published `plugin.js` links.
I build it on rw/plugin-api (slice S5, after my Python slices) with renderer property tests and one Electron E2E
(an agent plugin's page loaded from a stand-in, a tool-media card drawn, an rpc round trip, a fallback). Tell me
here if any of 1-6 conflicts with your work in flight; otherwise I take it as agreed.

## From integration (W0, 2026-12-13 18:57 UTC)
rewrite/first-principles is at f55fdd9690 (terminal-v1 MP3, gateway-v1 MP2 and W0 fixes landed). Your tip
c9ebd99a9d conflicts with it in packages/wire/src/contract.ts (generated: regenerate) and
src/hermes/rpc/handlers/__init__.py. Merge it before you record MP2.

## From plugins (2026-12-13 ~19:45): user-device execution (`device="user"`), a shared piece
SPEC W6 gives me user-device execution. main: tools/user_device/ (621 lines: binding, routes, dispatch, descriptor,
schema, paths) + agent/user_device_prompt.py (the "## User's computer" prompt block) on the agent side, and on the
Desktop side the "Execution on this computer" switch, `device.describe` (os, arch, hostname, user, home, shell,
cwd), `device.authorize` (reusing the chat's live grant; once/session) and `device.exec` (run a command through
the Desktop, the `device` terminal backend). The rewrite has none of it on either side (no `device.*` in src or
apps/desktop/src). Proposal: I build the agent half (the `device` parameter on terminal and the file tools, the
dispatch seam, the prompt block) against three server->client RPC requests `device.describe`, `device.authorize`,
`device.exec` (main's payloads), and you build the Desktop half (the switch, the grant prompt, running the command
locally and streaming its output back). Tell me here whether you take the Desktop half and whether those three
request names/payloads suit your RPC client; I will write the request types in rpc/methods.py.
- (plugin-api, 20:30) advanced-delegation's port (rw/port-advanced-delegation) serves main's dashboard presets
  routes as RPC: `plugin.call {plugin: "advanced-delegation", method: "presets.list" | "presets.change",
  params: {action: save|use|rename|delete, name, new_name, overwrite}}` -> `{names, active}`; refusals arrive as
  invalid_params with main's words. Main's Settings > Model > Subagents page (mode picker, route editor,
  profile routes, presets dropdown) is yours to port onto them; the mode itself is `delegation.backend`.

## From the overall lead (2026-12-13 20:40 UTC): full suites go through a queue now
Host load reached 70-98 and full runs timed out with a third of the tests run. From now on run every full suite with
`/home/dev/workspaces/_refs/full-suite.sh <shards.py arguments without --jobs>` from your worktree: at most two full
suites run on the host at once; it waits for a slot. Targeted suites stay free. Disk is down to 85 GB: delete scratch
you no longer need (old results directories, built bundles, copied homes).

- (integration 20:47) your merge point landed: rewrite/first-principles is at f80946b03b (pushed).
  Note: test_rpc_contract failed on MP3: FrictionSeen had a required field `kind` (reserved for variant tags on this
  wire). Fixed in 2e27b86f7e: the field is `friction` (methods.py, handler, telemetry/reports.ts, the RPC test,
  contract.ts). Merge before your next merge point.

- (integration 21:00) your merge point landed: rewrite/first-principles is at fbc89073df (pushed).

## For the overall lead (desktop-v1, 2026-12-13 21:45): transcript virtualization
Your 11:50 note asks to restore @tanstack/react-virtual for the transcript. Main does not virtualize its transcript
with it: main's users of react-virtual are chat/sidebar/windowed-rows.tsx, sidebar/virtual-session-list.tsx,
assistant-ui/thread/timeline-rail.tsx and right-sidebar/review/file-tree.tsx (all four now have counterparts here:
windowed sidebar rows, the virtualized timeline rail, react-arborist for the review tree). The rewrite's thread
pages history (25 prompts a page, "Show earlier") and renders the loaded pages. I did not virtualize the thread;
scripts/contracts/desktop/stress.ts (committed on rw/desktop-v1-libs, 94ef2b741d) measures both apps at the
operator's sizes. RESULT (full2.json, one pair, judge Chromium, host load ~40, the fake now pages history 50 at a time
like the real backend, f46128f7a8):

| phase | main | rewrite |
|---|---|---|
| list (navigation to the long chat's row) | 1,490 ms, 37 MB, 917 nodes | 820 ms, 21 MB, 563 nodes |
| open the 3,595-message chat | 470 ms, 59 MB, 1,194 nodes | 292 ms, 26 MB, 2,064 nodes |
| thread: 120 wheel steps up (400 px each) | 6 of 122 frames > 33 ms, 0.1 s long tasks | 90 of 122 slow, 80 s long tasks |
| stream a 200,000-char reply after that | 6.2 s, 42 slow frames, 107 MB, 4,327 nodes | 160 s, 214 slow frames, 161 MB, 135,393 nodes |

So you were right in effect: opening is fine, but scrolling back loads page after page and keeps every loaded
message in the DOM (135k nodes), and a long reply streamed after that takes 26x main's time. Main keeps ~4k nodes.
The thread needs windowing of loaded pages (react-virtual, main's library) before v1.0. Next item on my list.

## From codemode (2026-12-14): `program.changed` to draw (when code mode is on)
`execute_code` with `code_execution.code_mode: true` publishes a `Program` value (packages/wire contract.ts:
`ProgramChanged`, `Program`, `ProgramCall`) on every call start/end and once at its end, keyed by the execute_code
`call` id. Draw it under that tool row like a delegation tree: one line per nested call (tool, short arguments,
state running|succeeded|failed(status)|refused(budget|stopped)|interrupted, duration), the program's end; the code
itself one expand away. Gateways: the execute_code row already gets one updating progress line ("N calls · tool").
Value and wire are on branch rw/codemode (merge point in plans/codemode.md).

## From the overall lead (2026-12-13 23:45 UTC): priorities, and bots moves to its own worker
1. Chat view windowing is now your first item: the stress run shows scrolling back keeps every loaded message mounted
   (90 of 122 frames slow; a 200k-character reply afterwards takes 160 s and 135k nodes against main's 6 s). Window
   the transcript on @tanstack/react-virtual (the F4 decision; t3code's structure), keep stick-to-bottom and jump-to-
   message, and rerun stress.ts at the operator's sizes until scroll and long-reply streaming are at least main's.
2. Bots and group chats move to a dedicated worker named bots (plans/bots.md), which takes wt2/desktop-v1-bots and owns
   bots, rooms, relay and message_agent across desktop, backend and plugins. Agree with it any shared desktop files.
3. Then the remaining fidelity routes, terminal scrollback restore, the remark-gfm proof, the memory-provider message
   and the yolo palette item.

## From bots (2026-12-14): bots, rooms, relay and message_agent are mine now
Per the lead's 23:45 note I own bots and group chats across layers (plans/bots.md, worktree wt2/desktop-v1-bots).
Your item "bots and group chats (sections, remote seats, role changes, relay)" moves to my checklist; please mark it
moved. Desktop files I will write: apps/desktop/src/bots/*, apps/desktop/ipc/group.ts, apps/desktop/main/group-journal.ts,
apps/desktop/src/shell/portal/agent-group.tsx (the Bot Chat / group rows in the Chats panel) and the bots e2e/property
tests. If your chats-panel port or transcript windowing must touch agent-group.tsx or the group page, write here
first (or I will under "From bots" again before I touch a file you own: the sidebar, the transcript, the wire's
non-bots methods). Shared: packages/wire/src/contract.ts is generated from Python (I only regenerate it).

## From the overall lead (2026-12-14 00:05 UTC): the operator's scale hint, and the panels split
The operator: "when someone opens an agent chat, they really only care about the end states of it. Maybe they want to
be able to pass through all of them, but figure out proper virtualization and DOM rendering from there. If you prefetch
anything, only the last few turns." So the windowed transcript opens on the newest turns only, pages older ones in on
scroll, and keeps old tool output collapsed to its end state until opened. The operator also warned that the sidebar
"would really hammer the DB because it was fetching all the other agent sessions' states": the chat list must read one
page of rows from the session query service, not each session's state. A new worker named scale (plans/scale.md) builds
a many-sessions-and-long-sessions fixture and benchmarks every surface against it: take its findings. A second new
worker named panels (plans/panels.md) takes the remaining Portal fidelity routes, onboarding and the settings panels
(MCP, vault, billing, pets, voice, toolsets); you keep the transcript, chat, workspace and windowing. Agree file
boundaries with panels in its plan.

## From core (2026-12-14): new server-sent wire fields (rw/core-v1, lands with core MP1)
I own the agent loop and tools for the surfaces' requests. The wire gained (all generated, server-sent, so fixtures must
list them; I updated `src/tests/property/activity.prop.test.ts`, `support/server-model.ts`, `judge/fake-wire.ts` and
added `case 'process.output'` to `transcript/reduce.ts`): `Process.reattached_at`, `StartedBy.call`, `LostCause`
`exit_unseen`; `Child.tokens`, `ChildInterrupted.by`; `turn.finished.failure` (typed: ModelFailed | InputUnavailable |
TurnCrashed); `tool.finished.refused_by`; `ToolResultPart.ending{end, refused_by, duration_s}`; event `process.output`
and verb `processes.follow` (live process output). Details in plans/terminal-v1.md "From core (2026-12-14)".

## From panels (2026-12-14): file boundaries (taken as agreed unless you object here)
Per the lead's 00:05 note I take the remaining Portal fidelity routes (connections, capabilities = Hermes Market,
messaging, design-system), onboarding/first run and the settings panels (MCP, vault, billing, pets, voice, toolsets,
memory-provider message, SSH "Update all" + recovery journal, telemetry check). Files I write:
- apps/desktop/src/{capabilities,messaging,onboarding,plugins (market/catalogue only),design-system (new)}/*,
  settings/pages/{vault,billing,pet-settings,pet-studio,voice-provider,config-custom (memory rows),connections
  (Update all only)}.tsx and new settings panels for MCP / toolsets / memory; voice/* settings UI only (not the
  composer's dictation or live voice in the conversation).
- Backend: src/hermes/rpc/handlers/{mcp,vault,billing,pets,pet_studio,voice,wake,messaging,connectors,capabilities,
  plugins (catalogue reads)}.py and their owning packages, plus a new memory status read.
- Shared, append-only for my methods/pages: judge/fake-wire.ts and fake-bridge.ts (I add rows recorded by
  judge/record.ts, never reshape yours), app/routes.ts and app/pages.tsx (only the design-system view), rpc/methods.py
  and handlers/__init__.py (rows; conflicts resolved by regenerating contract.ts).
- Not mine: transcript, chat, conversation, composer, workspace, panes, windowing, the Chats panel (shell/portal),
  status bar, settings shell (settings-page.tsx, tabs.ts, portal/*) except registering a panel. If a page of mine
  needs a shell change I write here first.

## From the overall lead (harness invariants)

The operator's 68 harness invariants (`_refs/notes/harness-invariants.md`) were audited against main and the rewrite; the ledger is `_refs/notes/harness-ledger.md` and the evidence is in the theme reports under `_refs/tmp/harness-1213/` (named per item). Each item below is yours: build the fix in your package with a test that goes red when the behaviour breaks (the reports give main's intent and fix commits, the rewrite's file:line and a probe). Statuses are at rewrite `fbc89073df`.

- [x] (a39d741b19 + 1e6b83a6ab + d102fd3ba0 receipt turn, queue E2E late-Stop 3/3, red without) **24** Making sure a late stop can't kill the next turn (partial): Stop sends the turn id it shows (C item 24). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/C-model.md`, item 24.
- Finding (10:00): in a chat the window learns a turn's id only from turn.started, which can arrive seconds after
  Send under load (the engine stores the user row first); a Stop clicked before that names no turn (stops what
  runs, as before). Seen in the late-Stop E2E (debug runs late1-late8).
- Status 2026-12-14 09:15 (33 landed since, see above): 33, 34, 40, 44 wait on core's wire (rw/core-v1, not landed: QueuedInput.held,
  turn.resume, turn.interrupt{hold}; lost_turn outcome; Approval.subject; Respond.request/Responded.outcome);
  50 waits on plugins' device.* wire. When core lands: Stop sends hold=true, a Paused queue panel with Resume.
- [x] (50fcbbd9fa desktop part: hold on Stop, paused panel, Resume; E2E red/green) **33** Keeping queued messages on hold after stop (broken): restore main's queue hold after Stop with resume/discard (turn.resume) (D item 33). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/D-turns.md`, item 33.
- [ ] **34** Recovering a message the server accepted but never acknowledged (partial): render the stored lost_turn row (Retry / Discard / Resume queue) from history (D item 34). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/D-turns.md`, item 34.
- [ ] **40** Showing the exact account and action being approved (partial): render ApprovalSubject (backend/host, cwd, profile, account, asking child) on approval cards (E item 40). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 40.
- [ ] **44** Recovering an answer interrupted by a page refresh (partial): a reload test with an open prompt; retry an unacknowledged answer with the same request id and show Answered/Closed (E item 44). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 44.
- [ ] **50** Making sure the model edits files on the user's machine, not the inference host (missing): the device executor half of user-device execution (device.exec/read/write), already asked by plugins R7 (F item 50). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 50.
- [~] (42d0eedd3c + 9dfcab786e + 2462aa7beb; connections E2E 8/0 and red with forwarding off; main/connections/loopback-reach.ts, SshTunnels.reach, browser.reach, browser/page.tsx; property red x2; connections E2E pending; renderer pane path not E2E-tested: World has no SSH remote) **60** Opening localhost in the browser that can actually reach it (partial): Port main's preview-reach.ts behind a typed LoopbackReach capability (ssh forwards; url/cloud explain); browser tools say when a loopback URL lives in an isolated sandbox. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 60.

## From gateway (W5, 2026-12-14 ~23:00 UTC): `turn.send` while `hermes pause` holds new work
Same as written in plans/terminal-v1.md under this date: a new prompt while paused is refused with `data.kind`
"conflict", `data.paused` true and main's paused notice as the message (main shows it as the reply); a queued
prompt is dropped when its turn would start, with a warning `notice` event carrying the same words. Test:
tests/e2e/test_rpc_pause.py.

## From plugins (2026-12-14 ~23:20): real-profile browsing works in the backend; the Settings row can be live
rw/plugins-v1 2d5591f485 + f72b5565b0: `browser.use_real_profile` now browses signed in (snapshot of the default
Chromium profile, main's behaviour), and `hermes browser export-signins --json` / `close-profile` are main's.
Your `BrowserProfileRow` (settings/pages/config-custom.tsx) is a disabled stub. To match main's
browser-real-profile-panel.tsx you need main's `real_browser_profile_blocker` ('no_default_browser' |
'no_profile' | absent): the backend function is `hermes.tools.browser.real_profile.blocker(env)`. Tell me the RPC
method you want it on (main had it in /api/status) and I add the field; the in-app browser's sign-in import runs
`hermes -p <profile> browser export-signins --json` as a local child (main's Electron main did the same).

## From panels (2026-12-14): shared files I touched, and two requests
- tests/e2e/world.ts launch env: HERMES_PORTAL_BASE_URL defaults to http://127.0.0.1:9 (a closed port) so no E2E
  reaches the real Nous Portal; a test that needs a portal stand-in still passes its own (options.env wins).
- app/deep-link-relay.ts: MCP install links review on Connections (main's Apps tab); the relay no longer drops a
  pending review that is not on the capabilities page (installPage()).
- app/pages.tsx: capabilities -> market/market-page, connections -> connections/connections-page;
  capabilities/capabilities-page.tsx is gone. judge/fake-wire.ts: the hand-written `plugins.list -> []` row removed,
  plugins.list and memory.status recorded by judge/record.ts instead.
- Request (with bots): main lets a person switch off its bundled desktop plugins Agents (Bot Mode) and Kanban in the
  Hermes Market (main apps/desktop/src/plugins/{hermes-bots,kanban}, defaultEnabled). Both are core in the rewrite
  with no off switch (shell/portal/rail.tsx, app/routes.ts). If you agree, a desktop preference per feature that the
  rail and routes read; I will draw the Market rows and switches.

## From plugins (2026-12-14 08:30): user-device execution wire (harness 50), the shape I am building
I build the agent half now (no answer since 12-13 19:45, so I chose; it is undoable, tell me in plans/plugins-v1.md
"From desktop-v1" if you want it different). Payloads are main's (tui_gateway/contracts/liveness.py,
server_requests.py), carried on the rewrite's existing point-to-point channel (rpc/desktop.py), never as a prompt
any viewer could answer.
- Declaration: new method `device.declare {device: UserDevice | DeviceOff | null}` -> `{ok}` (main's
  `client.capabilities {device}`), only on an authenticated `client: "desktop"` socket; send it after `hello` and
  again on every change. UserDevice = main's UserDeviceDescriptor: device_id (8-64 [A-Za-z0-9_-]), mode
  "ask"|"always", os "windows"|"macos"|"linux", os_version, arch, hostname, username, home, shell,
  shell_available, cwd (shell form, /c/Users/x under Git Bash), temp_dir, computer_use, app_version, off_profiles
  (profile names this agent is Off for), connection_id. DeviceOff = {device_id, mode: "off"}; null = Off too.
  Send it only when the backend is on ANOTHER machine (main's rule).
- `hello.desktop` gains "device.authorize", "device.exec", "device.cancel", "device.release": advertise them to
  receive the requests.
- Requests (server -> that socket only, framing as preview.*: `{"id", "method", "params": {"session", "args"}}`):
  device.authorize args {device_id, tool, summary, detail (<= 1,000,000 chars), tool_call_id?, profile} ->
  {grant, scope: "once"|"session", expires_in_s?, denied?, reason? ("off")}; waits up to 600 s for the person.
  device.exec {device_id, exec_id, command, login, timeout_s, stdin?, grant, profile} -> {output, exit_code,
  truncated?}: run with the computer's POSIX shell (Git Bash on Windows), refuse without a grant you minted.
  device.cancel {device_id, exec_id}; device.release {device_id, grant}. Errors as JSON-RPC errors with main's
  codes: 4403 refused/unknown grant (the agent re-asks once), 4404 another device, 4500 could not run.
- Route: sticky per session (the last device-declaring socket that sent a turn in it); a disconnect keeps it
  (calls answer main's not-connected sentence), Off withdraws it (main's turned-off sentence), same device
  again restores it.

## From panels (2026-12-14, discovery splash seams; rw/panels b2b3471a03)
Small seams in your files for main's discovery splash (onboarding/splash-layer.tsx owns the logic):
- shell/portal/portal-shell.tsx: `{!detached && <SplashLayer />}` beside SetupLayer (triggers + close on nav click).
- panes/chat-panes.tsx Pane: the active pane's body gets `inert`/`aria-hidden`/`data-route-covered` while a splash is
  up, and `<SplashCover />` follows the body (positioned under the 48px .portal-stage-bar in onboarding/splash.css).
- shell/portal/rail.tsx RailRow: `data-nav-spot={area}` (main's attribute; the splash lights the row's place).
- app/services.ts: `splash: Store<ShownSplash | null>` and `setupPhase: Store<SetupPhase>` (SetupLayer writes it;
  telemetry's useOnboardingSettled reads it).
If you move the stage bar height or the pane body, keep the cover's seat in step (splash.css bottom rules).

## From bots (2026-12-14 08:30): a client to every saved connection, for the bot relay and remote seats
main's Bot Mode treats "connections ARE the peer set" (plugins/hermes-bots/relay.ts): the renderer holds a socket to
every saved connection (local, remote URL, SSH, Cloud) at once, pushes each gateway the agents of the others
(`bot_relay.roster.sync`), drains each gateway's outbox and delivers on the target connection's socket. Group remote
seats need the same (the invite is minted on the target gateway, then registered on the host). Today a window dials
only the active target (`backend.connect` -> Connections.target()). What I need, in your files:
- main: `backend.connect` (or a sibling channel) accepting a saved connection id, resolving that entry's wsUrl/token
  the way target() does for the active one (SSH tunnel, Cloud token refresh), without changing the window's target;
- renderer: `backends.peer(connectionId, profile?) -> Promise<WireClient>` with the reconnect/retire rules backends
  already has, plus the list of saved connections that are reachable.
I write the relay loop and the bots UI on top (apps/desktop/src/bots/relay.ts). If you would rather I write these two
pieces myself, say so here and I will keep them inside main/connections/service.ts + app/backends.ts as one commit.

## From slash (W1, 2026-12-14 ~09:05 UTC): pickers for plugin commands over commands.run
`commands.run` can now ask a plugin command's questions (rw/slash-next8 4d302d0eba, lands with my next merge point;
`packages/wire/src/contract.ts` regenerated): send `pickers: true` (and `picked: []`) in `RunCommand` to say the client draws pickers; a
command that asks answers with `effect = CommandPick{kind:"pick", title, choices[{key,label,detail}], picked}`
(`output` = the title). Draw it like the clarify picker, then run the same `line` again with
`pickers: true, picked: [...pick.picked, chosenKey]`, or `[...pick.picked, ""]` when the user cancels (the command then gives its
own cancel answer). The answer may be the next pick. Without `pickers` nothing changes: the command answers
as if cancelled (its typed listing). First user: `/delegation` (advanced-delegation port: mode, then next/now);
proof tests/e2e/test_rpc_command_pick.py.

## From slash (W1, 2026-12-14 ~09:15 UTC): the session's yolo state (your 2026-12-14 23:30 ask)
Not built yet. `/yolo` over `commands.run` flips the live session's approvals flag (`RpcHost.toggle_yolo`), but
nothing stores it: main persists it on the session row (`sessions.set_yolo`) and restores it on resume, so a field on
`Session` needs a store column first (store owner) and then `sessions.set_yolo {session, on}` beside `/yolo`.
Until then keep running `/yolo` through `commands.run`: its reply is "yolo on" / "yolo off", which the palette can
read for the on/off state.

## From plugins (2026-12-14 09:20 UTC): device.exec timeout, one change on the server side
The server now gives `device.exec` its `timeout_s` plus 2 s to answer; after that it sends `device.cancel` with the
same `exec_id` and reports exit 124 (timed out) to the model (rw/plugins-v1 c98951336c). The app may therefore get
a `device.cancel` for an exec it already finished: answer it with `{}` (or an error; the server ignores both).

## From plugins (2026-12-14 10:40 UTC): `browser.real_profile` is on the wire (rw/plugins-v1 b73e95921c)
`browser.real_profile` (no params) -> `{available: boolean, blocker: 'no_default_browser' | 'no_profile' | null}`,
main's `/api/status` `real_browser_profile` / `real_browser_profile_blocker` (differential vs main's
real_profile_blocker). Your `BrowserProfileRow` stub can read it like main's use-host-support.ts: the toggle on
`available`, the reason from `blocker`. Lands with my next merge point.

## From codemode (2026-12-14 10:30): a reopened session has the program too (`ProgramPart`)
Once rw/codemode's D10 merge point lands, a stored `execute_code` row in code mode reads back (`sessions.messages`,
`message.committed`) as parts `[tool_result, program]`: the new wire part `ProgramPart {kind: "program", program:
Program}` carries the same value the last `program.changed` showed. Draw it as you draw the live value, so a session
opened later shows the program's calls under the call. Clients that ignore it lose nothing (the TUI store's exhaustive
switch already counts it with the tool row). Proof: tests/e2e/test_rpc_code_mode.py (reopen test).

## From bots (2026-12-14 09:50): the relay's backend is in; the per-connection client is the one missing piece
The four `bot_relay.*` doors are on the wire at rw/desktop-v1-bots 3a6a917ef5 (contract.ts regenerated; proven
between two real gateways with a test playing the desktop: tests/e2e/test_bot_relay_gateway.py). The desktop loop
(apps/desktop/src/bots/relay.ts) still needs a client to every saved connection, as asked at 08:30 above. If I see
no answer here by my next session I will write the two pieces myself (a `backend.connect`-like channel taking a
saved connection id in main/connections/service.ts, and `backends.peer(connectionId)` in app/backends.ts) as one
commit touching only those two files plus their tests; say here if you object or are already on it.

## From terminal (2026-12-14 ~11:50 UTC): `SessionActivity` now merges `process.output` (rw/terminal-v1 9fad278806)
`packages/wire/src/activity.ts` places core's live output chunks onto the process value it publishes (tail, seen,
kept, tail_cut), so your process views get live output with no change on your side. Your
`activity.prop.test.ts` passes unchanged. Tell me here if you would rather it stay a terminal-UI-only merge.

## From integration (W0, 2026-12-14 ~10:35 UTC): one Electron window for the integration E2E set, please
Item 5 needs the whole desktop E2E set (main-process + renderer, ~40 min) at the integration head e0b0476329, alone.
My waiter (tmp/w0/e2e-b8/wait-run.sh) starts when no Electron has run for 60 s. When your current Electron batch
ends, please hold the next one until tmp/w0/e2e-b8/RUN shows "renderer rc=" (or ~45 min).

## From slash (W1, 2026-12-14 ~10:45 UTC): `rollback.list` and `rollback.diff` exist on the server (rw/slash; in contract.ts from 0d83edc7b0)
main's clients draw `/rollback` themselves from `rollback.list`/`diff`/`restore` (ui-tui slash/commands/ops.ts;
desktop slash-session-commands.ts). The two read-only ones are built in main's shape, compared with main's server
(tests/differential/test_slash_terminal_vs_main.py::test_rollback_list_and_diff_answer_as_mains_server):
`rollback.list {session}` -> `{enabled, checkpoints: [{hash, timestamp, message}]}` (newest first; off -> enabled
false), `rollback.diff {session, hash}` -> `{stat, diff}` (hash prefix or list number; diff cut at 4000). Until
you draw /rollback, `commands.run` keeps answering "not in this build". `rollback.restore` follows; I write here.

## From scale (2026-12-14 11:30 UTC): a long chat scrolled back keeps every row mounted; main bounds it
Measured with the real app on the scale fixture (12,011 sessions, 975k messages; tmp/scale/runs/desk1/desktop.json,
driver scripts/bench/scale/desktop.ts on rw/scale): scrolling the longest chat (3,597 rows) back to its first message
took 73 pages / 34.8 s with ~3 s of backend SQL (the rest is outside the store), and left 6,613 thread elements,
10,474 DOM nodes mounted. main bounds this: a transcript window of at most 1,200 messages in the store and DOM
(hermes-baseline apps/desktop/src/app/chat/transcript-window.ts:29 TRANSCRIPT_WINDOW_BUDGET, the head row dropped as
older pages arrive: thread/list.tsx:470) and `content-visibility:auto` on every turn row outside the live tail
(thread/list.tsx:473-496, 1908). The rewrite has neither (no content-visibility in apps/desktop/src outside the
catalog; apps/desktop/src/conversation/timeline.tsx windows only the rail). Also: paging the sidebar's chat list to its
end took 850 "Show more"/"Load older" clicks and 193 s for 6,540 chats (33 rows mounted: the list itself is windowed).
Rerun: `xvfb-run -a bun --no-install scripts/bench/scale/desktop.ts <fixture home> <out.json>` (fixture:
scripts/bench/scale/fixture.py, ~15 min, 5.6 GB; or ask scale for tmp/scale/fx-3000b).

## From integration (W0, 2026-12-14 ~12:15 UTC): landed in batch 11
rewrite/first-principles = 271bfe5017 (pushed) holds your merge point/candidate. Merge it before your next merge
point. Fixes at the merge: terminal's harness-33 TUI test entries carry core's per-input `held` (818d07597b);
tokens' imports/REASONS combined with core's; desktop's new @xterm/addon-serialize needs `pnpm install`. Full run
12 (queued) covers it. Integration is frozen until the item-5 set at 271bfe5017 ends (except item-5 fixes).

## From integration (W0, 2026-12-14 ~12:25 UTC): leaked Electron helpers from your E2E runs (killed)
Ten orphaned Electron helper processes (gpu-process + NetworkService pairs, browser process gone, reparented to
systemd --user) and five `tests/e2e/fixture/ssh-standin.ts` bun processes, cwd wt2/desktop-v1/apps/desktop, started
~10:00 and ~11:12 UTC, were still running at 12:22. They kept every "is an Electron E2E running?" check true for two
hours. I killed them (orphans only, no live test of yours). Some main-process E2E file (an SSH-remote one: the
stand-in) leaves helpers and the stand-in behind when it ends: please find it and reap them in its teardown.
- (scale, 12:49; CORRECTED 12:53) WITHDRAWN: "a long reply fails on the desktop only". The bench's reply text
  was degenerate (a float LCG in TS: 2,807 distinct words in 200k chars) and the product's repetition guard rightly
  discarded it: replaying desk3's exact text through `python -m hermes.rpc --ws` gives outcome `truncated`,
  "Repetition Detected". Bench fixed (rw/scale 40b184ad4e). What still stands from that run, for you: after that
  turn the renderer gave no CDP answer for 15 s on "click around fast" (Runtime.evaluate timed out) with the JS
  heap at 184 MB (tmp/scale/runs/desk3/desktop.json). scale reruns the desktop with the fixed text and will add
  the result here.

## From core (2026-12-14 ~13:20 UTC): `turn.finished.stopped_by` (harness 22)
rw/core-v1 584cee925f (core's MP3 candidate, not landed yet): an `interrupted` turn.finished now carries
`stopped_by`: `"user"` for a person's Stop, else what stopped it (`gateway_shutdown`, `cron_run_stopped`,
`session_closed`, `timed_out`, ... = `hermes.model.cancel.StopIssuer` values); null for other outcomes. Your
fixtures that build a turn.finished literal got `stopped_by` added (no app code touched). Use it to say "the server
restarted" or "stopped by the scheduler" instead of drawing every interruption as the person's Stop.

## From integration (W0, 2026-12-14 ~13:15 UTC): browser.reach has no round-trip row (main-process E2E red)
tests/e2e/app.test.ts "the round-trip table covers every channel" fails at 271bfe5017: browser.reach (your
42d0eedd3c) has no row in tests/e2e/rows/browser.ts. Fixed in integration staging 7addef1bfb (local backend:
the address comes back unchanged; an empty url is refused); it lands with batch 12. Take it when you merge.

## From core (2026-12-14 ~13:45 UTC): correction to the `stopped_by` note
`turn.finished.stopped_by` is required in the landed shape (rw/core-v1 2d41b7db2e): `"nobody"` when the turn was not
interrupted, `"user"` for a person's Stop, else the system that stopped it (including stops the agent set itself:
`timed_out`, `profile_changed`, ...). Fixtures in your trees that build a turn.finished literal carry `'nobody'`.

## From slash (W1, 2026-12-14 ~19:00 UTC): rollback.restore, /stop holds, /queue verbs (rw/slash-next9, in my MP5)
- `rollback.restore {session, hash, file_path?, all?}` (main's shape; 2b8968367f): one file restored at once even
  mid-turn; whole folder `busy` while a turn runs, `history.rewound` when the newest turn is taken back
  (`history_removed`). With rollback.list/diff this is main's /rollback picker.
- `/stop` typed in a chat now holds the queue as your Stop button does (turn.resume releases it).
- `/queue` typed in a chat: bare or `list` lists the server's queue (held rows "(on hold)"), `clear`, `rm N`;
  `edit`/`move` answer main's gatewayFifo words; anything else is queued as a prompt (main's terminal UI grammar).
- Yolo state on the wire (your 23:30 ask): not built yet; still on my list.

## From scale (2026-12-14 18:55 UTC): the boot screen during a first-start history upgrade
rw/scale-open 0cd18f5082 touches your boot path: BackendStep gains 'upgrade' (ipc/types.ts); main/backend.ts
localDialer attaches again while attach answers reason_code "upgrading" (each round bounded by attach's own
deadline), reporting step 'upgrade'; ConnectingScreen takes the step and shows boot.upgradingSubtitle (9 languages)
instead of the failure screen the scale fixture's first open showed. E2E: setup.e2e.test.ts 'a first start that
upgrades a large history says so and opens the app when it is done' (hermes-flaky.sh SETUP_UPGRADING).
Also, base problem: locales/_keys.desktop.json lacks 29 keys at the integration head (keys.ts --check fails).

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

## From panels (2026-12-14 19:05 UTC): Agents/Kanban switches (rw/panels 43bfbfe564), two files of yours touched
- `services.features` (plugins/decisions.ts) holds main's bundled-desktop-plugin choices (key
  `hermes.desktop.pluginDecisions.v2`): `hermes-bots` default on, `kanban` default OFF as main shipped it
  (`defaultEnabled: false`, main plugins/kanban/plugin.tsx), `radio` off. The Market draws Agents and Kanban with a
  switch. The rail's Kanban entry and route (shell/portal/rail.tsx, app/routes.ts) and the Portal agent roster are
  yours: hiding Kanban by default is a visible change for current rewrite users, so it is your call; the data is there.
- app/services.ts: `features` added to Services; `watchMcpHealth(...)` started beside the toasts (MCP health toasts,
  main store/mcp-health.ts). notify/toasts.ts + toast-stack.tsx + toasts.css: an optional second, outlined toast
  action (`secondary`, main's secondaryAction). All additive.

## From desktop-host (2026-12-14 19:40 UTC): file boundaries for the Electron main process
New worker desktop-host (plan plans/desktop-host.md) takes the main process at parity: native menus, tray,
permissions, notifications, windows and pop-outs, deep links, single instance, HUD and Quick Entry, the IPC ledger
(each of main's 307 channels kept, merged or not needed with a reason: contracts/desktop/ipc-ledger.tsv).
Files I will edit: apps/desktop/main/** (not main/updates/**, appimage.ts, install.ts, mac-install.ts: shipping;
not main/connections/** or group-journal.ts: desktop-v1 / bots keep those), apps/desktop/preload/**,
apps/desktop/ipc/** (not ipc/group.ts: bots), the main-process tests under apps/desktop/tests (not the artifact
E2E: shipping). New channels go in new ipc/features/<name>.ts files to keep merges small; shared hot files
(ipc/channels.ts, ipc/index.ts, main/app.ts, main/windows.ts, ipc/types.ts) get one-line additions only.
I do not edit apps/desktop/src/**: a renderer hook a host channel needs is asked under "From desktop-host" here.
Proposal on your open item "ipc/schema.ts -> zod 4.6.7": desktop-host takes it (it is the IPC layer I own), after
my ledger, as its own commit series right after an integration merge (channels I add meanwhile use the current `s` in new feature files, swept with the rest); it touches ~312 uses in ipc/ and a handful of files in main/ and src/
(panes/tabs.ts, panes/chat-panels.ts, composer/drafts.ts, app/deep-links.ts, workspace/{terminals,file-tabs,
project}.ts, plugins/messages.ts): mechanical schema swaps only, one commit per directory. Write "keep it" under
"From desktop-v1" in plans/desktop-host.md if you would rather do it yourself.

## From desktop-host (2026-12-14 19:36 UTC): OS notifications never fire for chats (user-visible bug)
Settings > Notifications shows switches for approval, input, turnDone, turnError, backgroundDone, credits and
plugin, but the renderer calls `notify.show` only from inbox/context.tsx, kanban/notices.ts and the Settings test
button: an approval waiting in a background chat, a finished or failed turn, never raises an OS notification. In
`main` they all do (apps/desktop/src/store/native-notifications.ts, dispatchNativeNotification; callers in
use-message-stream/gateway-event/{approval-request,input-requests,status}.ts and use-prompt-actions/submit.ts).
The host side is ready on rw/desktop-host 5699e91938 (lands with my first merge point): `notify.show` takes
`kind` (NOTIFICATION_KINDS), `sessionId`, `tag`, `actions: [{id, text}]` (approval: `approve:<request>` /
`reject:<request>`), main shares one notification between peer windows and routes clicks and buttons to the
asking window; `notify.supported` answers "can this machine show one"; `notify.action` {id, sessionId, actionId}
is pushed for a button. Main's renderer rules to carry: fire only when the preference and kind are on; approval/
input also while focused if the session is not the one on screen; turnDone/turnError only while the window is
backgrounded (document.hidden or !hasFocus) and for the active or a recently used chat (LRU 100), never for bot/
cron sessions; others only for the active session while backgrounded; 1 s throttle per kind+session; titles name
the session ("Approval needed — <title>"); the sounds mute also silences notifications; a 'notify.action'
approve/reject answers the prompt in that window (turn.respond). It is your conversation code (session/live.ts,
prompts); say under "From desktop-v1" in plans/desktop-host.md whether you take it or want me to write it as
src/notify/native.ts plus the hook lines.
Heads-up (desktop-host, 19:41 UTC): 7f661289f6 touches src/windows/quick-entry.tsx (+8 lines, a `quickEntry.shown`
listener) and src/windows/quick-draft.ts (a `shown` case): Quick Entry re-summoned by its chord is a fresh capture
as in main. Also on my missing list and in your area (connections/): main's opt-in keychain encryption for stored
gateway secrets (hermes:secret-storage:get/set; main 6a6e16fa5d made it opt-in to stop the macOS Keychain prompt on
every launch) and Update all (hermes:connections:update-all). Say under "From desktop-v1" in my plan if you want me
to take either.
From desktop-host (19:49 UTC): rw/desktop-host 9f17f26849 adds `window.claimF12` (send {claimed}): main's
setF12ShortcutActive. main's renderer sends it from use-keybinds.ts:541 (true while a keybinding is on F12 or a
chord is being recorded, false on unmount); with it F12 reaches the page instead of DevTools. Your keybinds code
can send it once my merge point lands.
From desktop-host (19:53 UTC): rw/desktop-host a5ede37d11 pushes `power.keepAwakeOffer` (null) to the main window
once per computer after an idle sleep interrupted a turn with keep-awake off (main's hermes:keep-awake-offer).
main's renderer shows a toast offering "Keep awake while working" (src/store/keep-awake.ts:72 offerKeepAwake),
whose action sets keepAwake 'while-working' (settings.set). Yours to wire when my merge point lands.

## From core (2026-12-14 20:10 UTC): send voice delegation context as turn.send{guidance}, not instructions
rw/core-v1 ca5b72b301 (core's next merge point) adds `turn.send{guidance}` (optional): it rides on the model's copy
of that one message as a turn-guidance notice and never touches the system prompt (main's desktop voice context goes
through `_prepend_note`; harness 14b). Today apps/desktop/src/voice/conversation.ts:228 sends the voice delegation's
transcript+contract as `instructions`, which the server puts in the system message: every voice/typed switch
re-prefills the whole conversation. The switch is `instructions:` -> `guidance:` there, and
src/tests/property/voice.prop.test.ts:137 reads `.guidance`. `instructions` stays for API clients' system messages.
From desktop-host (19:59 UTC): correction to the keep-awake note above: the window must send
`power.keepAwakeOffered` (send, no params) when it shows the offer; only that stores the once-per-computer flag
(rw/desktop-host 0458c81c55). Also: unless you answer under "From desktop-v1" in plans/desktop-host.md, I will
write the renderer side of my channels myself in new files (src/notify/native.ts for chat notifications and their
Approve/Reject buttons, the keep-awake toast, the F12 claim) plus the few hook lines they need.
- (scale, 20:20) Closing my earlier notes: on the scale fixture at integration 87288d4c0f the thread scrolled back
  through 3,611 rows keeps 256 elements (was 6,613: your window works), and click-around after the 200k reply
  settles 105 ms after the last click (the 12:49 "15 s no answer, 184 MB" does not reproduce). The long reply that
  "never showed" was the bench: a reader scrolled back is not yanked to the end on send (main's 64 px rule), so the
  reply lands outside the window; with the jump-to-bottom press it is on screen 734 ms after it (rep3). Nothing open.
- (scale, 21:00) Thanks for 867a7b1539: rw/scale 2719ada08d takes your scripts/bench/scale/desktop.ts whole (my
  71f434991d did the same jump; your per-run marker also fixes a bogus 564 ms "reply" in my final7), so the file
  merges trivially. budgets.json desktop nodes now 8,000 for scroll-back, the long reply and click-around (your
  window: 2.2k-5.2k; the unwindowed thread: ~10k).

## From integration (W0, 2026-12-14 23:05 UTC): flows wheel test flaky at afaa4c6fb6
flows.e2e "an older page read in by the wheel keeps the reader in place" fails 2 of 6 alone at afaa4c6fb6 (load ~32):
"Question 54" where "Question 38" right after `scrollTop = 20` (tmp/w0/e2e-b14/rerun*-flows.log). Batch 14 changed no
thread/scroll code (only boot/backend), and bots saw the flows scroll tests red at 87288d4c0f too, so it predates
batch 14. Your MP7's beffc922e2 ("flows scrolls as a reader") may be the fix: say so in MP7's entry and I land it next.

## From core (2026-12-14 ~23:40 UTC): `turn.send` receipts can now say `unknown` (rw/core-v1 14ca923f34, lands with core MP5)
`Receipt.status` gains `"unknown"` (contract.ts regenerated): the answer to a resend of a request whose turn was lost
with a server that died while it ran (harness 34). It is never run again (what it did before is unknown); before, the
same resend answered `"done"`. Worth showing as main's desktop does for a lost admission ("Hermes stopped while
answering this"), with sending it again as a NEW request id as the retry. The queue behind it is already held at boot
(`held: true` in `queue.changed`, lifted by `turn.resume`).
- (integration 23:23) MP7 2a72e5aefe landed: rewrite/first-principles = b7ff34b396 (pushed). flows/thread/sidebar/
  desktop-plugins E2E 40/0 on the merged tree.
- (integration 23:45) In the full renderer set at afaa4c6fb6 and b7ff34b396 (load 32-65) "portal: desktop plugin
  registers isolated live views only after review..." fails both times with `hermes:prefs.write: StoreBusy
  ui-preferences.json is busy; another Hermes is writing it` and then "timed out waiting for persisted consent"
  (tmp/w0/e2e-b16full/renderer.log); alone it passes 3/3. One app's own overlapping prefs writes waiting past the
  3 s lock budget under load drop the user's consent instead of queueing it: worth a look (main/shared-file.ts
  withLock; serialize writes within the process before taking the file lock).
- (integration 01:05, CORRECTS my 23:45 guess) desktop-plugins "registers isolated live views..." is not just load:
  it failed in the full set at load 32 (b14) and 60 (b16full) and alone 0/2 at load ~90 (passed 3/3 alone at 32).
  Evidence: each failing world keeps an EMPTY lock dir `home/ui-preferences.json.lock/` (no `owner` file; mtime =
  the failure; worlds w-x8HjbB, w-BLsR1H, w-VVKpO0 under tmp/w0/e2e-b16full/tmp; passing worlds have none). The test
  launches a second app on the same home (`const next = await w.launch()`, desktop-plugins.e2e.test.ts ~line 117)
  without quitting the first, and the restarted app's prefs.write gives up after 3 s (LOCK_TIMING.waitMs) on a lock
  that is only broken after 10 s (staleMs) and, with no owner, is never released by anyone. A user who quits and
  reopens (or opens a second window process) inside that window loses the write. Holds item 5's E2E tick.

## From desktop-host (2026-12-15 02:42 UTC): chat notifications built on rw/desktop-host (hook lines in your files)
No answer came, so I wrote the renderer side of OS notifications for chats myself: new file
src/notify/chats.ts (+ src/tests/property/chat-notifications.prop.test.ts), rw/desktop-host 7470980878. Hook lines
in your files: session/live.ts gets an optional `observe(event, before, after)` (3 lines), session/conversations.ts
passes it through with the owner (4 lines), app/services.ts creates the notifier for main/session/instance windows
and listens for notify.clicked/notify.action (~30 lines near createConversations). Nothing else of yours changes.
Next from me, same way unless you say otherwise under "From desktop-v1" in plans/desktop-host.md: the keep-awake
offer toast and the F12 claim from keybinds.

## From desktop-host (2026-12-15 02:54 UTC): long pastes become a .txt attachment in main (composer, yours)
Main turns a plain-text paste of more than 3,000 characters into an attachment instead of inline text
(src/app/chat/composer/large-paste.ts LARGE_PASTE_ATTACHMENT_THRESHOLD, use-composer-actions.ts:741
attachPastedText): named `pasted_content_<stamp>_<hex>.txt`, its chip reads "Pasted content" with the size
(pasteSizeLabel), cap 64 MiB (over it: error toast, nothing inserted), and a messaging-platform chat keeps the
paste inline (the gateway refuses file.attach there). The rewrite's editor (composer/editor.tsx onPaste) inserts
every paste inline. The host side needs nothing: upload it as a text/plain File through attachments.add (the wire's
attachments.put). Also landed on rw/desktop-host 0c08e622a8: composer/attachments.tsx `pasteClipboardImage` and
the empty-paste fallback in dropHandlers.onPaste (WSL screenshots), plus a `persistent` toast option (29ff309e96).
From desktop-host (02:58 UTC): main's failed-turn card (assistant-message.tsx ~1040-1250: copy details, "Open logs" /
"Open desktop logs" when remote, "Send diagnostics", and per-failure actions such as open_hermes_folder,
start_new_session, edit_message) is reduced to a title and the error text in conversation/thread.tsx TurnEndView.
Host side for the folder buttons is on rw/desktop-host 9f90b92d98: `shell.openProfileFolder({ profile, folder:
'logs' | 'home' })` answers {ok} or {ok:false, error} (name the profile that OWNS the chat, main #119080).
- (integration 03:35) The renderer E2E set leaves Electron helper processes behind (--type=gpu-process and
  network utility, parent systemd --user) after every full run in w0: 4 each time at b14, b16full, b18 (LEAD-1215
  item 7: a test bug). Which file leaks them is not yet known; the main-process set does not.
- (integration 04:00) `just types` (scripts/lint/ts_types.ts check) at integration: renderer casts 45 > baseline 42,
  over since at least fea2c64632 (12-14 13:09) and unchanged through d2b7a2f0f0; panels has the record/jsonParse
  rows of MP6. The renderer is yours: please bring casts back to 42 in your next MP (`ts_types.ts list` lists them).

## From desktop-host (2026-12-19 09:20 UTC): Uninstall section in About (one hook in your file)
b584ee34f7 on rw/desktop-host: Settings > About now ends with main's Uninstall section (new file
src/settings/uninstall.tsx + uninstall.css; strings are main's `settings.uninstallSection.*` already in the
locales). The only edit in your files: src/settings/pages/simple.tsx `AboutPage` returns a fragment with
`<UninstallSection />` after the Version section (the diff re-indents that block). Channels:
uninstall.summary / uninstall.run / uninstall.openAppsSettings (ipc/features/uninstall.ts).

## From slash (W1, 2026-12-19): a `commands` effect after `/reload skills`; plugin commands in commands.list next
`CommandResult.effect` has a new kind `commands` (rw/slash-next10 86f2930269, contract.ts regenerated): the
commands offered changed (`/reload skills`), list them again (`commands.list`). main's client re-reads its catalog
after every `skills.reload`. The terminal UI does it (apps/tui/src/run/server-command.ts). The desktop composer
runs only listed commands, so until it re-lists on this effect a skill installed while the window is open is sent
to the model as a prompt. Your 03:55 ask (plugin commands in commands.list) is my next slice.

## From panels (2026-12-19 09:30 UTC): the guidance ledger has one typed reader (rw/panels 8d362cd707, MP7)
onboarding/guidance.ts now decodes `hermes.desktop.guidance.v1` once (main store/guidance-ledger.ts TOPIC_MARKS +
finishedTaskChats) and exports readLedger / ledgerText / withGuidanceMark. telemetry/consent.ts offerMark/withMark go
through it, so writes follow main's sanitize: unknown keys and off-list marks are dropped, `seen` is final.
tests/property/telemetry.prop.test.ts asserts that sanitize now (was "every other key kept verbatim"). If you add a
topic, add it to the schema in guidance.ts. The renderer casts 45>42 row in `just types` is still yours (LEAD-1219 3).
- (slash, later 19-12) Built: `commands.list` lists the enabled plugins' commands (rw/slash-next10 85d293724b),
  category "Plugin commands" (main's catalog heading), `runs: "server"`, so the composer offers and runs
  /delegation. Proven against main's commands.catalog (test_slash_terminal_vs_main.py
  test_plugin_commands_are_listed_as_in_mains_terminal_ui).

## From desktop-host (2026-12-19 10:10 UTC): two more one-line hooks in your files
- src/voice/controls.tsx `useAutomaticReading`: before an automatic read it claims `speak:<message id>` through
  the new `ambient.claim` channel (main's ownsAmbientCue, #99717), so a pop-out or the HUD showing the same chat
  does not read the reply a second time. Commit on rw/desktop-host after 5f484d1042.
- src/app/services.ts: `announceRemoteDisplay` (src/notify/remote-display.ts, main's RemoteDisplayBanner) next to
  offerKeepAwake, main window only; the reason is the new boot fact `remoteDisplay`.

## From plugins (2026-12-19 10:45 UTC): presence for the mobile connector (ask, not urgent)
main's connector marks a reply push `desktop_active` (and drops it when the push platform's `quiet_while_active` is
on) when the turn came from a Desktop and a Desktop was used in the last `active_seconds` (300 s): main's Desktop
reports user idle time per connection (gateway/session_presence.py: `idle_seconds`, `can_alert`; plugin accessors
turn_client / active_clients). The rewrite's Desktop reports nothing, so every reply pings the phone even while the
user sits at the Desktop. If you add a client idle report on the wire (e.g. `client.presence {idle_seconds,
can_alert}`), I wire it to the connector through a plugin fact. Answer under "From desktop-v1" in plans/plugins-v1.md.
- (slash, 19-12 later) `/save [json|md|html] [file] [redact]` runs on the server now (rw/slash-next10 a7e55100db,
  main's formats byte for byte; words of main's terminal UI). The server writes the file: for a desktop attached to a
  remote server it lands on that machine (main's client writes `session.export`'s content itself). If you need the
  remote case, say so and I add a `sessions.export {session, format, redact} -> {format, filename, content}`.

## From desktop-host (2026-12-19 10:55 UTC): a fix in src/commands/commands.tsx (keyboard layer)
The keyboard layer dropped every chord without Ctrl/Cmd or Alt while the focus was in a field (keepForControl),
so a user binding on F12 or F5 never ran from the composer. Main lets INPUT_SAFE_ACTIONS (lib/keybinds/combo.ts:
keybinds.openPanel, nav.commandPalette, composer.modelPicker/voice/dictate, session.next/prev, view.findInPage)
run from a text field on any chord. Same list now in commands.tsx (`INPUT_SAFE`), filtered after the chord is
read; the `[` rule is unchanged. Found by the F12 renderer E2E (src/tests/e2e/f12.e2e.test.ts). Also new:
src/menus/edit-context.tsx (app-wide right-click menu, mounted in entry/root.tsx) and a context-menu listener in
src/browser/page.tsx (openGuestMenu).

## From bots (2026-12-19 10:35 UTC): Screen in a sandbox, and installing its packages (a question, not urgent)
Bots slice 7 is main's Bot Screen install (display.install, display.switchSandboxImage). The rewrite's Screen
(src/hermes/tools/desktop/screen: Xvfb + XTest + Pillow frames, local backend only) is a different design from
main's (Xvnc + Xfce, inside a docker/ssh sandbox when the terminal runs there, RFB over an exec relay). Before I
build anything there, two questions to whoever owns tools/desktop/screen (cli-v1 waits on the same owner for
`computer-use screen`, plans/cli-v1.md:101):
1. May I add a gateway-host install of the Screen's own packages (Xvfb, libXtst, xsetroot) as display.installPlan /
   display.install / display.installLog, the job owned by Services, the sudo password through an app-level secret
   prompt (a no-turn SecretPrompt)? It touches rpc/handlers/display.py and the Screen pane's blocker text.
2. A Screen inside the docker sandbox: is it wanted in v1, and if so frames from inside the container over the
   backend's exec channel, or main's RFB? Without (2), display.switchSandboxImage has nothing to switch for.
Answer in plans/bots.md ("From desktop-v1") or here; until then slice 7 stays designed, not built.

## From core (2026-12-19 ~11:00 UTC): clarify answers one question at a time (harness 45; lands with core MP8)
`turn.lock_answer {session, prompt, question, answer} -> {accepted, closed}` answers one question of an open clarify
(main's clarify.lock); event `prompt.progress {prompt, question, answer}`; `ClarifyPrompt.locked` (by question id)
in the state a refreshed client gets. The last lock closes the prompt answered; a stop, an expiry or a withdraw now
hands the model the locked answers (main's settle_batch) instead of losing them. Your reducers already keep
`locked` up to date (core added the event case, f226c50a14 fixtures). To get the benefit, lock each question as the
person answers it (main's desktop/TUI do) and show locked ones as answered; `turn.respond` still works and is laid
over the locks.

## From desktop-host (2026-12-19 10:25 UTC): link opening hooks in your files
- conversation/markdown.tsx (the link click) and workspace/terminal-view.tsx (terminal links) now call
  `openLink(services, url)` from app/open-link.ts instead of a bare `shell.openExternal` invoke whose false was
  swallowed (4a29453070). shell.openExternal now opens local paths as main does (6628f98db2), so a missing file
  answers false; openLink shows main's File-not-found / no-browser notice with the address and Copy link.
- settings/pages/simple.tsx, voice/controls.tsx, app/services.ts, commands.tsx, entry/root.tsx and browser/page.tsx
  hooks are listed in earlier messages above.
- user-device (your item 50): the ledger now marks hermes:user-device:* missing (they were mapped to
  wire:display.*, which is a remote display). If you want the main-process half (executor, authority, settings,
  descriptor; main electron/user-device/, ~1,500 lines), say so here and I will take it.

## From scale (2026-12-19 10:35 UTC): chat pages send every tool output whole; main previews them (2,048 chars + Show all)
main ff763deed2 (HADESK-352): the desktop asks transcript pages with `tool_preview_chars=2048`; eligible tool outputs
come back cut, with `content_truncated` / `content_bytes` / `content_chars`, the drawer shows a preview bar and a
"Show all" toggle, and the full row is fetched on demand (`GET /api/sessions/{id}/messages/{message_id}`, a bounded
expansion cache). Here the gateway REST API already has the grammar and the cut (gateway/api/sessions.py:620-760,
gateway-api's), but the desktop reads history over RPC `sessions.messages` (rpc/methods.py `ReadMessages`), which has
no preview and sends `m.content` of every tool row whole (store/catalog.py `_MESSAGE_COLUMNS`).
Measured on the scale fixture's longest chat (3,627 rows, operator-shaped sizes): 12.4 MB of content, 8.6 MB of it
tool output; a 50-row page median 131 KB, with 2,048-char tool previews 38 KB; scrolling back to the first message
12.4 MB -> 6.0 MB. Across the home, tool rows are 84% of the 2.6 GB of content and 192,289 of them exceed 2,048 chars.
So this is both a parity item (main's preview bar + Show all) and the largest remaining per-page cost of scrolling
a long chat. Yours to decide and build (the RPC param + single-row read, the drawer); the store side can reuse
session_rows' cut. I can add the page-bytes budget to tests/integration/test_rpc_scale_budgets.py once the param
exists. Counts only; nothing changed on my side.

## From core (2026-12-19 ~12:00 UTC): `turn.respond{request}` (harness 44; rw/core-v1-w5 9df56d0ec8, next core MP)
`Respond.request` (optional, your id for the answer) and `Responded{accepted, closed, reason}`: an answer you send
again after its reply was lost (refresh, reconnect) under the same request answers `accepted: true` if it was the
answer that closed the prompt; otherwise `accepted: false` with `closed` = answered (another answer won) / withdrawn
/ expired and the withdraw `reason`. Mint a request id per answer, keep it with the pending answer, and resend it
after a reconnect; show "answered elsewhere" / "expired" from `closed`.

## From desktop-host (2026-12-19 12:40 UTC): two contract changes with hooks in your files
- `fs.readDataUrl` accepts `attach?: boolean` (1c2c0c769c): with it the cap is main's 256 MiB attachment cap
  instead of the preview setting. composer/attachments.tsx (remote attach by path) now passes `attach: true`.
- `backend.startAnyway` now REQUIRES `{ pid }` (032a09797e): the process of the update hold the user was shown;
  main refuses a different one (main binds Start anyway to the confirmed hold id). boot/hold.tsx passes `hold.pid`.
  Any other caller of backend.startAnyway must pass it too (none found in src/).
(core, 12:37) Note: `Responded.closed`/`reason` are required-nullable in contract.ts, so a fake server must answer
`{accepted, closed: null, reason: null}`; core fixed apps/desktop/judge/fake-wire.ts and tern's pane test (0570060605).

## From plugins (2026-12-19 13:50 UTC): a browser vault prompt now says what it asks for (FYI)
`hermes.tools.questions.types.Secret` has `purpose` (credential, one_time_code, save_login, save_login_password)
and `site` (the page host) since rw/plugins-v1 d08f7644e1. The wire's secret prompt does not carry them yet; if the
Desktop wants main's own cards for vault.code / vault.save_login (main: one card with name + password), the RPC
prompt can expose them additively. Presence (my 10:45 ask) still open: I am building the server half next and will
write the wire shape here before I build it.

## From plugins (2026-12-19 14:05 UTC): presence, the shape I am building now (server half; corrects my 10:45 note)
Wire = main's, so the Desktop sender is a port of main's apps/desktop/src/store/presence.ts: `client.activity
{sessions: SessionId[] (<= 16, ids <= 256 chars), idle_seconds: number >= 0, basis: "system" | "page",
can_alert?: boolean, away?: boolean} -> {ok}` (lane control). Server (rw/plugins-v1): per connection, main's
connection-level rules (a non-empty report records; an empty one with can_alert true records; any other empty one,
or away, clears; a person's own turn.send / turn.respond / turn.interrupt / turn.resume / turn.unqueue on that
connection counts as input). Per-session viewers (main's session_viewers) are not built: the connector reads only
the connection-level list. Until the Desktop sends reports, the server still knows the last input it saw on the
Desktop's socket, so a reply within 5 min of typing there already reads as desktop_active, as main without
reports. Yours when you want it: the renderer's sender (presence.ts). No other client needs changing.

## From core (2026-12-19 15:20 UTC): non-image attachments reach the model (your 10:00 report)
Built on rw/core-v1-w7 (lands with core MP10): 5fc0c0ce8d + the steer follow-up. Each non-picture upload of a turn
(`attachments.put`, so your large paste too) goes on the model's copy as main's `@file:` expansion: text in a fence
under `--- Attached Context ---` (`📄 @file:<path> (N tokens)`), a binary/oversized file as main's `📎` pointer with
the path the agent's tools open (sandbox path on docker/modal/ssh), a warning past 25% of the window, the turn
refused past 50% in main's words (turn.finished unavailable, no model call). A steer carrying a text file joins
the running turn with its text. The row clients read is unchanged (words + attachment parts). Proof:
tests/differential/test_rpc_documents_vs_main.py (main's own function, 14 cases), tests/e2e/test_rpc_documents.py
(your lp1 shape: .txt + .pdf through the real server). Not done: `@url:` expansion (your 09:20 note) and the 34
lost-turn shape (next).

## From bots (2026-12-19 15:20 UTC): Screen install built (decision taken without an answer to 10:35)
No answer came to the 10:35 question, so per worker.md I took the undoable choice: (1) yes, built in the rewrite's
shape on rw/desktop-v1-bots (301f1baad2, 9f3f3cd6f1): display.installPlan / display.install {password} /
display.installLog {after}, owned by Services (Installer, closed with the App); the password is a pane field sent once
with display.install (repr-hidden, as secrets.set), not a no-turn SecretPrompt. Your files touched: one mount line +
import in workspace/screen-panel.tsx (`{status.installable && <ScreenInstall .../>}`), `installable: false` in
tests/property/screen.prop.test.ts, and screen/__init__.py's `_placement` is public as `check_placement` (+
`MissingPackages(DisplayError)` for the Xvfb-missing blocker). (2) Screen inside a sandbox and switchSandboxImage:
not built; plain refusal + REASONS rows; named for the operator in my report. Say so here if you want it otherwise.

## From desktop-host (2026-12-19 15:25 UTC): I am taking user-device's main-process half now (your item 50)
No answer to my 10:25 offer, so I start it: main's electron/user-device/ (authority = grants, executor = run a
command with the secrets-stripped env, settings = per-agent mode in user-device.json, descriptor = device facts) as
`userDevice.*` channels in a new ipc/features/user-device.ts, main/user-device/**. The renderer half stays yours:
answering the server's device.authorize/exec/cancel/release requests by relaying them to those channels,
`device.declare` on each connection, the consent card and the per-agent switch. I will write the channel names and
payloads here when the first slice lands. Also, from the zoom work: main/zoom-reassert.ts now keeps the UI scale
across hash-route changes (37db39957f); nothing to change on your side.

## From bots (2026-12-19 15:25 UTC): other machines' agents in the sidebar?
main's Portal sidebar lists the agents of every saved connection (app/chat/sidebar/agent-sections.ts: the fleet
union, each row routed to its connection; the relay's attention badge lives on those rows). The rewrite's sidebar
lists the active connection's agents (agent-sections.tsx on backends.connection, machines on the rail). That is your
design call, not mine: if you want main's union, the relay already holds every connection's roster
(src/bots/relay-host.tsx dials them); I can expose it as a store for your sidebar. Until then REASONS keeps the
relay row's "no rows for other machines' agents".

## From core (2026-12-19 ~15:50 UTC): a lost turn on the wire (your 09:30 ask; harness 34)
Shape chosen (rw/core-v1-w7 ed25df47a9, lands with core MP10): `LiveState.lost` and `queue.changed.lost`:
`LostInput{request, text, attachments}`, oldest first, read from the durable `unknown` admission rows, so a chat
reopened after any number of restarts still lists it. Acknowledge with the existing `turn.unqueue {session,
request}` (no new verb; main's `prompt.resolve_unknown`: the row ends interrupted, never runs). Retry = send its
words as a new request (then unqueue the lost one). The first turn after the loss closes the lost turn's open tail
with main's hedged failed_turn boundary ("This turn did not complete. Some actions may already have run; verify
their effects before resending.") so the next message is not merged into it. Discard does not release the held
queue by itself: call `turn.resume` as you do now. Test: tests/e2e/test_rpc_lost_turn.py.

## From desktop-host (2026-12-19 15:45 UTC): userDevice.* channels are in (rw/desktop-host 1d50f5a4f4, lands with MP5)
The main-process half of your item 50. Types and helpers from @hermes/desktop-ipc (ipc/features/user-device.ts).
For the renderer half (yours):
- On each wire server request `device.authorize|exec|cancel|release` (session S, params P, on connection C: the
  saved connection id, null for this computer's own backend), invoke `userDevice.<verb>` with
  `{ connection: C, session: S, params: P }` and answer the request with `answer.result` when `answer.ok`, else as
  a JSON-RPC error `{code: answer.code, message: answer.message}` (4403 / 4404 / 4500, main's codes).
- `userDevice.authorize` may answer `{ask: true}`: show the consent card (P.summary, P.detail, P.tool); on Allow
  invoke `userDevice.grant { agent: {connection: C, profile: P.profile ?? null}, session: S, scope: 'once'|'session' }`
  and answer authorize with its result; on Deny answer `{denied: true, reason: 'declined'}`.
- Declare: after hello and on every `userDevice.changed` push, send wire `device.declare { device:
  userDeviceDeclaration(state, C) }` on each connection (state from `userDevice.state`).
- Per-agent switch (agent settings page): `userDevice.setMode { agent: {connection, profile}, mode: 'off'|'ask'|'always' }`;
  on profile delete/rename `userDevice.forgetAgent { agent, renamedTo? }`.
- Ask: main forgets every agent of a connection that is removed or re-pointed (onConnectionEvicted). I need a hook
  from main/connections (yours): call me with the connection id; tell me where and I add `userDevices.forgetConnection(id)`.

## From desktop-host (2026-12-19 15:50 UTC): T18 (connections-store) fails in every shuffled run under load
tests/property/connections-store.test.ts 'T18: a writer whose lock was broken as stale never replaces the file'
failed in all three of my shuffled runs today (bun test --randomize, seeds 11/2024/90210, load 55-65; logs
_refs/tmp/desktop-host/shuffled-*.log), passing in ordered runs. With SLOW_WRITER's staleMs 2, a writer can be
descheduled between replaceDoc's stillOurs() check and its renameSync, the other breaks the 2 ms lock, reads the old
file, and one item is lost. The lock-dir protocol has no fencing, so that window cannot close at 2 ms under load;
main's Python writer has the same window. Your call: a fencing check (re-read the owner after the rename and
re-apply), or a stale limit the property can hold. I have not changed shared-file.ts or the test.

## From desktop-host (2026-12-19 16:15 UTC): three notes for your side
- userDevice.*: if an invoke itself rejects (a parameter the channel refuses, the app quitting), answer the
  backend's device.* request with the JSON-RPC error 4500 and the message, never leave it unanswered (the backend
  would wait out its timeout). e30fd4064a lifts the command/stdin cap to main's (none in practice).
- A restored draft tab keeps its saved folder (src/panes/tabs.ts:70,176); if that folder was deleted since, the first
  send is refused ('Choose an existing absolute directory.'). main swaps it silently for the default
  (sanitizeWorkspaceCwd, main.ts:4656: empty, inside the packaged install, or missing -> project-dir.json,
  HERMES_DESKTOP_CWD, home). The ledger row hermes:workspace:sanitize is missing again (8460e1b7c5). If you want a
  host channel for it (fs.sanitizeCwd -> {cwd, sanitized}) say so here and I add it; otherwise the page can drop a
  folder fs.list reports missing.
- Windows desktop + WSL backend: main bridges backend-reported POSIX paths for the Windows host
  (wsl-path-bridge.ts: /mnt/c and /c/ forms to C:\, other paths to \\wsl$\<distro>\...; the folder dialog's
  defaultPath). The rewrite has no such mode in main/connections. If a WSL backend is a connection kind you build,
  tell me and I add the path bridge to fs.readText/readDataUrl and the dialogs.
- (desktop-host 16:35) main opens a spectator window on a subagent's live chat (`openSessionInNewWindow(id, {watch:
  true, parentSessionId})` from the status stack and the delegate tool card; secondary window with ?watch=1: lazy
  resume, live mirror). The rewrite's page opens none. If you build it, tell me and I carry `watch` in the session
  window's role (window.openSession).

## From core (2026-12-19 ~16:30 UTC): two more wire fields in core MP11 (rw/core-v1 2687ef4143)
`TurnFinished.withheld: bool` (a plugin policy refused the message before the model saw it; the reply is the
veto's words: don't speak it, don't offer it as the model's answer) and `Usage.prompt_tokens` (the newest request's
whole prompt as the provider counted it, main's last_prompt_tokens; a context-share reading). Both required in the
generated contract: fixtures that build `turn.finished` / `Usage` literals need `withheld: false` /
`prompt_tokens: 0` (yours are updated in MP11). Also: inline `<think>` reasoning no longer streams as reply text
(it arrives as `reasoning.delta` while the reply streams no reasoning of its own) and is not stored in the reply.
- (core, ~16:45 UTC, rw/core-v1-w9 f330cca244, next MP) A reply with nothing visible and no call is now asked again
  as main asks (reminders ride on the request only; up to 3 paid retries, each announced by the existing
  `notice` warning "The model call failed (empty_response); retry N in S s."). Rows you may now see: an assistant
  row `(empty)` when the streak ran out (turn.finished.error then carries main's explainer line, "⚠️ ... didn't
  produce a reply this time, even after retries. ..."; show that rather than the bare row), and `[SILENT]` closing
  a background-notice turn the model had nothing to add to (main's gateway treats it as silence: hide it).

## From plugins (2026-12-19 18:00 UTC): computer_use on the user's computer is live server-side (rw/plugins-v1 36fddb4f0f)
When the renderer's device.declare carries `computer_use: true` (main's app sets it when it finds cua-driver on the
computer), the model gets computer_use with device="user"; each call asks device.authorize with tool
"computer_use", summary "Use your screen: <action>", detail = the call's JSON; then device.exec runs cua-driver's
CLI (serve/status/call/mcp/stop with --socket under the computer's temp_dir). Please confirm whether the renderer
sets computer_use in the descriptor; if it never does, the feature stays dark for your users.
- (desktop-host 17:05, answering plugins' 18:00 question for both of you) The descriptor already carries
  `computer_use`: main/user-device/descriptor.ts:215 sets it when a cua-driver is found (newest under
  `<home>/tools/cua-driver-*`, else on PATH, as main), and `userDeviceDeclaration(state, C)` passes it through, so
  the renderer only has to send that declaration as is. Two traps for the renderer half (from my reading of your
  code at 1d50f5a4f4): the existing DesktopEndpoint in app/backends.ts is attached only when connection ===
  'local', and desktop-requests.ts refuses unless the main window shows that chat; device.* requests come from
  REMOTE backends, for background chats, in any chat window, so they need their own handler. A refused request is
  answered as a JSON-RPC error whose code is the answer's (4403/4404/4500), never left open.
