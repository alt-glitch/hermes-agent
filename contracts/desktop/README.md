# Desktop UI judge

Golden files of what `main`'s desktop renderer shows, screen by screen, and a tool that compares
another renderer against them. The bar it serves: a user sees the same app, screen for screen and
interaction for interaction.

- Tool: `scripts/contracts/desktop/` (TypeScript, run with `bun`; its own `package.json` and `bun.lock`).
- Scenarios: `contracts/desktop/scenarios/*.json`, shared seeds in `contracts/desktop/seeds/`.
- Golden files: `contracts/desktop/golden/<scenario>/<capture>.{png,aria.yml,page.json}`.
- Index of every capture: `contracts/desktop/index.json`.
- What `main`'s renderer asked of the fake backend and bridge: `contracts/desktop/main-wire.json`.

Golden files are written only by `capture`, never by hand.

## Run it

```sh
cd scripts/contracts/desktop && bun install --frozen-lockfile && cd -   # once

# Golden files from main's renderer build (refuses to overwrite without --force)
bun scripts/contracts/desktop/judge.ts capture --target main --dist <main-dist> [--only <scenario>[/<capture>]] [--force]

# Compare a renderer against the golden files
bun scripts/contracts/desktop/judge.ts compare --target new  --dist <new-dist>  [--only ...] [--out <dir>]
bun scripts/contracts/desktop/judge.ts compare --target main --dist <main-dist> [--only ...]   # self-check

# Run scenarios and write every capture and the run's log, without comparing (for writing scenarios)
bun scripts/contracts/desktop/judge.ts shoot --target main|new --dist <dist> [--only ...] [--out <dir>]

# Re-record the backdrop (main's product catalogs) from main's backend on an empty home
bun scripts/contracts/desktop/judge.ts record [--home <empty dir>]
```

`<main-dist>` is `main`'s production renderer build: in a copy of `main`'s `apps/desktop` with its
dependencies installed, `node node_modules/vite/bin/vite.js build --outDir <dir>`.

Environment: `JUDGE_CHROMIUM` (default: Playwright's chromium headless shell 1248 under
`~/.cache/ms-playwright`), `JUDGE_MAIN_PYTHON` and `JUDGE_MAIN_RUNNER` for `record` (main's venv
python and the script that runs a command in main's environment).

`compare` prints one line per capture, `structure: equal|differs, pixels: <percent>%`, writes
`<capture>.actual.png`, `<capture>.diff.png`, `<capture>.structure.diff` into `--out` (default
`scripts/contracts/desktop/out/`) for each capture that does not match, and ends with
`MATCH: <n> of <N> (<k> noisy)`.

## Inspect: where and by how much a screen differs

```sh
# Layout of each selected capture, from the same run compare makes
bun scripts/contracts/desktop/judge.ts inspect --target main|new --dist <dist> [--only <scenario>[/<capture>]] [--out <dir>]
# Compare two layouts, or every capture two layout directories share
bun scripts/contracts/desktop/judge.ts inspect --diff <a.layout.json|dir> <b.layout.json|dir> [--out <dir>]
```

`inspect` runs the scenario with `compare`'s runner (same determinism; with `--only s/c` it stops
after that capture) and, right after the capture's screenshot, reads the page without writing to it.
It writes `<out>/<scenario>/<capture>.layout.json` (default `--out`:
`scripts/contracts/desktop/out/layout-<target>/`; it refuses `contracts/desktop/golden`) and prints
`<scenario>/<capture>: <n> elements, <size>, pixels vs golden: <percent>%` (0.000% for `main` shows
the run reproduced the golden screen). A layout holds:

- `rootVars`: every custom property a stylesheet declares, resolved on `:root`; `themeContainers`:
  elements that `[data-*]` rules restyle, with the variables that differ from `:root`;
