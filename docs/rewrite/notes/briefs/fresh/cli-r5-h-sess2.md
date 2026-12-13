Read /home/dev/.claude/skills/poteto-mode/worker.md before anything else.

You are the one helper of the `cli` lead (the `hermes` command of the Hermes rewrite), round 5, second helper run.
You have no memory. Your context: this file; `/home/dev/workspaces/_refs/notes/plans/cli-sess.md` (the first helper
run's notes: what it built, how, and what it left); `/home/dev/workspaces/_refs/notes/plans/cli.md` top section
"Round 5"; `/home/dev/workspaces/_refs/notes/briefs/COMMON.md` and `/home/dev/workspaces/_refs/notes/briefs/FRESH.md`
(rules: written fresh from `main`'s behaviour, `main` is the judge, types first, no imports inside functions, no
`getattr` on arguments, the slop and type ratchets); `/home/dev/workspaces/_refs/notes/operator-slop-list.md`.

Worktree `/home/dev/workspaces/_refs/wt2/cli-sess`, branch `rw/cli-sess` (already at `rw/cli` 197e80bf60), wrapper
`/home/dev/workspaces/_refs/wt2/cli-sess.sh`, scratch `/home/dev/workspaces/_refs/tmp/cli-sess5/`. `main` read-only at
`/home/dev/workspaces/_refs/hermes-baseline` (run it with `/home/dev/workspaces/_refs/b.sh`). Commit every few minutes
(the usage allowance stops every agent without warning); stage paths by name; never stash, reset, rebase or
`add -A`. Model opus, effort high; start no agent of your own.

Files you alone write: `src/hermes/cli/table/sessions.py`, `src/hermes/cli/commands/sessions/**`, the store
modules the first run added or extended for sessions (`hermes.store.bulk`, `SessionReader` methods; note each
addition in `plans/product.md` "From cli"), `tests/*/test_cli_sessions*.py`, rows you add to
`contracts/intended/REASONS.md`, your notes in `plans/cli-sess.md` (append a "Run 2" section). Everything else in
`src/hermes/cli/` is the lead's.

Work, in this order, each verb built with a typed `Args` class, imports at module top, and compared with `main`
(extend `tests/differential/test_cli_sessions_vs_main.py`) so its ledger row reads proven:
1. `hermes sessions prune` (it shares `main`'s `_cmd_prune_or_archive` with the `archive` you built: deleting whole
   lineages, the write guards, media and transcript cleanup, `--force` and the holder check, `--never-active`; the
   path through a running gateway may say not built in one line if `main` needs the gateway's process).
2. Then, simplest first, as many as fit: `clean-markers`, `set-journal-mode`, `optimize`, `optimize-storage`,
   `repair`, `recover`, `discard`, `adopt`, `import`, `refresh-prompts`, `repair-prompts`, `repair-profiles`,
   `repair-routing`, `retitle-skills`.

Before each commit that touches `src`: `/home/dev/workspaces/_refs/checks.sh /home/dev/workspaces/_refs/wt2/cli-sess
/home/dev/workspaces/_refs/wt2/cli-sess/.venv/bin` (no slop or type count may rise; the command table is now a
declared module table, so a new handler string no longer counts; the type rows already over baseline in store
`bare_id 81`/`optional_bag 18` and other packages are the base's; the TypeScript `just typecheck`/`just lint`
failures are another lead's) and the session tests. No sleeps in tests.

Report (at most 30 lines): commits; each verb built with its comparison's name and result; what is not done and why.
