# turn_tool_pairing: the turn loop and tool-call pairing

Bug classes: AC8 (a turn exit leaves an open tool tail), AC10 shape F (compression with a pending
call), and the pairing faces of AC1/AC2; arch survey invariants I1 and I3 (`agent-core.md` §4).

## Invariant

- `EveryCallAnsweredOnce`: every tool call gets exactly one result, its own, in the tool run right
  after it; a synthetic result never stands in for a real one (no duplicate result, no stored result
  left where the sender drops it and stubs its call, and "not run" only for a tool that never started).
- `ValidPrefixAtExit`: at every turn exit the stored transcript is a valid prefix for the next request
  as it stands: every call answered in the run right after it, no send-time repair needed.

## Harm

- `EveryCallAnsweredOnce`: the model is told a tool was skipped when it ran (or loses a result it was
  sent), so it re-runs it: a second billed image, a second connector action, a second write.
- `ValidPrefixAtExit`: the next request only works because the sender invents
  `[Result unavailable — see context summary above]` for the open calls; the stored history the CLI,
  TUI and ACP hosts hand back is not a request a provider accepts.

## Old code ↔ actions

Baseline `/home/dev/workspaces/_refs/hermes-baseline` at 770108ef16.

| TLA+ action | Old code | What it does |
|---|---|---|
| `UserSends` | `agent/conversation_loop.py:run_conversation` (1812), `_run_conversation_turn` (1649) | one turn starts with the user row |
| `ProviderReturnsText` | `agent/turn_final_response.py:finish_text_response` (179) | text reply, turn ends |
| `ProviderReturnsToolCalls(par, bad)` | `agent/turn_tool_round.py:run_tool_round` (50): append at :122; mixed batch error rows :115-137; `agent/tool_dispatch_helpers.py:_plan_tool_batch_segments` (215), parallel-safe table :36-47 | appends the tool-call row; `bad`: an unknown name answered with an error row; `par`: one concurrent batch |
| `StreamTruncatesToolCall` | `agent/turn_truncation.py:_retry_truncated_tool_call` (414): no append :430, terminal close :456 | cut call never stored; retry or end |
| `ApiErrorEndsTurn` | `agent/turn_api_error.py:settle_unrecovered_error` (301); `agent/conversation_loop.py:_close_durable_failed_turn` (1929) | turn ends; assistant boundary after a user/tool tail |
| `UserInterrupts` | `agent/interrupt_control.py:interrupt` (218) | sets `_interrupt_requested` |
| `TurnEndsOnInterrupt` | `agent/turn_iteration_prep.py:begin_iteration` (387-393); `agent/turn_finalizer.py:_close_transcript_tail` (241-248) | next iteration breaks; finalizer closes a trailing tool row |
| `ToolStarts(c)` | sequential `agent/tool_executor.py:_execute_tool_calls_sequential` (1907, stop checked :1918); concurrent `_ConcurrentBatch.run_worker` (1419) | a tool begins; concurrent workers start even after the stop |
| `ToolReturns(c, v)` | sequential `_publish_sequential_result` (1848) → `_commit_tool_result` (1088); concurrent `self.results[index] = outcome` (1431) | sequential appends at once; concurrent fills a slot; after abandonment the result goes nowhere |
| `ConcurrentBatchSettles` | `_ConcurrentBatch.await_completion` (1465; stop branch :1492-1521, 3 s grace :1520); `_append_batch_results` (1567; empty slot :1574-1578); `_unfinished_tool_result` (1545; "was skipped" :1554-1556) | writes one row per slot; an empty slot gets "was skipped" whether its worker started or not |
| `SequentialSkipsRest` | `_execute_tool_calls_sequential` (1918-1928, 1949-1957) via `_append_skipped_tool_results` (333) | "skipped"/"not started" rows for unstarted calls only |
| `RoundCompletes` | `agent/turn_tool_round.py:247` | next iteration |
| `PersistFails` | `agent/turn_tool_round.py:141-162` | tool-call row flush fails, turn breaks before execution, calls unanswered |
| `CompressorRuns` | `agent/turn_preflight.py:150` (pre-API gate), `:324` (post-tool), `agent/turn_overflow.py:171`, `agent/turn_recovery.py:1885`; `agent/context_compressor.py:_sanitize_tool_pairs` (4099, in-flight exemption :4112-4118), `_finalize_compressed` (4899-4901), `_reappend_inflight_user_task` (4329) | summarise older rows, keep the newest round, re-append the in-flight task (cron shape) |
| (invariant) send path | `agent/agent_runtime_helpers.py:_pair_tool_calls_positionally` (2396, stub :2428), `sanitize_api_messages` (2592) | drops a result outside its call's run, stubs the call |
| `TurnOver` | — | finished turn (no-op so deadlock stays meaningful) |

