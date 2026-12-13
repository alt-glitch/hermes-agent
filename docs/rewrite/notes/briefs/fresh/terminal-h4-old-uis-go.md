Read /home/dev/.claude/skills/poteto-mode/worker.md before anything else.

# Helper H4 of the terminal lead: the old UIs go (item 3 of the terminal lead's round)

You work for the terminal lead (plan `/home/dev/workspaces/_refs/notes/plans/terminal.md`; read its "Merge points"
top section, the "MP7 steps" list and section 1.6 L8). The project: Hermes is being rewritten from first principles;
bare `hermes` on a terminal already opens the new terminal UI (`apps/tui/src/main.ts`, bundle
`apps/tui/dist/hermes-terminal.js`, on OpenTUI). Two predecessors are still in the tree and must go: the Python
prompt `src/hermes/cli/repl/` (prompt_toolkit) and the old TypeScript TUI (`apps/tui/src/entry.ts` and what only it
reaches, bundle `hermes-tui.js`, its 82-screen judge under `apps/tui/judge/` and `contracts/tui/`).

Pace rules (the project's allowance stops every agent without warning): commit every few minutes of working change,
never hold more than twenty minutes uncommitted; write a merge point (commit id, what is green) at the top of
`plans/terminal.md` under a line `**H4 (old UIs go):**` the moment a step is green. Report failed, passed and skipped
counts together. No sleeps added to tests. Rules of the tree: `/home/dev/workspaces/_refs/notes/briefs/FRESH.md`
(its last sections) and `/home/dev/workspaces/_refs/notes/operator-slop-list.md`; `scripts/lint/slop.py --check` may
not rise (deleting `cli/repl/` lowers it: run `--ratchet` after).

Worktree: `/home/dev/workspaces/_refs/mkwt.sh terminal-old` (branch `rw/terminal-old`), then in it
`git merge rw/terminal`, then `/home/dev/workspaces/_refs/wt2/terminal-old.sh just install`. Run commands through
the wrapper `/home/dev/workspaces/_refs/wt2/terminal-old.sh`. Before each merge point:
`/home/dev/workspaces/_refs/checks.sh /home/dev/workspaces/_refs/wt2/terminal-old /home/dev/workspaces/_refs/wt2/terminal-old/.venv/bin`
(none red, no count risen) and `just tui test` (nothing failing).

Ownership: the command-line lead owns `hermes.cli` (`/home/dev/workspaces/_refs/notes/plans/cli.md`); the launcher of
the UI (`src/hermes/cli/commands/tui/`) and `src/hermes/cli/repl/` are the terminal lead's to change here. Write in
`plans/cli.md` (a section "From terminal (H4)") what you delete and when, which `hermes.cli` modules you moved, and
that the tests of the plain-line fallback are theirs to keep. The terminal lead is editing `apps/tui/src/views/`,
`apps/tui/src/state/`, `apps/tui/src/run/` and `apps/tui/tests/integration/` at the same time: in `apps/tui` touch only
what is listed below, so the merge is clean.

Steps, in this order, each its own commit(s) and merge point:

1. **Carry the flags into the new UI.** `src/hermes/cli/commands/tui/__init__.py` keeps chat launches that set a
   flag in `_NOT_CARRIED`/`_UNFORWARDED` on the prompt. Carry each one the wire's `NewSession` can hold
   (`packages/wire/src/contract.ts` `interface NewSession`: model and provider, reasoning, toolsets, skills, yolo,
   checkpoints, pass_session_id, accept_hooks, ignore_rules, ignore_user_config, title, source): the launcher hands
   them to the UI in one environment variable holding JSON (name it like the others, e.g. `HERMES_TUI_SESSION`;
   add it to `_HANDOFFS` so it never leaks into an inner launch); `apps/tui/src/launch.ts` decodes it at the entrance
   (into a typed `NewSession` field of `Launch`; a bad value is a `LaunchError`); `apps/tui/src/run/app.ts`'s one
   method `create()` spreads it (change nothing else in that file: it is at 798 lines of an 800-line ratchet).
   `--resume`/`-c` already work. For each remaining flag (`-q`/`--query-file`/`--image`/`--oneshot` stay the
   one-shot path, not the UI; `--verbose`, `--quiet`, `--max-turns`, `--worktree`, `--cpu-profile`, `--run-budget`,
   `--source`, `--api-key`, `--base-url`, `--safe-mode`) decide: carried (if the backend can take it: look at what
   `hermes.rpc` does with `NewSession`, `src/hermes/rpc/live/engine.py`), refused with `main`'s message and exit 2,
   or accepted and ignored, by what breaks least for a user, and write each decision as one row in
   `contracts/intended/REASONS.md`. A test per carried flag: the session the UI starts has it (an e2e in
   `tests/e2e/test_cli_tui.py` or a TS integration test reading the backend's `session.info`/the request the fake
   provider logged).
2. **No terminal goes to the plain-line fallback; `--cli` is accepted and ignored.** A chat launch without a tty runs
   the same bundle, which already prints plain lines without a terminal (`apps/tui/src/lines/run.ts`; it never
   draws a frame). `--cli` and `HERMES_TERMINAL=0` stop meaning the prompt (REASONS row: an old alias must not
   break). Move `cli/repl/launch.resolve` and the one-shot `single` path out of `cli/repl/` first (users:
   `cli/commands/chat.py`, `cli/commands/skin.py`, `cli/commands/tui/sessions.py`, `cli/slash/terminal.py`; grep
   for others).
3. **Delete `src/hermes/cli/repl/`** (5,179 lines) and **prompt_toolkit** (`pyproject.toml`, `uv.lock`,
   `core/config/table.py`, `cli/table/{chat,__init__}.py`; grep for the rest), and the judges that held the prompt
   to `main`'s screens: `tests/differential/test_cli_repl_vs_main.py` and its scenarios, `test_cli_repl_modals.py`,
   `test_cli_paste_order.py`, `test_cli_repl_prompt_lifecycle.py`, `tests/e2e/repl_pty*` and any test that spawns
   `hermes --cli` to reach the prompt (`test_cli_repl_consent`, `test_cli_repl_prompts`, `test_plugins_cli`,
   `test_services_setup_first_reply`, the drivers in `test_cli_slash_vs_main.py`, `test_services_setup_vs_main.py`,
   `test_model_auth_logins_vs_main.py`): for each, what it proved either moves to a test of the new UI or the
   fallback (when it is a behaviour a user still has: consent prompts, setup's first reply, plugin commands), or is
   retired as a screen of the old prompt. One row in `contracts/intended/REASONS.md` per retired judge, naming the
   operator's decision (FRESH.md "One terminal front end"). Parity ledger rows they proved: re-point or mark as
   lost with the reason (`scripts/parity/ledger.py`, `contracts/parity/`).
4. **Delete the old TUI**: `apps/tui/src/entry.ts`, the `hermes-tui.js` half of `apps/tui/scripts/build.ts`, every
   file under `apps/tui/src/` that `src/main.ts` no longer reaches (find them from the bundler's module graph or
   `tsc --listFiles` on an entry of `main.ts` alone; do not move or rename a file `main.ts` still reaches), the
   82-screen judge (`apps/tui/judge/run.ts`, `scenario*.ts`, the `capture`/`judge` recipes in `apps/tui/justfile`)
   and `contracts/tui/`, the launcher's `BUNDLE`/`HERMES_TERMINAL=0` branch, old tests under `apps/tui/tests/` that
   test only deleted modules. KEEP `apps/tui/judge/terminal.ts`, `judge/world.ts`, `judge/targets.ts` and anything
   else `apps/tui/tests/**` imports (the integration and requirements tests use them), at their paths. REASONS rows.

Report at the end: per step its commit, the line counts deleted (`git diff --stat` totals per area), the flag
decisions, what each retired judge became, and failed/passed/skipped counts of `just tui test`, the touched Python
tests, and checks.sh.
