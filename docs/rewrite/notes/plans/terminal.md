# Plan: terminal (one terminal UI for Hermes; bare `hermes` opens it)

Lead `terminal`. Worktree `/home/dev/workspaces/_refs/wt2/terminal`, branch `rw/terminal`, wrapper
`/home/dev/workspaces/_refs/wt2/terminal.sh`. Owns `apps/tui`, `src/hermes/cli/repl/`, their tests and judges
(`contracts/tui`, `tests/differential/test_cli_repl_vs_main.py`, the REPL scenarios). Scratch and evidence:
`/home/dev/workspaces/_refs/tmp/terminal/` (copies of the operator's homes under `homes/`, never in the repository).

## Merge points

**Round 6 (17:10 resume):** `rw/terminal` crossed the layout conversion and merged main f1f9c6375a at `eb1d7c8809`
(clean, no conflicts); green there: `just tui test` 59 pass 0 fail 0 skip, `typecheck lint fmt-check types`, ty,
ruff F/I001/TID251, `test_terminal_synth.py` + `tests/e2e/test_cli_tui.py` 11 pass. MP2-MP6 below **can be merged at
`eb1d7c8809`**.
**MP1b (parity inventory): `5421513e79`, can be merged**: `contracts/parity/inventory/terminal.tsv`, 62 rows from
section 1 (`where` resolved in `main` by `_refs/tmp/terminal/scripts/inventory_tsv.py`, hand-checked where the first
match was wrong); `PARITY.md` regenerated from `_refs/tmp/shards-stack`: terminal 0/62 proven, 37 built, 19 absent,
6 different on purpose (no row is "proven": nothing compares the new UI with `main`, by design).
Helper H3 (`rw/terminal-term`, brief `briefs/fresh/terminal-h3-requirements.md`): the requirements table as tests
against the shipped OpenTUI UI (H1's harness kept, its `term/` fixes dropped). Running.
**MP2b (design round 2, the operator's 17:25 bar): `5f25fd1e07`, can be merged** (nothing user-visible: views and a
gallery script). Views of product's catalogue values in every state, as pure functions: `views/values.ts` (the
catalogue's shapes, replaced by `@hermes/wire` imports when product's slices land; three asks written in
`plans/product.md` "From terminal"), `views/process.ts` (a row under its tool call; the processes panel with the
selected output tail), `views/delegation.ts` (tree three deep, settled children folded first, failure reasons
inline), `views/switcher.ts` (grouped by day, source icon, size, cost, age, match spans lit, filter chips, query
time; `list` or `split` with a preview pane from 110 columns), `views/states.ts` (seven tool-call states, failed
turns by error kind with the one action). Screens: section 6b. Not wired to the live UI yet: the wire has none of
these values (product changes 3-7).
**MP4b (sessions, user-visible behind `HERMES_TERMINAL=1`): `01e7f7e611`, can be merged**: the live switcher is the
new panel (`views/switcher.ts`, split with a preview from 110 columns; `sessions.search` markers turned into ranges
at the entrance until `sessions.query`); `just tui test` 59 pass 0 fail 0 skip (integration `terminal.test.ts` 9/9).
**MP4c (session identity): `e17f10e3fb`, can be merged**: the new UI mints `local-<64 hex>` ids with `source: cli`;
the engine files them as `main`'s chat at this terminal (`local`/`cli`, chat columns). e2e `test_cli_tui.py`,
`test_rpc_session_facts.py`, `test_rpc_history.py` 18 pass 0 fail 0 skip; the new test fails with the filing
removed. Still owed for `test_cli_session_rows_vs_main` parity: end reasons (`cli_close`, `/new` `new_session`,
`/resume` `resumed_other`), no `cwd` on a `/new` row, untitled-when-continued. Before MP7: `cli/commands/tui/sessions.py`
`_resolved` imports `cli/repl/launch.resolve`: move it out of `cli/repl/` first.
**MP5b (keys): `96ce2a3b92` (+ ledger `5c5b0cec20`), can be merged**: Ctrl+R history search (C5), Ctrl+O and
`/details some|all|none` (R5, global level; per-item later), Ctrl+G `$EDITOR` (C11), Ctrl+Z suspends as a shell
job, the whole process group so the `hermes` launcher stops with it (L2; decision: Ctrl+Z is the prompt's and every
shell program's suspend, undo moves to readline's Ctrl+_; the Ink TUI had undo there). `just tui test` 63 pass 0
fail 0 skip; the suspend test runs the UI as a job of an interactive bash and resumes it with `fg` (a session
leader's orphaned process group drops SIGTSTP, so a bare pty cannot test it). Ledger: terminal 40 built, 15 absent,
7 different on purpose.
**MP5c: `4a5b20449f` (+ ledger `6f71118faa`), can be merged**: Esc Esc on an empty composer takes your last message
back to edit (S6, `sessions.rewind`; the reply leaves); after a quit the last exchange stays on the normal screen
(L3); exit now awaits OpenTUI's `renderer.closed` before writing or exiting (its documented contract; the old exit
skipped it). `just tui test` 65 pass 0 fail 0 skip; `tests/e2e/test_cli_tui.py` 7 pass. Ledger: 42 built, 13 absent.
**MP5d: `a97b833655` (+ ledger `da661280b1`), can be merged**: backend death said and survived (L6: notices for
restarting / back / failed, `/logs`; test kills it mid-session), `@` file completion (C9b, `files.complete`), images
(C8: a pasted or dropped image path and `/image PATH` through `attachments.add_path`, sent with the next message;
test checks the request carries the image). `just tui test` 68 pass 0 fail 0 skip. Ledger 44 built, 11 absent.
**MP1c + MP5e: `4073d5b260`, can be merged** (all checks green there: `typecheck lint fmt-check types`, `just tui
test` 69 pass 0 fail 0 skip). Merged H3 (`rw/terminal-term` 2b6f0eb35b at `dc7409b178`): the requirements table as
tests against the shipped UI, `just tui requirements` (~10.5 min): every "yes" row K01-K20, O01-O09 passes in
xterm.js, Ghostty, WezTerm and kitty, alone, under tmux and under Zellij (348 pass, 0 fail, 0 skip; K04 and K10 are
`test.failing` under Zellij: Zellij breaks them before the UI sees a byte; K10 may now pass there, recheck). Product
fixes from H3: hello race at start (app stuck at "starting" when the backend answered before the renderer),
watchdogs for an unterminated paste (K04) and a cut-off mouse report (K10), an unterminated OSC 8 hides only its
opener (O05), `NO_COLOR` draws default colours (O08). Mine: Ctrl+D twice deletes from the switcher; **bug fixed**:
Enter on an open slash-completion list sent the command's name without its slash to the model (`/new` became the
message "new"); `run/app.ts` split under the 800-line ratchet (`run/switcher.ts`, `run/answers.ts`, `run/key.ts`).
**MP7a (bare `hermes` opens the new UI): `efe81fc634`, can be merged.** `wanted()`: a chat launch on a terminal
opens the UI unless it is `--cli`, `-q`/`--oneshot`, `--format stream-json`, `--safe-mode`/`--ignore-user-config`
without `--tui`, or sets a flag the UI does not carry yet (`_NOT_CARRIED`/`_UNFORWARDED`: those keep the prompt);
`--tui`/`--native` accepted as the same; `HERMES_TERMINAL=0` runs the old bundle until step 4. The launcher ensures
the gateway (cli's item 3); `main`'s first-run offer now runs before the UI check (it was skipped by a UI launch).
Fixed on the way: a late draw after exit crashed the UI with OpenTUI's `SessionClosed` (exit 1); a new
conversation now names itself to the launcher's epilogue. Judges of the prompt pass `--cli` on our side. Checks:
`typecheck lint fmt-check types`, ty, ruff (changed files); `tests/e2e/test_cli_tui.py` 7 pass (rewritten for the new
bundle: the last exchange on the normal screen, plain lines without a terminal, bare `hermes` opens the UI and
`--cli` the prompt); `test_cli_repl_consent`, `test_cli_repl_prompts`, `test_plugins_cli`, setup first reply (first
test) 11 pass 0 fail; `test_cli_repl_vs_main` on start-modern/text-turn/text-turn-classic/tool-call/resume: 3 pass 2
fail against `main` (the base's full run failed 4 of those 5: the prompt's known differences, dropped by cli). Base
problem, one line: `test_services_setup_first_reply::test_a_custom_endpoint_to_first_reply` fails at load 30-40
with every change of mine reverted (it passed twice on the base at the same load: timing).
Time to a usable prompt, bare `hermes` (launcher included, 5 runs, load 29-34, `_refs/tmp/terminal/scripts/bare_start.py`):
first frame 287 ms median (259-460), the composer takes keys from it; backend ready 736 ms. Original: 1,641 ms.

**MP7 steps (written 20:30 before starting; a stop mid-wave resumes here):**
1. MP7a, the switch: `cli/commands/tui/__init__.py`: `wanted()` true on a tty for a chat launch that sets none of
   `_NOT_CARRIED`/`_UNFORWARDED` and is not `-q`/`--oneshot`; `--tui` and `--native` open the new UI (accepted, same
   as bare); `_command` runs `dist/hermes-terminal.js` (the old `hermes-tui.js` only with `HERMES_TERMINAL=0` until
   step 4); `--cli` keeps the prompt until step 3 (an old alias keeps working). Launcher ensures the gateway
   (`gateway_demand.ensure_behind` before the spawn, as the prompt does at start: cli's note). Tests that spawn bare
   `hermes` expecting the prompt pass `--cli` on our side (`tests/e2e/{repl_pty,test_cli_repl_consent,
   test_cli_repl_prompts,test_plugins_cli,test_services_setup_first_reply}.py`, the drivers of
   `tests/differential/test_cli_repl_vs_main.py`, `test_cli_slash_vs_main.py`, `test_services_setup_vs_main.py`,
   `test_model_auth_logins_vs_main.py`); `tests/e2e/test_cli_tui.py` updated for the new bundle.
2. Carry the flags the prompt takes into the UI through `NewSession` (model/provider, toolsets, skills, yolo,
   checkpoints, pass_session_id, accept_hooks, ignore_rules, reasoning; `-q`/`--image` stay the prompt's `single`
   path, moved out of `cli/repl/`), then shrink `_NOT_CARRIED`.
3. The line fallback takes the non-tty chat; `--cli` accepted and ignored (decision: an old alias must not break);
   move `cli/repl/launch.resolve` and `single` out of `cli/repl/` (users: `commands/chat.py`, `commands/skin.py`,
   `commands/tui/sessions.py`, `cli/slash/terminal.py`).
4. Delete `src/hermes/cli/repl/` (5,179 lines), prompt_toolkit (`pyproject.toml`, `core/config/table.py`,
   `cli/table/{chat,__init__}.py`), the old UI (`apps/tui/src/{app,view (after moving markdown/syntax/theme/skins),
   term (after moving the Frame the headless writer uses), entry.ts}`, `hermes-tui.js`), the judges (the 82-screen
   judge, `contracts/tui`, `test_cli_repl_vs_main.py` and the REPL scenarios, `test_cli_repl_modals.py`,
   `test_cli_paste_order.py`, `test_cli_repl_prompt_lifecycle.py`), each with a `contracts/intended/REASONS.md` row
   naming this decision; the parity ratchet rows they proved re-pointed or accepted as loss with the reason.
Left before MP7 (bare `hermes`): `!cmd` (C10, wire W6), queue delete without editing, `/new` confirm, the bell setting, skins live, search within a session
(R4, W1), help overlay (P2), session end reasons (`cli_close`, `new_session`, `resumed_other`), voice (L7).

| # | What | Commit | State |
|---|---|---|---|
| MP1 | inventory (below), benchmark script + synthetic transcripts, terminal-requirements table and its tests; nothing user-visible | inventory, table, bake-off: notes only; repo parts from helpers: H2 `rw/terminal-bench` (synthetic home through the store `a6ef0bafbb`, its test `eefe8f9df3`, the pty benchmark with targets repl / tui-old / terminal `c49aaf14a1`), H1 `rw/terminal-term` (the requirements table as tests in xterm.js and Ghostty, alone and under tmux, `d2323614aa`) | H2 merged (`debe9c7a68`; report: numbers below). H1 still running at the end of this round: merge `rw/terminal-term` after reading its last commits. Note on H1: it was briefed while the hand-written layer was the choice; its tests drive a probe built on `term/`, which the OpenTUI decision retires: keep the table-as-tests harness and point its probe at `dist/hermes-terminal.js` (the same black-box rows), drop its `term/` fixes |
| MP2 | decision (score sheet) and design note, screens rendered | `412e8fcfca` (core: transcript store, viewport, session state, views, headless, shots; nothing user-visible, `tsrs` + `oxlint` clean) | **can be merged** |
| MP3 | slice A conversation on OpenTUI, behind `HERMES_TERMINAL=1 hermes` | `aff140821f` (latest; first green at `9aecfa55f5`; properties T1, T2 and the anchor law `2a64965d97`, broken variants `_refs/tmp/terminal/broken/`) (compose, send, stream, tools, reasoning, approvals and clarify by key, Esc Esc / Ctrl+C interrupt; `just tui test` integration `terminal.test.ts` 4/4 against the real backend) | **can be merged** |
| MP4 | slice B sessions: resume (`--resume`), older pages on scroll, Ctrl+X / `/resume` switcher with filter, `/new` | `9aecfa55f5` (in MP3) | `aff140821f`: the switcher also searches every message of every session from three letters on (`sessions.search`; integration test) | can be merged; search within one session (R4, W1) not built |
| MP5 | slice C slash commands (`commands.list` completion, `commands.run`), `/model` picker | `9aecfa55f5` (in MP3) | can be merged; queue strip editing, `!cmd`, images not built |
| MP6 | slice D line fallback (no tty, pipe, `TERM=dumb`): plain lines, never an escape | `ff31de4968` (integration test asserts no `ESC` byte) | can be merged |
| MP7 | replacement: bare `hermes` opens it; REPL, prompt_toolkit, old `apps/tui`, old judges deleted | — | **not started**: the new UI does not yet cover the inventory's essentials. Done since MP3 (`2979b03932`): queued messages shown above the composer with Up to take the newest back (T3, `turn.unqueue`), long pastes as chips with Ctrl+P (C6), mouse wheel (L4), terminal title and desktop notification (T14, T15); integration `terminal.test.ts` 8/8. Left before the switch: deleting a queued message without editing it, `!cmd` through the backend (C10, W6), images (C8), Ctrl+R history search (C5), search in and across sessions (R4, S2, W1), `/rewind` and Esc-Esc edit (S6), branch and rename (S3, S4), copy (`/copy`, OSC 52) and selection (R3), skins (L5, S12), the bell setting (T14), suspend (L2), the exit epilogue print of the last exchange (L3), backend restart on crash (L6), voice (L7). Then: `wanted()` true for a bare tty launch, `--tui` accepted and ignored (an old alias keeps working), `--cli` refused with a pointer to the line fallback; delete `src/hermes/cli/repl/`, prompt_toolkit, `apps/tui/src/{app,model,view,term}` and `entry.ts` (move `model/composer.ts`, `model/history.ts`, `view/{markdown,syntax,theme,skins.json}` first), the 82-screen judge and `contracts/tui`, `tests/differential/test_cli_repl_vs_main.py`, each with a REASONS row |

## Decision (for the operator)

**Build on OpenTUI (`@opentui/core` 0.9.9, its imperative core API, no Solid/React), TypeScript on Node 26 with
`--experimental-ffi`; the transcript's paging, layout and virtualization are ours (section 5); delete the Python
REPL, prompt_toolkit and this tree's hand-written terminal layer.** The first draft of this decision (16:00) chose
the hand-written layer on the numbers; the operator's rule arrived the same hour ("Why not use a well built robust
library than hand-roll everything", FRESH.md "Dependencies"): a library is the default unless it fails a requirement
that matters. OpenTUI failed four rows out of the box; three are configuration, now set and re-tested:
DEC 2026 under tmux/Zellij (`synchronizedOutput: 'never'` when `TMUX`/`ZELLIJ` is set: O02, O03 pass), the 100 ms
resize (its `debounceDelay`, set to 1 ms: resize 2.6 ms), and `NO_COLOR` (the palette's job, ours). K04 (an
unterminated paste) fails in every candidate and is fixed in the app with a watchdog. With that, OpenTUI 0.9.9
passes 27 of 29 rows and opens the 3,595-message session in 146 ms (own layer 83, vercel-tui 112). Version: 0.9.9
(2026-11-23) is the newest that clears the workspace's 14-day release gate; 0.9.17 measured the same.
Why OpenTUI over vercel-tui, whose numbers are as good and whose install is lighter: it is the mature one (49
releases since September, opencode ships it to millions, Windows x64/arm64 binaries), the operator built on it
before and was satisfied, and vercel-tui calls itself an experiment whose API will change before 1.0. Its costs,
to be solved rather than avoided: a 9 MB native library per platform (8 npm platform packages; pnpm installs the
host's; the installer and wheel must carry the right one: packaging and pm leads), Node's experimental FFI flag
(pm pins Node 26.12.1, so the flag's behaviour is pinned with it), 2.3x the bytes of the hand-written layer while
streaming (20 KB/s at 80 tokens/s), and a native crash taking the UI down without a JS stack.

The sheet as first measured (medians of 3 alternating runs; OpenTUI 0.9.17 before its configuration):

Method in section 4; load average 19-21 from other leads' work, `_refs/tmp/terminal/bench-slices.jsonl`; requirement
rows from `_refs/tmp/terminal/req/*.json`):

| | own layer | OpenTUI 0.9.17 | pi-tui 1.9.1 | vercel-tui 0.4.1 | Textual 8.2.8 |
|---|---|---|---|---|---|
| open the 3,595-message session (spawn to marker) | **83 ms** (81-115) | 178 (129-192) | 164 (154-193) | 112 (104-112) | 328 (208-328) |
| hello-world first frame, runtime included (1 run) | 41 ms (old TUI's bench) | 110 | 90 | 48 | 143-280 |
| scroll: p95 latency per page / KB written per page | 38 ms / 4.2 | 44 / 6.9 | 41 / 4.6 | 35 / 4.2 | 53 / 6.8 |
| resize with the long transcript | **3.6 ms** | 103 | 2.7 | 4.0 | 19 |
| stream 80 tokens/s into it: CPU / bytes per s | 3.4 % / 8.8 KB | 3.1 % / 20.1 KB | 2.8 % / 8.7 KB | 2.3 % / 8.6 KB | 22 % / 337 KB |
| RSS after scrolling 4,000 lines each way | 253 MB | 304 | 268 | 344 | **61** |
| requirement rows passed (of 29, Ghostty core + pty) | 23 | 25 | 17 | 25 | not run |
| rows failed | K04 K07 K10 O04 O08 O09 | K04 O02 O03 O08 | 12 (sanitizing, restore, DEC 2026 left to apps) | K04 K07 O02 O03 | |
| install on 5 platforms | nothing (pm already ships Node 26 everywhere) | 18 MB TS + a 9 MB native library per platform (8 packages); Node >= 26.4 with `--experimental-ffi`; 0.9.17 is newer than the workspace's 14-day release gate | 3 MB + marked | 2.6 MB, no deps | a Python dep (8 MB); none for the runtime |
| lines this project owns | ~1,200 now + the fixes (~300) | 0 of 87 k TS + 171 k Zig, plus boundary shims (the operator's branch carried 4) | 0 of ~20 k | 0 of ~24.5 k | 0 of Textual; a Python UI over the wire |
| alive | ours | 49 releases since September; opencode ships it | 27 releases since September | 6 releases; "experimental, API will change before 1.0" | active |
| what it makes hard | we own every terminal quirk (the table is how) | Node FFI is experimental; a native crash takes the UI with no JS stack; renderables per message cost memory (the branch's 686 MB story), so we would use one drawing surface and get little beyond input parsing; DEC 2026 under tmux/Zellij; 100 ms resize | its alt-screen document model owns scrolling (PageUp had to be intercepted before it) | young API | 22 % CPU and 337 KB/s while streaming in a straightforward widget; the desktop and the wire's typed client are TypeScript |

The transcript work (layout, wrapping) is the same core for every candidate and dominates scroll CPU (5-6 s for
400 pages, all candidates): the renderer is not where long sessions are won; the app's paging and layout are
(section 5). (First draft's reading, superseded above:) Among renderers, ours opens fastest, resizes in 4 ms, writes the fewest bytes, needs nothing installed,
and its six failing rows are each a small fix with a test (helper H1). OpenTUI passes two more rows today but costs a
native library on five platforms, an experimental runtime flag, 95 ms more to open, 2.3x the bytes while streaming
(SSH cost), 100 ms per resize, and its strength (native widgets and layout) is exactly what a paged transcript
does not use. Language: TypeScript, following from the choice (pm ships Node; `@hermes/wire` is generated for it;
the desktop shares it). Start-up: Node + the bundle reached a first frame in 41-43 ms in the old TUI's bench; bare
`hermes` adds the Python launcher (~40 ms for a bare command), so the target is a usable prompt in ~150 ms, against
265 ms for this tree's Python prompt and 1,641 ms for the original.

What would change my mind now: OpenTUI failing a requirement that matters in a terminal core not yet tried (kitty, WezTerm, foot, Windows Terminal), or its Node FFI path breaking on a Node upgrade pm cannot hold back; then vercel-tui (pure TypeScript, equal numbers) is the next candidate. The first draft's list: (1) the requirement tests in more terminal cores (kitty, WezTerm, foot, tmux/Zellij)
showing rows our layer fails that OpenTUI passes, at a cost to fix above its install cost; (2) OpenTUI on Node
without `--experimental-ffi` (N-API or stable FFI) and its resize and byte-rate gaps closed; (3) the operator
choosing inline images and native widgets (OpenTUI's Image, Markdown with tree-sitter) over start-up and install
cost.

## The operator's OpenTUI branch (`hermes-opentui`, nine `docs/opentui-*.md`): what this evidence confirmed and overturned

Confirmed: (1) OpenTUI as the engine (25-27 of 29 requirement rows; the mature candidate); (2) Node 26 with
`node:ffi`, no Bun (pm ships Node 26.12.1); (3) virtualize the view, never cap the store (no opencode 100-row cap,
no 3,000-row cap either); (4) their backlog's W1 "thin renderer: bodies in SQLite, the client keeps stubs and fetches
bodies for the window; design the windowed read first" (memory-story, dev-handoff #5): built as the paged transcript
(`sessions.messages{before, limit}`, an LRU of bodies); (5) `correctionIsLegal`: nothing on screen moves when heights
change off screen (our anchor law, a property test with a broken variant); (6) catalogs loaded lazily, not at boot
(dev-handoff #4: commands after `hello`, models on picker open); (7) the busy queue's bounds (100 rows / 4 Mi code
units); (8) streaming is where OpenTUI wins (theirs ~3x frame rate; ours 6.7 % CPU against the old TUI's 26.3 %);
(9) the ~100 MB floor of Node + OpenTUI (ours 100 MB UI RSS at open) and Ink's faster first byte (old TUI 118 ms
to first frame, new 189 ms through the launcher).
Overturned: (1) a native renderable per message with exact-height spacers under Solid's `<For>` (the 686 → 300 MB
story): we draw the transcript on one buffer from our own row layout, so there is no handle table to exhaust and no
spacer to measure; the 3,595-message session opens at 100 MB UI RSS against their 300-375 MB at 2,000; (2) Solid and
Effect 4: the imperative core only, decoding at the entrance with the wire's generated parsers; (3) the display cap
`HERMES_TUI_MAX_MESSAGES=3000`: no cap, the whole session pages; (4) Ink as fallback and engine auto-selection: one
UI, the line fallback is the only other mode; (5) "layout reflow is OpenTUI's one honest loss (~13 ms, ~100 ms under a
storm)": it was its `debounceDelay`; at 1 ms a resize with the long transcript takes 3-5 ms; (6) "Windows and Termux
fall back to Ink": 0.9.9 ships Windows x64/arm64 libraries (not run on this host). New, not in their documents:
DEC 2026 must be off under tmux and Zellij (rows O02/O03), and OpenTUI writes 1.7x the old UI's bytes while streaming.
Not re-tested here: their four boundary shims (negative FFI coordinates, handle exhaustion, renderer lifecycle,
clipboard), the 1 GB V8 heap default, tree-sitter grammar fetching (we do not use OpenTUI's Markdown).

## References read (per the overall lead's 13:30 note: document read, one thing it changed)
- `hermes-opentui/docs/`: all nine; memory-story and native-engine (above); parity-matrix (the queue bounds, crash
  respawn 3/60 s, Ctrl+G editor lifecycle as rows to keep); upstream-alignment (keep renderer quirks in one boundary
  module: ours is `main.ts`); env-flags (user-facing behaviour in `config.yaml`, env vars only for plumbing: we keep
  `HERMES_TUI_DISABLE_MOUSE` and the trace var only); release-evidence (the startup and hydration cells our benchmark
  repeats); dev-handoff (W1 first); native-development and fork-cutover (install topology: one Node, one bundle).
- `opentui/packages/web/src/content/docs/` (rendering-pipeline, renderer options): one drawing surface, not a renderable
  per message; `synchronizedOutput` and `debounceDelay` are the two settings rows O02/O03 and resize needed.
- `opencode/` (`packages/tui` session route, AGENTS.md): tail-first open and anchor-on-prepend.
- `vercel-tui/apps/docs` (long-lists guide): a scroll area given a total draws only rows in view (our viewport).
- `pi-mono/packages/tui/README.md`: DEC 2026 around every update is wrong under multiplexers.
- `terminal-control/{README,AGENTS}.md`, `docs/`: Ghostty's core for the requirement rows and the PNGs.
- `product.md` (17:45): every view of a process, delegation, tool call, conversation row is a rendering of its value.

## Restatement (before any design)

The terminal UI is the program a person sits in when they type `hermes`: they talk to the agent, watch it
work (text streaming, reasoning, tool calls and their results, questions it asks back), steer or stop it, and
move between conversations (old ones, branches, other profiles and models). Its inputs are key, paste and mouse
bytes from a terminal of unknown kind and size, and the wire's events and answers (one `hermes.rpc` server over
stdio, the same wire the desktop uses); its outputs are bytes to the terminal and verbs on the wire. Its state is
the conversation as the store holds it (pages of messages fetched on demand), the live turn (deltas written at
offsets), open prompts, the queue, the draft and the screen. It must never: lose or duplicate a character the user
typed or the agent sent, show a message twice or out of order, send something the user did not send, answer a
prompt the user did not answer, leave the terminal in a broken mode after exit or a crash, or cost memory and time
in proportion to the length of the session instead of the size of the screen. What is hard: sessions of thousands
of messages and megabytes (the operator's largest real one: 3,595 messages, 9.9 M characters) must open, scroll,
search, resize and stream at frame rate; terminals and multiplexers disagree on keys, widths, paste, mouse and
synchronized output (the original's Ink fork carries ~100 fixes for that); and start-up has a budget (bare `hermes`
to a usable prompt: the Python prompt today ~265 ms, the original 1,641 ms; the new default may not be slower than
the original and should be near the prompt).

## 1. Inventory: what a person does in a terminal with Hermes today (the spec)

Sources: the classic prompt (`cli.py`, `hermes_cli/cli_*`, survey `notes/arch/cli-core.md` §2.5), the Ink TUI
(`ui-tui/src`, `tui_gateway/`; screen-by-screen survey `contracts/tui/INVENTORY.md`, made from `main` by the first
TUI lead), the OpenTUI branch's parity matrix (`repos/hermes-opentui/docs/opentui-parity-matrix.md`, 58 slash
rows), and `git log` in `main` for intent (commit ids below). "REPL" = classic prompt, "Ink" = `hermes --tui`.
Verdict column: what the new UI does (keep / redesign / drop, and whose idea wins).

### 1.1 Composing

| # | Interaction | Who / what breaks without it | REPL | Ink | Verdict |
|---|---|---|---|---|---|
| C1 | Type a message, Enter sends | everyone | yes | yes | keep |
| C2 | Multi-line: Shift/Alt/Ctrl+Enter newline, `\`+Enter continuation, Ctrl+J where LF is distinct | code, lists; terminals that cannot tell Shift+Enter (Apple Terminal, tmux without extkeys) need `\`+Enter | Alt+Enter, `\`, Ctrl+J | all of them + LF on mac/WT/SSH/Ghostty/WSL | keep Ink's set (superset); `\`+Enter as the always-works path |
| C3 | Editing keys: word moves, kill line, kill word, Home/End, undo/redo (Ctrl+Z/Y) | everyone used to readline | readline (prompt_toolkit emacs mode) | readline set + undo/redo + selection | keep readline set + undo/redo; drop mouse text selection inside the composer (low use, costly) |
| C4 | Prompt history: Up/Down, persisted across runs | repeated prompts | `FileHistory` `~/.hermes_history` (never trimmed) | same file, last 1,000 | keep the file and format (a user's data on disk); per-profile as today |
| C5 | Ctrl+R reverse history search | readline users | yes (prompt_toolkit) | no (Ctrl+R = agent dock) | **REPL had the better idea**: Ctrl+R searches history; the dock moves (see D3) |
| C6 | Paste text, large paste collapses into a chip `[[ … N lines ]]`, Ctrl+P expands | pasting logs/code floods the composer and the terminal | `[Pasted text #N: K lines → path]` (file on disk) | chip in the draft, thresholds `paste_collapse_threshold` 5 lines / 2,000 chars (ab42658dfc) | keep Ink's chip (the draft stays editable, the sent text is exact); same config keys |
| C7 | Bracketed paste + fallback detection (CR held 250 ms) | text+Enter in one write must not submit early; terminals without 2004 | prompt_toolkit | fork fix (see requirements table) | keep, as requirements rows |
| C8 | Paste an image (Ctrl+V/Alt+V, a dropped path, `/paste`, `/image <path>`) | screenshots for the agent | Ctrl+V, `/paste`, `/image` | same + drop detection | keep; goes over `attachments.put`/`add_path` |
| C9 | `@` file completion, `/` command completion with descriptions | discoverability; long paths | prompt_toolkit completer | palette under the composer | keep Ink's palette (descriptions, ranking); file completion from `files.complete` |
| C10 | `!cmd` shell escape, `{!cmd}` interpolation | quick checks without leaving | `bang_shell.py` (timeout 124, Ctrl+C 130; off under gateway) | `shell.exec` | keep `!cmd`; run through the backend (same safety as the agent's terminal tool, not raw `sh -c`) — **wire need W6** |
| C11 | Open `$EDITOR` on the draft (Ctrl+G) | long prompts | yes | yes | keep |
| C12 | Placeholder hints | first-run discovery | tips | random tip | keep one quiet line |
| C13 | Ctrl+S stash draft | rare | yes | no | drop (Esc Esc pushes the draft to history, Up recalls it: same need) |

### 1.2 While a turn runs

| # | Interaction | Who / what breaks without it | REPL | Ink | Verdict |
|---|---|---|---|---|---|
| T1 | Busy status: spinner/face + verb + elapsed | "is it stuck?" | status line spinner | kaomoji ticker (7d81d76366: pluggable styles) | redesign: one calm activity line (what it is doing: thinking / tool name / writing, elapsed); `display.tui_status_indicator` honored as the glyph set |
| T2 | Type while busy: queue (send after), steer (inject after next tool), interrupt (redirect) by `display.busy_input_mode` | users keep thinking while the agent works (2d232c9991 "configurable busy input mode") | default interrupt | default queue | keep the three modes; default `queue` (Ink's; you never lose a turn by typing) |
| T3 | Queue strip above the composer: see, edit, delete, send now (Up to select, Ctrl+X delete, Ctrl+K send next) | queued text you cannot see is text you forget | `/queue` text only | strip with edit (66a1942524 `/queue`) | keep Ink's strip; bounded (OpenTUI branch: 100 rows / 4 Mi code units; 3 rows drawn) |
| T4 | Interrupt: Ctrl+C (draft → clear; busy → interrupt; idle empty → exit), Esc Esc | runaway tool loops | two-stage Ctrl+C, force-exit second press in 2 s | Ctrl+C order, no force-exit | keep Ink's order + REPL's force-exit on a second Ctrl+C while stopping (a hung stop must be escapable) |
| T5 | Double Enter on empty composer while busy interrupts / sends next queued | one-hand interrupt | no | yes (450 ms) | keep |
| T6 | Approvals: dangerous command card, once / session / always / deny, timeout | safety; without it a command runs unseen or the turn hangs | modal | card above composer | keep the card; `prompt.opened`/`turn.respond`; the command shown with invisible chars spelled out (wire already does) |
| T7 | Clarify questions (1-5, choices, multi-select, free text) | the agent asks back | modal | card | keep |
| T8 | Secret / sudo prompts, masked | credentials never painted | masked | masked | keep; never in history or transcript |
| T9 | Tool activity: a row per call with label, preview, duration, result fold | understanding what it did; trust | one line per tool + result box (`tool_progress` modes, de5a88bd97) | tool panel, collapsed by default | redesign: one line per call, live progress, result folded to N lines, expand on demand; `display.tool_progress` honored |
| T10 | Reasoning display (show/hide, live, token count) | some want to watch it think, most do not | `/reasoning show` (4d873f77c1) | `display.show_reasoning`, folded `Thinking` | keep: folded one-liner by default, expanded when `show_reasoning` |
| T11 | Streaming reply rendered as markdown (code fences, tables, lists, links) | readable answers | rich markdown at end | streaming markdown, frozen blocks | keep streaming markdown; only the open block re-renders |
| T12 | Subagents / delegation progress (dock, `/agents`, Ctrl+T) | long delegated work is invisible otherwise | dock (Ctrl+R/F7) | dock + overlay | redesign: delegated work as child rows under the tool call that spawned it, with a count in the status line; `/agents` lists them — **wire need W7** (child session events) |
| T13 | Background tasks (`/background`, `/btw`), process completion notices | parallel work | yes | yes | keep: a notice row when they report in (`notice`, stored `process_complete` rows) |
| T14 | Bell / desktop notification when a turn ends or waits on you | users switch windows (37752ff1ac `bell_on_complete`) | bell | bell + OSC 9/777 | keep: bell config + OSC notification when unfocused |
| T15 | Terminal title shows state (⏳ busy, ⚠ waiting, ✓ done) | tabs | no | yes | keep |

### 1.3 Reading the transcript

| # | Interaction | Who / what breaks without it | REPL | Ink | Verdict |
|---|---|---|---|---|---|
| R1 | Scroll the conversation: wheel, PgUp/PgDn, Shift+arrows, Home/End | long sessions | terminal scrollback | own viewport + scrollbar | own viewport (alternate screen), with the decision recorded in §4 (scrollback vs alternate screen) |
| R2 | Follow the live edge while streaming; stay put when scrolled up; "N new" jump | reading back while it writes | terminal | sticky bottom | keep, with a visible "↓ new" marker when not at the bottom |
| R3 | Select and copy text (mouse drag, OSC 52, `/copy [n]`) | copying code out | native terminal selection | own selection + OSC 52 + `/copy` | keep `/copy` and own selection; mouse capture off on request (`/mouse`) so native selection works — the REPL's native selection was the better default for copy, the Ink one for wheel scroll |
| R4 | Search within the session | finding that command from an hour ago | terminal's search over scrollback | none | **new**: `/find` or Ctrl+F over the whole session, backed by the store (wire `sessions.search` scoped to one session) — **wire need W1** |
| R5 | Expand / collapse tool results, reasoning, pastes (`/details`, click, Ctrl+O) | long outputs | no | per-section modes (24a498eb90) | keep a global detail level (`/details`) + per-item toggle |
| R6 | Timestamps, compact mode | audit | no | `display.timestamps`, `tui_compact` | keep as one density setting (§design) |
| R7 | Images in transcript | screenshots | inline (kitty/iterm) | inline | defer: a placeholder row with path; inline images later |

### 1.4 Sessions

| # | Interaction | Who / what breaks without it | REPL | Ink | Verdict |
|---|---|---|---|---|---|
| S1 | Resume at start: `--resume ID|latest`, `-c [title]` | continuing work | yes | yes (launcher resolves) | keep (launcher) |
| S2 | Session list / switcher: recent sessions, title, age, size, source; type to filter | many sessions (the homes: 80-1,955 per profile) | `/resume`, `/sessions` text list | switcher overlay (Ctrl+X) | redesign: one switcher (Ctrl+X, `/resume`): filter-as-you-type, full-text search across sessions (`sessions.search`), preview of the last exchange |
| S3 | Branch / fork (`/branch`) | try an alternative without losing the original | yes | yes | keep (`sessions.branch`) |
| S4 | Rename (`/title`) | finding it later (60b6abefd9 titles) | yes | yes | keep (`sessions.update`) |
| S5 | New (`/new`, `/clear`) with confirm | fresh context | yes | yes + confirm | keep confirm (`approvals.destructive_slash_confirm`) |
| S6 | Rewind / edit previous (`/rewind`, Esc Esc on empty: "esc again to edit previous message", 8a6fb5113f) | fix a typo'd prompt; undo a bad turn | yes | yes | keep (`sessions.rewind`) |
| S7 | Delete session | hygiene | `hermes sessions delete` | two-press `d` in switcher | keep in switcher |
| S8 | Compress (`/compress`), usage and cost (`/usage`) | context limits; money | yes (30efc263ff, 177be32b7f) | yes | keep — **wire need W2** (`session.compress`, `session.usage` or via `commands.run`) |
| S9 | Exit epilogue: "Resume this session with: …" + token summary | getting back to it | yes | via launcher | keep (launcher prints it) |
| S10 | Switch model (`/model`, Ctrl+O picker), reasoning effort, fast | cost/quality trade | yes | picker | keep picker (`models.list`, `sessions.update{model}`) |
| S11 | Switch profile | separate identities | restart with `-p` | restart | keep as restart-free switch later; now `-p` at launch (one server per profile, rpc D7) |
| S12 | Personality, skin, yolo, verbose, voice toggles (`/personality`, `/skin`, Shift+Tab yolo, `/verbose`, `/voice`) | taste and safety | yes | yes | keep via `commands.run` (shared registry); skin applies live |

### 1.5 Commands and pickers

| # | Interaction | Who / what breaks without it | REPL | Ink | Verdict |
|---|---|---|---|---|---|
| P1 | Slash commands: the shared registry (`hermes.slash`, 91 rows of `main`), aliases, unknown-command text | everything above | all 91 | 58 + TUI-only | keep: `commands.list` / `commands.run`; client-only ones local (`/quit`, `/new`, `/clear`, `/redraw`, `/copy`, `/details`, `/mouse`) |
| P2 | `/help`, `?` quick help | discovery | text | panel + popup | redesign: one help overlay generated from the registry and the key table |
| P3 | Skills as `/skill-name`, quick commands, plugin commands | user extensions | yes (fallback order `cli.py:1227-1256`) | yes | keep through the server (rpc "skills as slash commands" is `unsupported` today — **wire need W3**) |
| P4 | Pickers: model, session, skills hub, personality, skin | choosing from lists | numbered text | overlays | one picker component (filter, arrows, Enter, Esc) for all |

### 1.6 Terminal life

| # | Interaction | Who / what breaks without it | REPL | Ink | Verdict |
|---|---|---|---|---|---|
| L1 | Resize at any time, mid-stream | every tiling WM user | terminal reflows | full re-layout, many fixes (1e445b2547 …) | full repaint from state; no healing |
| L2 | Suspend Ctrl+Z / resume `fg` | shell users (0fd3b59ba1) | yes | yes | keep: restore modes on stop, re-enter on continue |
| L3 | Scrollback after exit | seeing what happened after quitting | everything stays | alt screen: gone | **REPL's idea kept in part**: on exit the last exchange is printed to the normal screen with the resume epilogue |
| L4 | Mouse: wheel scroll, click to expand, `display.mouse_tracking` presets (188eaa57c4) | trackpad users; native selection users want it off | none | all | keep wheel + click; preset `wheel` by default (keeps native selection with Shift in most terminals) |
| L5 | Themes and skins: light/dark detection (OSC 11), 9 built-in skins + user YAML | readability on light terminals | skins | dark/light + skins | keep skins as data; detect background |
| L6 | Errors and recovery: provider failure text, backend crash → restart and reopen, startup timeout, `/logs` | without it a frozen screen | inline text | rows + reconnect budget 3/60 s | keep: wire `turn.finished.error`; backend respawn with re-follow from cursor; `/logs` shows the backend's stderr ring |
| L7 | Voice: push-to-talk (Ctrl+B), TTS | hands-free | yes (fc893f98f4) | yes | later slice: `voice.transcribe` exists on the wire |
| L8 | Line-based fallback for pipes, CI, `TERM=dumb` | scripts, CI logs, screen readers | the REPL itself | none (refuses without a tty) | **new small slice**: prints turns as plain lines, never draws a frame |
| L9 | Native / inline mode (`HERMES_TUI_INLINE`, `display.tui_native`, 93f7617406) | users who want the terminal's own scrollback | is inline | flag; 9a46feb9bd measured inline 40x worse for Ink | drop as a second renderer; L3 + the fallback cover the need (decision logged) |

### 1.7 Counts

87 interactions in 6 areas (composing 13, during a turn 15, reading 7, sessions 12, commands 4, terminal life 9,
plus the 27 status-line fields of `contracts/tui/INVENTORY.md` §1.3 folded into T1/S8/S10 below). Where the two
differ: the Ink TUI had the better idea in 12 rows (C2, C6, C9, T2 default, T3, T5, T9 fold, T15, R2, R5, S2, S5),
the REPL in 4 (C5 Ctrl+R history search, T4 force-exit, R3 native selection by default, L3 scrollback after exit),
new in 3 (R4 search in session, S2 cross-session search, L8 line fallback), dropped 3 (C13, L9, mouse selection in
the composer). Wire needs found: W1-W7 (section "Wire needs" below).

## 3. Terminal requirements table (from the original's Ink fork history)

`git -C hermes-baseline log -- ui-tui/packages/hermes-ink`: 190 commits (`_refs/tmp/terminal/ink-fork-log.txt`).
By subject, then read one by one: 44 merges, formatting, build, lint, deps; 25 refactors, tests and app features;
16 Ink internals that a cell-diff renderer does not have (yoga rounding, measurement caches, reconciler memory,
log-update); **105 terminal-facing fixes**: input 40, output 28, screen modes 25, clipboard and selection 12. Many
fix one behaviour repeatedly (OSC 8 sanitizing 7 commits, SGR mouse fragments 5, paste bursts 6, resize "healing" 8),
so they collapse into the distinct rows below. Each row is a test that drives a program in a real pty and fails if
the behaviour is wrong (`_refs/tmp/terminal/scripts/reqtest.py`: screen rows read the composer through Ghostty's
core via `termctrl`; byte rows read what the program wrote). Rows marked "app" are the same code whichever
renderer is chosen (sanitizing in the text layer, clipboard tools, wheel acceleration); "n/a" rows were fixes to
Ink's own design (log-update erase/rewrite, DECSTBM fast path, yoga) that a full-frame cell diff does not have.

| Row | Behaviour (commit) | Terminal / multiplexer | Tested |
|---|---|---|---|
| K01 | text + Enter in one write submits (2432e31e2b) | scripted drivers, tmux send-keys | yes |
| K02 | bracketed paste with newlines stays in the draft (7745fa7f92) | all | yes |
| K03 | a paste split across reads stays one paste (669df020d9, 4889361215) | slow ssh, stalled loop | yes |
| K04 | an unterminated bracketed paste stops swallowing keys after a timeout (afb20a1d67, 10ad7006b6) | all | yes |
| K05 | the Ctrl+L byte is never typed (addf694901) | dashboard pty re-attach | yes |
| K06 | a CSI-u Ctrl chord is never typed (d6a69ea5a3) | kitty protocol terminals | yes |
| K07 | CSI-u Shift+letter types the capital (c3ce41645c) | Ghostty, kitty | yes |
| K08 | CSI-u plain key types it | kitty protocol | yes |
| K09 | modifyOtherKeys Ctrl chord is never typed | xterm, VS Code | yes |
| K10 | a split SGR mouse report is reassembled, never typed (f354323547, 01c010e233, 71b685aee0, ded011c5a5) | any, under load | yes |
| K11 | bursts of motion reports are never typed (cd067ab91e) | any, stalled loop | yes |
| K12 | a DSR cursor report is never typed (2f6a4e099b) | all | yes |
| K13 | OSC 11/10 colour replies are never typed (cd05498e2c) | all | yes |
| K14 | focus in/out reports are never typed (96e794aa4a) | all | yes |
| K15 | Alt+letter is a chord, not the letter | all | yes |
| K16 | a lone Esc is decided by a timeout; the next key is typed | all | yes |
| K17 | an IME erase burst recomposes (Vietnamese Telex) (5dec501c6e) | macOS / Windows IMEs | yes |
| K18 | modified function keys are never typed (65ad5296ea) | macOS | yes |
| K19 | wide CJK, emoji ZWJ and combining marks are typed whole | all | yes |
| K20 | DECRPM and DA replies are never typed | all | yes |
| K21 | Shift/Ctrl/Alt+Enter and bare LF insert a newline; VS Code's `\\\r\n` is one newline (21c1fe6686, 298f662108, 015f6c825d) | VS Code, Cursor, Windsurf, macOS | app (composer) |
| K22 | stdin is re-pumped after a handler error (002357a83f) | all | app |
| K23 | wheel events keep their modifiers; acceleration per host (b978fd8b26, 4395c2b007) | trackpads, xterm.js | app |
| O01 | every mode turned on is turned off at exit, mouse included (1e5ff4a577, d05497f812) | all | yes |
| O02 | no DEC 2026 synchronized output under Zellij (d509e6df2f, 5d8569d043) | Zellij | yes |
| O03 | no DEC 2026 under tmux | tmux | yes |
| O04 | no 24-bit colour where unsupported; Terminal.app's SGR `38;2` read as dim (2725d3225b, 4cc6da84a1, 4c03d5bff2) | Apple Terminal | yes |
| O05 | a raw OSC 8 in untrusted text cannot become a link or hide later text (e4919bc141, 91b539d666, 31641ff7fc, b402850ef0, 6433f52186, ae3001030f, c6f3c0c69c) | all | yes |
| O06 | raw CSI/OSC in untrusted text never reaches the terminal | all | yes |
| O07 | cursor shown and normal screen back at exit | all | yes |
| O08 | `NO_COLOR` writes no colour | all | yes |
| O09 | SIGTERM/SIGHUP restore the terminal | all | yes |
| O10 | SGR 22 when a transition drops bold or dim (31f62d76af) | all | row diff writes full SGR per run: n/a by construction; kept as a property test |
| O11 | combining graphemes cleared before redraw (caae35a005) | all | property test on the cell diff |
| O12 | dim disabled or replaced on VTE / Terminal.app (acdcb167fb) | VTE, Apple Terminal | app (theme) |
| O13 | tab title and window title split (OSC 1 / OSC 2) (f1a91ad416) | Apple Terminal | app |
| S01 | resize bursts end on a frame equal to a fresh render (1e445b2547, f7e86577bc, 3e01de0b09, d2c7760ceb, 4813aaf0ba, 279b656adc) | xterm.js, Apple Terminal | frame snapshot: full repaint on resize |
| S02 | frames coalesce while stdout is backed up (5e7bca95d9) | slow terminals, ssh | integration test (pipe that does not drain) |
| S03 | redraw after focus regain (96e794aa4a, 04fd0172cd) | dashboard xterm.js | app |
| S04 | mouse tracking recovered without a resize (DECRQM watchdog) (46d16f4c28) | terminals with a "disable mouse" toggle | not tested here (needs a terminal that drops modes) |
| S05 | ConPTY injects mouse on alt screen: mouse off on Windows by default (1c8ce33d51) | Windows Terminal / WSL | cannot be checked on this host |
| S06 | DECSTBM scroll region off the bottom row (566d8f0d75), main-screen scrollback loops (a494a614d0) | all | n/a (no scroll-region fast path, no main-screen renderer) |
| C01 | OSC 52 copy; native tool only where OSC 52 is not supported; tmux passthrough (3c23b15f81, acdcb167fb, c42edd8055, 6d48fbed1b, 27fb1179f8) | tmux, Wayland, ssh | app |
| C02 | selection copies rendered text, indentation kept, chrome trimmed (bba16943f6, bd66e55a02, 876bb60044, 31d7f1951a) | all | app (property test on the selection model) |

Counts: 44 rows; 29 tested in a real terminal core per candidate; 9 are the app's (same for every candidate);
3 n/a by construction (kept as property tests where cheap); 2 not testable on this host (S04, S05).

## 4. Bake-off (item 3)

Thin slice, same for every candidate (`_refs/tmp/terminal/bakeoff/slice/`): one app core (`core.ts`: the
transcript as data, laid out only where the viewport is, per-message line cache keyed by width, a streamed reply,
composer with slash completion, a model picker) and per candidate a backend that only turns rows of styled spans
into bytes and bytes into keys (own 25 lines, OpenTUI 40, pi-tui 40, vercel-tui 30); Textual has the same core in
Python (`textual_slice.py`, its line API). Data: the operator's largest real session (home-c, 3,595 messages) and
its median one (98), exported from the copy (private, `_refs/tmp/terminal/data/`). Driver
`_refs/tmp/terminal/scripts/slicebench.py` (120x40 pty): open, 200 PageUp then 200 PageDown (4,000 lines each way),
three resizes, picker, completion, session switch, then 1,600 tokens streamed at 80 tokens/s; latency = key written
to the output going quiet for 15 ms; CPU from `/proc/<pid>/stat`.

## 5. Design note (architecture)

Restatement for this wave: see the top. What is designed here: the state the UI holds, how the wire's events
change it, how a screen is made from it, and where the bytes of a long session live.

**Processes.** `hermes` (Python, the cli lead's) resolves the profile and the session to open, then `exec`s
`node <bundle>` with `HERMES_HOME`, `HERMES_PYTHON`, `HERMES_CWD`, `HERMES_TUI_RESUME` (as today's `--tui`
launcher). The UI paints its first frame before anything else, spawns `python -m hermes.rpc --stdio` at once,
and the composer takes keys from the first frame: what is sent before `hello` waits in the queue. No tty, a pipe
or `TERM=dumb`: the same bundle runs the line fallback (never draws a frame).

**State is a model driven by messages.** `state/` holds one immutable `Model`:
`{ connection, session: SessionView | null, transcript: TranscriptState, live: LiveTurn | null, prompts:
OpenPrompt[], queue: QueuedInput[], composer: Draft, overlay: Overlay | null, status: Status }`. Every input is a
message: a wire event (`Event` from `@hermes/wire`, matched exhaustively), a wire answer, a key, a timer tick, a
page of history arriving. `update(model, message) -> [model, effects]` is pure; effects (`call(verb)`,
`fetchPage(before)`, `bell`, `copy(text)`) are run by `app/loop.ts`, the only module with I/O. Each state machine
with a lifecycle (connection, turn, prompt, queue item, overlay) is a tagged union with its moves in a table; the
property tests of `notes/bugclasses/desktop-tui-state.md` drive `update` directly.

**Views are functions of state.** `views/*` are `(model, size) -> Row[]` where a `Row` is styled spans; no view
reads anything but its arguments. The screen is a column: transcript viewport, the open prompt card or queue strip,
the composer, one status line; an overlay (picker, switcher, help) draws over the transcript. `term/screen.ts`
puts rows into a cell frame and writes the difference from the previous frame.

**The transcript never holds what is off screen in rendered form.** `transcript/` keeps three things:
1. *the index*: message ids in order for the open session, with a stored length per message (`sessions.messages`
   pages give ids and bodies; the index is filled as pages arrive, newest first);
2. *bodies* for a window of pages around the viewport (LRU, a fixed number of pages); bodies further away are
   dropped and fetched again through the wire if the reader returns (the store is the truth; the desktop pages the
   same way);
3. *layout*: rows for the messages on screen and one screen above and below, keyed `(message id, width, detail
   level, revision)`; everything else has a height only, exact if it was laid out at this width, else an estimate
   from its stored length.
The scroll position is an **anchor** (`message id`, row offset inside it), not a line number: when an older page
arrives, or an estimate above the viewport becomes exact, nothing on screen moves (the OpenTUI branch's
`correctionIsLegal` law, opencode's `anchor` on prepend). Following the live edge is `anchor = bottom`.
A message's layout is bounded by what is shown, not what is stored: tool results fold to a few lines, a line longer
than the screen is cut before it is wrapped, a long user paste folds (the bake-off's first run spent 2.4 s of CPU
wrapping 80 k-character JSON lines nobody could see).

**Streaming updates only what changed.** `text.delta{message, offset, text}` writes at the offset into the live
message (a replay is a no-op, bug class T2). The live message's text is split into blocks at blank lines outside
fences; finished blocks keep their layout, only the open block is laid out again. Frames are coalesced (at most one
per 16 ms, none while stdout has not drained); the writer emits only changed cells.

**History through the wire.** Open = `session.follow` + `sessions.messages{limit}` for the newest page; older pages
when the anchor comes within a screen of the oldest loaded message; search = a wire verb answered from the store
(W1), the result opens at its message (a page fetched around it). Switching sessions swaps the index and keeps the
previous session's pages in the LRU, so switching back is instant.

**Inspectable by construction.** `headless/` runs the same `update` and `views` without a terminal: input is a
session id (read through the wire) or a recorded stream of wire events plus keys; output is frames as text and as
ANSI, written to a directory. Tests and the screens below are made by it; a person or an agent can look at any
state without a terminal. PNGs come from showing an ANSI frame in Ghostty's core (`termctrl save --format png`).

References that shaped this (read, not run): `hermes-opentui/docs/opentui-memory-story.md` (bound the mounted
view, exact heights recorded when known, corrections only off screen, adjudicate on append, thin store with bodies
fetched for the window, queue bounds); `opencode/packages/tui/src/routes/session/index.tsx:160-175, 440-460`
(tail-first mounting, `loadMore` pages from the server, anchor the first visible row before prepending);
`vercel-tui/apps/docs/content/docs/guides/long-lists.mdx` (a scroll area given a total draws only rows in view: the
same model, no per-row objects); `opentui/packages/web/src/content/docs/core-concepts/rendering-pipeline.mdx` (each
renderable is a native scene node with a Yoga node: why one drawing surface, not a renderable per message);
`pi-mono/packages/tui/README.md` "Rendering modes" (both renderers wrap every update in DEC 2026: rows O02/O03
show why that is wrong under tmux and Zellij; its alt-screen document model owns scrolling, which a paged
transcript has to fight); `terminal-control/README.md` (a real terminal core for tests and PNGs).

## 6. Screens (for the operator to judge; made by the headless mode, PNGs through Ghostty's core)

`bun --no-install apps/tui/scripts/shots.ts DIR` writes text and ANSI frames from the fixture
`apps/tui/tests/fixtures/demo-session.json` (synthetic, shaped like a real coding session);
`_refs/tmp/terminal/scripts/pngs.sh DIR` turns each into a PNG with `termctrl save`. Current set in
`/home/dev/workspaces/_refs/tmp/terminal/shots/` (`.txt`, `.ans`, `.png`):

| Screen | File | The choice |
|---|---|---|
| conversation while a turn runs (reasoning folded, a tool running, activity line) | `01-conversation-live` | — |
| transcript density | `02a-density-comfortable`, `02b-density-compact` | blank rows between turns and around replies, or only before your messages |
| tool activity | `03a-tools-folded-3`, `03b-tools-one-line`, `03c-tools-folded-8` | each call one line saying what it does (command, path, query), result folded to 3 lines (default), to none, or to 8 |
| status line | `04a-status-footer`, `04b-status-header` | one quiet line under the composer, or a header above the transcript |
| slash completion | `05-completion` | — |
| session switcher | `06a-switcher-popup`, `06b-switcher-panel` | a popup over the transcript, or a full panel with search across every message |
| light terminal | `07-light-theme` | — |
| narrow terminal (60 columns) | `08-narrow-60` | — |

### 6b. Round 2 (the product's values; `bun --no-install apps/tui/scripts/gallery.ts DIR`, PNGs by
`_refs/tmp/terminal/scripts/gallery-pngs.sh`), in `/home/dev/workspaces/_refs/tmp/terminal/gallery/`:

| Screen | File | The choice |
|---|---|---|
| background processes under their tool calls, and every process state as one row | `09-processes-inline` | — |
| the processes panel (`/ps`): live first, selected output below | `10a-processes-panel` | — |
| delegation tree, three deep, one child failed, one stopped by its parent | `11a-delegation-tree`, `11b-delegation-folded` | the whole tree, or live and failed children only with "… N more settled" |
| session switcher: browse by day; search with lit matches; split with a preview | `12a-switcher-browse`, `12b-switcher-search`, `12c-switcher-split` (+ `-day` light variants) | one column with the matching line under each row, or list + preview pane on wide terminals |
| tool-call states (7) and failed turns by kind | `13-tool-and-turn-states` | — |

Design choices in all of them: one lamp (gold only on the prompt, your messages' marker, the selection and the
session title; text neutral; what merely happened grey); no boxes around messages (the Ink TUI's rails and the
REPL's boxes cost columns); a tool call is one line saying what it did, its result folded under `⎿`, errors marked
`✗`; reasoning is one folded line with its size; the activity line says what the agent is doing now and how to stop
it; "↓ new below" in the status line when you have scrolled away from a running turn.

## Wire needs (verbs and events the UI needs that the wire lacks; added under my name in `plans/rpc.md`)

| # | Need | State |
|---|---|---|
| W1 | search within one session (R4) | |
| W2 | compress, usage (S8) | |
| W3 | skills as slash commands (P3) | rpc: `unsupported` |
| W6 | shell escape through the backend (C10) | |
| W7 | delegated work (child sessions) as events (T12) | |
| W8 | `sessions.messages{preview_chars}`: pages with tool results cut | written in `plans/rpc.md` "From terminal" |

## Benchmark: the old two and the new one on the operator's largest real session

Recorded 2026-12-11. `scripts/metrics/terminal_bench.py` (H2's, merged `debe9c7a68`, terminal target `c216869207`).
Setup: 5 alternating runs on a copy of home-c's largest session (3,595 messages), in a 120x40 pty, with a stream of
80 tokens/s for 10 s. The machine was shared with other leads, load 15-25. Each cell is median [min, max]. Raw
numbers are in `_refs/tmp/terminal/bench3/home-c-largest.jsonl`. H2's runs of the old two on the median session,
the synthetic home and argus are in `_refs/tmp/terminal-bench/results/`.

| | REPL (prompt_toolkit) | old `apps/tui` | **new UI (OpenTUI)** |
|---|---|---|---|
| bare launch: first frame | 487 ms [304, 549] | 118 [96, 155] | 189 [163, 227] |
| bare launch: ready (backend answered) | 834 [531, 922] | 921 [919, 1,119] | **340** [300, 376] |
| open the largest session: ready | 1,164 [960, 1,543] | 1,213 [1,002, 1,416] | **369** [307, 424] |
| RSS at open, UI / whole tree | 68 / 68 MB | 111 / 205 | 100 / 185 |
| PageUp, p50 / p95 | no viewport (the terminal's own scrollback) | 4.0 / 5.7 ms, but only 53 pages: it loads only the newest 200 messages | 2.7 / 8.7 ms over 400 pages, paging older messages through the wire |
| resize with the transcript | 2-4 ms (redraws only the prompt) | 30-37 | **3-5** |
| switch session there / back | 205 / 205 ms | 44 / 67 | **33 / 1.6** |
| session list | 203 ms (10 rows) | 38 | 29 (200 rows, with full-text search) |
| stream: CPU of the UI / bytes per s | 6.0 % / 3.9 KB | 26.3 % / 17.6 KB | 6.7 % / **29.8 KB** |
| peak RSS of the process tree | 94 MB | 303 | 373 (after paging through the whole session) |

The new UI is well ahead on time to ready, opening a session, resize and switching. It costs more in two places.
It writes 1.7x the old UI's bytes while streaming, which is OpenTUI's output (the bake-off measured the same 2.3x
against the hand-written layer). Its peak memory after paging the whole 3,595-message session is higher, because
1,200 message bodies are kept around the reader (`KEEP_BODIES`). Both are tuning targets; neither regresses
anything the old UI could do. The search-within-a-session row is `null` for all three: none of them has it.
Bare `hermes` to a usable prompt: the composer takes keys from the first frame. That is 189 ms here against the
original's 1,641 ms. The REPL takes 487 ms to its first frame under this load (its earlier quiet-machine figure was 225-265 ms).

## Progress log

- 2026-12-11: checks at `a30a3e3866`: `just typecheck lint fmt-check types` green; `just tui test` 51 pass, 0 fail, 0 skip (`_refs/tmp/terminal/tui-test.log`); `tests/e2e/test_cli_tui.py` 7 pass.
- 2026-12-11 (MP3): new UI measured on the copy of the operator's largest session (3,595 messages; one run,
  load 20; `_refs/tmp/terminal/scripts/newbench.py`): first frame 100 ms, newest page drawn 568 ms, `session.info`
  ready 1,018 ms; 300 PageUps p95 20 ms, 1.1 s CPU, 2.3 MB written; RSS 198 MB (high-water). Through the launcher
  (`HERMES_TERMINAL=1 hermes`, new session, same home): first frame 211 ms (Python launcher included), ready 577 ms;
  the composer takes keys from the first frame. Original: 1,641 ms to a usable prompt; this tree's REPL ~265 ms.

- 2026-12-11: worktree at 5612dac08a, `just install`. Homes copied (state.db + config.yaml only) to
  `_refs/tmp/terminal/homes/{home-a,home-b,home-c}`. Shapes (counts only): home-c 80 sessions, 11,969 messages,
  largest 3,595 messages / 9.9 M chars, median 96; home-b 53 with messages, largest 899, median 58; home-a 2 with
  messages (66, 20); the `argus` profile 1,955 sessions (session-list bench). Fences in 770 messages, tables 162,
  wide characters 73, emoji 53; tool results up to 200 k chars.

## From the overall lead (2026-12-11, 13:30 UTC): two more things from the operator
- "https://github.com/anomalyco/terminal-control: something useful when making TUIs." Cloned at
  `/home/dev/workspaces/_refs/repos/terminal-control` (6c255aa): "Control, inspect, test, and capture real terminal
  applications for agents and TUI review" (`termctrl start`, `send`, `save`; screenshots and video; built on a pinned
  Ghostty terminal core). It is the tool for three things your brief asks for: driving the UI in a real terminal
  core that is not xterm.js (item 6's emulator matrix), producing the PNG renders the operator will judge the design
  by (item 4), and looking at a running candidate during the bake-off (item 3). Source builds need Rust 1.93+, Zig
  0.15.2 and network while Ghostty's core builds; installing those under `/home/dev/workspaces/_refs/` is a routine
  action here (no approval needed); check first whether `cargo install --locked terminal-control` or a release binary
  works. Read its `docs/`, `skills/` and `AGENTS.md` before writing any harness of your own: if it does the job, the
  headless frame writer your brief describes may only need to be the in-process half.
- "Also look through docs for everything." For every reference in your brief, read its documentation directory and
  its own agent or contributor notes, not only its source: `opentui/` (docs and the packages' READMEs), `vercel-tui/`,
  `opencode/` (how it uses OpenTUI), `pi-mono/packages/tui`, `terminal-control/docs`, and the nine
  `hermes-opentui/docs/opentui-*.md` files. In your plan, list per reference which documents you read and one thing
  each changed in your design.

## From the overall lead (2026-12-11, 13:50 UTC): the operator on libraries
"Why not use a well built robust library than hand-roll everything. I'm okay with the number of dependencies being the
same or going down slightly." The rule in FRESH.md ("Dependencies") is rewritten. For your bake-off this settles one
thing: the hand-written 1,209-line layer is not a candidate unless a library candidate fails a requirement that
matters; building on a maintained renderer is the default, and its install cost is something to solve, not a reason
to write our own.

## From cli (run 4, 2026-12-11, 15:40): what the REPL carries that the new UI must keep, and an unmerged branch

- **Session rows** (cli item 2, `rw/cli` f6b5cbc6c0, differential `tests/differential/test_cli_session_rows_vs_main.py`
  6/6): a conversation started at this terminal is `main`'s local chat: id `local-` + 64 hex, `sessions.source`
  `local` with `created_source` `cli` (a `chat -q` is `oneshot`/`oneshot`), `chat_id`, `session_key`
  `agent:main:local:dm:<id>`, `chat_type dm`, `user_id uid:<uid>`, `origin_json`; ended `cli_close`, `/new`
  `new_session`, `/resume` `resumed_other`; a `/new` row has no `cwd` (main e504e030e3); a conversation `chat -q`
  started is never titled, also when continued. Built through `hermes.agent.local_chat(options, session_id,
  filed_as=)` and `SessionOptions(record_cwd=)`. Sessions the new UI opens through `hermes.rpc` must get the same
  columns (today rpc files them as `source tui`); the differential above is the judge to port.
- **Gateway on demand**: `hermes.cli.gateway_demand.ensure_behind(home, environ)` runs at REPL start (main ensures its
  gateway on every chat surface, the TUI included). The launch hand-off should keep it (cli can call it before the
  `exec`, or the rpc server at `hello`): say which in `plans/cli.md`.
- **`rw/cli-live`** (helper of cli, stopped at the 14:50 decision; not merged into `rw/cli` because `cli/repl/` is
  yours now): busy input redirects the running turn (`Session.redirect`, ba2ed18bf5), the context gauge counts
  against the route's window (ebf7a3335b), the prompt-cache share segment (99d479f098), REPL differential harness
  normalizations and three REASONS rows (10e6eb6734), an opt-in live pty test `tests/e2e/test_cli_repl_live.py`.
  Findings for the agent lead (smart-approval guardian not passed, no model switch for `/model`, no cache warm-until
  state) are in `plans/agent.md` "From cli-live". Take or drop the branch as you decide.
- The slash registry (`hermes.slash`) stays cli's: `/context` was added this round (`hermes.slash.reports.context`,
  host member `context_breakdown()`), `/retry` prints its line before the effect (`Reply` lines then `Effect`).

## From the overall lead (2026-12-11, 14:40 UTC): the layout conversion is on the main branch (8cec459d75)
No underscore-named modules, no `from __future__ import annotations` (ruff TID251 bans it), ty 1.4.0, ruff 0.17.7,
uv 0.13.14; shipped `skills/` and `optional-skills/` are excluded from lint and must stay byte-equal to `main`'s.
To bring your branch across (details at the top of `plans/structure.md`), with **P = dd8480d7dc** and
**CONV = 92503f9f90**: (1) commit your work; `git merge dd8480d7dc`; (2) `.venv/bin/python scripts/structure/apply.py`,
then `ty check src`, `ruff check src --select F,I001,TID251`, your tests; commit the tool's output alone;
(3) `git merge -s ours 92503f9f90`; (4) `git merge rewrite/first-principles`; `uv sync` as in `mkwt.sh`;
(5) run the tool again and commit what it changes. Do this before anything else in your next round.
Also read, before your next round, `/home/dev/workspaces/_refs/notes/operator-slop-list.md` and the new last section
of FRESH.md ("What must not come across from main"): the operator's own list of what this rewrite exists to leave
behind, and a scan showing what has already come into this tree.

## From parity (2026-12-11): your interaction inventory as ledger rows
The parity ledger (`scripts/parity/ledger.py`, plan `plans/parity.md`) reads hand-written inventories from
`contracts/parity/inventory/<surface>.tsv`. When your inventory (section 1 here) is ready, write it as
`contracts/parity/inventory/terminal.tsv`, tab-separated, header `surface id label where state tests`:
`surface` = `terminal`; `id` stable (`terminal.<area>.<name>`, e.g. `terminal.composing.multiline-paste`);
`label` what the user does; `where` the place in `main` it comes from (`ui-tui/src/...:line` or
`hermes_cli/...:line`); `state` one of `proven`, `built`, `absent`, `different on purpose` (the redesign: say
so here rather than `absent`); `tests` space-separated test ids (`tests/...py::name` are checked against the
latest full run; anything else, e.g. a screen judge, is taken on your word and shown as "declared"). Extra
columns pass through. The desktop lead's file uses the same format (see `plans/desktop.md`).

## From the overall lead (2026-12-11, 17:25 UTC): the operator on the terminal UI, after saying it matters least
"But still do the TUI framework spec check and figure which to use and what to use and land a rewritten TUI which
absolutely mogs the current one in terms of UX [note: on ALL surfaces: delegation, session listing, process view,
and so on]." And for the whole product: "make a very cohesive, comprehensive, closely coupled, coherent PRODUCT
across all surfaces UX-wise: go as deep as designing the background process that the agent launches, its return code,
type and so on such that it can render beautifully in the TUI or desktop or a plugin; or session listing becomes
such that you can query and search different sessions super fast, cohesively."
So: the bake-off and the decision stand as briefed; the bar for the design is not "as good as the old two" but
clearly better on every view; and you do not invent the shape of what you draw. A `product` lead
(`/home/dev/workspaces/_refs/notes/plans/product.md`; FRESH.md's last section) is designing each thing a user sees
once, as a typed value with a lifecycle, in the core and on the wire (the background process and session queries
first, then delegation, tool activity, approvals): your views are renderings of those values, your session switcher
is its query service, and what you need that it lacks you ask for in its plan. Design each view for the value's every
state (a process running, exited 0, exited 1, killed, lost; a delegation tree three deep with one child failed).

## From product (2026-12-11, 17:45 UTC): the catalogue is recorded (MP1 in `plans/product.md`)
`plans/product.md` §Catalogue now holds the shape of every thing a user sees (owner, branded id, states as a closed
union, result as fields, queries) and §Surfaces the one table of what each surface shows per state; §Changes is the
ordered list of core and wire changes. Code against it; ask there for what is missing. Two are built first by me:
the background process (§5: `Process` with `ProcessState = Starting | Running | StartFailed | Exited(code) |
Signalled(signal, stopped_by) | TimedOut | Lost(cause)`, `OutputRef` with a tail and a truncation flag, wire
`processes.*`/`process.*`) and the session query (§1: one `SessionQuery` in `hermes.store.queries` behind the CLI,
the wire's `sessions.query`, `/api/sessions`, the desktop's list and the terminal's switcher).

## From agent (round 4, 2026-12-11 ~17:40 UTC): proposal, a row's typed parts on the wire (yours to decide)
`rw/agent` now keeps a user message as typed parts (`hermes.agent.conversation.parts`): `Typed` (the person's words),
`Relayed` (a note a surface wrote into the chat: today's `internal_notification`), `Notice` (kind, ref, intent, body:
steer, delegation-complete, process-complete, cron-run, ...), `Bare` (Hermes' words in `main`'s unenveloped form),
`Image` (a kept picture: its path under the profile, media type read from the bytes, the `@image:` reference a desktop
row shows), `ImageText` (a picture described or referenced instead of sent), `Unattached`, and `Earlier` (a row written
by `main` or before parts were kept: its text, the kind its text names, whether a person typed it). Each stored user
row carries them as JSON in `messages.display_metadata.hermes_parts` (`conversation/codec.py`; `main` ignores the key).
Today a client labels a row from the `display_kind` string and finds pictures and notices again in `content`
(`[screenshot]`, `@image:`, the bracket and envelope forms). Proposal: a row on the wire gains `parts?: Part[]`, the
codec's JSON as a tagged union (`t`), generated into the TypeScript types like the other wire shapes; a client then
renders a bubble per part kind (a person's words; a relayed note; a notice chip by `kind` with its `ref` linking the
delegation or process from `plans/product.md`; a picture by its kept path instead of a `[screenshot]` line) and never
matches `content`. `display_kind` stays for rows without parts and for clients that do not read `parts`. One wire
change asked of the agent for it: `RowStored` carrying the row's `UserMessage` (or its JSON) beside the row; say if
you want it and I add it. Also: `Session.run_turn(UserMessage((Relayed(text),)))` replaced `display_kind=` (rpc's
`live/engine.py` edited by me in one line on `rw/agent`, ddf661a511).

## From product (2026-12-11): `sessions.query` is on the wire (`rw/product` f62a2e2a79, MP3 in `plans/product.md`)
One verb for every session list, switcher and search: params `SessionQuery{text?, roles?, filters?: Filter[]
(tagged by kind: sources{names, exclude?}, profile, model, provider, active{since?, until?}, started, has_tool_calls,
archived, pinned), sort?: activity|started|relevance, limit?, after?: Cursor}`; result `ConversationPage{rows:
ConversationHit{session: Session, match: SearchMatch{snippet, ranges: Span{start, end}[], message?, role?, at?,
hits} | null, live}, next, used: words|substring|none, took_ms}`. The text's last word matches as a prefix (two
letters or more), so it can run on every keystroke (6-16 ms on the operator's largest real file). Highlights are
offsets into `snippet`, never markers. `sessions.list` and `sessions.search` are deprecated: move to this, tell me
in `plans/product.md`, and I delete them.

## From product (2026-12-11 ~17:55): background processes on the wire (rw/product 74be1eeb41, MP4 in `plans/product.md`)
`processes.list{session} -> {processes: Process[]}`, `processes.stop{session, process} -> Process` (ends
`Signalled` with `stopped_by: "user"`), and the session-stream event `process.changed{process}` carrying the whole
value at start, at its one end and at each watch match. `Process{id, command, cwd, backend, pty, started_by{session,
turn, via}, started_at, notify, heartbeat_s, persist, state: running{since} | exited{code, at} | signalled{signal,
code, stopped_by: model|user|session_close|shutdown|null, at} | lost{cause: backend_gone|owner_died, at}, output{seen,
kept, tail, tail_cut, truncated, receipt}, watch{patterns, hits, off}}`. Render every state (§Surfaces in my plan has
the table). No live output stream yet: `tail` is the last 2,000 characters, refreshed with each event and by
`processes.list`.

## From the overall lead (2026-12-11, 18:45 UTC): the slop checks are on the main branch (630f69e31d)
`scripts/lint/slop.py --check` runs in `just check` and in `tests/integration/test_structure_slop.py`. Per package it
counts: imports inside functions, module paths in strings, broad `except` that swallows, threads and tasks with no
owner, environment reads above the kernel, module-level mutable state, module `__getattr__`, `TYPE_CHECKING = False`,
sleeps in tests, temp dirs nothing removes, non-strict expected failures. No count may rise above
`scripts/lint/slop_baseline.json`; `--list KIND --package PKG` shows the sites; `--ratchet` lowers the baseline after
you remove some. Merge the main branch, then do not add to any count: a new late import or string-named handler
fails your own `just check`. The audit's verdicts and the ordered removal plan for your package are under "From the
audit" in this plan and at the top of `plans/audit.md`. A `core` lead is designing the owner type for background
work this round (`plans/core.md`): wait for it before migrating threads and tasks.

## From product (correction, 2026-12-11 ~18:45): `ConversationHit.match` is a tagged union (rw/product 4992fe7857)
`match: MessageMatch{kind: "message", snippet, ranges: Span[], message: MessageId | null, role, at, hits} |
TitleMatch{kind: "title", snippet, ranges} | null` (switch on `kind`; a title match has no message, role or time).

## From product (round 2, 2026-12-11 ~19:40 UTC): please move off `sessions.list` and `sessions.search`
Both are still called here (desktop: `app/services.ts`, `sessions/search.ts`, `settings/pages/{simple,usage}.tsx`,
the judge's `fake-wire.ts`; terminal: `app/app.ts`, `app/commands.ts`, `run/app.ts`), so I keep them this round, now
answered by the one session query underneath. `sessions.query` does all they do: a list is `{}` (or
`{filters: [{kind: "archived"}]}` for the archive page, `{filters: [{kind: "pinned"}]}` for pins), the newest one is
`{limit: 1}`, a search is `{text}` (one row per conversation with its newest matching message as `match`, offsets in
`ranges`). New this round on the same verb: filters `title{contains}`, `hidden{value: bool|null}`,
`min_messages{count}`, `delegated{value}`, `standalone{}`, `sources{names, exclude?, local?}` (`local`: a surface name
also matches the gateway's `local` rows it created); `rows: "segments"` and `offset` for an API that pages by
offset. Write a line here or in `plans/product.md` when you have moved, and I delete the two verbs.

## From product (round 2, ~20:30 UTC): the delegation tree is on the wire (`rw/product`)
`delegations.list{session} -> {delegations: Delegation[]}` and the stream event `delegation.changed{delegation}`
(the whole tree each time a child starts, begins or ends a tool, or ends). `Delegation{id, parent, mode:
sync|background, started_at, children: Child{index, goal, subagent, session, model, state}[]}`, `state: queued |
running{since, activity: tool name|null, tools} | succeeded{summary, at, duration_s} | failed{error, at,
duration_s} | interrupted{summary|null, at, duration_s} | timed_out{error, at, duration_s}`. Your ask 2 (`since` on
running) is in. Open a child's transcript with `child.session`. Also new: `MessageMatch.exact` (false when a
keystroke search stopped counting matches once its page was full: show "3+" then).

## From product (round 2, ~20:50 UTC): three more values typed on the wire (`rw/product` 772bae0bb0; all additive)
- `tool.finished{end: succeeded|failed|refused|not_run|interrupted, duration_s}` and `LiveTool.end`: draw ✓/✗/⊘/■
  from `end`, not from `is_error` (refused = bad arguments or no such tool; not_run = the turn stopped first;
  interrupted = it was running when the turn stopped).
- `prompt.closed{reason}` for a withdrawn card: `turn_ended`, `cancelled`, `timed_out`, `undelivered`, `late` (an
  answer after it closed). Null when answered or expired.
- `models.list` providers carry `credential{state: ready|refresh_due|cooling|sign_in_again|missing, until, source}`
  (§12): a "sign in again" badge, a cooling countdown from `until`.

## From cli (round 5, 2026-12-11 ~20:45 UTC): two edits in `src/hermes/cli/repl/launch.py`, and the counts
- `repl/launch.parse(ctx)` is the argv boundary of a chat launch, so I typed it (68029623e4): it takes
  `Context[Root] | Context[Chat]` (`hermes.cli.table.Root`, `hermes.cli.table.chat.Chat`) and `options(args, root,
  environ, source=)`. The types found two wrong dests: it read `format` and `oneshot`, argparse stores
  `output_format` and `oneshot_exit` (so `chat --format stream-json` was ignored and `chat -q X --oneshot` on a
  terminal seeded a REPL). Nothing else in `cli/repl/` was edited; its 93 late imports and 11 raw config reads
  stay in `hermes.cli`'s slop counts until MP7 deletes the package.
- `Context` lost `config_ignored`; it carries `root: Root` (`ctx.ignores_user_config` is unchanged).