## Segments (harness items 2 and 3)

`Segmented = TRUE` (`TurnPairingNewSegments.cfg`) gives each round three calls run as
`hermes.tools.registry.rounds.plan` runs them: the first two in one concurrent segment, the third
alone and only after both are answered (`agent/turn.py` `_run_round`). Every fault is on, so a stop
lands before, inside and between segments. `NoCallOvertakes`: a started call never overtook an
earlier call outside its segment (that call had its result first). With `ToolStarts`' segment guard
removed TLC breaks it at once.

`Deadline = TRUE` adds `DeadlinePasses` (harness 36, `main`'s `timeouts.tools.concurrent_batch`,
`agent/turn.py` `_run_together`): while a call of the concurrent segment runs, the deadline may pass,
and every call of the segment still without a result is answered `timedOut` at once; nothing waits
for the running ones, and the turn goes on. Their late results are refused by the transcript like any
result of a closed call. `TurnPairingNewSegments.cfg` holds every invariant (35,917 states);
`TurnPairingNewSegments_LateResult.cfg` (`LateAppends = TRUE`: a late result appended after its call
was answered `timedOut`) breaks `EveryCallAnsweredOnce` (about 1,000 states).

## Bounds

One user turn, `MaxRounds = 2` rounds of 2 calls, each fault at most once (`interrupt`, `apiError`,
`truncate`, `invalidName`, `toolRaises`, `persistFail`, `compress`). `Concurrent` turns concurrent
batches on; `MidRoundCompress` adds a compress caller that fires while a call is running (old only;
the new spec always allows it). No `CONSTRAINT` except `ChartBound` in the chart config.
`formal/run.sh turn_tool_pairing` (11 s; an old run stops at its first violation, so its state count
varies with `-workers auto` scheduling):

```
ok    turn_tool_pairing        TurnPairingOld=fail:EveryCallAnsweredOnce (562 states); TurnPairingOld_PersistFail=fail:ValidPrefixAtExit (188 states); TurnPairingOld_MidRoundCompress=fail:EveryCallAnsweredOnce (688 states); TurnPairingNew=pass (3543 states); TurnPairingNewChart=pass (312 states) 11s
```

Full old space: 5,031 states (real loop), 7,743 with the mid-round caller. With `Concurrent = FALSE`
and `MidRoundCompress = FALSE` the old spec holds `EveryCallAnsweredOnce` (961 states): the
sequential executor is honest.

## Left out

