# Notes: cli-sess (helper of the `cli` lead, round 5)

Brief `briefs/fresh/cli-r5-h-sess.md`. Worktree `_refs/wt2/cli-sess`, branch `rw/cli-sess` (from `rw/cli`
d29e819d56). Scratch `_refs/tmp/cli-sess5/`. Owns `table/sessions.py`, `commands/sessions/**`, new
`tests/*/test_cli_sessions*.py`, the session-rows differential, REPL differential harness normalizations.

## Log

- 20:12 merged c941b2df89 (product MP6) as 45a7d821ec: conflicts in `rpc/handlers/sessions.py` (imports: took
  MP6's) and `slop_baseline.json` (rpc late_import: kept 116, actual 115). No dependency change. checks: ty, ruff
  clean, slop 0 rose, type counts 29 rows over baseline (the base's, none in hermes.cli).
- Item 1 (37ac915b09): session rows 6/6 against main (`_refs/tmp/cli-sess5/rows2.txt`). `system_prompt_hash` left
  out (`LEFT_OUT`), REASONS row added below the notices row. Evidence: in `repl-turn-exit` each side's stored hash
  is sha256 of the system prompt it sent, and `intended.translate(main's prompt) == ours` byte for byte
  (`_refs/tmp/cli-sess5/hashcheck.py <case dir>`).
- Item 3 browse (84bd3ecf96): `hermes sessions browse` away from a terminal is `main`'s numbered fallback (its
  curses picker cannot start without a tty): rows of `sessions list`'s scope (`access.listing_scope`), up to
  `--limit` (0 means 500, as `main`), each with its last-turn tag (`done/intr/err/empty`, store
  `SessionReader.last_turns`), message count, relative time, source; then `  Select [1-N]: ` read from stdin (EOF,
  empty, q/quit/exit cancel: "Cancelled."; non-numbers and out-of-range numbers re-ask with `main`'s words). A choice
  prints "Resuming session: <id>" and runs `hermes [-p profile] --resume <id>` in this process (`main` re-execs
  itself; it also carries -m/--provider/... from the original argv: not done, Invocation does not keep the root
  tokens. Ask of the lead: `Invocation.root_argv`). On a terminal: NotBuilt (the curses picker with live search and
  `d` delete is the terminal UI's). Judge: `test_cli_sessions_vs_main.py::test_sessions_browse_matches_original`
  40/40 (stdin answers drawn from q, empty, EOF, junk, 0, 99, -1, `1_000`). Also: sessions handlers import at module
  top (new `access.py` holds the store openers and shared lines; late imports in `hermes.cli` 518 -> 500);
  `filters.py` reads a typed `Selected` protocol (no getattr); `jsonl_export.py` typed (`SessionsExport`), no getattr.
- Item 3 archive (6da902dc37): `hermes sessions archive` on new `hermes.store.bulk` (Bulk: archived=False,
  tips_only, include_open, pins spared). Order and words are `main`'s: plugin hooks check (NotBuilt in a profile
  with plugins: archive fires `on_session_delete` in `main`), parse errors, the refusal without a narrowing filter
  (`filters.selects_something`: a 0 bound does not count, as `main`), pinned note, open note, "No sessions match",
  listing (15 rows, all with --dry-run), confirmation (no answer on a non-tty stdin: exit 1), archive of each
  match's whole compression line (`archived=1, auto_archived=0`). Judge:
  `test_cli_sessions_vs_main.py::test_sessions_archive_matches_original` 100/100 (state compared: archived,
  auto_archived, pinned, hidden, title, runtime_revision, gateway.* state_meta keys, sessions/ files).
- d2009cacc0: bare `hermes sessions` takes `Sessions` (its subcommand slot); no sessions path on argparse's namespace.
- Help pages of `sessions`, `sessions list|browse|archive` byte-equal to `contracts/cli/` (COLUMNS=100).

- Item 2 (REPL differential, edb57c8264 + this table). Whole file once at load 32-38: 20 failed, 2 xfail (not the
  brief's 15: `_refs/tmp/cli-sess5/repl1/out.txt`). Each failing case then run alone twice
  (`_refs/tmp/cli-sess5/alone/summary.txt`, load 21-40 throughout: no low-load window on this machine). The causes,
  each seen in the alone runs (rec1/rec2 frames under `_refs/tmp/cli-sess5/alone/`):
  - T, title arrival (load): the generated title ("Fake title") is stored by both (state.db `title_source=llm`); main's
    rule shows the first message until its background title lands, which at this load is often after the snapshot.
    Proof: text-turn-classic passed alone in pass 2; text-turn's pass 2 main frame has "Fake title" too.
  - G, gap row (repl, code): main writes a blank row after the answer's closing rule when the turn ends; ours defers
    it to the next output (`src/hermes/cli/repl/app.py:728` `self._gap = not self.view.classic`).
  - E, context estimate after tool rows (repl, code): ours `~55` where main `~89` (tool-call), ~30-40 lower in every
    tool scenario: `src/hermes/cli/repl/app.py:794` sizes each stored row as `len(str(dict(row)))//4`, not main's.
  - F, footer cwd/padding (load, harness fixed in edb57c8264): room for the cwd and the hint padding follow the clock
    fields' printed widths (same rule both sides: main `hermes_cli/cli_modern_layout.py:350`, ours
    `repl/display/chrome.py:211`). After the fix help and unknown-slash pass alone; slash-help-skills passed alone.
  - R, busy Enter in `interrupt` mode (repl, code): main redirects the live turn ("↪ Redirected current turn",
    34d0de80e6); ours interrupts and resends (`repl/app.py:489` `_busy_input`).
  - C, Ctrl+C while streaming (repl, code + timing): ours prints `interrupting_again_hint` ("⚡ Interrupting agent...
    (press Ctrl+C again ...)"), main's frame has none; where the stream is cut is timing.
  - M, modal close (repl, code): after a clarify modal closes, main's screen has lost ~11 banner rows (its modal erase),
    ours keeps them (`repl/modals.py`); seen in clarify-interrupted and ctrl-c-streaming.
  - X, exit with the completion menu open (repl, code): `/exit` typed shows the menu; ours leaves 11 blank rows under
    it, main 1 fewer blank row above (`repl/completion.py` menu height).
  - D, tool row duration (load): main's tool row shows `$T` when the call takes long enough; ours none in pass 2 only.
  Per case: text-turn T+G; text-turn-classic T (passed alone once: load); markdown-reply T+G; tool-call T+E+D;
  parallel-tools E; multiline-alt-enter T+G; paste-3-lines T+G; paste-8-lines T+G; ctrl-c-streaming C+M+F;
  busy-interrupt R+T+G; busy-queue F+T (queue dock frame in pass 1: timing); busy-steer T+E+F; help F (fixed: load);
  unknown-slash F (fixed: load); exit-command X; ctrl-d-exit T+G; clarify T+E+F; clarify-interrupted M+E;
  slash-help-skills F (fixed: load); slash-confirm F + the /reset modal still open after Enter in the full run
  (passed alone: load). None is the cli package's own code outside `repl/` (the terminal lead's, `plans/terminal.md`);
  E and R are the ones a user notices.

## For the lead (cli)
- **module_string rises by one per built verb** (the handler string in the table row: browse, archive -> hermes.cli
  185 -> 187). The table is the declared lazy seam, but `scripts/lint/slop.toml [module_tables]` does not list
  `hermes.cli.table`, and audit row A2 (handlers as imported callables) is not done. Either lands A2 or allow-lists the
  table; until then each new command fails `slop --check` by +1. I committed with the rise and say so here.
- Late imports in `hermes.cli` fell 518 -> 500 (commands/sessions/): `slop.py --ratchet` can lower the baseline.
- `Invocation.root_argv` (the tokens before the command) would let browse carry `main`'s inherited flags.
- Ledger: browse and archive comparisons name their argv as literals in `test_cli_sessions_vs_main.py`; regenerate
  PARITY.md with `--results` from a shard run.

## Not done (item 3)
prune (whole-lineage delete, write guards, media and transcript cleanup, the gateway-owner path, holder scan and
`--force`, `--never-active`), and the maintenance verbs (optimize, optimize-storage, clean-markers, repair*, recover,
set-journal-mode, refresh-prompts, retitle-skills, discard, adopt, import). The browse on a terminal.
