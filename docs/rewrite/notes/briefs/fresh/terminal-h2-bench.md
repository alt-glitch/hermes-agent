Read /home/dev/.claude/skills/poteto-mode/worker.md before anything else.

You are a helper of the terminal lead (plan: `/home/dev/workspaces/_refs/notes/plans/terminal.md`; read the top,
section 2 of this brief's parent and section 5 "Design note"). Hermes is being rewritten; its one terminal UI
(TypeScript, `apps/tui`) must stay fast on the operator's real sessions: thousands of messages, megabytes of tool
output. Your slice makes that measurable in the repository: synthetic sessions of the real shapes, and one
benchmark script that drives a terminal UI in a pty and prints numbers only.

Rules: `/home/dev/workspaces/_refs/notes/briefs/FRESH.md`, `COMMON.md` and the last section of `RESTART.md` (commit
every working unit within minutes; a speed claim is both sides, alternating, at least 5 runs, median and range,
load noted). Python is 3.14, no `from __future__ import annotations`, typed, `ruff` and `ty` clean.
Worktree: `/home/dev/workspaces/_refs/mkwt.sh terminal-bench` (branch `rw/terminal-bench`), then `just install`
with `XDG_CACHE_HOME=/home/dev/workspaces/_refs/tmp/cache PNPM_STORE_DIR=/home/dev/workspaces/_refs/tmp/pnpm-store`.
Scratch: `/home/dev/workspaces/_refs/tmp/terminal-bench/`. At most 6 processes of your own at a time.

Privacy: the operator's homes are copied (state.db + config.yaml only) under `_refs/tmp/terminal/homes/`
(`home-c`, `home-b`, `home-a`, `argus`). Read only those copies, never `_refs/hermes-homes/`. Nothing from them goes
into the repository, a test, a commit message or a report beyond counts and shapes.

Files you alone write: `scripts/metrics/terminal_synth.py`, `scripts/metrics/terminal_bench.py`,
`tests/integration/test_terminal_synth.py`. Nothing else.

1. `terminal_synth.py HOME [--seed N]`: writes a fresh `HERMES_HOME` whose `state.db` is made through this tree's
   store (`hermes.store`, the same writer the agent uses: read `src/hermes/store/README.md` or its `__init__`) and
   holds sessions of the real shapes, measured from the copies (`_refs/tmp/terminal/scripts/shapes.py` prints them):
   one session like the largest real one (about 3,600 messages: ~140 user messages, median 270 chars, one of 63 k;
   ~1,160 assistant messages, most tool-call-only, text up to 10 k chars, ~860 with reasoning; ~2,300 tool results,
   median 1.5 k chars, up to 87 k, many a single JSON line with escaped newlines); one median session (~100 messages);
   ~2,000 small sessions for the session list; delegation children (parent_session_id) two levels deep; content with
   code fences, markdown tables, CJK, emoji ZWJ sequences, combining marks, very long lines, and hostile text (raw
   OSC 8, CSI, C0 controls). Deterministic for a seed. An integration test opens the result with the store and
   `hermes.rpc`'s `sessions.list` / `sessions.messages` (real SQLite, the real server over stdio).
2. `terminal_bench.py --target NAME --home HOME [--session largest|median|ID] [--runs N]`: drives a terminal UI in a
   120x40 pty and prints JSON numbers: launch to first frame; launch to interactive transcript (a marker the target
   draws); open a session (time, RSS); PageUp to the top and back (per-key latency p50/p95/max, CPU s, bytes);
   resize with the full transcript; search within the session (if the target has it); switch between two large
   sessions; the session list with every session in the home; a long reply streamed at a realistic rate into the long
   transcript (CPU %, bytes/s) using `tests/e2e/fake_provider.py` (`chunk_delay`) as the model. A target is a small
   table entry: argv, env, the keys for each action and the marker; ship entries for `repl` (this tree's
   `hermes` REPL: `src/hermes/cli/repl`), `tui-old` (this tree's `apps/tui`, `hermes --tui`) and `terminal` (the
   new UI: `HERMES_TERMINAL=1 hermes`; its keys: PageUp/PageDown scroll, Ctrl+X session switcher, `/find TEXT`
   search, its marker the status line's `ready`). What a target cannot do is reported as `null` with the reason.
   The scratch driver `_refs/tmp/terminal/scripts/slicebench.py` measures most of this for the bake-off slices:
   take its method, not its code shape.
3. Run it, 5 alternating runs, for `repl` and `tui-old` on the copies (largest and median real session of `home-c`;
   the session list on `argus`) and on the synthetic home; write the table into your report with the load average.

Done when: both scripts committed with the test passing; the numbers for the old two on the real copies and the
synthetic home. Report (under 40 lines) to the terminal lead: commits, the table, what each target could not do, what
limited each number.
