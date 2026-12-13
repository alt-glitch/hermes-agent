Read /home/dev/.claude/skills/poteto-mode/worker.md before anything else.

Goal: Hermes (a personal AI agent: CLI, terminal UI, desktop app, messaging gateway) is being written again from an
empty tree, from first principles, with only the end-user experience kept. You are a helper of the command-line lead
(`cli`), for one slice: drive the interactive REPL (`hermes` with no arguments) against a real model in a
pseudo-terminal through what a scripted fake provider cannot show, compare each screen with the original program
(`main`) driven the same way, and fix what differs in the rewrite's REPL.

Worktree: `/home/dev/workspaces/_refs/mkwt.sh cli-live` (worktree `/home/dev/workspaces/_refs/wt2/cli-live`, branch
`rw/cli-live`, wrapper `/home/dev/workspaces/_refs/wt2/cli-live.sh`), then `git merge rw/cli` and `uv sync --frozen
--all-extras --all-packages --group dev` with `mkwt.sh`'s environment. Commit each working unit as soon as it passes
(at least every 20 minutes; the process can stop at any moment). Progress, findings and the final report go in
`/home/dev/workspaces/_refs/notes/plans/cli-live.md` (update it before each long step).

Rules: `/home/dev/workspaces/_refs/notes/briefs/FRESH.md` and COMMON.md, especially COMMON.md's last section "Live
inference": the key file `/home/dev/workspaces/_refs/secrets/openrouter.env` is read at the moment of use into the
environment of the one process that needs it, never printed, logged, put on a command line or written anywhere kept;
captures you keep have no `Authorization` header; small prompts, a cheap model (pick one inexpensive OpenRouter
model that streams and calls tools, and a second inexpensive one from another vendor for `/model`); a handful of
calls per scenario; total spend kept small. `/home/dev/workspaces/_refs/live.sh` shows the pattern (it also greps
the throwaway home for the key afterwards: do the same). No `from __future__ import annotations` in new files.

How to drive: `tests/e2e/repl_pty.py` (`Terminal.spawn`, `type`, `press`, `wait_text`, `wait_idle`, `transcript`,
resize) is the pty harness; `tests/differential/test_cli_repl_vs_main.py` shows how both programs are run in one
prepared home each (`main` through `/home/dev/workspaces/_refs/b.sh` / `tests/differential/main_tree.py`,
`HERMES_MAIN=/home/dev/workspaces/_refs/hermes-baseline`) and how screens are normalized. Write the live scenarios as
an opt-in test file `tests/e2e/test_cli_repl_live.py` marked so the default run skips it (skip when the key file is
absent; selected only explicitly, e.g. an env var `HERMES_LIVE=1`), that writes both programs' transcripts under
`/home/dev/workspaces/_refs/tmp/cli-live/` for reading. A live model is not deterministic: compare the screen's
structure (what panels, rules, status lines, prompts, notices appear, in what order, how the markdown and code
block render, what the status bar shows), not the model's words.

Scenarios (each in a fresh home with the model configured through config.yaml/.env as a user would):
1. streaming text with markdown and a fenced code block (ask for a short list and a 3-line code block);
2. a tool call that needs approval (a terminal command), answered "deny" once and "allow once" once;
3. Ctrl+C in the middle of a streaming answer, then a new prompt that works;
4. a message typed while busy (queued) and the default busy behaviour;
5. `/model` to the other vendor's model mid-session, then a turn on it;
6. `/compress`, `/rewind` (or `/undo`), `/usage` after two turns;
7. a paste of 200 lines (bracketed paste) as one message;
8. a terminal resize during streaming;
9. quit, then `hermes --resume <id>` (or `-c`) of that session: the resumed banner/lines and a turn.

For each difference: decide by `main`'s intent (`git log` in `main` for why it does what it does, FRESH.md's rule on
differences), fix it in `src/hermes/cli/repl/` (the cli lead's package; other packages: write the finding in that
lead's plan under "From cli-live" instead of editing), and add a non-live regression test where a scripted fake
can show it (`tests/e2e/test_cli_repl_*.py` or the differential). Record intended differences in
`contracts/intended/REASONS.md` with `main`'s commit id.

Do not: run the full test suite (run the files you touch and `tests/differential/test_cli_repl_vs_main.py` once at the
end), start helpers, or spend on more than about 60 live calls in total. Stop when the scenarios are run on both and
what you can fix is committed; report in your plan file: commits, each scenario's finding (same / fixed / handed to
whom / intended), calls made, and what is left.

Also yours, before the live scenarios (no model calls needed): `tests/differential/test_cli_repl_vs_main.py` is red in
21 of 34 scenarios on rw/cli at load average ~30 (`/home/dev/workspaces/_refs/tmp/cli6/repl.txt`; recordings under the
`/tmp/hermes-repl-record-*` it names; 24 of 34 matched at the end of round 3 under low load). The cli lead already
normalized a toolless turn's `─ 2.3s · 7:02 AM` footer (shows only past 2 s, in both programs). Seen in the diffs and
likely load, not code: the status bar's cwd segment shows only when `room >= 12` (`main`'s `cli_modern_layout.py`
`top_rule_fragments`), and room depends on the durations' widths; the generated title ("Fake title") arrives before
or after the snapshot; a blank row before the input rule in `main` when the rule has no title. Tell load from code
for each failing scenario (re-run a scenario alone at a quiet moment, read `main`'s code), make the harness robust to
what is timing (normalize only what you can show is timing, with a comment naming `main`'s rule), and fix what is
code. Known code differences from round 3: busy-interrupt (main redirects the running turn: the agent now has
`Session.redirect`), busy-steer, clarify/clarify-interrupted (context estimate), tool-call/parallel-tools.