- `fonts`: each `@font-face` in `document.fonts` with its status (`loaded`, `unloaded`);
- `elements`, one per line in document order: every element with a non-zero border box, not
  `visibility: hidden`, inside the viewport or a scroll container: `path` (tag and nth-of-type
  chain from `html`), `role` and `name` (Chromium's accessibility tree; layout roles omitted),
  `text` (own text nodes, or an input's value or placeholder, at most 80 chars), `box` `[x, y, w,
  h]` (CSS px, 0.01), `style` (the pixel-deciding computed styles in `STYLE_PROPS` of `layout.ts`;
  a property at its `STYLE_DEFAULTS` value is omitted), `before`/`after` (pseudo-elements with
  content or paint, plus their size and placement), `scroll` (`[left, top, width, height]` of a
  scrollable container).

`inspect --diff` matches elements by role and accessible name, then by own text, then by path (each
in document order), and reports per matched pair only what differs (box deltas in px with both
boxes, style values on both sides, role/name/text/scroll), then the elements only in `a` and only
in `b`, and the variables and fonts that differ. It prints one summary line per capture (and the
full report when there is one), ends with `LAYOUT EQUAL: <n> of <N>`, and writes `layout-diff.txt`
and `layout-diff.json` into `--out` (default `scripts/contracts/desktop/out/layout-diff/`).

`main`'s layouts for every capture are derived data, not committed; regenerate them with
`inspect --target main --dist <main-dist> --out <dir>`.

## What a capture is

Each `capture` step stores three files:

- `<capture>.png`: a 1280x800 screenshot.
- `<capture>.aria.yml`: Playwright's `ariaSnapshot()` of `<body>`: roles, accessible names, states
  and nesting. This compares renderers by what the page means, not by its markup.
- `<capture>.page.json`: what the aria snapshot leaves out but a user meets: the document language
  and writing direction (Arabic lays the whole app out right to left; aria has no word for it), the
  window title, and the focused element (where typing goes).

A capture **matches** when both structure files are byte-equal and the share of differing pixels
(pixelmatch, threshold 0.1) is at most `PIXEL_TOLERANCE_PERCENT` in `judge.ts`.

## Tolerance

The tolerance is 0.0 %. Two captures of `main` on the same machine are pixel-identical for every
capture not marked noisy (see "Noise"), so any pixel difference is a real difference; pixelmatch's
0.1 color threshold already absorbs anti-aliasing. A renderer that must differ on purpose records the
reason in `contracts/intended/`, not by raising the tolerance.

## Determinism

Every run, for every target:

- viewport 1280x800, deviceScaleFactor 1, locale `en-US`, timezone UTC, `colorScheme` from the
  scenario theme (light everywhere today), `reducedMotion: 'reduce'`;
- the page clock is installed and paused at 2026-12-01T12:00:00Z (`CLOCK_START` in `scenario.ts`).
  It moves only in 100 ms steps: 40 steps after a page load, 15 after each user action, 3 after a
  backend push, and `advance` steps for more. Between steps the runner waits for the target's
  in-flight requests and 40 ms of real time, so network and socket answers land, but the amount of
  page time is fixed;
- `Math.random` is seeded (mulberry32), per page load;
- a stylesheet sets every animation and transition to 0 s and hides the caret; screenshots are taken
  with Playwright's `animations: 'disabled'` and `caret: 'hide'`;
- Chromium runs with `--font-render-hinting=none --disable-lcd-text --force-color-profile=srgb
  --hide-scrollbars`;
- every request to any origin other than the judge's own server is aborted (and logged): connector
  logos from `logos.composio.dev`, Google Fonts, the plugin catalog on GitHub Pages. They show
  their fallback.

## Noise

`capture` runs every scenario twice and compares the two runs. A capture whose runs differ is marked
`noisy` in `index.json` with the measured difference. `compare` still reports noisy captures; read
their result with that in mind.

Measured on the capture that wrote these golden files: 0 of 177 captures differ between the two
runs, in pixels or structure (the first full capture before it, without the page files, also had 0
of 175). The measures under "Determinism" were in place from the first capture, so no capture had to
be flagged; one was added for the same reason: the fake's `gateway.ready` turns the heartbeat off,
because its pings would run on the stepped page clock.

## Scenarios

A scenario is renderer-neutral domain data (types and vocabulary: `scripts/contracts/desktop/scenario.ts`):

- `seed`: the user's data: profiles, providers and models, the current model, sessions with
  messages made of parts (text, reasoning, tool call and result, image), config values, files,
  skills, cron jobs, MCP servers, ids for new sessions. A list the seed omits is empty. `seed` may
  name a file in `seeds/`; `seedPatch` overrides its top-level fields.
- `settings`: shell (`portal` or `classic`), locale, theme, window kind, first run.
- `steps`: `navigate` (route path), `reload`, `click`/`hover`/`type`/`press` (targets by ARIA role and
  accessible name, or by visible text; never CSS or test ids), `push` (backend events: turn started,
  text delta with turn, segment and offset, reasoning delta, tool started/progress/completed,
  approval requested/resolved, clarify requested, turn completed, session title, sessions changed),
  `advance` (page clock), `capture`.

## Coverage

38 scenarios, 177 captures, every one in both shells (`portal`, the default redesign, and
`classic`, chosen through the persisted key `hermes.desktop.agentShell.v1`). `index.json` lists each
capture with its route, shell, locale, theme, window kind, viewport, noise flag and a one-line
description.

| Scenarios | What they capture |
|---|---|
| `routes-*` | every route in `APP_ROUTES` with nothing open: chat, settings, command center, session import, connections, capabilities, messaging, webhooks, artifacts/library, cron/routines, inbox, profiles, agents, starmap, design system |
| `settings-*` | settings home and all 23 tabs (`config:model` … `config:advanced`, providers, gateway, web access, keybinds, keys, vault, notifications, billing, usage, system, sessions, backup, plugins, about) |
| `dialogs-*` | command palette, model menu, effort menu, profile/agent picker, session row menu, agent row menu (portal), notifications, new chat, a hovered session row |
| `window-<kind>-*` | the `?win=` window kinds: `secondary` (session pop-out), `hud`, `quick` (Quick Entry), `wake`, `browser`, `overlay` (pet; empty without a pet) |
| `flow-send-*` | (a) type and send a prompt; the reply streams reasoning, a tool call and its result, then text; the title arrives |
| `flow-approval-*` | (b) a command needs approval: card shown, Run clicked, result and reply shown |
| `flow-settings-*` | (c) switch a setting off in Settings › Chat, reload, still off |
| `flow-switch-session-*` | (d) open one chat from the sidebar, then another |
| `flow-shell-*` | (e) switch shell in Settings › Appearance, chat route in the other shell, reload |
| `flow-locale-*` | (f) switch the language to French in Settings › Appearance; settings, chat route and a chat in French |
| `locale-ar-*`, `locale-ja-*` | chat route, a chat, settings home, appearance and the command palette in Arabic (right to left) and Japanese |
| `first-run-*` | first launch: the discovery splash a new user sees |
| `no-provider-*` | first launch with no model provider configured |

Everything else a user sees in `main` and these scenarios do not reach is listed in "What the judge
does not cover" below.

## The `main` target

`main`'s renderer is the Electron renderer bundle (`index.html`), not the `webapp` surface, run in
headless Chromium:

- **Bridge.** An init script defines `window.hermesDesktop` before any page script
  (`main/bridge.ts`): connection descriptors, `api()` (REST, forwarded to the judge server),
  preferences, files, window controls, HUD, Quick Entry, wake indicator, and the rest of the
  members boot and the flows call. It is wrapped in a Proxy that reports every member read; a member
  the fake does not define stays `undefined`, the way an older preload lacks it. The list of members
  provided and absent is in `main-wire.json`.
- **Backend.** `main/backend.ts` answers REST (`hermesDesktop.api`) and the gateway WebSocket
  (`/api/ws`, JSON-RPC 2.0) from the scenario, and turns the scenario's neutral pushes into `main`'s
  events and server requests (`approval`, `clarify`). Unanswered REST paths get 404 and unanswered
  methods -32601, what an older backend answers; both are logged. `main-wire.json` lists every REST
  path and method `main`'s renderer called in the captured scenarios, answered or not, with the
  scenarios that called it.
- **Backdrop.** Product catalogs a scenario has no word for (config schema and defaults, toolset
  catalog, slash command catalog, languages, provider and connector catalogs, plugin list, messaging
  platforms, cron blueprints, the default SOUL) come from `main/backdrop.json`, recorded by
  `judge.ts record` from `main`'s own backend (`hermes_cli.web_server`, in-process) on an empty
  home, with machine paths, host name, sizes and timestamps replaced by fixed values
  (`main/record.py`; the request list is `main/requests.json`).
- **Wire.** The bridge hands out a plain gateway URL (no `native_dial`), so the renderer offers no
  subprotocol and negotiates the legacy session wire (`gateway.ready` with `session_authority: false`),
  which `main` still speaks to remote gateways. The local Electron app dials the canonical wire
  (`hermes-gateway-v1`, `session.mutate`, admissions, replay). The screens are the same; the
  canonical-only paths (replay after reconnect, revision fences) are not exercised.

## The `new` target

The tool side of the contract the new renderer implements:

1. The judge serves `<dist>` on `http://127.0.0.1:<port>/` and opens `<dist>/judge.html#<route>`;
   an auxiliary window kind adds `?win=<kind>` before the hash (`quick`, `secondary`, `hud`,
   `wake`, `browser`, `overlay`). Routes change in place by setting `location.hash`; `reload`
   reloads the page.
2. Before any page script: `window.__HERMES_JUDGE__ = { scenario, settings, push: null }`.
   `scenario` is the resolved scenario (seed inlined, `seedPatch` applied; types in `scenario.ts`),
   `settings` is `scenario.settings`.
3. The renderer answers every read from `scenario.seed` and sets `__HERMES_JUDGE__.push` to a
   function once it can take backend events. It keeps the state the user's actions change (sessions
   created and sent to, settings saved) for the rest of the run. A `reload` step installs
   `__HERMES_JUDGE__` afresh with the original scenario, so state that must survive a reload (a
   saved setting, the chosen shell or language) must be kept by the renderer itself: browser storage
   (`localStorage`, `sessionStorage`, IndexedDB) starts empty for every scenario and survives
   reloads within it. `main`'s backend keeps such state on the server; the scenarios
   `flow-settings-*` and `flow-shell-*` check it.
