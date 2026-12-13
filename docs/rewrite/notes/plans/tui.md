# Plan: tui (the terminal UI, `hermes --tui`)

Worktree `/home/dev/workspaces/_refs/wt2/tui`, branch `rw/tui`, wrapper `/home/dev/workspaces/_refs/wt2/tui.sh`.
Owns `apps/tui/` and `contracts/tui/`. Scratch and evidence: `/home/dev/workspaces/_refs/tmp/tui/`.
Budget: main's TUI is 56k lines of app + 27k of forked Ink; the target is at most 12k lines of source.

## Interface table (what other leads code against)

| Name | What |
|---|---|
| `apps/tui/dist/hermes-tui.js` | the bundle `just tui build` writes: one ESM file, Node 22+ (also runs under Bun), 108 KB |
| argv the bundle reads | `--resume ID`, `-r ID`, `--resume=ID`, `--continue`/`-c` (newest session); the launcher should resolve and pass `HERMES_TUI_RESUME` instead |
| launch env (read once, `src/launch.ts`) | `HERMES_HOME` (required), `HERMES_PYTHON` (interpreter that runs `-m hermes.rpc --stdio`; default `python3`), `HERMES_TUI_BACKEND` (JSON argv, overrides `HERMES_PYTHON`; for tests and attach), `HERMES_CWD` (the user's cwd; default `process.cwd()`), `HERMES_TUI_RESUME` (a session id to open), `HERMES_TUI_ACTIVE_SESSION_FILE` (the TUI writes `{"session_id": "<id>"}` there, mode 0600, whenever the shown session changes), `HERMES_TUI_THEME` (`light`/`dark`), `HERMES_TUI_STARTUP_TIMEOUT_MS`; run 2: `HERMES_TUI_NATIVE`, `HERMES_TUI_INLINE` (toggle), `HERMES_TUI_TERMUX_MODE`, `HERMES_TUI_DASHBOARD`, `OSC7577_TOKEN` + `HERMES_TUI_OWNER_PID` + `HERMES_TUI_RESUME_ARGV` (JSON) + `HERMES_TUI_RESUME_SESSION_ONLY` (stripped before the backend starts), `TMUX`, `TERM`/`KITTY_WINDOW_ID` |
| exit codes | 0 normal exit (also "hermes-tui: no TTY" when stdin is not a terminal), 1 fatal I/O, 130 SIGINT, 143 SIGTERM, 129 SIGHUP |
| `bun apps/tui/judge/run.ts capture\|check` | the judge (below) |

### What the launcher must do (`cli` lead, `hermes --tui`)

1. Parse `--tui`, `--resume ID|latest`, `-c [name]` exactly as main does; resolve the session id with the
   cli's existing resolver (`repl/launch.py` `resolve()`), printing main's errors before the TUI starts.
2. Create the active-session temp file (`hermes-tui-active-session-*.json` in the system temp dir) and pass its path
   in `HERMES_TUI_ACTIVE_SESSION_FILE`.
3. Run `node <tui bundle>` (pm's node; the bundle lives at `apps/tui/dist/hermes-tui.js` in a checkout and in the
   wheel next to `hermes_cli`'s successor) with stdio inherited and env: `HERMES_HOME` (resolved profile home),
   `HERMES_PYTHON=sys.executable`, `HERMES_CWD=os.getcwd()`, `HERMES_TUI_RESUME=<id>` when resuming, plus the
   display env it already reads. Do not import anything heavy first: the TUI starts the backend itself, so every
   millisecond the launcher spends is added to time-to-first-frame. `os.execve` is fine when no epilogue is due.
4. After the TUI exits with 0 or 130, read the session id from the temp file and print main's epilogue
   (`Resume this session with:` ... `Tokens:`) for a session that has messages; delete the file.
5. `--dev` and `HERMES_TUI_DIR` keep their meaning: `HERMES_TUI_DIR/dist/hermes-tui.js` wins when present.
6. The backend must run with the installed runtime's tools first on `PATH` (pm's python, node, rg, ...), exactly
   the `PATH` main's launcher gives its gateway: the system prompt's toolchain line is built from what `python3`
   and friends resolve to, so a bare `PATH` changes the prompt the model is sent (rpc plan, run 3: +128 chars).
   The TUI passes its own environment to the backend unchanged (`launch.backendEnv`), so the launcher sets
   `PATH` for both.
7. Native and inline mode: `display.tui_native` or `--tui-native` sets `HERMES_TUI_NATIVE=1` (main:
   `main_tui_launch.py`); `HERMES_TUI_INLINE` passes through from the user's shell.
8. OSC 7577 (program resume): when the pane has a valid `OSC7577_TOKEN` and main's `resume_argv_prefix("tui",
   *flags)` gives a prefix, pass `OSC7577_TOKEN`, `HERMES_TUI_OWNER_PID=<launcher pid>`, `HERMES_TUI_RESUME_ARGV`
   (JSON list) and, for a launch with bypass flags, `HERMES_TUI_RESUME_SESSION_ONLY=1`; pop all four otherwise
   (main `main_tui_launch.py:506-528`). The TUI never lets them reach the backend.
9. Exit code 0 or 130 prints the epilogue (item 4); the TUI now exits 130 on SIGINT after clearing its OSC 7577
   record (a user quit), 143/129 without clearing it.

## Stack decision: a small renderer of our own, no React, no Ink

Evidence:
- main forked Ink on 2026-04-11 (8760faf991 "fork ink and make it work nicely") and then changed it 190 times
  (`git log -- ui-tui/packages/hermes-ink | wc -l`). The fork exists because upstream Ink redraws the whole tree into
  the main screen with log-update (erase N lines, rewrite): that breaks once the output is taller than the terminal and
  on every resize. The fixes are the cost of keeping that model: 1e445b2547 "heal post-resize alt-screen drift",
  f7e86577bc "heal xterm.js resize-burst render drift", 3e01de0b09 "preserve composer after resize-burst healing",
  071bdb5a3f revert of "force full xterm.js alt-screen repaints", 0d353ca6a8 "bound retained state against idle OOM",
  5b386ced71 "selection perf". The fork grew a pure-TS yoga (2,393 lines), a virtualised ScrollBox, a terminal querier
  and an incremental differ: 27k lines.
- The interface needs far less than a general layout engine: a column of regions (transcript viewport, prompt zone,
  composer, status rule), bordered boxes floating above the composer, one scrollbar column. Every region is a list of
  styled lines of known width. There is no flex layout to solve.
- pi-mono's terminal UI (`repos/pi-mono/packages/tui/src/tui-alt-screen.ts`, `stdin-buffer.ts`) has no React: components
  render `(width) -> string[]` and a differential writer updates changed lines. opencode uses opentui (a native core with
  Solid), which needs a native binary per platform. deepseek-harness's CLI is not a full-screen UI.
- Startup: main's bundle is 4.1 MB, of which react-reconciler 1,080 KB (both builds) and undici 770 KB
  (`notes/arch/tui-web.md` §8). Without React the bundle is the app.

Design:
- `term/input.ts`: bytes to events, a pure state machine (chunking cannot change the result; Esc vs sequence is decided
  only by `idle()`).
- `term/screen.ts`: a frame is `rows x cols` cells (grapheme, width, style id). Regions render to styled lines; the
  compositor writes them into the frame; the writer diffs against the previous frame per row and emits only changed
  runs (cursor moves + SGR). Resize = new frame size, full repaint, no "healing".
- `term/width.ts` + `view/wrap.ts`: graphemes (Intl.Segmenter) and an East Asian width table; wrapping of styled text.
- State is feature-owned and every view is derived: `model/transcript.ts` (one store keyed by wire ids), `model/turn.ts`
  (turn phase), `model/prompts.ts` (open prompt cards), `model/composer.ts` (draft as segments: text and paste chips).
- `app/bindings.ts`: key dispatch as a table `(context, key) -> action`; `app/commands.ts`: slash commands from
  `commands.list` (the shared registry, served by rpc) with the few that draw client-side handled locally.
- Bundle: `bun build --target=node --minify` to one file; no runtime dependency besides `@hermes/wire` (inlined).

## The judge (`apps/tui/judge/`, goldens in `contracts/tui/`)

`bun apps/tui/judge/run.ts capture` drives main's `hermes --tui` (its TUI built from a copy at
`_refs/tmp/tui/main-copy`, main's backend through `b.sh`) in a pseudo-terminal (`Bun.spawn` with `terminal`) seen
through `@xterm/headless` (the emulator the dashboard embeds, with the Unicode 11 width addon), against
`tests/e2e/fake_provider.py` (now also streams `reasoning` and paces chunks with `chunk_delay`). Each scenario
(`apps/tui/judge/scenarios.ts`) runs in a fresh home under `HERMES_TUI_JUDGE_ROOT` (default `_refs/tmp/tj/<name>`) and
keeps named screens as `contracts/tui/<scenario>/NN-<name>.txt` and `.styled.txt`, indexed in `contracts/tui/INDEX.md`.
`check --target new` replays the same scripts against this tree's TUI on this tree's backend and prints a verdict per
screen and `MATCH: n of m (with colors: k)`. Normalized before comparing: clock times, elapsed times, session ids, the
version stamp, spinner frames, the random placeholder and the random busy face/verb. A row a normalization touched is
not compared for colour.

`contracts/tui/INVENTORY.md` is the screen-by-screen inventory of main (layout, banner, rows, composer, keys, palette,
pickers, prompts, errors, resume, resize, themes, files), with pointers into main.

What the judge does not cover: mouse (wheel, clicks, selection, scrollbar drag); OSC 11 background detection and light
terminals (xterm headless does not answer OSC 11, so every run is the dark palette unless set); kitty keyboard and
modifyOtherKeys negotiation (the emulator does not advertise them); terminal title and OSC 7501/7577 output; native
(inline) mode; Termux; images; the exit epilogue (launcher); the `$EDITOR` handoff; voice; timing (how fast anything
appears; mid-stream screens are racy and not counted); other terminal emulators' width tables; macOS and Windows key
conventions; locales other than English; skins other than `default` and `ares`; the agents, journey, billing,
connectors, plugins and pet overlays; queue editing and busy-input modes other than the default.

## Slices

| # | Slice | Judge | Budget | Commit |
|---|---|---|---|---|
| 0 | judge + goldens + inventory + plan | `run.ts capture` on main; `check --target main` reproduces main (40 of 41, see log) | 900 | [x] 296d291860 |
| 1 | pure core: input parser, width/wrap, markdown, transcript store, composer, history file | property tests (bug classes below), broken variants fail | 2,500 | [x] cb4cf74c49 |
| 2 | terminal + renderer + app shell: intro panel, transcript, composer, status rule, streaming, tool rows; backend over stdio | integration 5/5 (tool turn, clarify, interrupt, --continue, resize mid-stream) | 3,500 | [x] 92a31ea780 |
| 3 | prompts (approval, clarify), interrupt, slash palette, /help, pickers (model, sessions, skills), theme/skin, resume, composer features | judge: the remaining scenarios | 3,500 | [~] 3bfa2198fe (approval/clarify/interrupt/palette/help/pickers/theme/resume/paste drawn; see "Not done") |
| 4 | bundle + start-up measurements vs main | `scripts/bench.ts`, 5 alternating runs | 200 | [x] 3bfa2198fe |
| 5 | skins (main's table as data, `/skin` repaint), model picker steps 2-3, session switcher columns, skills hub inspect, queue strip and busy modes, `!cmd`, Esc Esc, undo, sticky prompt, mouse wheel acceleration, native mode, OSC 7501/7577, title/bell | judge + new scenarios | 3,000 | [~] run 2, see log (sticky prompt, wheel acceleration not built) |
| R2.1 | layout causes of 26 screens (title column, intro padding, failure/note gaps, blocked input rows, latency/t/s) | judge | 100 | [x] da6c2dd6de, 272757da25 |
| R2.2 | judge: title race (wait for the title), intended screens, OSC capture, palette-rows tool, timing normalizations | judge self-consistency | 300 | [x] dde13bc68e, 83a871c0e2, e0626dc545 |
| R2.3 | slash palette ranking against `commands.list` (+ Ink edge-space wrap) | judge vs stand-in backend | 200 | [x] 83a871c0e2 |
| R2.4 | terminal title, OSC 7501, OSC 7577, bells | integration `reports.test.ts` | 250 | [x] 4b23e34345 |
| R2.5 | inline and native mode | integration `inline.test.ts` | 250 | [x] 2b07c0a7be |
| R2.6 | mouse selection + OSC 52 copy | property `selection.test.ts`, integration `selection.test.ts` | 200 | [x] 1da9b50be5 |
| R2.7 | queue strip, busy modes, `!cmd`, Esc Esc, undo/redo, `$EDITOR`, pending-input journal (input helper) | judge `scenarios-input.ts` (9), property undo/queue/journal/interpolate, integration `input.test.ts` | 1,300 | [x] merged 025a065713 |
| R2.8 | skins as data, session switcher, model picker steps, skills inspect | judge `scenarios-views.ts` (4) | 600 | [x] 04805433c4, 9e391aa2fd |
| R2.9 | `/new`/`/clear` confirmation, switcher history columns, two-press delete, switcher colours | judge `sessions-delete` (6), integration | 250 | [x] bba9e33b7d, f3dc16dcae |

Bug classes pinned by property tests (`apps/tui/tests/property/`), each with its counterexample and a broken variant
shown to fail (evidence under `_refs/tmp/tui/broken-*`):
- input/paste/keys (T23 family): any chunking of a key/paste byte stream parses to the same events; paste order kept.
- T1/T2 transcript identity, replay and resume: a wire-event sequence with duplicates and replays gives the same
  transcript as the clean one; text written at offsets.
- T12 prompt cards: open set = opened minus closed, never resurrected.
- T21 markdown: rendering leaves code spans and fences byte-identical.
- T23 chips: the sent text equals the on-screen draft with chips expanded in on-screen order.
- wrapping at any width never loses, duplicates or splits a character.

## Needs from rpc (and the leads behind it), state at run 2

| # | Need | State |
|---|---|---|
| 1 | `commands.list` serves the shared registry for the terminal UI | **waits on cli** (registry move, cli plan). Contract, captured from main: `contracts/tui/palette-rows/slash.tsv` (the 95 rows main's palette offers at `/`, order and text) and `slash-mo.tsv` (`/mo`), made by `judge/palette-rows.ts`. Serve main's registry order (`hermes_cli/commands.py` COMMANDS: aliases right after their command), without what main's TUI drops (`handoff worktree backup palette mcp pet`, aliases `reset compact discard`), skills after (category `Skills`, as today), **and add `shared: bool` to `Command`** (main's `GATEWAY_KNOWN_COMMANDS`, i.e. registry `surfaces` all/gateway): a bare `/` lists shared commands first and caps the terminal-only ones at 30, while a typed word breaks ties in registry order, so one order cannot serve both. The TUI side is built (`app/palette.ts`, `SharedCommand` predicate, today "all shared") and checked against a stand-in backend serving those rows (`_refs/tmp/tui/r2/harness/`): slash/01, 03, 04 match in display order, slash/02 in registry order (+ intended row). main's TUI-only rows (`/logs`, `/mouse`, widget demos) are not served by anyone yet. |
| 2 | tool preview on `tool.started` | not served; `view/toolLabel.ts` derives it (tools lead) |
| 3 | release date in the version line; MCP servers in the panel | not on the wire (normalized by the judge) |
| 4 | the active skin | `config.get display.skin` + `config.changed{keys}`; skins are data in the TUI (run 2, views slice) |
| 5-8, 10, 11 | context window, context used, stored reasoning, titles, failure text, panel facts | **done** by rpc run 3 (`session.info`, `Usage.context_tokens`, `session.updated`, `turn.finished.error`) |
| 9 | approval prompts | **waits on tools** (detector `hermes.tools.approval.detect` on no branch); judge approval/01, 02, approval-deny/01 time out |
| 12 | `Usage.model_seconds` | **done** (bd98fe74c7); the wide rule draws `◷`/`↑ t/s` (`model/speed.ts`, last 10 calls) |
| 13 | the model picker's provider list (49 providers, chat labels, key state, main's order) | **waits on model lead** ("providers and whether each has usable credentials"; rpc plan); pickers/01 differs until then |
| 14 | a shell verb for `!cmd` | not asked: the TUI runs the shell itself in the session's cwd (the backend is on the same machine) |
| 15 | rewind / edit history (`Esc Esc` on an idle empty composer, `/rewind`) | waits on agent A5 + rpc `sessions.rewind` (rpc plan) |

## Interfaces I added for others

- `packages/wire/src/validate.ts:73`: `object(value, path)['kind']` (index-signature access; the strict base config
  the apps use refused `.kind`). No behaviour change. rpc lead: keep it when regenerating.
- `tests/e2e/fake_provider.py`: a step may carry `reasoning` (streamed first as `reasoning_content`) and
  `chunk_delay` (seconds before each chunk). Old scripts behave as before.

## Imitations of main kept on purpose (observed, not designed)

- The status rule shows `1 session` until the first answered turn of a session started in this process, and again
  after `/new` (main's count of its gateway's other live sessions behaves so in every golden, sessions-delete/06).
- Until the backend names the session, the right side of the status rule shows the prompt being answered; an
  answered turn clears it (main does the same: `─  long one` after an interrupt, the cwd after an answer).
- (Run 1 listed "a title's trailing pad cell falls past the right edge": wrong. main's right box is the label's
  own width after ` ─ `, trailing pad inside it, `appChrome.tsx:316-335`; fixed in da6c2dd6de.)
- Text wraps as Ink's does (wrap-ansi, `trim: false`): a word ending exactly at the edge sends the next space to
  the start of the next line, where it shows (palette usage lines, any reply). The composer keeps its own rule.

## Not done (next run)

- Waits on others: `commands.list` with main's rows and a `shared` flag (cli + rpc, need 1); approval producer
  (tools, need 9); the provider list (model lead, need 13: pickers/01, model-steps/01); rewind/edit (agent + rpc,
  need 15: the second Esc Esc and `/rewind`); `config.get` cannot tell an unset key from the default, so an
  explicit `display.busy_input_mode: interrupt` is read as the TUI default `queue` (busy-interrupt/01; rpc: say
  which keys are set); a shell verb with main's safety (`!cmd` runs `sh -c` locally, without main's dangerous-
  command block, secret redaction or credential stripping; tools/rpc).
- Not built: copying a soft-wrapped row as one line (main joins wrapped rows); native clipboard tools
  (pbcopy/wl-copy) besides OSC 52; reading the clipboard for right-click paste; sticky prompt; wheel
  acceleration; skin busy faces and verbs; user skins from `$HERMES_HOME/skins/*.yaml`; colour derivation and
  contrast floors of main's `fromSkin` (authored skin keys are exact, derived tones keep the base palette);
  key entry and disconnect in the model picker; typing to filter in pickers; plugins/agents/journey/billing
  overlays; Shift+Tab yolo; `tui-theme-boot.json`; i18n; `display.timestamps/sections`, `tui_compact`,
  `status_bar.fields`; kitty keyboard negotiation; Termux specifics beyond inline.
- Debt: `app/app.ts` is 1,110 lines (guideline ~800): move mouse selection, the Esc/Enter state and the
  editor hand-off into their own modules.

## Progress log

### Run 1 (2026-12-10)

- Judge: 18 scenarios, 44 screens (3 racy). `check --target main` (main against its own goldens):
  `MATCH: 39 of 41` at 3bfa2198fe (`_refs/tmp/tui/selfcheck-final.log`); the two misses (a placeholder the rule did
  not know, resize/01 captured before main's auto title) fixed in f124d8a69f and re-run 3 of 3.
- `check --target new` at 3bfa2198fe (`_refs/tmp/tui/new8.log`): `MATCH: 0 of 41`, `same below the session panel:
  16`, 4 MISSING (3 approval: no producer in the backend; error: different failure text). Why the rest differ,
  by cause (counted with `_refs/tmp/tui/below.sh` on `new8/`):
  - every screen with the session panel on it: backend facts in the panel (tool list, 0 skills, no system prompt
    size) — rpc/tools needs 3 and 11;
  - 9 screens whose only difference under the panel is the status rule's right side: no session title from the
    backend (need 8), so the cwd shows and the bar/clock budget changes with it;
  - slash palette (3) and /help: the command list is rpc's, not main's 91-row registry (need 1);
  - pickers (6): model list, sessions columns and skills hub not built to main's detail (slice 5) and backend data;
  - theme/03-ares: skins not built (slice 5);
  - resize/01: one list-wrap difference, fixed in f124d8a69f.
- Property tests (`apps/tui/tests/property/`, 17 tests): input chunking, wrap, markdown code (T21), transcript
  identity under duplicates/replays/resets (T1, T2), draft chips (T23), prompt cards (T12). Broken variants and
  their counterexamples: `_refs/tmp/tui/broken/*.log` (t23-chips-by-insertion, t2-concat-deltas,
  t1-match-user-by-text, t21-escape-dollars-everywhere, wrap-loses-on-split, input-esc-chunk,
  t12-no-closed-latch); each fails.
- Integration (`apps/tui/tests/integration/conversation.test.ts`): 5/5 against `python -m hermes.rpc --stdio`.
- Start-up (`apps/tui/scripts/bench.ts`, 100x30 pty, 5 alternating runs, load 3.1-3.3 on 24 cpus; raw
  `_refs/tmp/tui/bench2.txt`). main = `hermes --tui` through main's Python launcher; new = `node dist/hermes-tui.js`
  with no launcher (the cli lead's `hermes --tui` row does not exist yet: add its own start, ~35-45 ms for the
  cli's bare commands).

  | case | first frame, median (range) | ready, median (range) |
  |---|---|---|
  | main cold (fresh home: gateway daemon starts) | 840 ms (818-849) | 5,678 ms (5,568-6,196) |
  | new cold | 43 ms (41-44) | 225 ms (215-233) |
  | main warm (daemon up) | 766 ms (740-770) | 868 ms (844-874) |
  | new warm | 41 ms (38-49) | 201 ms (197-206) |

  What limits the new numbers: first frame = Node start (~10 ms) + evaluating the 108 KB bundle + one paint.
  Ready = the backend: `hello` answers 105 ms after its spawn, `tools.list` 40 ms more (tool registry import),
  then the UI's own ~15 ms; the backend is spawned before the first paint so the two overlap.
- Lines: `apps/tui/src` 5,270; tests 1,250; judge + scripts 1,295. Commits: 296d291860, cb4cf74c49, 92a31ea780,
  3bfa2198fe, f124d8a69f.

### Run 2 (2026-12-10/11)

- Start: merged `rewrite/first-principles` ed76a94d26 and `rw/rpc` bd98fe74c7 (54390dc72a; conflicts in agent
  `_open/_turn/session` and rpc `_agent/_app` resolved by keeping both sides; rpc suites pass; the agent's five
  compaction tests fail on the base: `_compacting.py:125` passes `reasoning_effort` to `Route`, which has no such
  field). Two helpers ran in sibling worktrees: input (`rw/tui-input`, merged 025a065713) and views (`rw/tui-views`:
  it captured four scenarios, then stopped with nothing committed; its goldens were taken over, the code written here).
- Judge, original 41 screens: before `MATCH: 8 of 41` (`_refs/tmp/tui/r2/before.log`), after `MATCH: 33 of 41`, 4 of
  them against intended screens (`_refs/tmp/tui/r2/final3.log`, whole run `MATCH: 66 of 76 (with colors: 50; 14
  compared to an intended difference)`). Causes fixed, once each: the rule's right label sits in a box its own
  width (11 screens); the intro's `paddingTop` row (7 thumbs); a prompt's own trailing blank row (error, `!cmd`);
  input rows hidden under a picker (2); latency/t/s (1); skins (1); the two title-race screens now wait for the
  title on both sides (main polls its roster every 1.5 s, `useMainApp.ts:759-772`: the untitled screen was a race).
  Still differing, by owner: approval/01, 02, approval-deny/01 (tools: no approval producer); slash/01, 03, help/01
  (cli/rpc: `Command.shared` and main's rows are on `rw/cli`, not merged; the cli lead reports `MATCH: 5 of 5` for
  slash+help with this UI over `rw/cli`); slash/02 (same, then intended); pickers/01, model-steps/01 (model lead:
  the 49-provider list); busy-interrupt/01 (rpc: `config.get` cannot tell an unset key from its default).
- Intended differences (`contracts/intended/tui/`, `REASONS.md`): main's stale scrollbar thumb (6), the hole a
  shrinking overlay leaves (2), `⚔` measured as two cells (1), queue-edit order main's comment asks for (2), the
  daemon-less session switcher (2), the palette running into the input row (1).
- New judge flows: 13 scenarios, 35 screens (input 9 / views 4), goldens captured from main first;
  `judge/palette-rows.ts` captures the rows main's palette offers. Judge rules added: a skin's agent name, t/s,
  the system prompt size (the prompt carries the weekday), a truncated session id, clock/rate digits do not move
  the compared rule's fill; the styled comparison re-applies new rules to the rows they touch.
- Tests: `just tui test` 46/46 (property: input, wrap + Ink edge space, markdown, transcript, composer, prompts,
  palette, selection, undo, queue, journal, interpolate; integration: conversation, reports, inline, selection,
  input). Broken variants this run: `_refs/tmp/tui/broken/palette-rest-before-prefix.log`,
  `selection-drag-order-kept.log`, and the input helper's undo-keeps-redo, queue-edit-to-back,
  journal-clear-first, interpolate-finish-order.
- Start-up (`apps/tui/scripts/bench.ts`, 100x30, 5 alternating runs, load 1.35-1.60; `_refs/tmp/tui/r2/bench.txt`):

  | case | first frame, median (range) | ready, median (range) |
  |---|---|---|
  | main cold | 799 ms (787-825) | 5,199 ms (5,179-5,335) |
  | new cold | 43 ms (41-47) | 465 ms (457-473) |
  | main warm | 724 ms (716-731) | 823 ms (814-830) |
  | new warm | 42 ms (40-44) | 421 ms (419-426) |

  First frame: Node start + evaluating the 168 KB bundle + one paint. Ready is slower than run 1 (225 ms) because
  the panel now waits on rpc's `session.info`, which opens the agent session at start: measured on a running
  server, `hello` 105 ms, `skills.list` 125 ms, `session.info` 149 ms (`_refs/tmp/tui/r2/bin/verbs.py`), and the
  two run one after the other (~300 ms between hello and ready). That moves `Session.open` off the first send
  (rpc plan, run 3). The limiter is the backend's skills sync and session open, not the UI.
- Lines: `apps/tui/src` 7,780 (run 1: 5,270), tests 2,480, judge + scripts 1,710. `app/app.ts` 1,110 (debt above).

### Run 2, resumed after the second host restart (2026-12-11)

- State found: `rw/tui` at 16fae05f7f (20 commits not on main); `rw/tui-input` merged; `rw/tui-views` holds one
  wip commit 0be34cb739 whose goldens are byte-identical to the ones already on `rw/tui` (04805433c4) and whose only
  new content is three uncaptured steps (switcher delete: confirm, deleted, closed) in `scenarios-views.ts`.
- Steps, in order: judge on 16fae05f7f (`_refs/tmp/tui/r3/before.log`); merge `rewrite/first-principles`,
  `just install`, `uv sync`; fix `conversation.test.ts` (clarify test read the last request, now the title side
  call); recapture the four views scenarios from main twice and keep only goldens both captures agree with;
  judge after; `just check`; mark the merge point here.
- Judge before (16fae05f7f, `_refs/tmp/tui/r3/before.log`): `MATCH: 66 of 76 (with colors: 50; 14 intended)`.
- Merged `rewrite/first-principles` 72ec92f73e as 66ca04dc9a (conflicts: `REASONS.md` kept both tables' rows;
  `rpc/_agent.py`, `_app.py`, `handlers/turns.py` taken as main has them, since the only rpc edits on this branch
  were the older `rw/rpc` merge). `uv sync`, `just install` done.
- The red test on main (`conversation.test.ts`, clarify: reads the last request, now the title side call) is
  already fixed on this branch in da6c2dd6de: it takes the last request that carries tools (side calls carry none,
  `tests/e2e/fake_provider.py:14`). Main is red only because `rw/tui` is not merged.
- **Merge point: 66ca04dc9a.** `just check` green (desktop 90/90, tui 46/46; `_refs/tmp/tui/r3/check2.log`); judge
  `MATCH: 66 of 76` (`_refs/tmp/tui/r3/merged.log`), i.e. 33 of main's original 41 screens, where main's branch
  stands at 8 of 41 (QUEUE.md, rpc r3 merge). One desktop property test (T20 workspace-children, 1.5 s
  liveness wait) failed once in four runs under load 3.7, passed the other three: not this lead's, flaky.
- Still differing at 66ca04dc9a, by owner: approval/01, 02, approval-deny/01 MISSING (tools: no approval producer);
  slash/01, 03, help/01, slash/02 (cli: `Command.shared` and main's rows are on `rw/cli`, not on main yet);
  pickers/01, model-steps/01 (model: the provider list); busy-interrupt/01 (rpc: `config.get` cannot tell an unset
  key from its default).
- Views goldens re-checked: two fresh captures of main (`_refs/tmp/tui/r3/mainA`, `mainB`, judge root `tj3/`)
  agree with each other and with the committed `skin-start`, `skills-inspect`, `model-steps`, `sessions-stored`
  goldens except in what the judge normalizes (ids, version, prompt size, t/s) and the judge-root path: kept as they
  are. The wip commit on `rw/tui-views` (0be34cb739) is not merged: its goldens equal these, and its three extra
  steps (switcher delete after Ctrl+D) cannot happen on main in that flow (Ctrl+D fails, "not attached"). The
  branch can be deleted.
- Found while reading main's switcher: the rewrite's stored rows showed the model where main shows `N msgs`, aged
  by last activity instead of start, and the footer offered `d delete` with nothing behind it; `/new` and `/clear`
  ended the conversation without main's confirmation. New judge flow `sessions-delete` (6 screens: `/new` confirm,
  switcher with a resumable row, history row, `press d again to delete`, deleted, closed), goldens from main,
  three captures agree (bba9e33b7d; rule: main's `local-<hex>…` ids cut to a column normalize like ours).
  Built in f3dc16dcae: the confirm box in the prompt zone (Enter, y, n, Esc, Ctrl+C; `approvals.
  destructive_slash_confirm: false` or `HERMES_TUI_NO_CONFIRM` skip it; `/new` mid-turn starts at once with main's
  "previous one keeps running" note, `/clear` mid-turn refuses with main's text), `new session started`, stored rows
  in main's history columns, the two-press delete over `sessions.delete` (any other key disarms), the switcher in
  main's colours (pickers/05-sessions now matches with colours). After `/new` the rule keeps `✓ <dur>` and counts
  `1 session` again, as main's does. Intended (REASONS.md): sessions-delete/01-04 (main leaves cells of the box
  before standing and blanks the panel row above the switcher), 06 (main's lagging thumb). Integration:
  `conversation.test.ts` "/new asks first; ... d, d" (`just tui test` 47/47).
- Judge after (f3dc16dcae, `_refs/tmp/tui/r3/after.log`): `MATCH: 72 of 82 (with colors: 57; 19 intended)`,
  before 66 of 76 (colours 50). The same ten screens differ, same owners as listed at the merge point.
- **Merge point: f3dc16dcae** (`just check` green: desktop 90/90, tui 47/47, `_refs/tmp/tui/r3/check4.log`; two
  earlier `just check` runs each hit one different desktop timing test under load 3.7-5.4, which passed on rerun).
- Lines: `apps/tui/src` +223 net this resume (8,106 .ts lines); `app/app.ts` 1,229 (debt grows: the confirm and
  switcher-delete state belong in their own module with the selection and editor code).

## From cli (round 3, 2026-12-10)
- `commands.list` now serves the shared registry (`hermes.slash`, main's rows and descriptions) as main's terminal UI
  offers them: registry order, aliases after their command, the names main's palette leaves out dropped
  (`commands.json` `terminal_ui_hidden`: reset, handoff, worktree, compact, backup, discard, mcp, pet, palette), and
  each row carries `shared` (wire `Command.shared`: main's gateway-known split). One line on your side:
  `paletteItems(this.commands, this.skillList, command => command.shared)` in `app.ts`. With that line on `rw/tui`
  merged over `rw/cli` (scratch `_refs/tmp/cli4/tuijudge`), `run.ts check --target new --only slash,help`:
  `MATCH: 5 of 5` (colors 2; the 3 colour misses are the description colour `#fff8dc` vs main's `#c0c0c0`, TUI theme).
  Terminal-UI-only rows main shows (`/logs`, `/mouse`, `/dialog-test`, `/grid-test`, `/ticker`, `/weather`) are not
  served: they are the client's own.
- `commands.run` now runs every registry command through the shared dispatch; `/title`, `/branch`, `/model` stay
  rpc's; `quit`, `new`, `clear`, `redraw`, `skin` are `runs: "client"` (refused on the server, as before).

## From rpc (round 4, 2026-12-11): judge at rw/rpc 81652f3e18 and what is left is drawing

`bun apps/tui/judge/run.ts check --target new`: `MATCH: 78 of 82` (with colors 59; log and screens
`_refs/tmp/rpc/r4/judge-resume{.log,/}`; was 73 at e9cb7764e7, main has 76). The wire now carries what the four
left need; each difference is in how the screen is drawn:
- `approval/01-asked`: `main` leaves one blank row between the tool row and the card and three blank rows under
  the card (the composer's rows, kept while the card is up), so the transcript sits 4 rows higher; `main`'s card
  title row ends `│║` (the transcript scrollbar column drawn inside the card's right edge); the status rule keeps
  `│ 1 session` while the card is open (ours drops it). The card itself (title, command, five choices, hint) matches.
- `busy-interrupt/01-after`: a send while busy with `display.busy_input_mode: interrupt` answers
  `Receipt.status: "redirected"` (the agent's `redirect`: same turn, the cut reply kept). `main` draws it as a
  `·  correction redirected` note under the first prompt, shows no `❯ second` row and no `───` turn separator,
  and (its own quirk) the final answer twice. Ours draws a new turn. Read `redirected` and draw main's note.
- `pickers/01-model`, `model-steps/01-global`: provider rows come from `models.list` = the model layer's
  `inventory()` in its table order (model lead; written in `plans/model.md`).
- Approval answers: `ApprovalPrompt.expires_at` (Unix seconds) and `prompt.closed{outcome: "expired"}` are new;
  `turn.respond` answers `accepted: false` when the timer or another client was first.

## From model (round 3, 2026-12-11): the picker's provider list
`models.list` now lists `main`'s picker providers in `main`'s order with `main`'s names (rw/model d4ed5ce31a). In the
judge's `pickers/01-model` and `model-steps/01-global` every row number and name now equals `main`'s; what differs is
the scroll window: `main` fills the window to the list's end (rows 38-49 with the cursor on 44, "↑ 37 more"), this TUI
keeps the cursor near the bottom ("↑ 32 more", rows 33-44, "↓ 5 more"). That is drawing (yours).
Screens: `_refs/tmp/model/r3/tuijudge/`.

## From the overall lead (2026-12-11, 13:50 UTC): the terminal UI is low priority
The operator: "I kinda don't care about the TUI... so save your tokens; also some differential in screens is quite
fixable." No new terminal UI work is to be started: no renderer bake-off, no third round, no chasing the last four judge
screens. What is already in progress in `apps/tui` finishes only where it is cheap: the type rules and lint stay (they
are tree-wide), the two small drawing fixes and the `app.ts` split are dropped unless already done. Known and accepted
as a gap for the final report: the terminal layer has been checked in one emulator only (headless xterm.js), and the
original's Ink fork carries about 100 real-terminal fixes that were never turned into tests here.

## From the overall lead (2026-12-11, 14:50 UTC): the interactive prompt and the TUI become one terminal UI
Operator's decision (FRESH.md, "One terminal front end"): `hermes.cli.repl` and `apps/tui` dissolve into one new
terminal UI; bare `hermes` opens it; no `--tui`; it is redesigned, not matched to the original. A terminal lead
(`notes/plans/terminal.md`) owns `apps/tui`, `src/hermes/cli/repl/` and their tests from now on.
For the command-line lead: stop all work on the Python REPL at once: the 24 `test_cli_repl_vs_main` failures, the three
`slash-*` REPL differentials, and your brief's item 5 (the live REPL run) are dropped; do not fix them. Everything else
in your brief stands (plain commands, the session rows, gateway on demand, the slash REGISTRY, which the new UI will
use over the wire). The `hermes` entry point stays yours: the terminal lead will ask you for the launch hand-off.
