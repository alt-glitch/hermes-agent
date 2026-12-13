# deps-acp: `hermes acp` on the agent-client-protocol SDK (row `agent-client-protocol` of `plans/deps.md`)

Helper of the `deps` lead. Worktree `/home/dev/workspaces/_refs/wt2/deps-acp`, branch `rw/deps-acp` (from `rw/deps`
3ba92a88ae, already across the layout conversion: module names have no underscore; new modules get plain names),
wrapper `/home/dev/workspaces/_refs/wt2/deps-acp.sh`, scratch `/home/dev/workspaces/_refs/tmp/deps-acp/`. Files you alone
write: `src/hermes/rpc/acp/**`, `tests/*/test_rpc_acp*.py` (and the ACP e2e `tests/e2e/test_rpc_acp.py`), ACP stand-ins,
`pyproject.toml`/`uv.lock` (the ACP lines), this file. The rpc lead is not running this round (`plans/rpc.md` has a
note from deps saying this row is restore).

## The brief
Read first: `/home/dev/workspaces/_refs/notes/briefs/FRESH.md` (item 6 "Dependencies", "Before a wave of work", "Module
names and package shape", "Types", "The code wins"), `COMMON.md` beside it, the last section of `RESTART.md`, and
`plans/rpc.md` (the package's lead; its interface table).

The operator's rule: where `main` uses a library for a job, this tree uses the same library for that job at `main`'s
pin; never hand-write a protocol. `main` serves ACP (editors such as Zed talk to `hermes acp` over stdio) through
`agent-client-protocol==0.9.0` (25481d4286; `acp_adapter/*` in `/home/dev/workspaces/_refs/hermes-baseline`). This tree
speaks it by hand: `rpc/acp/jsonrpc.py`, `connection.py` (the JSON-RPC framing, requests/responses/notifications,
cancellation) and the hand-built message shapes in the rest of `rpc/acp/` (2,000 lines).

Do:
1. `pyproject.toml`: `main`'s pin (an extra or base as `main` ships it: read `main`'s pyproject), `uv lock` with
   transitive pins at `main`'s lock versions (`uv lock --upgrade-package name==version`), sync as `mkwt.sh` does.
2. Replace the protocol with the SDK as `main` drives it (its `Agent` interface / connection over stdio, the SDK's
   schema types for requests, updates and permission requests), deleting the hand-written JSON-RPC and framing in the
   same commits (no flag, no fallback). Keep what `hermes acp` does for the editor: the session verbs, prompts and
   their streamed updates, tool calls and results as the editor shows them, permission questions, cancellation, the
   exit codes and stderr words; and keep the engine-facing side (`hermes.agent` sessions) unchanged.
3. The SDK is imported at the top of the module that uses it; that module is reached only through `hermes acp`'s
   command handler (the CLI command table is the lazy seam), never on `hermes --version`, `--help` or the first prompt.
   No `from __future__ import annotations` in a file you write.

Judges: `tests/*/test_rpc_acp*.py`, `tests/e2e/test_rpc_acp.py`, any `*_vs_main` comparison of ACP (with `main` named:
`/home/dev/workspaces/_refs/tmp/deps/scripts/pt.sh deps-acp LOG args...`), `ty check src`, `ruff check src --select
F,I001,TID251`. Run them once before you change anything and record failed/passed/skipped; after, the same, with no
new failure (the e2e `test_cancel_during_a_slow_step_answers_cancelled` is timing-sensitive under load: rerun once).
Start-up: `/home/dev/workspaces/_refs/tmp/deps/scripts/probe.py` (add `acp` to its watch list).

Work rules (RESTART.md): commit every working unit (at least every 20 minutes), staging paths by name; write progress
below before each long step; at most 6 processes of your own; never `git stash/reset/rebase/checkout --/clean/add -A`;
never push. Report at the end (at most 40 lines): commits (the merge point); lines deleted and added; judges
before/after (failed/passed/skipped, skip reasons); start-up evidence; what is not done.

## Progress
- (start) Read the brief, FRESH/COMMON/RESTART, rpc.md's ACP rows, `rpc/acp/*`, main's `acp_adapter/entry.py`
  and `server.py` (SDK use: `acp.run_agent(agent, use_unstable_protocol=True)`, `acp.Agent` subclass with
  `on_connect(conn)`, `conn.session_update`, `conn.request_permission`). Next: judges before any change.
- Judges before (base 3ba92a88ae): e2e+differential ACP 53 tests: 52 passed, 1 failed (cancel, timing; rerun alone
  passed), 0 skipped; `ty check src` and `ruff check src --select F,I001,TID251` clean; probe (`acp` added to
  the watch list): `--version`, `--help`, `acp --version`, `acp --check` load none of the watched libraries.
- 04e3126dea: the `acp` extra (`agent-client-protocol==0.9.0`), lock at main's versions, synced.
- (next, long step) Rewrite `rpc/acp` onto the SDK in one unit: `connection.serve` runs `acp.run_agent` on
  asyncio streams over the given handles; `verbs.Agent` implements the SDK's `Agent` methods returning schema
  types; `turn.Turn` async (deliver hops onto the loop; questions are tasks cancelled when settled elsewhere);
  `questions`/`sessions`/`tool_calls`/`prompts` build and read schema types; `jsonrpc.py` deleted. The
  differential test serializes this side through the SDK's `serialize_params`, as main's side already is.
- 34365aa197 (merge point so far): the swap. ACP e2e+differential 53/53 passed, 0 skipped; ty, ruff clean.
  Next: start-up probe, exit/stderr on hang-up, an approval round trip through the real process (scratch).
- 1cf33cb859: e2e approval card (allow_once answered, card closed `completed`, command ran) and clarify as form /
  as card, through the real process: the SDK's `request_permission` and the raw `elicitation/create` both work.
- The cancel e2e fails about half of full-file runs here (passes alone 5/5). Cause, from timestamps
  (`_refs/tmp/deps-acp/cancel-race-evidence.log`): the cancel lands between the receipt (`started`) and the
  engine's `TurnStarted` (~600 ms under load 15); `live.sessions.interrupt` emits `TurnStopping`, but the turn then
  starts and the model call runs to its answer, which streams before the turn ends `interrupted`. An engine race
  (`hermes.rpc.live`), not ACP's: the ACP side calls interrupt with the right turn id. The faster async send makes
  the editor's cancel land in that window more often than before.
- Next: hang-up exit code / stderr through `hermes acp`, then the parity script's rewrite side.
- 1b78b68644: the parity surface reads the SDK Agent's methods (ratchet test passes). e64b9dcb01: docstring.
- Final (merge point e64b9dcb01): ACP e2e+differential 56 tests: 55 passed + cancel (failed in the full run,
  passed on its rerun alone), 0 skipped; ty, ruff clean; side suites (cli table, pm extras, packaging, structure,
  fresh install, version/sessions/toolsets vs main, parity ratchet) pass. `hermes acp`: hang-up mid-prompt exits 0
  in 0.2 s with empty stderr; `--check` prints "Hermes ACP check OK". Probe: only `acp --check` loads acp/pydantic.
- Not done: `[all]` does not exist in this tree's pyproject (main ships `acp` inside `[all]`, so every install
  has it); whoever owns pm's default extras must include `acp`. The engine's cancel race (above) is rpc's.
