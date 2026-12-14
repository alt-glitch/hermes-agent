# Harness invariants, theme C (items 18-29: model calls and streams)

Auditor key C-model, 2026-12-13, read-only. Rewrite at `fbc89073df` (`rewrite/first-principles`); main at
`770108ef16` (`_refs/hermes-baseline`). Scratch, probes and raw results: `_refs/tmp/harness-1213/C-model/`.

## Summary

| # | Invariant | Status | One line |
|---|---|---|---|
| 18 | Context kept after a failed model call | holds-unproven | The next request carries the failed turn's user row and tool rows, and the failed-turn notice stays out of the request (probe). Only the stored rows are proven, by a differential test against main. |
| 19 | Refuse to resume with history missing | **missing** (both trees) | A session row whose message rows were deleted resumes silently with empty history in main and in the rewrite. The request then goes out as `[system, user]`. |
| 20 | Retry a stream that dies mid-answer | holds-and-proven | Before any text: reopened up to `HERMES_STREAM_RETRIES` times. After text: kept as a partial and continued (differential test against main, 3/3 pass). Making `_stream_step` never reopen turned the reopen test red. |
| 21 | Errors arriving as chunks in a 200 stream | **partial** | A dict `error`, a choice `error` and `finish_reason:"error"` are caught. Run end to end on both trees: a string `error` is taken as a partial and continued 3 times, `error_finish` prints the fragment as the answer (exit 0), and DeepInfra's `error_type` loses the provider's message. Main handles those three, but misses choice-level errors, which the rewrite catches. Turning off the chunk-error check left all 4 wire test files that were run green. |
| 22 | Provider abort vs user stop | **partial** | A provider abort vs a user stop is told apart by the typed `Cancel` event and proven. User vs system stops (cron, kanban, profile problem, shutdown) all end as `interrupted_by_user`, with the cause kept only as a free string. Main fixed this in 6a99766424. |
| 23 | Stop actually cancels the model call | holds-unproven | Measured on the chat wire over plain HTTP on loopback, both trees: the stream closes 1-6 ms after the stop and the tool's process group dies in 28-62 ms. TLS, a proxy and the Anthropic, Codex and Bedrock wires were not measured. Main is 6-131 ms on the same backend scenarios, so the operator's 5-10 s was **not reproduced** at the backend. A tool that ignores TERM takes 2.05 s in the rewrite against 1.06 s in main. The tests' bounds are `<5 s` and `<10 s`. |
| 24 | A late stop can't kill the next turn | **partial** | The server refuses a stop that names an older turn (probe). `apps/tui` and `/stop` send no turn id, so a late Esc stops the next turn. No test covers this. |
| 25 | Reconnect without replaying the answer | holds-and-proven | Text already on screen is never sent again (a mutation went red). RPC clients resume from their cursor (e2e). |
| 26 | "Never sent" vs "sent, no response" | **partial** | The model client marks it with a string `stage` (`connect`/`request`/`stream`), and both pre-answer stages read "Connection error.". OAuth and the gateway already have typed `NotSent`, in two separate classes. |
| 27 | Same idempotency key across retries | holds-unproven (narrow) | Inference APIs take no idempotency key, and main sends none (OpenAI SDK `_idempotency_header = None`, retries off). The rewrite's session-affinity keys (`session_id`, `x-client-request-id` = `prompt_cache_key`) come from the session, so every retry reuses them. No test compares them across retries. |
| 28 | Check whether a write landed before retrying | holds-and-proven (credential refresh) | The only write in this theme is spending an OAuth refresh token. Before spending it, the rewrite checks whether a peer already rotated it, and keeps both copies after an ambiguous failure. Tests cover both. |
| 29 | Cap retry backoff before the math overflows | **broken** | `backoff()` computes `base * 2**(n-1)` before `min(cap)`, so attempt ≥1025 raises `OverflowError`. Through the real `Caller` with `api_max_retries: 2000` the call crashes after 1026 sends. Main has guarded `exponent >= 63` since e1befe5077. No test. |

