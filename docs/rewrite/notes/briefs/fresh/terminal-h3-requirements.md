Read /home/dev/.claude/skills/poteto-mode/worker.md before anything else.

You are a helper of the terminal lead (plan: `/home/dev/workspaces/_refs/notes/plans/terminal.md`; read its
"Decision", section 3 "Terminal requirements table" and section 5 "Design note" first). Hermes is being rewritten;
its one terminal UI is TypeScript on Node in `apps/tui`, drawn by **OpenTUI** (`@opentui/core` 0.9.9; the renderer is
built in `apps/tui/src/main.ts`, with `synchronizedOutput: 'never'` under tmux/Zellij, `debounceDelay: 1`, an app
watchdog for unterminated pastes, colour depth from the palette). An earlier helper (H1, branch `rw/terminal-term`,
worktree `/home/dev/workspaces/_refs/wt2/terminal-term`) wrote the requirements table as tests, but against a probe
built on this tree's hand-written layer (`apps/tui/src/term/`), which the OpenTUI decision retires. Its harness is
good (cores: xterm.js, Ghostty via termctrl, WezTerm mux, kitty under Xvfb; fronts: alone, tmux, Zellij). Its last
commit `0090f6ff69` is an unverified draft saved when its process stopped (Zellij limits as `test.failing`, settled
screen reads).

Rules: `/home/dev/workspaces/_refs/notes/briefs/FRESH.md`, `COMMON.md`, last section of `RESTART.md` (commit every
working unit within minutes, never hold 20 minutes uncommitted; report failed, passed and skipped counts together).
TypeScript: `/home/dev/.claude/skills/typescript-best-practices/SKILL.md` + `references/patterns.md`,
`/home/dev/workspaces/_refs/notes/plans/types-ts.md` (no `as`, exhaustive switches, `just lint` type-aware).
Environment wrapper: run commands as `/home/dev/workspaces/_refs/wt2/terminal-term.sh <cmd>` if it exists, else
copy `/home/dev/workspaces/_refs/wt2/terminal.sh` with the worktree path changed. Scratch:
`/home/dev/workspaces/_refs/tmp/terminal-term/`. At most 6 processes of your own at a time.

Files you alone write: `apps/tui/tests/requirements/**`, `justfile` lines for `tui requirements` only, and, only
where a row fails in the shipped UI, the smallest fix in `apps/tui/src/main.ts`, `apps/tui/src/text/**` or the
module that owns the behaviour (say which in the commit). Do not touch `apps/tui/src/term/**` (it is being deleted).

Do, in order, committing after each:
1. In `wt2/terminal-term`: run the draft's tests once (keep the log in scratch), then `git merge rw/terminal`
   (at `eb1d7c8809`: main merged and the layout conversion crossed). Resolve conflicts by taking `rw/terminal`'s
   side for everything outside `apps/tui/tests/requirements/`; drop H1's `term/` fixes (commit `f6cb5d8815`'s
   changes under `src/term/` and the parts of `src/text/sanitize.ts` that `rw/terminal` rewrote as a scanner).
   Then `just install` (caches as in `mkwt.sh`).
2. Point the rows at the shipped UI. The rows must exercise the code the shipped UI runs: the same renderer
   construction, key and paste handling and sanitizing. Prefer the built bundle `apps/tui/dist/hermes-terminal.js`
   driven black-box (the draft read off the composer row; a backend is not needed for key rows if the UI draws its
   composer before `hello`: check); if a row needs something only a probe can show (the draft's code points),
   write a probe that imports the app's own construction function rather than re-creating it, and say why. No test
   hooks in product code unless there is no other way, and then one env var, documented.
3. Every row of section 3 marked "yes" runs in xterm.js and Ghostty, alone and under tmux, and in the other cores
   the harness found. Rows the UI fails: fix the smallest thing, and show each fix's test failing on a broken
   variant (output kept in scratch). Rows a multiplexer breaks before the UI sees a byte stay `test.failing` with
   the reason in one line.
4. `just tui requirements` runs them; `just tui test` stays as fast as it is (requirements not in it unless under
   a minute). Write the emulator x rows table into your report.

Done when: every "yes" row passes (or is a named multiplexer limit) in xterm.js and Ghostty, alone and under tmux,
against the shipped UI; `just typecheck lint fmt-check` and `just tui test` green. Report (under 40 lines) to the
terminal lead: commits, rows passed per core and front, what failed and why, fixes made in product code, lines
added and removed, what you could not do. Merge nothing into your branch except `rw/terminal`.
