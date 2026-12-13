# Plan: desktop (all of `apps/desktop`: renderer, main process, preload, IPC)

Lead `desktop`. Worktree `/home/dev/workspaces/_refs/wt2/desktop`, branch `rw/desktop`, wrapper
`/home/dev/workspaces/_refs/wt2/desktop.sh`. Scratch `/home/dev/workspaces/_refs/tmp/desktop/`.
Owns all of `apps/desktop` (renderer `src/`, main process `main/`, preload `preload/`, IPC contract `ipc/`),
the desktop judges (`scripts/contracts/desktop/`, `contracts/desktop/`), `contracts/parity/inventory/desktop.tsv`.
Replaces `desktop-ui` and `desktop-main` (their plans stay as history).

## PROPOSAL for the overall lead: the desktop split among parallel leads (round 6, 2026-12-11 evening)

Ready to launch from `rw/desktop` at the round's merge point (below). Each lead owns whole directories (no file has
two owners), branches from that merge point, and is merged by the overall lead in any order; I keep the foundation,
the shell and the review of every desktop merge (a review = I run the judge and the renderer e2e on the merge and
answer in the lead's plan within the round; I do not hold a merge for style). Directories are `apps/desktop/src/<dir>`.

| Lead | Owns (directories) | Inventory rows (proven/built/absent of total) | Backend feature groups (of 48): on the wire today / not | What it needs from the core that does not exist (owner) |
|---|---|---|---|---|
| `desktop` (me): foundation, shell, review | `ui/` (kit, tokens, theme), `core/`, `app/` (root, routes, `areas.ts`), `entry/`, `i18n/`, `judge/`, `shell/`, `menus/`, `commands/` (palette, keymap), `windows/`, `notify/`, `overlay/`, `panes/` (right sidebar frame, terminal, editor); `scripts/contracts/desktop/`, `contracts/desktop/` (judge code, inventory script) | shell 4/140/285 of 429 | client / preview, pet, embeds | in-app preview read/act (tools), link embeds (gateway), pets (services) |
| `desktop-conversation` | `conversation/`, `transcript/`, `composer/`, `session/`, `hud/` | conversation 1/105/301 of 407 | turn, attachments, commands, prompts, notifications, voice / subagents, checkpoints, processes, review, device, vault, app-control, llm, connections | subagent stream + `subagents.list` (agent); `checkpoints.list/diff/restore` (agent); `processes.*` (product: on `rw/product`, not merged); `sessions.compress`; `turn.send` modes background/aside; `turn.requeue`/`turn.steer_queued` (rpc); `todo.changed` (tools); context share and cost on usage (agent, model); `messages.react`; `client.request`/`client.respond` for the agent's requests to the app (rpc design, tools per tool); typed `parts` on rows (agent: done; rpc: wire); `sessions.update{cwd}` (agent); `voice.speak` (tools: answers `unsupported` today) |
| `desktop-sessions` | `sessions/`, `session-import/`, `projects/` (new), `panes/files/`, `panes/review/` (new: file tree, git review) | sessions 1/18/142 of 161 | session / inbox, projects, host-files, usage | `sessions.query` (product: on `rw/product`; the list moves to it); projects and repo scan (services); files on the host: list/read/write/rename beyond `files.complete` (tools); `inbox.list/read` (cron); usage analytics (rpc) |
| `desktop-settings` | `settings/`, `onboarding/`, `boot/`, `profiles/`, `agents/`, `model/` | settings 0/202/81, profiles 0/11/59, onboarding 0/0/39: 0/213/179 of 392 | config, credentials, model, profiles, memory / provider, billing, local-models, updates, telemetry, i18n, maintenance, cloud, onboarding, reload | provider accounts and custom endpoints (model: owed verbs in `app/owed.ts`); profile import/export and SOUL.md (cli/services; SOUL via `memory.get/set` from the panes helper); billing (none: services); local models (model); backup/doctor/logs (services, cli); onboarding checks (services); updates of a remote backend (pm) |
| `desktop-capabilities` | `capabilities/` (new), `cron/`, `webhooks/`, `kanban/`, `starmap/`, `library/` (new), `inbox/` (new) | capabilities 0/9/26, cron 0/4/4, other 0/14/32: 0/27/62 of 89 | plugins, skills, cron / toolsets, mcp, connectors, actions | toolset configure + terminal backend (tools); MCP servers list/add/auth/reload (tools: `rw/tools-mcp`); connectors catalog/accounts (gateway); skills hub search/install (services) |
| `desktop-bots` | `bots/` (new: the hermes-bots plugin), `messaging/` (new: platforms, pairing) | messaging 0/6/41 of 47 | none / hermes-bots, messaging | the bots plugin's verbs: bots, rooms, relay, delivery (gateway: `rw/gateway-bots` has the core side, no wire); platform setup and pairing, gateway restart (gateway) |
| `desktop-main` | `apps/desktop/main`, `preload`, `ipc`, `packaging`, `apps/desktop/scripts` | main-process 0/23/57 of 80 | (IPC, not wire) | each of `main`'s 307 IPC channels kept, merged or not needed; tray, native menus, notifications, `electron-updater`, `node-pty` |

Rules that keep them from colliding:
- **The kit (`ui/`)**: any lead may ADD a component (its own file, main's markup where main's is a leaf, a test
  where it has a rule). CHANGING an existing component's props, markup or classes, the tokens or the Tailwind theme
  goes through me: one commit with the full judge run before and after, because every screen draws through it.
- **The wire**: a lead adds verbs only in its namespace (`turn.*`/`session.*`/`attachments.*`/`voice.*`/`subagents.*`/
  `checkpoints.*` conversation; `sessions.*`/`projects.*`/`files.*`/`inbox.*` sessions; `config.*`/`secrets.*`/
  `profiles.*`/`models.*`/`providers.*`/`billing.*` settings; `skills.*`/`tools.*`/`mcp.*`/`plugins.*`/`connectors.*`/
  `cron.*` capabilities; `bots.*`/`gateway.*`/`messaging.*` bots) in `src/hermes/rpc/methods.py` (its section, one
  line in `METHODS` per namespace), with the handler, the method-table test and `packages/wire` regenerated in the
  same commit, and a line in `plans/rpc.md`'s change log. A thing a user sees gets its shape in `plans/product.md`
  first. A verb in another lead's namespace, or a core feature, is asked in its owner's plan, never written.
- **The composition root**: each area's window services are built by its own factory in its own directory and
  registered in `app/areas.ts` (one line in `Areas`, one in `createAreas`; screens read `services.areas.<area>`).
  It exists (`0ea4b227fd`, the panes area is the first); a launched lead adds its own two lines and never edits
  `app/services.ts` or another area's line. Existing fields of `Services` move to their area as each lead takes it.
- **Routes and pages**: the route union and the page table are mine; a lead asks for a page id in this plan and I
  add it in one line the same round.
- **Locale strings**: keys prefixed by area; each lead adds only its prefix's keys in `apps/desktop/locales/en.json`
  (sorted), other locales follow the locale proof.
- **IPC**: `desktop-main`'s; a renderer lead asks in this plan with the request and result types and builds
  against the typed stub `desktop-main` adds first.
- **Judge and inventory**: each lead adds judge scenarios for its area (files prefixed by area), captures them from
  `main` with `judge.ts capture`, and flips its own inventory rows (proven needs a comparison of behaviour with
  `main`, not a screenshot alone); the judge's code and `inventory.py` are mine (`--check` refuses a proven row
  without a passing judge).