4. For each `push` step the judge waits (up to 10 s) until `push` is a function, then calls
   `page.evaluate(ev => window.__HERMES_JUDGE__.push(ev), ev)` and awaits a returned promise.
   `ev.session` is omitted when the push is about the session the user last sent a prompt in.
5. When the user creates a session, its id is the next of `seed.newSessionIds`.
6. The page must make no request outside its own origin; such requests are blocked.
7. The same determinism applies: the page clock is Playwright's, so timers, `Date` and
   `requestAnimationFrame` advance only with the judge's steps.

The path is tested against a stub page (not in this tree) that implements only this contract.

## What the judge does not cover

- **Electron's main process.** Everything behind the preload bridge is faked: backend spawn and
  boot progress, the install/bootstrap and update flows, connection registry and remote/SSH/Cloud
  connections, OS notifications, deep links (`hermes://`), the tray, keep-awake, global shortcuts
  (Quick Entry's hotkey), zoom, spellcheck, find-in-page, the terminal pane's PTY, git operations,
  file watching. The renderer's side of each is captured only in the state the fake answers.
- **Native surfaces.** Native menus (application menu, context menus), file and folder pickers,
  save dialogs, the macOS traffic lights and window frame, window translucency/vibrancy.
- **Multiple windows.** Each scenario is one window. Pop-outs (session windows, the Browser, the
  HUD, Quick Entry, the wake indicator) are captured as their own page with `?win=`; the relay
  between windows (Quick Entry's submit reaching the main window, HUD session sync) is not
  exercised, and their real window size, transparency and placement come from Electron.
- **Pet overlay** (`?win=overlay`): renders nothing without a hatched pet; captured as that empty
  state.
- **The canonical session wire.** See "Wire" above.
- **Hover and motion.** One hover state per shell is captured (`dialogs-*/session-row-hover`).
  Animations and transitions are frozen at their end state, so loading shimmers, spinners and
  enter/exit motion are not compared. Tooltips that need a pointer dwell are only as covered as
  that hover capture.
- **Timing.** The page clock moves in fixed steps; screens that depend on real elapsed time
  (reconnect backoff, 45 s silence probes, 5 min watchdogs, polling intervals beyond a capture's
  settle window) are not reached unless a scenario `advance`s to them.
- **Fonts and platform.** Captures come from Chromium's headless shell on Linux (navigator
  platform `Linux x86_64`, renderer-drawn window controls). Text rendering, emoji and fallback
  fonts differ on macOS and Windows, so golden PNGs are only comparable on the same OS and
  Chromium build; the aria and page files are platform-independent except for platform-dependent
  labels (shortcut glyphs `Ctrl` vs `⌘`).
- **External content.** Connector logos, Google Fonts and the online plugin catalog are blocked;
  their fallbacks are what the golden files show.
- **Dark theme.** Every scenario is light. The theme setting is wired (`settings.theme`) but no
  scenario captures dark.
- **Plugins.** Bundled plugins load as they do in `main`; Bot Mode and kanban screens, runtime
  plugins from `$HERMES_HOME/desktop-plugins`, and plugin routes are not captured.
- **Long lists and paging.** Seeds are small; sidebar paging, transcript history windows and large
  transcripts are not covered.