The worst gaps for users:
1. **19:** missing history resumes as a blank conversation. The model loses everything and nothing tells the user. This
   is main's bug; main's own intent says otherwise (bd945ec384, #72046: "Desktop rendered it as deleted history").
2. **24:** the rewrite's terminal UI sends `turn.interrupt` with no turn id. An Esc pressed as one turn ends kills the
   queued turn that starts next.
3. **21:** a string `error` chunk is continued as if it were a partial reply. An `error_finish` chunk ends as a
   successful answer (exit 0). A DeepInfra `error_type` chunk loses the provider's message. No test guards in-stream errors on the chat or Anthropic wires.
4. **22:** a cron watchdog, a kanban limit or a revoked profile is booked as the user pressing stop. The same bug sent
   main's investigation to the wrong subsystem (#112647).
5. **29:** a large `api_max_retries` or `auto_recovery_cycles` turns a long outage into a crash.

---

## Item 23 measured: stop to stream closed, and stop to process group dead

Rig (all in `_refs/tmp/harness-1213/C-model/`):
- `slow_provider.py` is an OpenAI-compatible server. Each streamed request polls its socket every 5 ms and logs the
  wall-clock moment the client closes it.
- `measure_stop.py` drives the real stdio JSON-RPC backends on scratch homes:
  - rewrite: `n.sh .venv/bin/python -m hermes.rpc --stdio`, with `hello` / `session.follow` / `turn.send` / `turn.interrupt`;
  - main: `b.sh python -m tui_gateway.entry`, with `session.create` / `prompt.submit` / `session.interrupt`, which is
    the backend Ink and Desktop drive.
- t0 is the moment the stop request is written to the backend's stdin. Process-group death means no live
  `sleep <marker>` process is left in `/proc`; the poll runs every 5 ms.
- Raw rows: `results.jsonl` and `results2.jsonl`; 3 runs per cell (2 for retry and next).

| Scenario | Rewrite | Main |
|---|---|---|
| Text streaming (a chunk every 0.2 s): stop → provider sees the socket close | 0.002-0.006 s | 0.025-0.131 s |
| Waiting for the first byte (no headers yet) | 0.005-0.006 s | 0.011-0.071 s |
| Headers sent, then silence | 0.001-0.006 s | 0.006-0.076 s |
| Stop → `turn.finished` / `message.complete` (streaming) | 0.04-0.08 s | 0.08-0.16 s |
| `terminal` running `sleep N \| sleep N`: stop → whole group dead | 0.028-0.062 s | 0.045-0.065 s |
| Same, with TERM ignored (`trap '' TERM; …`) | **2.03-2.05 s** | 1.05-1.06 s |
| Stop during a 503 retry backoff → turn ends (no further request either side) | 0.025 s | 0.30-0.50 s |
| Stop, then the next prompt → its request reaches the provider | 0.11-0.26 s | 0.37-0.61 s |

What explains the numbers:
- **Model call:** `model/client.py:137` registers `_cut` on the turn's `Cancel`. `Cancel.set` (`model/cancel.py:31`)
  runs the hook on the stopping thread, and `_cut` (`client.py:174`) calls `shutdown(SHUT_RDWR)` on every socket the
  request opened, recorded through httpx's trace hook (`client.py:121-130`). A blocked read returns at once.
- **Backoff:** waits are `Cancel.wait` (`recovery.py:405`, `agent/turn.py:257`), which wake at once.
- **Tool:** `tools/exec/spawn.py:_pump` polls `stop()` every 50 ms (`_TICK_S`, line 35). Then `Child.kill`
  (`spawn.py:111`) sends TERM to the tree, waits up to `GRACE_S = 2.0` (line 33), and sends KILL. Main's grace is
  1.0 s (`terminal_backends/local.py:1188`, `term_grace_s: float = 1.0`), so a TERM-ignoring child is 1 s slower to
  die in the rewrite.
- **Main:** its stream monitor polls `_interrupt_requested` every 0.3 s (`agent/chat_completion_stream_monitor.py:276`,
  `_call_done.wait(timeout=0.3)`), then calls `_abort_for_interrupt` (line 300). I did not read that function. The
  measured tail (under 0.15 s) fits a poll of at most 0.3 s; the mechanism behind the faster runs is not established.

**Main at 5-10 s: not reproduced.** Covered: a chat-completions custom endpoint over plain HTTP on loopback, during
text, during the first-byte wait, on a silent stream, in a terminal tool, during a retry backoff, and the next prompt
after a stop. Not covered (candidates for the operator's figure):
- TLS to a remote provider, and HTTP/2;
- the Anthropic, Codex Responses and Bedrock wires;
- a stop during compaction, during delegated children or during an approval prompt;
- the Ink TUI, the classic CLI and the Desktop (`hermes serve` over WebSocket) front ends. For example, the Ink
  canonical path awaits the interrupt RPC reply before clearing state (`ui-tui/src/app/turnController.ts:393`).

Blocking points in the rewrite that a stop does **not** reach (read, not measured):
- the OAuth refresh `urllib_post` (`model/credentials/oauth.py:539`, `REFRESH_TIMEOUT = 20 s`), reached from
  `Caller._refresh` / `_ensure_nous` inside a turn;
- the turn lease `acquire(path, timeout=5.0)` (`agent/session.py:_lease`), taken before the turn's `Cancel` exists;
- `quirks.mint.token(...)` (`client.py:119`).

**Tests:**
- `tests/integration/test_agent_session.py::test_interrupt_cuts_a_waiting_request` asserts `elapsed < 5` (s).
  Mutation: `_cut` turned into a no-op in a scratch copy, and the test went **red**.
- `test_interrupt_kills_a_running_command_and_answers_its_call` asserts `< 10` s.
- `tests/integration/test_model_wires_local.py::test_a_cancel_cuts_a_stream_the_server_will_close`.
- The live test `test_agent_live.py::test_an_interrupt_mid_stream_stops_at_once_and_the_next_turn_works` asserts
  `< 3.0` s but needs a real provider.

None asserts that the provider saw the socket close, that the process group is dead, or a bound near the measured
latency. A regression to 4 s would stay green. Status: **holds-unproven**.

**Fix (owner `tests/e2e`, plus `hermes.tools.exec`):**
- Promote this rig into one e2e test over `python -m hermes.rpc --stdio`. Assert the provider-side close within
  0.5 s of `turn.interrupt`, an empty process group within `GRACE_S + 0.5 s` (TERM honoured within 0.5 s), and the
  next prompt's request within 1 s.
- Lower `GRACE_S` to main's 1.0 s, or make it a `Seconds` field on the backend so interrupt and timeout can differ.
- Make `oauth.urllib_post` take the turn's `Cancel` (the same `on_cancel` / socket-cut pattern as `client.py`), so a
  stop during a refresh is immediate too.

---

## 18. Preserving context after a failed model call — holds-unproven

**Main:**
- A turn whose model call fails keeps the user row and any tool rows in history.
- The failed-turn boundary row (`display_kind`) is stored for reopening and never sent. This is shown by the
  differential test below; main's modules for it were not opened.
- The intent behind the differential's "a-tool-ran" case: the model must later see what the tools did.

**Rewrite:**
- `agent/turn.py:248` appends the user row before the first request.
- A failure ends the turn with `EndReason.MODEL_ERROR` (`turn.py:322`).
- `agent/session.py:497` `_close_failed` adds a `record_only` notice row with `display_kind=FAILED_TURN`
  that is never sent.
- A stopped stream keeps its visible text as an interrupted row (`turn.py:304-310`).

**Probe** (`probes/failed_call_context.py`): the turn runs a tool, then gets a 400. The next turn's request was
`[user "FIRST-ASK…", assistant(tool_calls), tool "did-it", user "SECOND-ASK"]`. Context is kept and the notice is not
sent.

**Tests:**
- `tests/differential/test_agent_failed_turn_vs_main.py::test_a_failed_turn_stores_what_main_stores` proves the stored
  rows equal main's.
- `test_agent_session.py::test_a_stopped_stream_keeps_the_visible_prefix_and_uid_on_resume` covers the stop case.
- No test asserts the next request after a failed call.

**Fix (owner `hermes.agent`):** add a case to the differential test that runs a second turn and compares the second
request's `messages` with main's.

## 19. Refusing to resume a session with its history missing — missing (main and rewrite)

**Main:**
- `hermes -z X --resume <id>` on a session whose `messages` rows were deleted answers normally with
  `[system, user]` (probe `probes/main_resume_missing.py main`).
- Main's intent is the opposite. In bd945ec384 (#120274) a corrupt `state.db` "showed up differently on every
  surface… Desktop rendered it as deleted history (#72046)". Main then latched corruption into one degraded state and
  told the user "missing chats were not deleted", but only for structural SQLite corruption, not for rows that are
  simply absent.

**Rewrite:**
- `agent/session.py:296-324`. `store.load(sid)` → `stored.replay()` (`store/records.py:146`) →
  `Transcript.restore(...)` with whatever rows exist. Only an unknown id is refused (`SessionNotFound`, line 298).
- The same probe on the rewrite resumed with 0 rows and sent `[system, user]`. `sessions.message_count` still said 6.
- pi-durable's equivalent rule: an invalid history read fails the call (`StorageRequestError`, "history a document
  does not keep").

**Tests:** none.

**Fix (owner `hermes.store` detects, `hermes.agent` refuses):**
- `SessionStore.load` returns a `StoredSession` with `expected_rows` (from `sessions.message_count`, which every
  delete path already maintains: append, rewind at `store/sessions.py:287`, prune) and the rows found.
- Where they disagree (or the newest stored uid named by the usage anchor or lineage is gone), `load` raises a typed
  `HistoryMissing(session, expected, found)` instead of returning a short transcript.
- `Session.resume` lets it out. Surfaces (CLI `--resume`/`-c`, RPC `sessions.open`, gateway) show one plain message
  naming `hermes sessions recover` and never start a turn. Nothing is rewritten.
- Test: an integration test deletes rows behind a closed session and asserts the refusal and an unchanged
  `state.db`; a differential note records that this deliberately differs from main's bug.
- Safe for existing homes, checked against the data: across the operator's 16 `state.db` files (2,531 sessions, read
  with `immutable=1`, counts only), `message_count` is never above the rows present (0 sessions). In 43 sessions it is
  below them, which a "fewer rows than counted" rule leaves alone. So the refusal must fire only when rows found <
  `message_count`, never on inequality; that would have refused 0 of 2,531 sessions.

## 20. Retrying a model stream that dies mid-answer — holds-and-proven

**Main:**
- `agent/chat_completion_helpers.py:3636` `_call` loops `HERMES_STREAM_RETRIES` (default 2) reopenings, and checks
  for an interrupt before each retry.
- Fix history: 65bb16c8ce "detect text-only stream drops with no finish_reason (#32086)", 2355d593f3 "stale-killed
  stream unwedges its reader and reconnects (#110769)".

**Rewrite:**
- `model/recovery.py:448` `_stream_step`. A stream broken before any text reopens with a 1 s / 2 s / 4 s wait
  (`STREAM_RETRY_BASE/CAP`).
- Once text is shown, the text that arrived becomes a partial reply (`_partial`, line 471), and `agent/turn.py:484-524`
  asks for a continuation (`CONTINUED_AFTER_DROP`).
- A call broken while it was being written is reopened behind main's mark (`MID_CALL_MARK`).

**Tests:**
- `tests/integration/test_model_recovery.py::test_a_stream_broken_before_any_text_is_reopened_after_a_second`;
  `test_text_on_screen_is_never_streamed_twice`; `test_a_call_broken_while_written_is_reopened_with_main_s_mark`;
  `test_a_clean_close_mid_answer_is_a_partial_reply_whose_call_never_runs`.
- `tests/differential/test_model_recovery_vs_main.py` (cases "a stream closed before any event…", "a stream reset
  while a call is written…") compares the request sequence with main's.
- `tests/differential/test_agent_continuation_vs_main.py::test_a_reply_that_stopped_short_ends_as_on_main` covers the
  after-text half: the reply is continued and the parts joined, the same as main. Run with `HERMES_MAIN` set: 3/3 pass.
- Mutation: `_stream_step` made to return `None` for a transient pre-text drop (never reopen), and
  `test_a_stream_broken_before_any_text_is_reopened_after_a_second` went **red**.

## 21. Catching errors that arrive as chunks in a successful stream — partial

**Main:**
- The OpenAI SDK (`openai/_streaming.py:87`) raises on any truthy top-level `error` in a chunk, string or dict. Not on a
  choice-level `error`: main misses that one end to end (table below).
- Main adds its own checks:
  - choiceless `error_type`/`error_message` chunks: 48cca664c6 "detect in-stream error chunks…DeepInfra… causing
    EmptyStreamError and pointless retries", and 5d9e4aaaf2;
  - `finish_reason` in `{"error","error_finish"}` with the error body as text
    (`chat_completion_helpers.py:63, 332`);
  - an OpenRouter-relayed ban in a 200 stream (2c948e6aa2).

**Rewrite:**
- `model/client.py:337` `_checked` raises only when `error` is a non-empty dict.
- The chat accumulator raises on a choice `error` dict and on `finish_reason == "error"` (`wire/chat.py:492-496`).
- Responses `error` / `response.failed` are caught at `wire/responses_stream.py:96-150`, and Bedrock exception frames
  at `wire/eventstream.py:86-97`.

**Probes:**
- `probes/chunk_errors.py` runs the rewrite's client directly.
- `probes/chunk_errors_both.py` runs end to end: `hermes -z hi` on both trees, `api_max_retries: 1`,
  `HERMES_STREAM_RETRIES=0`, one shape per run, after the text "Hel". Output is in `C-model/chunk_errors_both.txt`.

| Chunk | Rewrite end to end | Main end to end |
|---|---|---|
| `{"error": {"message": "upstream overloaded"}}` | fails, "overloaded" words, 1 request | same |
| **`{"error": "upstream timeout"}`** (string) | **taken as a partial reply and continued: 4 requests, prints "Hel Hel Hel Hel", exit 2** | fails at once, 1 request |
| choice-level `error` dict | fails at once (classified `timeout`), 1 request | **misses it:** 4 requests, "Hel Hel Hel Hel" |
| `finish_reason: "error"` | fails, 1 request | fails, 1 request |
| **`finish_reason: "error_finish"`** | **prints "Hel" as the answer, exit 0** | fails, 1 request |
| **choiceless `error_type`/`error_message` (DeepInfra)** | **generic "didn't answer"; the provider's message is lost** | surfaces the provider's refusal (classified as too large) |
| `{"type":"error","error":{…}}` on the chat wire (direct probe only) | raises | not run |

The rewrite is better than main on choice-level errors and worse on string errors, `error_finish` and DeepInfra's
shape.

**Tests:** none for chat or Anthropic in-stream errors. Mutation: `_checked` made a pass-through. These four files ran
and stayed **green**: `tests/property/test_model_responses_wire.py`, `tests/property/test_model_anthropic_wire.py`,
`tests/property/test_model_stream_accumulator.py`, `tests/integration/test_model_wires_local.py`.
`test_model_recovery.py` and the differential suite were not run under this mutation.

**Fix (owner `hermes.model.wire`):**
- Parse each wire's error shapes once into a typed `StreamFault(status, code, message)` inside the accumulator that
  owns the wire. In chat, that covers: any truthy `error` (string or dict), choiceless `error_type`/`error_message`,
  `finish_reason in {error, error_finish}` with the body parsed from the text.
- The accumulator raises `ModelError(classify(...))` from the fault, so `_checked` in the client goes away and no wire
  depends on a generic dict probe.
- Add `{"error_chunk": …}` steps to `tests/e2e/failing_provider.py` and a property test per wire: an error chunk after
  N text deltas raises with the provider's message and is never returned as an answer.

## 22. Distinguishing a provider abort from the user hitting stop — partial

**Main:**
- `agent/interrupt_control.py:22-38`: `USER_INTERRUPT_REASONS` and `interrupt_issuer`.
- 6a99766424 (#112647): "a cron run killed by the scheduler's inactivity watchdog, a turn aborted by the liveness
  watchdog, a lost session turn lease… all read as a human pressing stop, and the investigation went to the wrong
  subsystem". The exit reason became `interrupted_by_system(<issuer>)` / `interrupted_during_api_call(<issuer>)`.
- 027f587ea4: a gateway-shutdown interrupt never relabels a user Stop already pending.
- Both are implemented with strings (`_tool_interrupt_reason`).

**Rewrite:**
- *Provider abort vs user stop* holds. Any transport error is first checked against the turn's `Cancel`
  (`client.py:157` `cancel.check()` in the `except`; `client.py:161` after a clean end, "a cut connection can also read
  as a clean end of stream"; `recovery.py:397` before any rotation or fallback).
- So a user stop never benches a key, never falls back and never retries. A provider close mid-answer becomes a
  partial reply (`_stream_step`), never `INTERRUPTED`.
- First cause wins (`Cancel.set` returns False once set, `cancel.py:31-36`), which matches 027f587ea4.
- *User vs system stop* does not hold:
  - `Cancel.reason` is a free string, set to `"runtime limit"` / `"kanban claim lost"` (`services/kanban/worker.py:53-158`),
    `"cron run stopped"` (`cron/run.py:126`), the profile problem's prose (`model/recovery.py:332`,
    `tools/registry/types.py:379`) or `"interrupted"`.
  - `agent/turn.py:284` `_interrupted` always sets `exit_reason="interrupted_by_user"`, and RPC sends outcome
    `"interrupted"` for all of them (`rpc/live/engine.py:118`).

**Tests:** `test_a_clean_close_mid_answer_is_a_partial_reply_whose_call_never_runs` (provider abort is not a stop),
`test_interrupt_cuts_a_waiting_request` (stop is `INTERRUPTED`), and
`tests/property/test_rpc_cancel_points.py::test_an_acknowledged_interrupt_ends_its_turn_interrupted`. Nothing covers
attribution.

**Fix (owner `hermes.model.cancel`, read by `hermes.agent.turn` and `hermes.rpc`):**
- `Cancel.set(cause: StopCause)`, where `StopCause` is a frozen union: `UserStop(surface)`, `Redirect`,
  `SystemStop(issuer: Issuer)` with an enum `Issuer {cron_stopped, kanban_runtime_limit, kanban_claim_lost,
  profile_changed, gateway_shutdown, lease_lost, …}`, and `Shutdown`.
- `TurnResult` carries the cause. `exit_reason` and the RPC `TurnFinished` outcome come from it
  (`interrupted_by_user` vs `interrupted_by_system(<issuer>)`, main's words).
- A property test for each producer: its stop ends with its own cause, and a user stop pending first is never
  relabelled.

## 23. Making stop actually cancel the model call — holds-unproven

See the measurement section above.

## 24. Making sure a late stop can't kill the next turn — partial

**Main:**
- The Ink TUI fences an interrupt to `execution_generation`, the destination and the authority epoch, and drops it if
  the turn already settled. `ui-tui/src/app/turnController.ts:379-410`: "Completion or navigation may win the RPC
  race; never cancel its successor" (a218e81c0d).
- The gateway side: c4004c5a87 "stop only the stopped turn", daaa56b755 "fence pending-turn drain on run generation".

**Rewrite:**
- The server holds. `rpc/live/sessions.py:459-471` `_interrupt_locked` returns `None` when `turn` names a turn other
  than the current claim.
- Probe `probes/stale_stop.py`: with turn 2 running, `turn.interrupt{turn: <turn1>}` → `{"turn": null}` and turn 2's
  stream stayed open; `turn.interrupt{}` stopped turn 2.
- The per-turn `Cancel` is created per `run_turn` and the `_Stop` hook is unregistered when the job ends
  (`rpc/live/engine.py:216`, `:491`), so a stop that reaches the agent late cannot carry over.
- The clients do not bind:
  - `apps/tui/src/app/app.ts:660` and `apps/tui/src/run/app.ts:660` call `turn.interrupt` with only `{session}`,
    although `this.turn.turn` is known;
  - `/stop` passes `None` (`rpc/handlers/slash.py:466`);
  - Desktop's rerun path passes no turn (`apps/desktop/src/session/live.ts:386`). Desktop's main interrupt passes
    `turn ?? null` (`:418`), and `apps/tern/src/pane.ts:444` passes it.

**Tests:**
- `tests/property/test_rpc_turn_claim.py` only ever interrupts with `None` (line 151).
- No Python or TypeScript test sends a stale turn id or covers the end-of-turn race.

**Fix (owner `hermes.rpc`, with `apps/tui` and `apps/desktop`):**
- Make `Interrupt.turn` required on the wire for user stops, with a separate explicit
  `Interrupt.scope = "session"` used only by `/stop` and shutdown.
- `apps/tui` passes the turn it is showing.
- Add a rule `interrupt(stale_turn)` to `TurnClaimMachine` with the invariant that the running claim is untouched,
  plus an e2e test: finish turn 1, queue turn 2, send the stop for turn 1, and assert turn 2 answers.

## 25. Reconnecting a stream without replaying the answer twice — holds-and-proven

**Main:**
- Text already delivered is not resent; the turn continues from the partial.
- A mid-call drop shows "⚠ Connection dropped mid tool-call; reconnecting…" and then a fresh attempt
  (`chat_completion_helpers.py:3636` and the stream-retry handler).

**Rewrite:**
- Model layer: `recovery.py:456-461`. `attempt.shown` stops a resend once text is on screen; only a call that was
  being written is reopened, behind the mark. The stored reply is the second attempt only.
- Client layer: the RPC event log with `seq` and the cursor replay.

**Tests:**
- `test_model_recovery.py::test_text_on_screen_is_never_streamed_twice`, which went red under the mutation in item 20.
- `test_a_call_broken_while_written_is_reopened_with_main_s_mark`.
- `tests/e2e/test_rpc_conversation.py::test_a_client_that_drops_mid_turn_resumes_from_its_cursor_with_nothing_lost_or_doubled`.

## 26. Telling "never sent" from "sent but no response" — partial

**Main:** the httpx/SDK exception class names the stage: `APIConnectionError` vs `APITimeoutError` vs a `ReadError`
mid-stream. The rewrite's docstring credits `main`'s `rebuild_primary_before_fallback` with keying on it; I did not
open main's code for this.

**Rewrite:**
- `model/client.py:124-131` keeps a one-element list `stage = ["connect"]`. The trace moves it to `"request"` when
  the body is sent and to `"stream"` at the headers.
- It travels as `ModelError.stage: str`, and `recovery._kind_of` (line 115) re-derives main's class names by comparing
  **message text** (`message == "Request timed out."`, `message.startswith("Provider returned an empty stream")`).
- `_words` (`client.py:166`) gives "Connection error." for both `connect` and `request`, so the user and the ladder
  treat "never reached the provider" and "sent, no answer" the same, except that `connect` tries the fallback chain
  before a rebuild (`recovery.py:523`).
- Elsewhere the right type already exists twice: `model/credentials/oauth.py:135 NotSent(OSError)` (raised only for
  connection refused or DNS, so a possibly spent refresh token is never assumed unsent), and
  `gateway/platforms/http_client.py:40,44 NotSent` / `Lost`.

**Tests:**
- The differential cases "connection reset before an answer" and "connection reset every time…fresh connection after
  6 s…" cover the `request` stage.
- No test covers a refused connect (`connect` stage) vs a reset after sending.

**Fix (owner `hermes.core`, a `net` or `dispatch` module, used by model, credentials and gateway):**
- One frozen outcome type: `Unsent(reason)`, `Unanswered(sent_at)` (body written, no status), and `Cut(after_bytes)`
  (stream started).
- `ModelError.dispatch: Dispatch` replaces `stage: str`. `_kind_of`'s text matching goes away, because main's class
  names map from the type.
- The two `NotSent` classes merge into it. The recovery ladder may resend `Unsent` at once on the same route.
  `Unanswered` counts as an attempt that may have been billed.

## 27. Reusing the same idempotency key across retries — holds-unproven (narrow scope)

**Applies narrowly.** Chat Completions, Messages, Responses and Converse accept no idempotency key for inference.
Main sends none (`openai/_base_client.py:406 _idempotency_header = None`), and its SDK retries are off
(`anthropic_adapter.py:596 max_retries=0`), so main has no key to reuse. Main's one real idempotency key in this area
is the billing charge (`agent/billing_view.py:351 new_idempotency_key`, "reuse across retries of the SAME buy"). That
is a Desktop billing feature outside theme C; the rewrite has no `/charge` client (grep finds none).

**What the rewrite sends:**
- Codex `session_id` + `x-client-request-id` = `prompt_cache_key` (`model/wire/responses.py:149-159`), xAI
  `x-grok-conv-id`, and `quirks.session_header` (`wire/chat.py:132`, `wire/anthropic.py:282`).
- All of them come from `ChatRequest.session_id`, so every resend in `Caller.complete` carries the same values.
  pi-durable does the same: a persisted `sessionId` "survives reopen, retries…".
- The user-facing idempotency key, the `turn.send` request id, belongs to theme D (item 34) and is proven there by
  `test_a_tool_turn_streams_in_order_with_carried_ids_and_a_resend_runs_nothing`.

**Fix (owner `hermes.model`):** extend `tests/integration/test_model_recovery.py` with a 503-then-200 script against
a Codex-shaped route, and assert equal affinity headers on both requests.

## 28. Checking whether a write landed before trying it again — holds-and-proven (credential refresh)

The write in this theme is spending an OAuth refresh token during a model call (`Caller._refresh`,
`recovery.py:758`).

**Main:**
- Refresh is under the auth-store lock, rereading the store and spending only a token that is still the stored one.
- `agent/credential_pool.py:1300-1335` syncs tokens "refreshed by another process" from `auth.json` instead of
  spending the refresh token again; `peer_rotation` was added in d2d1dc3745, with #70111 on adopt-on-difference.
- `agent/credential_auth_recovery.py:1-15`: "each forced refresh redeems the single-use refresh token… adopting a
  peer's rotation but never POSTing again".

**Rewrite:**
- `credentials.refresh(..., failed_access_token=…, force=True)`. If the stored access token is no longer the one the
  provider refused, a peer already refreshed and nothing is spent.
- An ambiguous failure (429, 503, unreadable 200) keeps both copies.
- `_ensure_nous` (`recovery.py:725-756`) rereads the grant under `store.lock()` and refuses with "The Nous login
  changed" when it moved.
- Inference itself writes nothing a client could look up: neither tree uses `background` / retrieve on Responses
  (grep empty). A broken stream with an unfinished call never dispatches the call (`_partial`).

**Tests:** `tests/integration/test_model_credentials.py::test_a_401_for_an_old_bearer_does_not_spend_the_peer_rotation`,
`test_a_temporary_refresh_failure_keeps_both_copies` (3 cases) and `tests/integration/test_model_auth_refresh_kill.py`
were run in the scratch copy and passed. `test_a_clean_close_mid_answer_is_a_partial_reply_whose_call_never_runs` also
covers this. No mutation was tried here.

## 29. Capping retry backoff before the math overflows — broken

**Main:**
- `agent/retry_utils.py:195-207` `jittered_backoff`:
  `delay = max_delay if (exponent >= 63 or base_delay <= 0) else min(base_delay * (2 ** exponent), max_delay)`.
- The guard has been there since the function's first commit e1befe5077 ("add jittered retry backoff"). Its intent:
  never compute a power that cannot be represented.

**Rewrite:**
- `model/recovery.py:122-125` `backoff`: `delay = min(base * 2 ** max(attempt - 1, 0), cap)`. The float times a huge
  int raises before `min` runs.
- `backoff(1024)` = 85.3 s; `backoff(1025)` raises `OverflowError: int too large to convert to float`.
- `RetryPolicy.from_config` (line 98) bounds `api_max_retries` and `auto_recovery_cycles` from below only. The same
  shape appears in the stream reopen delay (`recovery.py:466`, `HERMES_STREAM_RETRIES` unbounded) and in
  `_arm_cooldown` (`min(60 * 2 ** level, 14400)`, line 842; an int, so no overflow, but unbounded bigint growth).
- Probe `probes/backoff_overflow.py`: a `Caller` with `RetryPolicy(2000, 0)` against an always-503 send crashes with
  `OverflowError` after 1026 sends instead of giving up with a `ModelError`.
- Reaching it needs a large configured retry count, and through real waits about 17 h of outage, so it is rare but
  real. The failure is a crash in place of the classified failure words.
- Tenacity is in neither `pyproject.toml`. Its `wait_exponential` catches `OverflowError` and returns `max`, but its
  retry loop does not fit the ladder (rotation, repair, fallback, cycles), so use at most its wait functions.

**Tests:** none (`grep backoff( tests` finds only metrics and gateway backoffs).

**Fix (owner `hermes.model.recovery`):**
- A frozen `Backoff(base: Seconds, cap: Seconds, jitter: float)` whose `delay(attempt)` clamps the exponent first:
  `n = min(attempt - 1, ceil(log2(cap / base)))`.
- Use it for the ladder, the cycles and the stream reopenings.
- `RetryPolicy.from_config` also clamps `max_retries` and `recovery_cycles` to a documented ceiling, as typed config,
  and `HERMES_STREAM_RETRIES` is parsed once with a ceiling.
- A Hypothesis property: for every `attempt >= 1`, `delay` is finite and `<= cap * (1 + jitter)`.

---

## Probes and artefacts

All under `/home/dev/workspaces/_refs/tmp/harness-1213/C-model/`:

| File | What it does |
|---|---|
| `slow_provider.py`, `measure_stop.py` | Item 23 rig. Modes: stream, ttfb, silent, tool, stubborn, retry, next. |
| `results.jsonl`, `results2.jsonl` | Raw timing rows. |
| `probes/chunk_errors.py` | Item 21. |
| `probes/stale_stop.py` | Item 24. |
| `probes/failed_call_context.py` | Items 18 and 19 in the rewrite. |
| `probes/main_resume_missing.py` (`main` \| `ours`) | Item 19 in both trees. |
| `probes/backoff_overflow.py` | Item 29. |
| `tree/` + `t.sh` | Scratch copy for mutations: `_cut` no-op went red; `_checked` pass-through stayed green; `attempt.shown` guard removed went red. All mutations were restored. |