- **Order**: launch `desktop-conversation`, `desktop-sessions` and `desktop-main` first (the operator's "I can start
  using something": open a real home, pick up a chat, send, see tools, approve, attach, switch); then
  `desktop-settings` and `desktop-capabilities`; `desktop-bots` when the gateway's bots verbs exist.

## THE METHOD (third, 2026-12-11 evening; overrules everything below it that disagrees)

**Decision (a) in "The seam" below is OVERRULED.** The new core does not serve `main`'s desktop protocol and
`main`'s app is not carried over. **D6 "No Tailwind" and D7 "own markdown" of `plans/desktop-ui.md` are
OVERRULED.** What holds instead, in the operator's words: "I WANT full feature and structural parity. I want
v1.0 ... 1-1"; "hand-rolling what shiki does is probably not going to work"; "handwritten CSS is not scalable";
"where a library is being used in main, keep using it unless there is a really dumb reason"; "we don't copy
over the strongly coupled systems ... a ground-up rewrite from first principles"; reusing a clean component's
markup and Tailwind classes: "like ya sure, of course"; transcript rendering: yoink t3code (MIT, notice kept).

So: the app's code is written fresh, one owner per piece of state, on `main`'s libraries for the jobs
libraries do, to full feature parity with `main`, over the new typed wire (`hermes.rpc` -> `@hermes/wire`).
A feature of `main` comes over; a coupling of `main` does not. Clean leaves (markup + class list of a
component, icon sets, token tables, tuned strings) may be reused as they are. Systems (stores and their
cross-talk, the 11-boolean turn state, the gateway client, `electron/main.ts`) are read for what the user gets.

What stays from the seam work: "The seam (step 1)" counts and `scripts/contracts/desktop/seam.py`: under this
method they are the work list of wire verbs the core must add (grouped into far fewer, better verbs).

### The operator's answers since the brief (RESUME-1710, 17:10 UTC)

- An installed desktop app of `main` need not talk to the new core; the wire is ours: no compatibility surface
  for `main`'s 268 methods. Features carried, verbs redesigned, declared once in the core, TypeScript generated.
- The bots plugin (47k lines in `main`) is in scope.
- Order: "I should be able to start using something, or at least start reading the code". Within the brief's
  order, the path to an app the operator can open and hold a conversation in comes first (conversation and
  transcript, sessions, the shell) over breadth; the code is worth reading at every merge point.

## Merge points (newest first)

00. **Round 6: MERGE POINT 4 at `66f0e3dfea` on `rw/desktop`** (merge point 3 + the helpers' F5 terminal on xterm.js and
   F6 CodeMirror with SOUL.md, the 40 rich-reply judge captures, the conversation fixes they showed, `app/areas.ts`, the
   core's ensure guard). Judge **79 of 290 structure-equal** (79/250 old, 0/40 new; MATCH 26; median pixels 1.48 %;
   `_refs/tmp/desktop/judge-312ffb8e7c.log`); renderer e2e on the real core **74 pass, 1 skip, 0 fail** of 75
   (`e2e-312ffb8e7c.log`; the classic profile-rename flake fixed at its cause); property 48/48; typecheck, oxlint,
   oxfmt, type counts clean; `tests/integration/test_rpc_transports.py` 6/6. Inventory desktop **9 proven / 562 built /
   1,034 absent** (round start 6/532/1,067): three `scenario` rows proven by main's own Playwright test passing on
   main AND the rewrite's port passing (chat send, a one-question clarify, relaunch with the transcript intact;
   helper `rw/desktop-main-e2e`: main's suite runs here, `scripts/contracts/desktop/main-e2e/run.sh`,
   `contracts/desktop/main-e2e.tsv`, map `main-e2e-map.tsv`, `inventory.py --main-e2e ... --e2e-log ...`). After the
   judged head: `17f1ed5677` (pill counts a message not read to its end) and `097da86457` (no action row under a
   stopped reply), judged on their scenarios only. The 40 new captures differ by the chrome's disabled voice, group-chat,
   bots and layout-editor controls (features of other areas) plus the residue listed in the round's log.
0. **Round 6: MERGE POINT 3 at `107abd1608` on `rw/desktop`** (carries the main branch 5502da2fff). Judge **79 of 250
   structure-equal (was 41)**, MATCH 26, median pixels 1.158 %, none over 10 % (`_refs/tmp/desktop/judge-bfe59a2fd8.log`);
   renderer e2e on the real core **71 pass, 1 skip, 0 fail** of 72 (`e2e-bfe59a2fd8.log`; +2: the real-home test in
   both shells); property tests 45/45; typecheck, oxlint, oxfmt, type counts clean; integration test for Import
   profile on the real CLI. Inventory desktop **6 proven / 540 built / 1,059 absent** (was 6/532/1,067). In it: cause 1
   fixed where the feature could be built (folder chip with main's workspace menu, update dialog, swap sidebar sides,
   manage gateways, the portal device panel, Import profile through the CLI), new chats named by their prompt in
   classic, message times in the machine's locale; the kit's tooltip (app-wide state designed away) and loader; the
   full thread virtualized on `@tanstack/react-virtual` (chosen on the bench against main's windowed tail and
   t3code's list); entry chunk 2.33 -> 1.27 MB (reply rendering one lazy chunk; icons per glyph); start-up measured
   against main; state libraries judged not needed; the split proposal at the top; the operator's bar judged end to
   end on a copy of a real home; `_refs/try-desktop.sh`. Next: merge the helpers' F5 terminal / F6 CodeMirror
   (`rw/desktop-panes`) and judge scenarios (`rw/desktop-judge`).
1. **Inventory: MERGE POINT 1 at `eacc65860e` on `rw/desktop`** (2026-12-11, after the fifth stop).
   `contracts/parity/inventory/desktop.tsv` (1,605 rows, the ledger's format, read by `scripts/parity/ledger.py`
   as is) + `contracts/desktop/{INVENTORY-GENERATED.md,operations.tsv,libraries.tsv,groups.tsv,wire-map.tsv}`,
   generated by `python3 scripts/contracts/desktop/inventory.py --main <main> --judge-log
   _refs/tmp/desktop/judge-46c6cb428b.log --earlier-log _refs/tmp/desktop-ui/r3c/judge-full-f5bbbc52b1.log`
   (stdlib, deterministic, 3 s). `PARITY.md` regenerated on the same shard results as the main branch's
   (`shards-stack`): **desktop 6 / 1,605 proven, 500 built, 1,099 absent**; overall 307 / 6,003.
   The branch also carries `rewrite/first-principles` f1f9c6375a.
   By area (proven / built / absent / total): conversation 1/91/315/407; sessions 1/18/142/161; settings
   0/201/82/283; shell 4/123/302/429; capabilities 0/9/26/35; cron 0/4/4/8; messaging 0/6/41/47; onboarding
   0/0/39/39; profiles 0/11/59/70; main-process 0/23/57/80; other 0/14/32/46.
   **The judge today: 41 of 250 captures structure-equal** at `46c6cb428b` (was 114 of 243 at desktop-ui's
   `f5bbbc52b1`): desktop-ui's later commit `9ba8527361` draws the chrome's unwired controls disabled (the
   status bar's Home, the version drawer...), which `main`'s goldens have enabled, so every screen with that
   chrome differs by `[disabled]` (e.g. `settings-portal/config-model`: two lines). Honest, not a regression to
   undo: the controls do not work yet. Earlier equal captures count as `built` evidence only.
   By kind: setting 459, scenario (`main`'s Playwright test titles) 271, ipc 183, library 179, shortcut 111,
   slash 74, settings-page 68, menu-item 58, extension 54, feature 48, dialog 39, command 31, window 7,
   route 12, overlay 11. Backend operations `main`'s desktop uses: 565 (rpc 224, server-request 20, event 72,
   rest 249) in **48 feature groups**; 17 groups have a counterpart on this wire for at least one operation.
   Honest limits: `proven` = every judge capture mapped to the row is structure-equal in the existing
   renderer's judge log (`r3c/judge-full-f5bbbc52b1.log`); a `setting` row is never proven by a screenshot
   alone (the page shows the control, not the value reaching config: 107 rows moved to `built` for that);
   `built` is a literal or counterpart found in this tree (a heuristic named in the script); a `feature`
   row is `built` when at least one of its group's operations has a counterpart.
2. (in progress) **Foundation, first part landed on `rw/desktop` at `c1ffcbd1e7`**: F1 Vite + React Compiler and
   F2 Tailwind 4 with main's theme (helper drafts, finished and verified by me), plus the compiler-safe chat
   lists (`c30c86e70f`). Judge at `c1ffcbd1e7` (`_refs/tmp/desktop/judge-c1ffcbd1e7.log`): **41 of 250
   structure-equal, the same 41 captures as before F1** (`judge-46c6cb428b.log`); MATCH 26 of 250 both;
   median pixel difference 1.072 % -> 1.158 % (Tailwind's preflight), none over 10 %. Renderer property tests
   42/42; typecheck, oxlint, oxfmt, type counts clean.
   **F4 in the app landed on `rw/desktop` at `d74a0d791b`**: replies on streamdown (main's class lists), KaTeX
   through a memoized math plugin, fenced code on main's code card with shiki loaded on first use (main's
   themes), one markdown kit per window in `Services`; `markdown/parse.ts`, its CSS and its T21 property gone;
   renderer casts 46 -> 42 (baseline ratcheted). Judge (`judge-e64d2a3c5c.log`): 41/250 structure-equal, the
   same set; median pixel 1.158 % unchanged; the portal session captures moved closer to main (3.75 -> 3.64 %
   and alike), `relay-portal/hud-on-chat` 0.26 -> 1.01 % (the HUD's reply text sits ~2 px off: prose spacing
   in the compact host, to fix with the conversation slice). Renderer e2e on the real core: 65 pass + the 2 send
   tests after their selector moved to streamdown's `data-streamdown="strong"` (2/2), 1 skip; the classic
   profile test passed this run (flaky, see the log below). Entry chunk 1.54 -> 2.24 MB (streamdown and KaTeX
   in the entry; shiki is its own lazy chunk). Not judged by any capture yet: math and highlighted code (the
   judge has no reply with either): add a scenario with the conversation slice. F3 the kit: helper on `rw/desktop-kit` (worktree `wt2/desktop-inv`, brief `_refs/tmp/desktop/briefs/kit.md`).
   Rest of the original item: Vite build as `main`'s, Tailwind with `main`'s theme and plugins, the kit on Radix,
   the transcript stack chosen on one benchmark, xterm.js, CodeMirror; judge numbers before/after (111 of 223
   structure-equal at round 2's end; 117 of 243 at desktop-ui's last point).
3. (pending) Areas, one merge point each, in this order: conversation and transcript; sessions and chat list;
   settings; the shell (panes, sidebar, palette, menus, tray, notifications, updates); capabilities, skills,
   tools, MCP; cron and routines; bots plugin and messaging; onboarding; the rest.
4. (pending) Main process and preload: each of `main`'s 307 channels accounted for.
5. (pending) Proof per area: five fix commits of `main` replayed; `main`'s user-data copy opens.

Earlier, under the stopped method (history): seam document `65a61b5bf4`; fixes census `9555004ef4`;
`rewrite/first-principles` merged at `46c6cb428b`.

## Steps

1. **Contract (inventory).** Generated, never typed by hand: one row per thing a user can do or see, by
   area, with the backend operations it needs (the operations grouped into features). Row format agreed
   with `parity` (note in `plans/parity.md`). State: `proven` (judged equal by a named judge that ran),
   `built`, `absent`. Judge: `screenshot` (the judge's capture id), `e2e` (Electron under Xvfb against the
   real core and a scripted model), `property`. `main`'s 154 Playwright specs are the scenario mine.
2. **Foundation** (waves; each re-judged):
   - F1 Vite build as `main`'s (`vite`, `@vitejs/plugin-react`, React Compiler as `main` runs it), same
     `dist/renderer/{index,judge}.html`; the Bun bundler goes. Judge unchanged.
   - F2 Tailwind 4 (`tailwindcss`, `@tailwindcss/vite`, `@tailwindcss/typography`, `tw-shimmer`) with
     `main`'s theme (`src/styles.css` `@theme`, `app/redesign/tokens/tailwind.css`, the shells' variables)
     as content; KaTeX and codicon CSS as `main` imports them.
   - F3 The kit: `components/ui` on Radix + `class-variance-authority` + `clsx` + `tailwind-merge`, the
     clean ones' markup and classes from `main` (button, dialog, dropdown-menu, context-menu, input,
     tooltip, tabs, command (`cmdk`), ...). New screens use only the kit.
   - F4 Transcript stack by evidence: `main`'s (streamdown + `@streamdown/code`/`math`, shiki via
     `react-shiki`, KaTeX, `@tanstack/react-virtual`, `use-stick-to-bottom`) against t3code's techniques
     (block chunking with per-chunk memo, `@legendapp/list`) on one benchmark: a long real-shaped
     conversation, time to open, scroll frame time, memory, CPU while a reply streams, same look.
     The loser's code is not written. `src/markdown` (own parser) goes in this wave.
   - F5 Terminal on `@xterm/xterm` + addons (fit, serialize, unicode11, web-links, webgl) and `node-pty`
     in main; F6 editor on CodeMirror (`@codemirror/*`, `@lezer/highlight`, `language-data`).
   - F7 State: kept (see "The existing renderer, judged" below); server reads move onto
     `@tanstack/react-query` and client atoms onto `nanostores` as `main` has them, created in the
     composition root only (a check refuses module-level atoms and queries outside the wire adapter).
   - The hand-written CSS (13.3k lines) goes area by area as each area is rebuilt on the kit.
