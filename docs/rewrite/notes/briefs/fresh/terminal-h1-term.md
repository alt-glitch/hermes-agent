Read /home/dev/.claude/skills/poteto-mode/worker.md before anything else.

You are a helper of the terminal lead (plan: `/home/dev/workspaces/_refs/notes/plans/terminal.md`, read sections 3
"Terminal requirements table", 4 "Bake-off" and 5 "Design note" first). Hermes is being rewritten; its one terminal
UI is TypeScript on Node in `apps/tui`, drawn by this tree's own terminal layer (`apps/tui/src/term`,
`apps/tui/src/text`): the bake-off chose it over OpenTUI, pi-tui, vercel-tui and Textual. Your slice makes that layer
pass the terminal-requirements table, as tests in the repository, in every terminal core this Linux host can run.

Rules: `/home/dev/workspaces/_refs/notes/briefs/FRESH.md`, `COMMON.md` and the last section of `RESTART.md` (commit
every working unit within minutes; report failed, passed and skipped counts together). TypeScript rules:
`/home/dev/.claude/skills/typescript-best-practices/SKILL.md` + `references/patterns.md`,
`/home/dev/workspaces/_refs/notes/plans/types-ts.md` (no `as`, exhaustive switches, `just lint` type-aware).
Worktree: `/home/dev/workspaces/_refs/mkwt.sh terminal-term` (branch `rw/terminal-term`), then `just install` with
`XDG_CACHE_HOME=/home/dev/workspaces/_refs/tmp/cache PNPM_STORE_DIR=/home/dev/workspaces/_refs/tmp/pnpm-store`.
Scratch: `/home/dev/workspaces/_refs/tmp/terminal-term/`. At most 6 processes of your own at a time.

Files you alone write: `apps/tui/src/term/**`, `apps/tui/src/text/**`, `apps/tui/tests/requirements/**`,
`apps/tui/tests/property/{input,wrap}*.test.ts`. Nothing else.

What exists: `_refs/tmp/terminal/scripts/reqtest.py` runs 29 rows black-box against a probe program (the bake-off
slice `_refs/tmp/terminal/bakeoff/dist/own.mjs`, built from `bakeoff/slice/{core,common,own}.ts`) through Ghostty's
core (`termctrl`, binary at `_refs/tmp/terminal/termctrl/node_modules/@kitlangton/terminal-control-linux-x64-gnu/bin/termctrl`,
`XDG_RUNTIME_DIR=_refs/tmp/terminal/termctrl/run`) and a raw pty. This tree's layer fails six rows:
K04 (an unterminated bracketed paste swallows later keys forever), K07 (CSI-u Shift+r types `r`), K10 (a split SGR
mouse report is typed), O04 (24-bit colour on Apple Terminal, `TERM_PROGRAM=Apple_Terminal` without `COLORTERM`),
O08 (`NO_COLOR` ignored), O09 (SIGTERM leaves the terminal in raw mode / alternate screen). Results per candidate:
`_refs/tmp/terminal/req/*.json`.

Do, in order, committing after each:
1. A probe program in the repository (`apps/tui/tests/requirements/probe.ts`: the smallest program on `term/` that
   shows a composer line and the rows the table needs, hostile text included) and the table as tests
   (`apps/tui/tests/requirements/*.test.ts`, run by `just tui test`), one test per row of section 3 marked "yes",
   plus O10 and O11 as property tests on the cell diff. Each test runs the probe in a real pty and reads the screen
   through `@xterm/headless` (see `apps/tui/judge/terminal.ts` for the pty + xterm harness already in the tree);
   the same tests also run through `termctrl` when its binary is present (`HERMES_TERMCTRL` env names it) and
   inside `tmux` (installed here) in front of each. Commit with the six rows failing as `test.todo` naming the row.
2. Fix the six rows in `term/` and `text/` (sanitizing untrusted text belongs in `text/`); for each, run the test
   against a deliberately broken variant and keep the failing output under your scratch dir. Colour depth is one
   decision made once at start from the environment (`NO_COLOR`, `COLORTERM`, `TERM`, `TERM_PROGRAM`) and passed in;
   signals restore the terminal and exit 128+n.
3. The emulator matrix: find which terminal cores can run headless here besides xterm.js, Ghostty (termctrl) and
   tmux (installed): zellij (a static release binary under `_refs/`), WezTerm (`wezterm-mux-server` + `wezterm cli
   get-text`), kitty or foot under Xvfb. Install what works under `/home/dev/workspaces/_refs/tmp/terminal-term/`
   (routine; no approval needed), run the requirement tests through each, and write a table: emulator x rows
   passed, plus which cannot run on this host (Apple Terminal, iTerm2, Windows Terminal / ConPTY) and the one
   command a person there runs (`just tui requirements`).

Done when: every "yes" row passes in xterm.js and Ghostty, alone and under tmux; `just check` green; the matrix
written. Report (under 40 lines) to the terminal lead: commits, rows passed per emulator, what failed and why, lines
added, what you could not do. Do not touch any other file; do not merge anything into your branch except
`rewrite/first-principles` if you must.