- Call identity: ids are unique and given (AC1's id spellings, Codex/Anthropic encoders are out).
- Role-alternation repair passes (AC2), thinking blocks, /steer, budget notices appended to tool rows.
- The outer-loop exception fill (`agent/turn_loop_errors.py:120-142`), the batch deadline timeout
  (worded "timed out", effect "unknown"), a mid-batch flush failure (`tool_executor.py:207-232`), a
  `KeyboardInterrupt` raised inside a sequential tool (`tool_executor.py:1817-1830`).
- Compression is one summary row plus the newest round; more turns, tail budgets and summary role
  choice (AC10 G/H) are out. In the new spec a late real result is refused; surfacing it to the next
  turn as a note is outside the model.

## Old design counterexample

TLC: `TurnPairingOld.cfg` violates `EveryCallAnsweredOnce`; `TurnPairingOld_PersistFail.cfg` violates
`ValidPrefixAtExit`; `TurnPairingOld_MidRoundCompress.cfg` violates `EveryCallAnsweredOnce`.

Main (`chart-old/report.md`, reached in the real loop):
1. the user sends a message (`run_conversation`);
2. the model returns two parallel-safe calls; `run_tool_round` appends `assistant[c1, c2]` and runs one concurrent batch;
3. a worker starts c1;
4. the user presses stop (`agent.interrupt()`);
5. `await_completion` polls (5 s), waits a 3 s grace, abandons the running worker and cancels the queued one; `_append_batch_results` writes `[Tool execution cancelled — c1 was skipped]` for c1, which did start.

Turn exit (`chart-old-persistfail/report.md`, real loop): user sends; `assistant[c1, c2]` appended;
the flush of that row fails (`turn_tool_round.py:154`), the turn breaks: the transcript ends on
unanswered calls.

Mid-round compression (`chart-old-midroundcompress/report.md`, function level): round 1 closes;
`assistant[c3, c4]` is appended and c3 is running; `compress()` keeps the pending row (in-flight
exemption) and appends the in-flight task row after it; c3's result lands after that user row; the
sender drops it and stubs c3.

**Reach.** AC8 as suspected (the 5 `close_interrupted_tool_sequence` sites) does not break pairing for
the listed faults: that function only adds an assistant row after a trailing tool row
(`message_sanitization.py:308-310`), and no listed fault exits with an unanswered call (refused calls
are never appended, both executors answer every appended call, the outer handler fills the rest). The
one exit that leaves calls unanswered is the persistence failure, and the old design means it:
`tests/agent/test_tool_call_incremental_persistence.py:220-229` pins "cold-resume reconciliation" by
the sender. AC10 F has no caller in the loop: every compress site runs with every call answered
(pre-API gate, overflow recovery, post-tool after `_execute_tool_calls` returns, turn-start
compaction), the gateway's `session.mutate(compress)` is fenced by `require_not_executing`
(`persistence/sqlite/authority/_runtime_guards.py:17-29,44-50`), and prepared compaction works on a
copy. The real "stub over a real result" in the loop is the concurrent stop above.

## Replay on the real old code

```
V=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin
BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/turn_tool_pairing/home-$RANDOM /home/dev/workspaces/_refs/b.sh $V/python /home/dev/workspaces/_refs/wt/formal/formal/turn_tool_pairing/replay_old.py
```

A and B run the real `AIAgent.run_conversation`; C calls the real `ContextCompressor.compress` and
`sanitize_api_messages`. Patched: the provider client (fake OpenAI-compatible responses), the tool
backends behind `tools.calls.handle_function_call`, the SQLite append in B
(`_flush_messages_to_session_db` returns False), the summariser call and model-metadata lookup in C.
A sets `image_gen.max_parallel_requests: 1` in the scratch `config.yaml` (a real setting) so c2 waits
in the pool, exactly as in the TLC path. C follows an 11-step path of the same config: the 9-step
shortest path holds 6 rows and `compress()` refuses ≤ 6 rows with `protect_first_n=1`
(`context_compressor.py:4976`). Output (trimmed):

```
A. TurnPairingOld.cfg -> EveryCallAnsweredOnce (stop during a concurrent batch)
  3. ToolStarts(1): a worker thread runs image_generate c1 (the image backend call is in flight)
  4. UserInterrupts: you press stop: agent.interrupt() while c1 is running
  5. ConcurrentBatchSettles: await_completion gave up after its grace wait (8.2s); ...
       tool      c1 '[Tool execution cancelled — image_generate was skipped. User interrupt]'
       tool      c2 '[Tool execution cancelled — image_generate was skipped. User interrupt]'
  6. ToolReturns(1,"real"): after the turn, c1 returns 'REAL RESULT c1: image saved'; the transcript has no place for it
B. TurnPairingOld_PersistFail.cfg -> ValidPrefixAtExit (the tool-call row fails to save)
  3. PersistFails: ... turn exit 'session_persistence_failed', tools run: []. Transcript handed back as history:
       user       'look around'
       assistant ['c1', 'c2'] ''
C. TurnPairingOld_MidRoundCompress.cfg -> EveryCallAnsweredOnce (function level ...)
  10. CompressorRuns: ... keeps the pending assistant[c3, c4] verbatim and re-appends the in-flight task after it
  11. ToolReturns(3,"real"): the executor appends tool row c3 after the replayed user row
       tool      c3 '[Result unavailable — see context summary above]'
     c3 stubbed on the wire: True; c3's real result dropped: True
REPRODUCED: EveryCallAnsweredOnce (stop during a concurrent batch ..., end to end); ValidPrefixAtExit (... end to end); EveryCallAnsweredOnce (mid-round compress ...; function level only)
```

Verdict: A reproduced end to end; B reproduced end to end; C reproduced at function level only (no
loop caller compresses while a call is pending).

## Design rule

`Transcript` is the only owner of pairing. `append` refuses an illegal successor: while the open
round has a pending call, only that round's results may follow, each call once. The turn is a `Phase`
machine whose steps yield `Outcome = Continue | Restart | End`; every `End` (answer, API failure, cut
stream, stop, failed save) goes through one scope exit that closes each pending call exactly once, with
a synthetic result chosen from the call's state: `NotRun` if its tool never started, `OutcomeUnknown`
if it did. A real result that arrives after that replaces nothing (append refuses it). Compression
replaces whole closed rounds; the summary rides on the head turn, and nothing is appended after an open
round, so it may run at any point. `TurnPairingNew.tla` encodes these as `Legal`, `TurnScopeExits`,
`Synthetic`, `ToolReturns` and `CompressorRuns`, with the same faults, bounds and invariants.

Maps to ARCHITECTURE.md layer 3 (`Transcript`, `Phase`, `Outcome`). ARCHITECTURE.md should add: the
synthetic result's wording comes from the call's execution state (started or not), never from the exit
path; a store failure ends the turn through the same scope exit; and a stop does not wait for running
tools, their late results replace nothing.

## New design chart

```mermaid
stateDiagram-v2
  s0: Waiting for your message
  s1: Asking the model
  s2: Turn ending, no call open
  s3: Tool calls open
  s4: Turn over, every call answered
  s5: Turn ending, calls still open
  s6: Turn over, a tool still running
  s7: Tool calls open (older rounds summarised)
  s8: Asking the model (older rounds summarised)
  [*] --> s0
  s0 --> s1: you send a message
  s1 --> s2: the turn ends: an answer, an API failure, a cut stream or stop
  s1 --> s3: the model asks for two tools
  s2 --> s4: the turn's one exit
  s3 --> s5: you press stop, or saving the tool-call row fails
  s5 --> s4: the turn's one exit closes each open call once
  s5 --> s6: the turn's one exit closes each open call once
  s6 --> s4: a late tool result is refused
  s3 --> s1: every call answered, next request
  s3 --> s2: you press stop, or saving the tool-call row fails
  s5 --> s2: a running tool's result is appended
  s3 --> s7: the compressor runs mid-round, the open round stays
  s7 --> s5: you press stop, or saving the tool-call row fails
  s1 --> s8: the compressor folds closed rounds
  s7 --> s8: every call answered, next request
  s7 --> s2: you press stop, or saving the tool-call row fails
  s8 --> s2: the turn ends: an answer, an API failure, a cut stream or stop
```

Drawn from `TurnPairingNewChart.cfg` (312 states; faults limited to stop, compression, failed save,
API failure). Truncation, unknown names and tool exceptions are checked in `TurnPairingNew.cfg`
(3,543 states) but not drawn. Hidden: the `TurnOver` no-op on finished turns. Not drawn because they
stay in one state: tool starts and tool results inside a round, the cut-stream retry.

## Property test

AC8/AC10/AC1, Hypothesis `RuleBasedStateMachine` over the rewrite's real `Transcript` and turn `Phase`
machine, with a fake provider and fake tools whose threads are stepped by the test. Rules: the provider
returns 1-3 calls (parallel-safe or not, some unknown names, some cut mid-stream); a tool starts,
returns or raises at any time, including after the turn ended; stop at any point; the store fails;
compress at any point, including while a call runs; the API fails. Invariants after every rule: one
result per call id, every stored result in its call's run, a `NotRun` result only for a call whose tool
never started. At every turn exit: the stored transcript plus a new user row is a valid request with no
send-time repair. Lives in `tests/property/test_turn_pairing.py`.

## Coverage

Modeled at 770108ef16: `agent/conversation_loop.py` (`run_conversation`, `_run_conversation_turn`,
`_close_durable_failed_turn`), `agent/turn_tool_round.py` (`run_tool_round`),
`agent/turn_tool_validation.py` (`validate_tool_calls`, `_partial_exit`), `agent/turn_truncation.py`
(`_retry_truncated_tool_call`), `agent/turn_iteration_prep.py` (`begin_iteration`),
`agent/turn_finalizer.py` (`_close_transcript_tail`), `agent/turn_api_call.py`
(`handle_api_interrupt`), `agent/message_sanitization.py` (`close_interrupted_tool_sequence`),
`agent/tool_executor.py` (`execute_tool_calls_concurrent`, `_ConcurrentBatch.await_completion`,
`_append_batch_results`, `_unfinished_tool_result`, `_execute_tool_calls_sequential`,
`_append_skipped_tool_results`), `agent/turn_preflight.py` (`compress_after_tool_results`),
`agent/context_compressor.py` (`compress`, `_sanitize_tool_pairs`, `_finalize_compressed`,
`_reappend_inflight_user_task`), `agent/agent_runtime_helpers.py` (`sanitize_api_messages`,
`_pair_tool_calls_positionally`).

Regenerate (statechart needs the comment-stripped standard modules from `formal/_lib`):

```
formal/run.sh turn_tool_pairing
S=$(mktemp -d); cp formal/turn_tool_pairing/{*.tla,*.cfg,view.mjs} formal/_lib/*.tla $S/; cd $S
export JAVA=/home/dev/workspaces/_refs/_tools/java/bin/java TLA2TOOLS=/home/dev/workspaces/_refs/_tools/tla/tla2tools.jar
SC=/home/dev/.claude/skills/statechart/scripts/statechart
$SC TurnPairingNew.tla --config TurnPairingNewChart.cfg --view view.mjs --out chart
$SC TurnPairingOld.tla --config TurnPairingOld.cfg --view view.mjs --out chart-old
$SC TurnPairingOld.tla --config TurnPairingOld_PersistFail.cfg --view view.mjs --out chart-old-persistfail
$SC TurnPairingOld.tla --config TurnPairingOld_MidRoundCompress.cfg --view view.mjs --out chart-old-midroundcompress
```