3. **Areas** as merge point 3. Each: wire additions (method table + test, written in `plans/rpc.md`; a
   missing core feature is a row in its owner's plan), screens on the kit, rows judged.
   After the foundation: the split for parallel leads (below) goes to the overall lead.
4. **Main process + preload**: typed IPC with one contract (`ipc/`), lifecycle, menus, tray, permissions,
   `electron-updater`, `node-pty`; `main`'s 307 channels each kept, merged or not needed with a reason.
5. **Proof**: per area five fix commits of `main` replayed red; no module mocking; `main`'s user-data copy.

## F4 result: the transcript stack (benchmark `scripts/bench/desktop-transcript/`, commit `5dcad4b299`)

Data: 400 messages (200 turns), 1.18 MB of the repository's own Markdown (docs: prose, lists, tables, 686
fenced code blocks in many languages; display and inline math every seventh reply); an 8 KB reply streamed in
24-character deltas every 16 ms. Same look checked by screenshots (`results/*-up.png`): one shared code card
(shiki, lazy languages, `main`'s `lineNumbers={false}`), KaTeX with single-dollar inline math as `main` sets it.
Chromium headless shell 1248 (the judge's), 1280x800, 5 alternating runs per variant, **load 28-30 on 24 cores**
(other leads' suites), raw `_refs/tmp/desktop/bench-transcript-run5.{log,json}`. Median (range):

| variant | open, ms | JS heap, MB | DOM nodes | scroll: frames over 33 ms of 150 | main thread busy while streaming |
|---|---|---|---|---|---|
| react-virtual + streamdown (`main`) | 607 (582-676) | 12.8 | 2,119 | 5 (3-7) | 21 % (21-30) |
| legend-list + streamdown | 559 (529-647) | 11.7 | 1,530 | 5 (2-9) | 26 % (24-28) |
| react-virtual + t3 chunks | 575 (543-617) | 9.7 | 2,057 | 3 (1-4) | 21 % (19-22) |
| legend-list + t3 chunks (t3code) | 587 (537-680) | 9.6 | 1,484 | 4 (1-5) | 28 % (28-30) |

Reading: time to open is the same within the noise for all four (the bundle and first layout dominate).
`@legendapp/list` costs 5-7 points more main-thread time while a reply streams (its `maintainScrollAtEnd`
re-measures), and gains nothing measurable on open or scroll: **the list stays `@tanstack/react-virtual`**
(`main`'s). t3code's chunked unified pipeline uses about 3 MB less heap and drops slightly fewer frames on
scroll (ranges overlap), at the cost of having no incomplete-Markdown repair while streaming (streamdown's
tail repair; writing one is hand-rolling a parser): **the Markdown renderer stays `streamdown`** (`main`'s),
and t3code's block splitter is the candidate for streamdown's `parseMarkdownIntoBlocksFn` (the slot `main`
fills with its own cached splitter): measured when the conversation area lands. Limits: headless shell, not
Electron's own Chromium; a loaded host; one conversation shape. To rerun: `node make-data.py <repo>
public/convo.json 200`, `vite build`, `node run.ts 5`.

## The existing renderer, judged (before the foundation)

Verdict: **its state model and wire client stay; its styling, markdown and terminal go** (each in its wave).
Evidence, at `46c6cb428b` (`bun scripts/lint/ts_types.ts`, `rg` in `apps/desktop/src`, tests excluded):
- One record per lifecycle: a session's transcript is one pure reducer (`transcript/reduce.ts`) over the
  wire's events keyed by wire ids; rows are a tagged union (`streaming | unsaved | turn-end | notice`); busy
  is derived from the server's run state (`transcript/view.ts`), never a client latch. No turn booleans:
  `main`'s 11-boolean turn state has no counterpart. Property tests for T1-T4, T7, T8, T10-T13, T21-T23 with
  broken variants shown failing (`desktop-ui.md`, "Bug classes").
- One owner per piece of state: one composition root (`app/services.ts`) builds every store and passes it
  down; `createStore` is used in 3 files; module-level mutable state: 3 memo caches in `i18n/format.ts`
  (Intl formatters and parsed messages; to move into the translator object).
- Parsing at the wire: `@hermes/wire`'s `WireClient` decodes every frame against generated shapes; IPC
  through `@hermes/desktop-ipc`'s schemas. Not yet at the bar: 46 casts, 11 `Record<string, unknown>`,
  8 `JSON.parse`, all at `localStorage` reads and tool arguments (`composer/drafts.ts`, `session/outbox.ts`,
  `settings/keymap.ts`, `menus/notification-tray.tsx`, `settings/pages/notifications.tsx`,
  `conversation/tool-title.ts`): they move to one `stored(key, schema)` per key (types-ts rule 2) as the
  areas are rebuilt; the baseline only shrinks.
- No module mocking (0 `mock(` in `src/tests`); e2e drives the real app against the real core with the fake model.
- What goes: 13.3k lines of hand-written CSS (F2/F3 then area by area), `markdown/parse.ts` and the
  mdast renderer (F4), the hand-rolled terminal if any (F5), the Bun bundler (F1).
- What changes in the model: server reads move to `@tanstack/react-query` (one QueryClient in the root,
  keys from the wire method + params, invalidated by `config.changed`/`sessions.changed`/`session.updated`)
  in place of the hand-written `Resource<T>`; client atoms to `nanostores` (`main`'s library for the job)
  created in the root only. Reason: `main` uses both for these jobs; the coupling the operator flags
  (664 module-level atoms writing each other) is where they were created, which the root and a check
  (no `atom(`/`map(` at module level, no `useQuery` outside the wire adapter) prevent.

## Libraries (`main`'s 84 runtime dependencies; importer counts in `main`'s non-test source, R renderer / E main)

Kept for the same job, at `main`'s pin, brought in by the wave or area that first needs it:
- Build and styling (F1-F3): `tailwindcss`, `@tailwindcss/vite`, `@tailwindcss/typography`, `tw-shimmer`,
  `radix-ui` (21 R), `class-variance-authority` (12), `clsx`, `tailwind-merge`, `cmdk` (palette), `motion` (7),
  `lucide-react`, `@tabler/icons-react`, `@vscode/codicons`, `pixelarticons`, `@icons-pack/react-simple-icons`
  (brand marks), `blobatar` (agent art), `unicode-animations` (glyph spinner), `web-haptics`.
- React (F7): `react`, `react-dom`. (`react-router`, `@tanstack/react-query`, `nanostores` + `@nanostores/react`:
  judged not needed in round 6, below and in the round's log.)
- Transcript (F4): `streamdown`, `@streamdown/code`, `shiki`, `react-shiki` (diff view), `katex` with `main`'s
  memoized math path (`remark-math`, `unified`, `vfile`, `unist-util-visit-parents`, `hast-util-from-html-isomorphic`,
  `hast-util-to-text`), `@tanstack/react-virtual` (4 R) or the F4 winner, `use-stick-to-bottom`, `pele`
  (mermaid), `dompurify` (SVG and local previews), `frimousse` + `emojibase-data` (reactions and emoji
  completion; `main` serves the data from the package, `vite.config.ts:90`).
- Terminal (F5): `@xterm/xterm` + `addon-fit`, `addon-serialize`, `addon-unicode11`, `addon-web-links`,
  `addon-webgl`; `node-pty` (E). Editor (F6): `@codemirror/{commands,language,language-data,state,view}`,
  `@lezer/highlight`.
- Areas: `@dnd-kit/{core,sortable,utilities}` (tabs, chat rows, status bar), `react-arborist` + `dnd-core` +
  `react-dnd-html5-backend` (file tree), `ignore` (file tree's .gitignore), `d3-force` (starmap), `driver.js`
  (tours), `qrcode` (messaging pairing), `fflate` (loadouts), `@novnc/novnc` (bots plugin screen pane).
- Main process (step 4): `electron-updater`, `semver`, `https-proxy-agent`, `proxy-from-env` (update feed
  through a proxy), `simple-git` + `@simple-git/argv-parser` (git review pane), `js-yaml` (skins, plugin
  manifests), `dbus-native` (Linux tray and notifications), `get-windows` (window-below for the pet/HUD).

Judged not needed (reason; each checked by `rg` over `main`'s `src`, `electron`, `scripts`, tests excluded):
- `nanostores`, `@nanostores/react`, `@tanstack/react-query`, `react-router` (round 6, F7): this tree's state model
  holds under the slop list and does their jobs in ~150 lines (`core/store.ts`, `core/react.ts`, `core/latest.ts`,
  `app/routes.ts`), with server state pushed by wire events rather than pulled; reasons in "Round 6".
- `@assistant-ui/core`, `@assistant-ui/react`, `@assistant-ui/react-streamdown`: the chat runtime `main`'s
  transcript is built on (an external-store runtime with its own message model, 70 R importers). Its job
  here is done by the wire-driven transcript reducer (one record per session, property-tested); keeping it
  would mean a second message model fed by translation, the coupling the operator rejects. Operator: "I
  don't care about assistant-ui too much". Its markdown wrapper's job goes to `streamdown` directly.
- `@streamdown/math`: 0 importers; `main` replaced it with its memoized KaTeX path (`lib/katex-memo.ts`).
- `remend`: 0 direct importers (reached only through `@assistant-ui/react-streamdown`'s `tailBoundedRemend`;
  `streamdown` carries its own tail repair).
- `@audiowave/react`, `@chenglou/pretext`: 0 importers anywhere (audit: "two declared dependencies are not used").
- `yaml`: only `scripts/perf/lib/seed-home.mjs` (a perf seed script, not the app); the app's YAML job is `js-yaml`.

## Conversation area: what the wire lacks (first area's work list; from `seam.json`, call sites under
`app/chat` (sidebar aside), `app/session`, `components/assistant-ui`, `components/chat`, `app/hud`)

`main`'s conversation reaches 169 operations (70 methods, 20 canonical, 61 events, 18 server-to-client
requests); 7 have a same-name method here, about 25 more a counterpart by meaning (`prompt.submit`->`turn.send`,
`session.resume`->`session.follow`, `session.interrupt`->`turn.interrupt`, `session.steer`/`redirect`->`turn.send
mode`, `approval.respond`->`turn.respond`, `message.*`/`tool.*`/`reasoning.*` events -> the session stream,
`complete.path`->`files.complete`, `complete.slash`/`slash.exec`->`commands.list`/`run`, `image.attach_bytes`->
`attachments.put`, `session.branch*`->`sessions.branch`, `session.title`->`sessions.update`). The rest, as
features with the fewer verbs proposed (owner in brackets; each goes to `plans/rpc.md` or the owner's plan when
the conversation slice starts, with its test):
1. Subagents shown live under the tool row (`subagent.start/progress/thinking/tool/complete/spawn_requested`,
   `subagent.list/roster/tail`) -> stream events `subagent.started/progress/finished` + `subagents.list` [agent].
2. Mixture-of-agents progress (`moa.phase/progress/reference/aggregating`) -> `turn.phase` with a typed detail [agent].
3. Checkpoints and rollback (`rollback.list/diff/restore`) -> `checkpoints.list/diff/restore` [agent].
4. Compression (`session.compress`) -> `sessions.compress`, result as a stored notice [agent].
5. Side prompts (`prompt.background`, `prompt.btw`, `background.complete`, `btw.complete`) -> `turn.send` modes
   `background` and `aside`, finished as notices [agent, rpc].
6. Queue editing (`prompt.replace_queued`, `prompt.steer_queued`, `prompt.resume_queue`, `prompt.cancel`) ->
   `turn.unqueue` exists; add `turn.requeue{request, text}` and `turn.steer_queued{request}` [rpc].
7. Todo list (`todo.updated`) -> stream event `todo.changed{items}` [tools].
8. Usage and status bar (`session.usage`, `status.update`, `session.status`) -> `Usage` on `turn.finished` and
   `session.updated` exists; add the context-window share and cost fields `main` shows [agent, model].
9. Reactions (`message.reaction`, `reaction`) -> `messages.react{message, emoji}` + `message.updated` [rpc, store].
10. Background processes (`process.list/stop`, `agent.terminal.output`) -> `processes.list/stop` + stream event
    `process.output` [tools].
11. Working directory and worktrees (`session.cwd.set`, `session.worktrees`) -> `sessions.update{cwd}`,
    `session.info.worktrees` [agent].
12. Requests the agent sends to the desktop (`preview.read/act`, `window.read`, `terminal.read`, `theme.pick/apply`,
    `tour`, `sudo`, `vault.*`, `device.*`, `display.install.sudo`, `setup_beat`): today `prompt.opened` covers only
    approval, clarify and secret. One mechanism: `client.request` on the stream (typed union of request kinds,
    each answered by `client.respond{id, result}`), so a client tool is one more union member, not a new
    channel [rpc: design; tools: each tool].
13. Not conversation, reached from it (other areas' rows): handoff, wake, vault, connectors, plugins, billing,
    free tier, preview restart, notifications.

## Proposed split for parallel leads (after the foundation; for the overall lead to launch)

Five leads, each owning whole directories (no file owned by two), branching from the foundation's merge
point, merged by the overall lead in any order. Directory names are `apps/desktop/src/<dir>` unless noted.

| Lead | Owns | Areas (inventory `area`) | Wire namespaces it adds verbs to |
|---|---|---|---|
| `desktop` (me): kit and conversation | `ui/` (the kit), `core/`, `app/` (composition root, routes), `i18n/`, `tools/`, `entry/`, `judge/`; `conversation/`, `transcript/`, `composer/`, `session/`, `hud/`; `scripts/contracts/desktop/`, `contracts/desktop/` | conversation | `turn.*`, `session.*`, `attachments.*`, `voice.*` |
| `desktop-shell` | `shell/`, `sessions/`, `menus/`, `commands/` (palette, keybinds), `windows/`, `notify/`, `panes/` (right sidebar: files, git, terminal, preview, browser), `overlay/` | sessions, shell | `sessions.*`, `files.*`, `git.*` |
| `desktop-settings` | `settings/`, `onboarding/`, `boot/`, `profiles/`, `agents/`, `model/` | settings, onboarding, profiles | `config.*`, `secrets.*`, `profiles.*`, `models.*`, `auth.*` |
| `desktop-features` | `capabilities/` (new), `cron/`, `webhooks/`, `messaging/` (new), `bots/` (new: the bots plugin), `kanban/`, `starmap/`, `session-import/`, `library/` (new), `inbox/` (new) | capabilities, cron, messaging, other | `skills.*`, `tools.*`, `mcp.*`, `plugins.*`, `cron.*`, `gateway.*`, `kanban.*`, `bots.*` |
| `desktop-main` | `apps/desktop/main`, `preload`, `ipc`, `packaging`, `scripts` | main-process | none (IPC channels in `ipc/`) |

Rules that keep them from colliding:
- **The kit (`ui/`) changes by one rule:** any lead may ADD a component (its own file, with a test); CHANGING
  an existing component's props, markup or classes goes through its owner (me) in one commit with a full
  judge run, because every screen draws through it. Tokens and the Tailwind theme are the kit's.
- **Locale strings:** `apps/desktop/locales/en.json` keys are prefixed by area; each lead adds only its
  prefix's keys, sorted, so merges are line-disjoint; other locales follow the locale proof.
- **Wire verbs:** added in `src/hermes/rpc/methods.py` in the lead's own namespace (table above), with the
  test, and a line in `plans/rpc.md`'s change log; `packages/wire` is regenerated in the same commit.
  A verb another lead's namespace needs is asked in that lead's plan, not written.
- **The composition root (`app/services.ts`)** registers each area's services through one typed entry per
  area (`app/areas.ts`, one line per lead), so a new area never edits another's line.
- **The inventory is the shared progress bar:** each lead flips its rows' state with the judge id in its
  own merge; `inventory.py --check` refuses a `proven` row without a passing judge.
- **IPC channels** are `desktop-main`'s; a renderer lead needing one asks in `plans/desktop.md` with the
  channel's request and result types, and builds against the typed stub `desktop-main` adds first.

## The seam (step 1)

### How `main`'s desktop reaches its backend

Measured by `python3 scripts/contracts/desktop/seam.py --main <main> --openapi
contracts/desktop/seam/main-openapi.json` (a call site = a string literal naming it in non-test source;
the OpenAPI is `hermes_cli.web_server.app.openapi()` dumped from `main`'s environment).

- **Process.** The Electron main process runs `hermes [--profile P] gateway ensure --json`
  (`electron/main.ts:10777`, `:11170`; `main`'s `hermes_cli/gateway_runtime_cli.py:cmd_gateway_ensure`),
  then dials the gateway's own HTTP+WebSocket server. One process serves both the JSON-RPC socket
  (`/api/ws`) and the dashboard's REST routes (`hermes_cli/web_server.py` + `web_routers/*`, FastAPI).
- **Counts:**

| Surface | `main`'s table | Used by the desktop | Call sites (renderer / electron / shared) |
|---|---|---|---|
| JSON-RPC methods (`tui_gateway`, one OpenRPC table `apps/shared/src/gateway-contract.openrpc.json`) | 268 | 208 | 1,119 (1,034 / 5 / 80) |
| canonical JSON-RPC methods (same table, `x-canonical-methods`) | 59 | 40 | 428 (365 / 0 / 63) |
| server-to-client requests (`x-server-requests`) | 20 | 20 | 126 |
| events (`x-notifications`) | 80 | 72 | 1,122 (858 / 216 / 48) |
| REST routes (dashboard server `/api/*`, FastAPI) | 375 | 202 (231 operations) | 415 (322 / 93 / 0) |
| REST/WS paths not in the server's OpenAPI (WebSockets `/api/ws`, `/api/display/ws`, `/api/audio/*-stream`, `/api/host-terminal`; plugin and relay prefixes) | - | 18 | 67 |
| IPC channels (preload `hermes:*`) | 307 | 307 | 316 preload sites; 175 of 183 `window.hermesDesktop` members used, 601 renderer sites |
| files the main process names directly (HERMES_HOME `config.yaml`, `auth.json`, `state.db`, `.env`, update markers; its own user-data JSON files) | - | 77 | 124 |
| **this tree** today: wire methods / events / desktop IPC channels | 52 / 21 / 139 | | |

  So the desktop depends on the web dashboard's server: **202 of its 375 routes** are the desktop's
  backend (listed with their call sites in `SEAM.md`, "REST routes used by the desktop"); the other 173
  are dashboard-only and stay out. 25 of the 202 are called by the Electron main process (`/api/status`
  21 sites, `/api/profiles` 18, `/api/sessions` 9, `/api/profiles/sessions` 8, `/api/health` 4, ...).
- **Against this tree's wire:** by name only `config.get`, `config.set`, `profiles.list`,
  `profiles.create`, `ping` coincide; by meaning about 30 of the 248 used methods have a counterpart
  (`session.list`/`resume`/`history` -> `sessions.list`/`session.follow`/`sessions.messages`,
  `prompt.submit` -> `turn.send`, `session.interrupt`/`steer`/`redirect` -> `turn.interrupt`/`turn.send
  mode`, `approval.respond`/`clarify.respond` -> `turn.respond`, `slash.exec` -> `commands.run`,
  `complete.path` -> `files.complete`, `image.attach_bytes` -> `attachments.put`, `cron.manage` ->
  `cron.*`, ...). The other ~218 methods, all 202 REST routes and ~60 of the 72 events have no target on
  the new wire under either option: the features behind them do not exist in the new core yet.

### Decision: (a), the new core serves `main`'s desktop protocol, from `main`'s own tables (OVERRULED 2026-12-11: see THE METHOD at the top)

- **Why, by the counts.** The work that dominates is the ~430 operations whose features the core lacks;
  they must be built in the core whichever way the seam goes. Under (b) each also needs a new wire verb
  designed and a translation written in the app (~470 translations, ~3,200 call sites behind them),
  and that translation layer is code no test of `main` covers (`main`'s Vitest files mock at `@/hermes`
  and the gateway client, above it). Under (a) the protocol is already one table with types generated
  from it: the OpenRPC document (268+59 methods, 20 server requests, 80 events, 953 schemas) from which
  `main` generates `gateway-contract.generated.ts`, and FastAPI's OpenAPI for the REST routes. The core
  validates against those tables (carried as data, as golden files are), `main`'s app runs unchanged,
  and `main`'s 146 Playwright specs, which run the app against a real backend with a fake model
  (`e2e/fixtures.ts`), become direct judges of the core.
- **What (a) means in code.** A compatibility surface `hermes.rpc.desktop` (rpc's package; I build its
  frame and write it into `plans/rpc.md`): one table loaded from `contracts/desktop/protocol/`
  (`main`'s OpenRPC JSON and the 202-route OpenAPI subset), a dispatcher that checks params and results
  against the table's schemas, the `/api/ws` socket with `main`'s handshake, the REST routes on the
  same server, and `main`'s event names projected from the core's events. Handlers call the same core
  services the new wire calls (`turn.send` and `prompt.submit` reach one `Session.run_turn`). Each
  operation the core cannot serve answers `main`'s "not supported" shape and is a row in the feature
  inventory naming the core package and its lead.
- **The mix.** Nothing goes through an adapter inside the app. The IPC between renderer and main
  process is `main`'s (both sides come over together; this tree's 139-channel contract is not
  compatible with `main`'s 307 channels). `hermes gateway ensure --json` and the files the main process
  reads in HERMES_HOME are CLI and on-disk contracts the core already owes. The new wire (`@hermes/wire`,
  `hermes.wire.v1`) stays for the terminal UI; the desktop moves onto it only where step 4 shows a
  measured gain, never as a translation layer.
- **Who builds the handlers.** The frame and the session/turn/event projection: me (the app cannot
  boot without them). Domain operations: rows in the owning lead's plan (services: profiles, cron,
  kanban, projects, skills, plugins, backup; model: providers, OAuth, models; tools: MCP, toolsets,
  browser, voice; gateway: messaging, connections; agent: sessions, compression, rollback), each with
  the failing Playwright spec or Vitest name.

## Progress log (newest last)

- Created worktree, merged `rw/desktop-ui` (`6b93b435f7`). Seam measured and committed `65a61b5bf4`.
- Next: bring `main`'s `apps/desktop` and `apps/shared` over verbatim (one commit), retire this tree's
  renderer and main process (one commit, REASONS row), install, run `main`'s Vitest suite.

## From the overall lead (2026-12-11, 14:15 UTC): HOLD before step 2
The operator answered the description of this method with "mmm no" and asked for their asks to be restated. Until
the overall lead writes again here: do step 1 (the seam, with counts) and step 3's inventory extraction (both
read-only and needed under any method). Do NOT bring `main`'s `apps/desktop` into the tree and do NOT retire the
existing renderer. The likely correction: the app's own code is written fresh and clean on `main`'s libraries
(Tailwind, shiki, KaTeX, CodeMirror, xterm.js, virtualization) with t3code as the model for how to write rendering,
to full feature parity; `main`'s code is not carried over wholesale.

## Progress after the hold (desktop lead)

- The hold arrived while step 2 was under way. On `rw/desktop`: `4f0df5dd7a` (retire the re-derived
  app) and `88f33c0315` (`main`'s `apps/desktop` + `apps/shared` verbatim, 6,730 files, 89 MB) were
  committed, then reverted by `3155c668e0` and `671362b089`; the tree at `671362b089` equals the seam
  point `65a61b5bf4` (`git diff --stat` empty). Tag `desktop/main-import-770108ef16` keeps the import
  commit if the method comes back to it. **To merge without carrying the 89 MB of blobs in history,
  merge `65a61b5bf4`** (or ask me for a branch with the later work cherry-picked onto it).
- Doing now, read-only from `main`: step 3's inventory extraction (`scripts/contracts/desktop/inventory.py`).
- `9555004ef4` **What broke before** (`scripts/contracts/desktop/fixes.py`, `contracts/desktop/FIXES.md`):
  11,674 non-merge commits touch `main`'s `apps/desktop`; 7,210 are `fix` commits; **5,784 (80 %) touched a
  test in the same commit, 1,426 did not**. Most fixes by area: `src/app/chat` 856 (163 untested),
  `src/app/session` 624 (72), `src/store` 595 (78), `src/plugins/hermes-bots` 483 (55), `src/lib` 443,
  `src/i18n` 413 (98), `electron/main` 406 (**156 untested**, the largest untested share),
  `src/components/assistant-ui` 329 (85), `src/app/settings` 230. So `main`'s own tests already encode
  four in five of its past breakages; the 1,426 untested ones (samples per area in `FIXES.md`) are the
  list to add tests for, `electron/main.ts` first.
- Helper `rw/desktop-inv` (brief `_refs/tmp/desktop/briefs/inventory.md`) is generating the feature
  inventory (`scripts/contracts/desktop/inventory.py`): routes and windows, settings and keys, commands
  and shortcuts, menus, IPC members, plugin areas, and per library what the app uses (shiki languages
  and themes, KaTeX, xterm addons, CodeMirror languages, streamdown plugins, pele, virtualization), each
  with `main`'s covering tests.
- **Where a user's desktop state lives in `main`** (`electron/product-identity.ts:33-46`,
  `electron/main.ts:745-751`): Electron `userData` = `<appData>/Hermes` for the stable product
  (`~/.config/Hermes`, `~/Library/Application Support/Hermes`, `%APPDATA%\Hermes`; other channels use
  their identity's `appNamePascal`), overridable by `HERMES_DESKTOP_USER_DATA_DIR` or
  `HERMES_DATA_DIR_SUFFIX`. In it: about 40 JSON files the main process names (`window-state.json`,
  `zoom-state.json`, `translucency.json`, `native-theme.json`, `quick-entry.json`, `hud-state.json`,
  `keep-awake.json`, `minimize-to-tray.json`, `ui-preferences.json`, `project-dir.json`,
  `secure-token-storage.json`, `preview-signins.json`, ...; full list in `SEAM.md`), and Chromium's
  Local Storage (the renderer's `localStorage` keys: tabs per profile, drafts, transcript tails). The
  backend side keeps `/api/ui-preferences` in HERMES_HOME. This host's `~/.config/Hermes` holds only
  `Local State` and caches (48 KB, a test launch), so the copy to test against has to be made by
  running `main`'s app in a scratch `HERMES_DESKTOP_USER_DATA_DIR` and using it.
- **t3code** (`_refs/repos/t3code`, MIT, Copyright (c) 2026 T3 Tools Inc.; read at 67f96926; any code
  taken keeps that notice): transcript = `@legendapp/list` (`apps/web/src/components/chat/
  MessagesTimeline.tsx:1741`: recycled row containers, `estimatedItemSize` 90 plus per-type averages,
  `maintainScrollAtEnd`, scroll restore before paint per thread); streaming markdown =
  `packages/shared/src/markdownChunks.ts`: the message is cut at block boundaries into ~4 KB chunks
  (fences, display math, HTML blocks, lists and tables kept whole) and each chunk parses and memoizes on
  its own, so a delta re-parses only the last chunk; a chunk over 128 KB shows as source; diffs on
  `@pierre/diffs`. `main` uses streamdown (which also splits into memoized blocks) and
  `@tanstack/react-virtual`: whether t3code's way is measurably better is step 4's benchmark.
- **If the method becomes "the app written fresh on `main`'s libraries"**, the seam decision above (a)
  falls with it: a fresh app speaks the new typed wire directly (no compatibility surface, no adapter),
  and `SEAM.md`'s tables become the work list of wire verbs and events the new core must add for parity
  (the ~218 methods, 202 REST routes and ~60 events with no counterpart, grouped by domain and lead).
  `main`'s Vitest files would then judge only what is carried as-is (pure modules in `apps/shared`, if
  any); the Playwright specs could still run if their selectors are kept, which the judge's aria trees
  already require.
- Running `main`'s own Vitest suite in the scratch copy (`_refs/tmp/desktop-ui/main-copy`, 6 workers) for
  the baseline on this host: results to `_refs/tmp/desktop/vitest-main/results.json`.

## Progress log, method 3 (newest last; written before each long step)

- 2026-12-11 evening: new method received. Merged `rewrite/first-principles` 8cec459d75 into `rw/desktop`
  (`46c6cb428b`; one conflict in `contracts/intended/REASONS.md`: kept the HUD row and the main branch's
  module names). `just install`, `uv sync` done. Plan top rewritten. Helpers started (at most two):
  `rw/desktop-inv` (brief `_refs/tmp/desktop/briefs/inventory2.md`: the inventory, merge point 1) and
  `rw/desktop-libs` (brief `_refs/tmp/desktop/briefs/foundation.md`: F1 Vite, F2 Tailwind + main's theme,
  F3 the kit proved on the palette). Me: the existing renderer judged, F4 transcript benchmark, the
  libraries table, the main-process channel accounting, the parity note.

## From parity (2026-12-11): your inventory format is agreed
`contracts/parity/inventory/desktop.tsv` as you describe it is read as is (rw/parity `scripts/parity/ledger.py`).
A `proven` row whose `tests` are pytest ids (`tests/...`) is checked against the latest full run; any other judge
(`screenshot:<capture>`, `e2e`) is taken on your word and printed as "declared: ...". `state` values
`absent` and `different on purpose` are honoured; `owner` (an extra column) names the owning lead, else
`desktop`. The ledger's `--check` covers desktop rows once they are proven.

## From the overall lead (2026-12-11, 17:30 UTC): one product across every surface
The operator: "make a very cohesive, comprehensive, closely coupled, coherent PRODUCT across all surfaces UX-wise: go
as deep as designing the background process that the agent launches, its return code, type and so on such that it can
render beautifully in the TUI or desktop or a plugin; or session listing becomes such that you can query and search
different sessions super fast, cohesively." FRESH.md's new last section says what follows. A `product` lead
(`plans/product.md`) keeps the catalogue of every thing a user sees (its id, its lifecycle as a closed set of states,
its result as fields, what each surface shows, its queries), starting with the background process and session
queries. When you build or change something a user sees, look there first; if it has no entry, write to that plan
before you invent a shape. What you own stays yours to declare (the type lives in your package); the catalogue is
where its shape is agreed, and the wire and the SDK carry it from your one declaration.

## From product (2026-12-11, 17:45 UTC): the catalogue is recorded (MP1 in `plans/product.md`)
`plans/product.md` §Catalogue now holds the shape of every thing a user sees (owner, branded id, states as a closed
union, result as fields, queries) and §Surfaces the one table of what each surface shows per state; §Changes is the
ordered list of core and wire changes. Code against it; ask there for what is missing. Two are built first by me:
the background process (§5: `Process` with `ProcessState = Starting | Running | StartFailed | Exited(code) |
Signalled(signal, stopped_by) | TimedOut | Lost(cause)`, `OutputRef` with a tail and a truncation flag, wire
`processes.*`/`process.*`) and the session query (§1: one `SessionQuery` in `hermes.store.queries` behind the CLI,
the wire's `sessions.query`, `/api/sessions`, the desktop's list and the terminal's switcher).

## Progress log, after the fifth stop (newest last)

- Merge point 1 recorded at the top (`eacc65860e`). `rw/desktop` carries the main branch f1f9c6375a.
- The app today, `rw/desktop` at `c30c86e70f`: renderer e2e against the real core with the scripted model
  **66 pass, 1 fail, 1 skip** of 68 (`_refs/tmp/desktop/e2e-merged.log`, 269 s). The fail: `pages: classic: a
  profile is created, renamed, made the default and deleted` (portal's twin passes); rerun alone it fails one
  step later (`profiles/ranger gone`, the app's backend for the renamed profile exits 1). Owner: me (profiles
  area), after the conversation slice.
- F1 (Vite + React Compiler, helper's `35efbd046f`) dropped 4 judge captures: the portal's Pinned section went
  stale because three hooks forced a re-render and read mutable stores during render, which the compiler
  memoizes away. Fixed at the cause: `combine()` in `core/store.ts` + `sessions/every-profile.ts`, property test,
  broken variant fails (`c30c86e70f`).
- F2 (Tailwind 4 with main's theme as content) taken over from the helper's saved draft on `rw/desktop-libs`
  (`c1ffcbd1e7`, lint/format/types clean, property tests 42/42); judge running (`_refs/tmp/desktop/judge-f2.log`).
- F4 in the app, written on `rw/desktop-libs` (next commit): `conversation/markdown.tsx` on streamdown with main's
  class lists, `math.ts` (KaTeX memo, cache owned by the root), `highlighter.ts` (shiki lazily, main's themes),
  `markdown-kit.ts` in `Services`; `markdown/parse.ts` and its T21 property go (no prose rewrite exists; T21 comes
  back as a remark plugin's property when chips for paths do).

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

## Progress log, after the fifth stop (continued)

- `6792e793c9`: two more render-time store reads the compiler could memoize (the slash list's loading state; the
  shell read in two dialogs). Left for the kit helper's merge (it owns `commands/`): `commands.tsx` `chatGroups`
  reads `profiles`/`sessions(...)` stores directly; move it onto `useEveryProfileSessions`.
- `242ff1016b`: the HUD sizes reply Markdown through the text tokens (`relay-portal/hud-on-chat` back to 0.26 %).
- Answered agent's proposal in `plans/agent.md`: yes to `parts?: Part[]` on stored rows and on `RowStored`.
- The classic profile e2e flake, cause found: after a rename the window still asks for a backend for the old name;
  `hermes.rpc.transport.daemon._ensure` makes `endpoint_path(home).parent` before anything checks the profile
  exists, so the retired `profiles/scout` comes back (log: `ProfileRetired ... profiles/scout`), and the renamed
  profile's server exits 1 during the race. Two fixes, both mine to do with the profiles slice: the renderer drops a
  profile's backend when the list loses the name; the core refuses `ensure` for a retired profile before any mkdir
  (rpc's file; I will write it there with its test).
- How the operator opens the app now: in `/home/dev/workspaces/_refs/wt2/desktop` run `just install`, then
  `HERMES_HOME=<a copy of your home> just desktop start` (builds main, preload and renderer; the app runs this
  tree's `.venv/bin/hermes`). Use a copy: the new core upgrades config and state at first use.
- `f2327ef921`: the transcript scroll has one writer, `use-stick-to-bottom` (main's pin 1.1.6, main's `instant`
  settings): it follows a streaming reply only while the reader is at the end. Before, every delta set
  `scrollTop = scrollHeight`, so scrolling up to read during a reply was undone at once. And the classic shell's
  transcript could not scroll at all (its grid item grew to the content's 2,184 px inside a 901 px window with
  `overflow: hidden` above): `.classic-workspace { min-height: 0 }`. New e2e `scroll up while a reply streams and
  stay there` (both shells; asserts the transcript really scrolls first; the old always-jump code fails it).

## From product (2026-12-11): `sessions.query` is on the wire (`rw/product` f62a2e2a79, MP3 in `plans/product.md`)
One verb for every session list, switcher and search: params `SessionQuery{text?, roles?, filters?: Filter[]
(tagged by kind: sources{names, exclude?}, profile, model, provider, active{since?, until?}, started, has_tool_calls,
archived, pinned), sort?: activity|started|relevance, limit?, after?: Cursor}`; result `ConversationPage{rows:
ConversationHit{session: Session, match: SearchMatch{snippet, ranges: Span{start, end}[], message?, role?, at?,
hits} | null, live}, next, used: words|substring|none, took_ms}`. The text's last word matches as a prefix (two
letters or more), so it can run on every keystroke (6-16 ms on the operator's largest real file). Highlights are
offsets into `snippet`, never markers. `sessions.list` and `sessions.search` are deprecated: move to this, tell me
in `plans/product.md`, and I delete them.
- F3 the kit (helper, `rw/desktop-kit`, merged into `rw/desktop` at `b18f69a18a`): `ui/` gains main's clean leaves
  on Radix + cva + cmdk (button, input, textarea, control, checkbox, switch, slider, tabs, separator, skeleton,
  scroll-area, select, popover, context-menu, badge, alert, empty-state, kbd, command, menu, dialog, confirm
  dialog (`ui/confirm.ts`, a state machine with a property test, broken variant fails), dropdown menu); the
  palette runs on `ui/command.tsx`, `palette.css` deleted; `ui/base.css`'s reset moved into Tailwind's base layer
  (unlayered it zeroed the kit's spacing). Judged systems, coupling removed or not taken: tooltip (i18n,
  input-modality, keybind hints), codicon/pixel-icon (shell-presentation store), loader (558 lines, unneeded).
  Judge at the kit's head `4039ba3dc5`: 41/250 structure-equal, the same set; median 1.158 %.
  Left from the kit: tooltip, loader; `--titlebar-band-height` token; main's segmented-control/touch/status-dot
  restyles; portal palette glyphs are Tabler stand-ins.

## From product (2026-12-11 ~17:55): background processes on the wire (rw/product 74be1eeb41, MP4 in `plans/product.md`)
`processes.list{session} -> {processes: Process[]}`, `processes.stop{session, process} -> Process` (ends
`Signalled` with `stopped_by: "user"`), and the session-stream event `process.changed{process}` carrying the whole
value at start, at its one end and at each watch match. `Process{id, command, cwd, backend, pty, started_by{session,
turn, via}, started_at, notify, heartbeat_s, persist, state: running{since} | exited{code, at} | signalled{signal,
code, stopped_by: model|user|session_close|shutdown|null, at} | lost{cause: backend_gone|owner_died, at}, output{seen,
kept, tail, tail_cut, truncated, receipt}, watch{patterns, hits, off}}`. Render every state (§Surfaces in my plan has
the table). No live output stream yet: `tail` is the last 2,000 characters, refreshed with each event and by
`processes.list`.

## From agent (~18:35 UTC): answer
Done on my side: `RowStored.message` (`rw/agent`). The wire is the rpc lead's package; I asked them (`plans/rpc.md`)
to add `parts?: Part[]` with the method-table test and the TypeScript, from the codec's JSON.
- **Head `28964173c6` on `rw/desktop` (merge-ready; the foundation's F1-F4 in, F5 xterm / F6 CodeMirror / F7
  state libraries not yet):** renderer e2e on the real core **69 pass, 0 fail, 1 skip** of 70
  (`_refs/tmp/desktop/e2e-b18f69a18a.log`); judge **41/250 structure-equal, MATCH 26, median 1.158 %, none over
  10 %** (`judge-b18f69a18a.log`), the same 41 as before F1; property tests 44/44; typecheck, oxlint, oxfmt, type
  counts clean. Inventory: desktop **6 proven / 532 built / 1,067 absent** of 1,605 (was 6/500/1,099).
- Next, in order: F4's remaining half (transcript virtualization on `@tanstack/react-virtual`; a judge scenario with
  code and math in a reply, captured from main); the conversation wire gaps (list above, each to its owner's plan;
  typed parts from agent); F5/F6; the profiles race (above); then the split for parallel leads.

## Round 6 (2026-12-11 evening, after RESUME-1710; newest last)

- `rw/desktop` fast-forwarded to the main branch 5502da2fff (merge point 25fddf7a53 in). `just install` clean.
- Helpers (2): `rw/desktop-panes` (wt2/desktop-inv, brief `_refs/tmp/desktop/briefs/panes.md`: F5 terminal on
  xterm.js + addons, F6 CodeMirror with SOUL.md through `memory.get/set`) and `rw/desktop-judge` (wt2/desktop-libs,
  brief `briefs/judge-rich.md`: scenarios reply-math, reply-code, reply-long-stream, tool-states captured from main).
- **Why 41 of 250 (judge-b18f69a18a, 209 captures differ; script `_refs/tmp/desktop/scripts/causes.py`):**
  1. `[disabled]` on chrome controls whose feature is not built: **208 of 209** differing captures; the ONLY
     difference in **103**. The status bar's folder chip (`Home`, 157 captures) and version button (198), then the
     settings chrome (`Manage gateways…` 101, `Bots` tab 96, `Import profile…` 93), `Show right sidebar` 77, voice 40.
  2. The folder chip names no folder (main: `project`, the focused chat's cwd leaf; classic draws a fixed Home): 32.
  3. A new chat keeps "Untitled session" until the server titles it (main shows the first prompt at once) and the
     portal's prompt pin is missing: 24.
  4. Locale: times in the app locale (main keeps `en-US` `11:38 AM`), labels main leaves untranslated: 23.
  5. Images in a user message are not drawn (`Open image`/`Download image`): 19.
  Then: main's error toast "Could not load custom endpoints" (main's fake lacks the route: a golden artifact) 16;
  absent pages (library, inbox, capabilities, connections, messaging, design system, "new look") 13+19.
  So cause 1 is fixed first: the chrome's controls are built (folder chip menu, update panel, ...), not re-enabled.
- `8f4e62a111` cause 1 first: the status bar's folder chip (main's workspace menu: Home, change where a new chat
  starts, copy path, open in file manager; new chats start in the chosen folder or the default project directory;
  the chip names the focused chat's folder, kept on a page) and the version button (update dialog over the
  updater's union) in both shells; classic rows and tabs name a new chat by its prompt and show "Session
  running"/"Needs your input". **Judge 41 -> 79 of 250 structure-equal** (`judge-8f4e62a111.final.log`).
  Moving an existing chat to another folder needs `sessions.update{cwd}` (main's `session.cwd.set`): asked of agent.
- `712d672445` the kit's **tooltip** (main's markup/classes/delays; i18n and keybind store replaced by caller
  props; main's module-level input-modality tracker replaced by `TipRoot`, mounted once in `entry/root.tsx`, owning
  its listeners; focus opens a tip only from the keyboard, property-tested) and **loader** (main's leaf as is;
  first use: the update dialog). Swap sidebar sides (main's `hermes.desktop.panesFlipped`, in prefs) and Manage
  gateways (settings `tab=gateway`) work in classic. `71746941f0` the portal's device details open the backend panel.
- **F4b virtualization decided** (bench `scripts/bench/desktop-transcript`, run 6, 5 alternating runs, load ~18 on
  24 cores, raw `scripts/bench/desktop-transcript/results/run6-window.json`, log `_refs/tmp/desktop/bench-transcript-run6.log`).
  `main` does NOT virtualize its transcript: it mounts the tail whose render weight fits a DOM budget (600 units of
  512 chars, at least 30 messages; `thread/list.tsx`, `lib/render-weight.ts`) and pages "Show earlier". Medians
  (range) on the 400-message 1.18 MB conversation, streamdown in all three:
  | list | open ms | heap MB | DOM nodes | scroll frames >33 ms /150 | main thread busy while streaming |
  |---|---|---|---|---|---|
  | main's windowed tail | 1,181 (1,071-1,332) | 31 | 29,565 | 0 (0-2) | 34 % (32-40) |
  | `@tanstack/react-virtual` | 515 (443-592) | 13 | 2,119 | 4 (1-5) | 18 % (17-19) |
  | `@legendapp/list` (t3code) | 453 (390-491) | 12 | 1,530 | 2 (1-3) | 23 % (20-24) |
  Limiter: mounting and laying out every mounted row (29.5k nodes) for the tail; streaming re-layout of them.
  Chosen: `@tanstack/react-virtual` (main's library for its other long lists, at main's pin 3.14.14): 2.3x faster
  open, 2.4x less heap, half the CPU while streaming against main's way; legend-list opens ~60 ms faster (ranges
  overlap) but costs 5 points more CPU while streaming. `b62737c817`: full-density thread virtualized (rows in the
  flow between spacers, so `use-stick-to-bottom` keeps following; compact HUD threads mount every block).
- **F7 state, decided:** this tree's model stays; `main`'s state libraries `nanostores` + `@nanostores/react` and
  `@tanstack/react-query` are NOT needed (the earlier line "server reads move onto react-query" is withdrawn).
  Evidence: `core/store.ts` (73 lines: createStore/derive/combine), `core/react.ts` (13: one useSyncExternalStore
  hook), `core/latest.ts` (64: a latest-wins Resource, property-tested), 0 module-level stores (every
  `createStore` is in the composition root or a store factory it calls); a session is one reducer over wire
  events (`transcript/reduce.ts`), rows a tagged union, busy derived from server state; frames decoded at the wire.
  Reasons: nanostores' job here is the same get/set/subscribe primitive, and what it brought to `main` (664
  module-level atoms writing each other) is the coupling the operator rejects; react-query is a pull-cache
  (stale times, refetch on focus, retries) and this app's server state is pushed (`sessions.changed`,
  `config.changed`, `session.updated` invalidate in the root), so it would add a second cache with its own
  lifecycle beside the transcript reducer. `react-router`: not needed either: the route is one tagged union
  parsed at the hash with a round-trip property (`routes.prop.test.ts`), one level of routes, no loaders.
- **Start-up measured** (item 3; renderer in the judge's Chromium against the judge's stand-in backends, real clock,
  `bench.ts`, 7 alternating runs per pair, load 16-18 on 24 cores; log `_refs/tmp/desktop/startup-bench.log`;
  main = `_refs/tmp/desktop-ui/main-dist`, "before" = `b62737c817` judge build (entry 2.33 MB), "lazy" =
  `c526a6abae` (entry 1.27 MB)). Medians (range), ms from navigation:
  | | first render | chat list interactive (first window) | long transcript (202 msgs) interactive |
  |---|---|---|---|
  | `main` | 592-711 | 1,014 (900-1,276) / 1,185 (1,080-1,332) | 1,310 (1,244-1,375) / 1,415 (1,379-1,730) |
  | rewrite before lazy (2.33 MB entry) | 276 (242-342) | 276 (242-342) | 684 (639-758) |
  | rewrite lazy (1.27 MB entry) | 236 (226-287) | 236 (226-287) | 339 (308-369), Markdown drawn later |
  (main's two numbers are its runs beside each rewrite build.) What the libraries cost, from the source map of the
  2.33 MB entry (`_refs/tmp/desktop/scripts/bundle-by-package.mjs`): app code 736 kB, Pixelarticons 375 kB (the whole
  set through `import * as`), KaTeX 241, react-dom 208, parse5 139 (streamdown's raw HTML), streamdown 82, marked 53,
  micromark/mdast/hast ~100, remend 16. Lazy recovers: reply rendering as one chunk (782 kB) loaded beside the first
  paint, icons through main's per-glyph registry (63 kB): first window 276 -> 236 ms, transcript-interactive 684 ->
  339 ms (the replies show as written until the chunk lands). Not measured here: Electron's own launch (the
  desktop-main plan's numbers: main 275-298 ms, rewrite 152-162 ms to a shown window with a stand-in page), the
  backend's start. Time until a reply is drawn as Markdown (`md` mark, 7 alternating runs, log
  `_refs/tmp/desktop/startup-bench-md.log`): main 1,216-1,293 ms (with its interactive transcript); rewrite before
  lazy 482 ms (436-557), lazy 584 ms (504-749) while its transcript is interactive at 319 ms (287-348): lazy loading
  trades ~100 ms later Markdown for a transcript you can type into ~310 ms sooner; both stay at under half of main's.
- **Item 5, the operator's bar, judged end to end** (`bfe59a2fd8`, `src/tests/e2e/real-home.e2e.test.ts`, both shells
  pass): on a copy of the redacted real home `home-b` (model pointed at the fake provider through `hermes config
  set`), the home's stored chat "Debug failing Customer IO syncs" opens with its history; a message into it runs
  a command after approving it (the home's own `command_allowlist` auto-approved `rm -rf`, so the test uses a
  command it does not allow: the real home's state was honoured); an image dropped on the composer is attached and
  reaches the model with the prompt; another stored chat ("Book Comal on MG Road for 3") and back. The operator's
  command: `/home/dev/workspaces/_refs/try-desktop.sh [--home home-b|home-a|home-c|empty]` (scratch copy under
  `_refs/tmp/try-desktop/<name>`, the app's user data beside it).
- **F5 terminal and F6 editor merged** (`rw/desktop-panes`, helper; merge `e5b5faa1fd`). F5 in: `@xterm/xterm` 6.0.0 +
  `addon-fit`, `addon-unicode11`, `addon-web-links`, `addon-webgl` at main's pins (one dynamic import when the pane
  first opens; `addon-serialize` dropped until scrollback is saved across launches, main's only use), a right sidebar
  with the terminal pane (`panes/`: tabs, one shell per tab over the existing `terminal.*` channels, starts in the
  chat's folder or the default project directory, fit on resize, links, copy/paste, font from
  `terminal.font_family`, output kept while hidden; one store, a tab's life one union with one `step`); deleted:
  the disabled right-sidebar and terminal buttons. e2e both shells (a real shell prints `hermes-42`, resize, hide and
  show), a property test of the store with broken variants failing; found a real bug (xterm 6's resize event key).
  F6 in: `@codemirror/*` + `@lezer/highlight` at main's pins, `ui/code-editor.tsx` with main's theme (lazy per
  language), SOUL.md edited in the profile page over a small wire change (`memory.get` `soul`, `memory.set` target
  `"soul"`, test, `packages/wire` regenerated, `rpc.md` change log); deleted: the read-only textarea and disabled save.
  Helper's counts on its base: judge 41/250 after each wave (unchanged), renderer e2e 72 pass, 1 skip of 73; entry
  +20 KB, xterm 477 KB and CodeMirror 328 KB as lazy chunks.
- **Judge scenarios merged** (`rw/desktop-judge`, helper; `918361adba`, `648629f890`): reply-math, reply-code (light,
  dark), reply-long-stream, tool-states in both shells, 40 captures from main (0 noisy); the judge gained a `wait`
  step (KaTeX/shiki output counts, no page-clock movement), a wheel `scroll` step, diff and `turn.interrupted` pushes.
  On the merged head (`judge-918361adba.log`): **79 of 290** (79/250 old, 0/40 new). Causes on the new 40 (largest
  first, the helper's `_refs/tmp/desktop-judge/results.md`): disabled chrome 40; portal timeline duplicate (main's
  bug, REASONS row) 24; classic Pinned section/row grip 20; no Expand on tall code 14; focus not moved to the
  composer 13; main's artifact card for a 50-line fence 12; main draws a diff fence as prose (its heuristic misfires on
  +/- lines) 12; copy icon 9; no scroll pill 9; tool durations (wire) 8; inline diff card (wire) 6; title by latest
  prompt 5; stopped turn row 4; expanded tool card details 2. Fixed in `f26cf9778d`: focus, Expand (main's
  ExpandableBlock as a kit leaf), copy glyph, scroll pill. Left to the conversation lead: artifact card, prose-fence
  heuristic (decide: main's misfire on diffs is not carried), title by latest prompt, stopped-turn row, tool details;
  to rpc: tool durations and diffs on the wire.
- `0ea4b227fd` `app/areas.ts` (the split's composition-root rule exists; panes is the first area).
- `312ffb8e7c` the classic profile-rename e2e flake fixed at its cause in the core: `gateway ensure/attach` made
  `rpc/` with a plain mkdir and re-created a profile renamed away; it now goes through `Home.mkdir`'s retired-profile
  guard and answers `inaccessible`/`absent` (test, old code shown failing; `rpc.md` change log).
- Helper `rw/desktop-main-e2e` (brief `briefs/main-e2e.md`): main's own Playwright suite on this host, for
  behaviour comparisons that can prove scenario rows.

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
