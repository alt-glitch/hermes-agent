Read /home/dev/.claude/skills/poteto-mode/worker.md before anything else.

You are the one helper of the `cli` lead (the `hermes` command of the Hermes rewrite) for its round 5. You have no
memory: this file, `/home/dev/workspaces/_refs/notes/plans/cli.md` (read its top "Round 5" section and "Run 4") and
the code are your context. Read `/home/dev/workspaces/_refs/notes/briefs/COMMON.md` and
`/home/dev/workspaces/_refs/notes/briefs/FRESH.md` (rules: written fresh from `main`'s behaviour, `main` is the
judge, types first, no new late imports, no new `getattr` on arguments, the slop and type ratchets) and
`/home/dev/workspaces/_refs/notes/operator-slop-list.md`.

Worktree `/home/dev/workspaces/_refs/wt2/cli-sess`, branch `rw/cli-sess` (made from `rw/cli` d29e819d56), wrapper
`/home/dev/workspaces/_refs/wt2/cli-sess.sh`, scratch `/home/dev/workspaces/_refs/tmp/cli-sess5/`. `main` read-only
at `/home/dev/workspaces/_refs/hermes-baseline` (run it with `/home/dev/workspaces/_refs/b.sh`). Commit every few
minutes (the usage allowance stops every agent without warning); stage paths by name; never stash, reset, rebase or
`add -A`. Model opus, effort high; start no agent of your own.

Files you alone write: `src/hermes/cli/table/sessions.py`, `src/hermes/cli/commands/sessions/**`, new
`tests/*/test_cli_sessions*.py` files, `tests/differential/test_cli_session_rows_vs_main.py`,
`tests/differential/test_cli_repl_vs_main.py` (harness normalizations only), rows you add to
`contracts/intended/REASONS.md`, your notes in `/home/dev/workspaces/_refs/notes/plans/cli-sess.md`. Everything else
in `src/hermes/cli/` is the lead's (it is converting every handler to typed arguments in the same hours): if you
need a change there, write it in your notes and the lead does it. `src/hermes/cli/repl/` belongs to the terminal lead
(`plans/terminal.md`): read it, do not edit it; a fault there goes in your notes with file:line.

Start: `git merge c941b2df89` (the product lead's merge point MP6: `hermes sessions list/pinned/stats` read through
the one session query service `hermes.store.queries`; `plans/product.md` row MP6). Then `uv sync` as in
`/home/dev/workspaces/_refs/mkwt.sh` if dependencies changed.

Work, in this order:
1. The four session-row comparisons that fail (`tests/differential/test_cli_session_rows_vs_main.py`, run with
   `HERMES_MAIN=/home/dev/workspaces/_refs/hermes-baseline`): they differ only on `system_prompt_hash`, because the
   notices section changed the system prompt, which the operator accepted. Record that intended difference in
   `contracts/intended/REASONS.md` (find the notices row there and the commit that changed the prompt; follow the
   format of the rows around it) and make the test compare every other column (leave this one column out with the
   REASONS row named, like `LEFT_OUT`). Green 6/6, then commit.
2. The 15 REPL screen comparisons that fail on the main branch (`tests/differential/test_cli_repl_vs_main.py`):
   for each, say in your notes whether it is the cli package's bug (file:line), another package's (which, file:line),
   or load (it passes when run alone at low load: run it alone twice). Fix only harness normalizations that are load
   (a width or timing that depends on the machine), never by loosening what a user sees. Two runs at most of the
   whole file; it is slow.
3. `hermes sessions` verbs that answer "not in this build" (rows with `handler=None` in `table/sessions.py`; the
   ledger `PARITY.md` lists them under `## cli`: browse, prune, archive, repair, discard, adopt, import, recover,
   optimize, optimize-storage, clean-markers, set-journal-mode, refresh-prompts, repair-*, retitle-skills).
   Order: `browse` (on `hermes.store.queries`; `main`'s picker without a terminal prints its list form: check what
   `main` does with no tty), `prune`, `archive`, then the rest by how simple they are. Each built with a typed `Args`
   class in `table/sessions.py` (the mechanism: `hermes.cli.spec.Args`, `Context[T]`; see `table/logs.py` and
   `commands/logs.py`), no `getattr` on arguments, imports at module top (no imports inside functions: the slop
   check counts them), and a comparison with `main` (extend `tests/differential/test_cli_sessions_vs_main.py` or add
   one beside it) so its ledger row reads proven. A store method you need goes in `hermes.store` with a one-line
   note in `plans/product.md` "From cli" (the product lead owns the query service).
   Also convert the one sessions path still on argparse's namespace and the `getattr` reads in
   `commands/sessions/filters.py` and `jsonl_export.py`.

Before each commit that touches `src`: `/home/dev/workspaces/_refs/checks.sh /home/dev/workspaces/_refs/wt2/cli-sess
/home/dev/workspaces/_refs/wt2/cli-sess/.venv/bin` (no count may rise; the type-count rows already over baseline in
other packages are the base's) and the session tests (`tests/*/test_cli_session*.py`). No sleeps in tests.

Report (at most 40 lines): commits; the session-row result; the 15 REPL cases each with its verdict; which sessions
verbs are built and proven (test names); what you could not do and why.
