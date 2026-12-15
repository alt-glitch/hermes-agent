# gateway_session: busy follow-ups, Stop fencing, the TUI busy claim and event sequence numbers

Bug classes: GD-08 (busy follow-ups dropped or reordered), GD-09 (Stop/new generation fencing of
in-flight output), T9 (the tui_gateway `running` busy claim has many writers), T5 (event seq
stamped outside the socket's ordering lock). Reports: `notes/bugclasses/gateway-delivery.md`,
`notes/bugclasses/desktop-tui-state.md`; arch surveys `notes/arch/gateway-cron.md` §4,
`notes/arch/tui-web.md` §4.

Three spec pairs, one per state machine:

| Pair | Machine | Old cfgs | New cfg |
|---|---|---|---|
| `GatewaySession*` | one messaging chat: FIFO, steer buffer, turn, Stop, egress | `GatewaySessionOld.cfg` (GD-08), `GatewaySessionOld_Stop.cfg` (GD-09) | `GatewaySessionNew.cfg` (+ `GatewaySessionNewChart.cfg`) |
| `TuiClaim*` | one TUI session's busy claim: auto-continue kickoff, `prompt.submit`, Stop | `TuiClaimOld.cfg` (Stop clears a claim it does not own), `TuiClaimOld_Window.cfg` (check-then-claim) | `TuiClaimNew.cfg` |
| `EventSeq*` | one TUI session's event frames on one WebSocket, client cursor, replay | `EventSeqOld.cfg` (gap after replay), `EventSeqOld_Order.cfg` (reordering) | `EventSeqNew.cfg` |

## Invariant

- `FollowUpsDeliveredOnceInOrder` (`GatewaySession*`): the model receives the chat's messages in
  arrival order, each once, and when the session is at rest (no turn, nothing queued, nothing to
  send) every message that arrived was delivered to the model or cancelled by a Stop that said so.
  In `GatewaySessionNew` (harness invariant 33, the operator's hold design) a person's Stop cancels
  nothing: it holds what was queued in place, input sent after it may overtake what it holds, and
  at rest every message was delivered, is still held for the person, or was removed by them.
- `NothingHeldRuns` (`GatewaySessionNew`): nothing a Stop held reaches the model until the person
  releases it (`turn.resume`; chats `/queue`). Mutants checked by hand (2026-12-14): a turn that
  takes a held entry, and a Stop that empties the queue, both violate `FollowUpsDeliveredOnceInOrder`.
  The `chart/` drawing predates the hold (Stop, Resume and Remove are not in it).
- `NoStaleOutput` (`GatewaySession*`): once a Stop is accepted, nothing written by a turn of the
  superseded generation reaches the chat.
- `OneBusyOwner` (`TuiClaim*`): at most one turn body runs on a session's agent, and a running body
  is always covered by the session's busy claim.
- `ReplayCoversEverySeq` (`EventSeq*`): once every frame is written and the client is connected
  (live or after its replay), the client has every seq the server stamped.
- `WireInSeqOrder` (`EventSeq*`): frames reach the live socket in seq order.

## Harm

- `FollowUpsDeliveredOnceInOrder`: the chat answers "Steered into current run", but the message
  never reaches the model; it stays in the cached agent's steer buffer (it can surface at a tool
  boundary of some later turn on the same agent, `agent/turn_iteration_prep.py:291`, out of order
  and inside an unrelated turn, or vanish when the agent is evicted).
- `NoStaleOutput`: the user presses Stop, sees "Stopped", and then the stopped turn's answer is
  posted anyway, and the leftover steer starts a new turn after the Stop.
- `OneBusyOwner`: two turns run at once on one agent and one transcript (interleaved tool calls,
  one turn's history overwriting the other's), or a turn runs while the session reads idle, so
  the next prompt starts a second one.
- `ReplayCoversEverySeq`: after a reconnect the TUI/desktop silently misses a frame (here the
  turn's `message.complete`): the replay from the client's cursor returns nothing and says it is
  not truncated, so the client never re-fetches.
- `WireInSeqOrder`: the live client applies `message.complete` after a later `tool.progress`; a
  frame parked during a replay goes through `dispatchIfNewer`
  (`apps/shared/src/json-rpc-gateway.ts:1109`), which drops it because its seq is below the cursor.

## Old code ↔ actions

Paths are in the baseline at 770108ef16.

| Action | Old code | What it does |
|---|---|---|
| `MessageArrives` (gateway) | `gateway/session_ingress_burst.py:dispatch_busy_burst` (76) → `gateway/run_inbound.py:_hm_admit_to_fifo` (1328) → `_hm_busy_preempt` (814) → `gateway/run_busy.py:_resolve_busy_steer_or_redirect` (851) → `agent/interrupt_control.py:steer` (370) | with the runner holding the turn's agent, a steer is buffered ON THE AGENT and answered "steered", never admitted; any other kind becomes a durable admission row in the authority FIFO |
| `TurnStartsFromFifo` | session authority drain → `session_ingress.execute_admission` → `runner._run_agent` | the FIFO head becomes the next turn |
| `AgentTakesSteerAtToolBoundary` | `agent/turn_iteration_prep.py:_deliver_pending_steer_at_tool_tail` (282) | buffered steers join the running turn |
| `AgentFinishes` | `agent/turn_finalizer.py:_settle_leftover_steer` (651) | the buffer becomes `result["pending_steer"]`; the agent thread returns. A steer buffered after this line stays in the buffer |
| `RunnerDrains` | `gateway/run_turn.py:_run_agent_drain_pending` (1453), `_run_agent_deliver_first_response` (1513); `_release_running_agent_state` (`gateway/run_agent_cache.py:308`, called at `run_turn.py:1790`, `run_inbound.py:1480`) | a stale generation is discarded (`run_turn.py:230`); a leftover steer sends this turn's final through the queued lane first; otherwise the runner releases the agent and the waiter sends the final |
| `FinalSent` | `gateway/platforms/base.py:send_final_ledgered` (4116); queued lane `gateway/run_notifications.py:_deliver_queued_first_response` (314) | the network write; the queued lane carries and checks no generation |
| `FollowUpStarts` | `gateway/run_turn.py:_run_agent_queued_followup` (1594) | recurse into `_run_agent` with the leftover steer, same run generation |
| `StopAccepted` | `gateway/run_busy.py:_busy_stop_command` (1308) → `gateway/run_agent_cache.py:_interrupt_and_clear_session` (546), `_invalidate_session_run_generation` (477); `run_inbound.py:_hm_stop_owner_turn` (690); `interrupt_control.py:_settle_turn_end_steer` (354) | run generation + 1, hard interrupt, queued rows cancelled; the authority drain running the queued lane is not cancelled |
| `KickoffClaims` | `tui_gateway/session_auto_continue.py:_maybe_schedule_auto_continue` (58), claim at 101-106 | crash auto-continue: under `history_lock`, bail if running or a cancel is latched, else `running = True`; the kickoff thread is started without `session=`, so `_run_thread` stays unset |
| `KickoffRunsBody` | `session_auto_continue.py:111` `_ensure_active_session_slot` → `:130` `tui_gateway/prompt_turn.py:_run_prompt_submit` (1176) → `_admit_prompt_turn` (145) | the body starts on `prompt-turn-{sid}` (`prompt_turn.py:1324`) without re-checking `running` or `_turn_cancel_requested` |
| `SubmitChecks` | `tui_gateway/methods_prompt.py:934-937` | `prompt.submit` reads `running` under `history_lock`, then releases the lock |
| `SubmitClaims` | `methods_prompt.py:_claim_submit_turn` (842) → `_lock_in_submit_turn` (801, `running = True` at 831-833) | claims in a second lock section without re-reading `running`; the run thread starts the body (:1012) |
| `StopArrives` (TUI) | `tui_gateway/session_lifecycle.py:_interrupt_session_turn` (828), clear at 873-878 | latch the cancel; with no live `_run_thread` and no compaction, clear `running` itself |
| `TurnBodyEnds` | `prompt_turn.py` finally (1270-1272) | `running = False`, whoever holds the claim |
| `ThreadStamps` | `tui_gateway/server.py:write_json` (558) → `tui_gateway/event_replay.py:_stamp_event` (76) | seq + ring entry under `_replay_lock` only, then the lock is released |
| `ThreadWrites` | `server.py:575` `t.write(obj)` | the transport's own lock orders socket writes; nothing spans stamp and write |
| `SocketDrops`, `ClientReplays` | client `apps/shared/src/json-rpc-gateway.ts:recordSeq` (690); server `event_replay.py:events_since` (193) | the client keeps the highest seq it saw and replays frames above it after reconnect |

## Bounds

`GatewaySession*`: `N = 2` messages (`<<text, steer>>`) for the old cfgs and the chart; the new cfg
explores `N = 3` over every kind sequence in `{text, command, steer}^3` with one Stop.
`TuiClaim*`: one kickoff, one `prompt.submit`, at most one Stop. `EventSeq*`: two emitting
threads and one drop (old), three threads and one drop (new).

From `formal/run.sh gateway_session` (2 s for all ten runs):
`GatewaySessionOld=fail:FollowUpsDeliveredOnceInOrder (28 states); GatewaySessionOld_Stop=fail:NoStaleOutput (51 states); GatewaySessionNew=pass (3606 states); GatewaySessionNewChart=pass (43 states); TuiClaimOld=fail:OneBusyOwner (31 states); TuiClaimOld_Window=fail:OneBusyOwner (18 states); TuiClaimNew=pass (44 states); EventSeqOld=fail:ReplayCoversEverySeq (83 states); EventSeqOld_Order=fail:WireInSeqOrder (15 states); EventSeqNew=pass (138 states)`.

## Left out

- Only `busy_input_mode: steer`; the `interrupt` and `queue` modes, the adapter's own
  `_pending_messages` slot, media bursts and `/new` are not modeled (`/new` bumps the same
  generation as Stop).
- One session, one adapter, no restart: crash recovery of admission rows is `gateway_delivery`'s.
- The gateway's late-steer scavenger (`gateway/run_busy.py:265-285`) is not an action: in the
  replayed interleaving it does not run, and the replay shows the steer stranded.
- TUI: manual compaction, the WS-orphan reaper, hosted room members and more than one
  `prompt.submit` are left out. The old `TuiClaimOld.cfg` takes `prompt.submit`'s check and claim
  as one step, so its break needs the Stop; `_Window` shows the split alone.
- Event seq: ring eviction (`truncated = True`), replay epochs and the client's replay hold are
  left out; frames are opaque seqs.

## Old design counterexample

TLC: `GatewaySessionOld.cfg` violates `FollowUpsDeliveredOnceInOrder` in 6 steps (`chart-old/report.md`):

1. A text message arrives; the authority admits it to the FIFO (`admit_message`).
2. The drain starts turn 1 from the FIFO head (`_run_agent` → `run_conversation`).
3. The model gives its last reply; `_settle_leftover_steer` finds nothing buffered; the runner
   still holds the agent.
4. A steer arrives; the busy path calls `agent.steer()`, which buffers it on the agent, and the
   chat is told "Steered into current run".
5. The runner releases the session (`_release_running_agent_state`); nothing reads the buffer.
6. The final is sent. The session is idle, the FIFO is empty, and the steer never reached the model.

`GatewaySessionOld_Stop.cfg` violates `NoStaleOutput` in 7 steps (`chart-old-stop/report.md`):
text arrives, turn 1 starts, a steer is buffered, `_settle_leftover_steer` moves it to
`result["pending_steer"]`, `_run_agent_deliver_first_response` begins sending turn 1's final
through the queued lane, Stop bumps the run generation, and the queued-lane write lands anyway.

`TuiClaimOld.cfg` violates `OneBusyOwner` in 3 steps (`chart-old-claim/report.md`): the
auto-continue kickoff sets `running = True`; Stop finds no live `_run_thread` and clears
`running`; the kickoff gets its slot and starts the body, which checks nothing. A body runs with
`running = False`.

`TuiClaimOld_Window.cfg` violates `OneBusyOwner` in 4 steps (`chart-old-claim-window/report.md`):
`prompt.submit` reads `running = False` and releases the lock; the kickoff claims and starts its
body; `prompt.submit` claims without re-reading and starts a second body.

`EventSeqOld.cfg` violates `ReplayCoversEverySeq` in 6 steps (`chart-old-seq/report.md`): the
turn thread stamps `message.complete` seq 1; a tool thread stamps `tool.progress` seq 2 and writes
it (client cursor 2); the socket drops; seq 1 is written to the dead socket; the client
reconnects and replays from 2, getting nothing. `EventSeqOld_Order.cfg` violates `WireInSeqOrder`
in 4 steps: the same two stamps, then the writes in the order 2, 1.

## Replay on the real old code

```
V=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin
BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/gateway_session/home-$RANDOM \
  /home/dev/workspaces/_refs/b.sh $V/python formal/gateway_session/replay_old.py
```

Each section runs in its own subprocess with its own `HERMES_HOME`. Real code: `GatewayRunner`,
`DiscordAdapter`, the session authority with its SQLite admission store, the real
`InterruptControlMixin` steer buffer and `_settle_leftover_steer`, the tui_gateway server
(`prompt.submit` through `handle_request`, `_maybe_schedule_auto_continue`,
`_interrupt_session_turn`, `write_json`, `event_replay`). Patched: the model (a fake agent whose
`run_conversation` records what reached it and waits for the replay), the network (context-length
lookup, `DiscordAdapter.send`, the TUI stdout pipe, a fake WebSocket that can drop), and the
interleaving (a wrapper that pauses, then calls the real function, at the line where the model
splits a step: `_record_delivery_obligation`, `_ensure_active_session_slot`, `_claim_submit_turn`,
right after `_stamp_event`). Output (trimmed):

```
=== A: GatewaySessionOld.cfg -> FollowUpsDeliveredOnceInOrder
3. AgentFinishes: turn_finalizer._settle_leftover_steer ran (nothing buffered); runner still holds the agent: True
      chat <- '⏩ Steered into current run. Your message arrives after the next tool cal'
5. RunnerDrains: _release_running_agent_state; session running: False
6. FinalSent: model received ['first']; agent._pending_steer still holds 'Gateway message origin ...'; admission rows [('m1', TERMINAL)]
=== B: GatewaySessionOld_Stop.cfg -> NoStaleOutput
5. RunnerDrains: _run_agent_deliver_first_response -> send_final_ledgered for turn 1 (run generation 1), paused before the write
      chat <- '⚡ Stopped. You can continue this session.'
6. StopAccepted: /stop -> _invalidate_session_run_generation; run generation 1 -> 2
7. FinalSent: the chat after the Stop reply: ["answer to 'first'"]
   and the leftover steer reached the model after Stop: ['...also check the logs']
=== C: TuiClaimOld.cfg -> OneBusyOwner
2. StopArrives: _interrupt_session_turn (no live _run_thread) -> running=False, _turn_cancel_requested=True
3. KickoffRunsBody: _run_prompt_submit -> _admit_prompt_turn -> run_conversation('[System note: Your previous turn'); running=False
   consequence: prompt.submit -> {'status': 'streaming', 'user_row_id': 1}; concurrent run_conversation calls on one agent: 2
=== C2: TuiClaimOld_Window.cfg -> OneBusyOwner
4. SubmitClaims: _lock_in_submit_turn set running=True without re-reading it -> {'status': 'streaming', ...}; concurrent run_conversation calls: 2
=== D: EventSeqOld.cfg -> ReplayCoversEverySeq
5. ThreadWrites(turn): written to the dead socket; wire [('tool.progress', 2)]
6. ClientReplays: events_since(2) -> [], truncated=False
=== D2: EventSeqOld_Order.cfg -> WireInSeqOrder
4. ThreadWrites(turn): wire [('tool.progress', 2), ('message.complete', 1)]

REPRODUCED: FollowUpsDeliveredOnceInOrder (GatewaySessionOld.cfg), NoStaleOutput (GatewaySessionOld_Stop.cfg), OneBusyOwner (TuiClaimOld.cfg), OneBusyOwner (TuiClaimOld_Window.cfg), ReplayCoversEverySeq (EventSeqOld.cfg), WireInSeqOrder (EventSeqOld_Order.cfg) on the real baseline code
```

Verdict: all six counterexamples reproduced on the real baseline code (exit 0).

## Design rule

1. **One inbox per session, nothing else holds input.** Every inbound message, whatever its kind
   and whether a turn runs, is appended once as a typed entry (`Text | Command | Steer`) to the
   session's ordered inbox. There is no agent-side steer buffer. The inbox is consumed at one
   point under the session lock: an idle session takes the head as its next turn; a running turn,
   at a tool boundary, takes the head only if it is a `Steer`; a settled turn takes nothing, so a
   late steer waits for the next turn, in order. `GatewaySessionNew.tla`: `MessageArrives` is one
   `Append`; `TurnTakesInboxHead`, `TurnTakesSteerAtToolBoundary` are the only consumers.
2. **Every outbound write carries its turn's generation; the one egress drops a stale one.** Stop
   bumps the generation and cancels the entries admitted before it, and the egress compares the
   write's generation with the session's in the same critical section that Stop's bump takes.
   `GatewaySessionNew.tla`: `FinalSent` appends only when `out = gen`.
3. **The busy claim is an owner token, not a bool.** `acquire()` is a compare-and-set
   none → me (the loser takes the busy path, it never overwrites); `release()` is a no-op unless
   the caller holds the current token; Stop marks the holder cancelled and never clears the token
   itself; a holder re-checks its token (current, not cancelled) under the same lock when its body
   would start. `TuiClaimNew.tla`: `SubmitClaims` is the CAS, `KickoffAbandons`, owner-only
   release in `TurnBodyEnds`.
4. **Stamp, ring append and socket write are one step.** Each session has one writer; seq
   assignment, the replay-ring append and the hand-off to the socket happen under the lock that
   already orders that socket's writes, so wire order equals seq order and a frame written to a
   dead socket is still in the ring above any cursor. `EventSeqNew.tla`: `ThreadEmits`.

ARCHITECTURE.md maps: layer 4 "`gateway` owns sessions: one authority … `tui_gateway` is the RPC
transport to it, not a second owner" (rules 1 and 3: the inbox and the busy token live in the
authority, and the TUI's `session["running"]` disappears), and "Session identity is carried end
to end as ids and sequence numbers" (rules 2 and 4). ARCHITECTURE.md should name the session
`Inbox`, the busy owner token, the generation-checked egress and the per-session writer as
layer-4 elements.

## New design chart

`chart/chart.mmd` (from `GatewaySessionNewChart.cfg`, 43 states). The view hides only the
end-state no-op `Done`; steps that stay in one chart state are not drawn (a message arriving or a
steer taken while a turn runs):

```mermaid
stateDiagram-v2
  s0: Idle
  s1: Idle, a message is queued
  s2: Turn running
  s3: Last model reply given, turn not yet released
  s4: Turn stopped, winding down
  s5: Turn over, its reply waits to be sent
  s6: Turn over, a reply from before Stop waits
  [*] --> s0
  s0 --> s1: a message arrives and joins the inbox
  s1 --> s2: the next queued message starts a turn
  s2 --> s3: the model gives its last reply
  s2 --> s4: you send Stop
  s3 --> s4: you send Stop
  s3 --> s5: the turn ends#59; its reply is stamped with its generation
  s4 --> s6: the turn ends#59; its reply is stamped with its generation
  s5 --> s0: the reply is sent
  s6 --> s0: the send is refused: generation changed
  s5 --> s1: the reply is sent
  s5 --> s2: the next queued message starts a turn
  s6 --> s1: the send is refused: generation changed
  s6 --> s2: the next queued message starts a turn
```

`chart-claim/chart.mmd` (`TuiClaimNew.cfg`, 44 states). Not drawn because they stay in one chart
state: Stop marking the holder cancelled, and a `prompt.submit` that loses the CAS and queues
while a turn runs:

```mermaid
stateDiagram-v2
  s0: No turn
  s1: Auto-continue holds the claim, waiting for its slot
  s2: prompt.submit saw the session idle
  s3: Auto-continue turn running
  s4: Your turn running
  [*] --> s0
  s0 --> s1: auto-continue claims the session
  s0 --> s2: you submit a prompt#59; the session reads idle
  s1 --> s3: auto-continue gets its slot and starts the turn
  s2 --> s4: prompt.submit claims and starts the turn
  s2 --> s1: auto-continue claims the session
  s1 --> s0: auto-continue sees the Stop and lets go
  s3 --> s0: a turn ends
  s4 --> s0: a turn ends
  s1 --> s2: auto-continue sees the Stop and lets go
  s3 --> s2: a turn ends
```

`chart-seq/chart.mmd` (`EventSeqNew.cfg`, 138 states; frames written in one chart state are not drawn):

```mermaid
stateDiagram-v2
  s0: Connected, nothing sent yet
  s1: Connected, the client has every frame
  s2: Socket dropped
  s3: Reconnected, nothing sent yet
  s4: Reconnected, the client has every frame
  [*] --> s0
  s0 --> s1: a frame gets its seq and is written, in one locked step
  s0 --> s2: the socket drops
  s1 --> s2: the socket drops
  s2 --> s3: the client reconnects and replays from its last seq
  s2 --> s4: the client reconnects and replays from its last seq
  s3 --> s4: a frame gets its seq and is written, in one locked step
```

## Property test

- GD-08: Hypothesis `RuleBasedStateMachine` over the rewrite's session authority with a fake
  agent: rules `inbound(kind ∈ {text, command, steer})`, `tool_boundary`, `agent_finishes`,
  `turn_ends`, `stop`. Invariant: the model's received ids are strictly increasing, and at rest
  every arrived id was received or cancelled with a notice.
- GD-09: same machine plus a fake chat whose writes can be delayed past a generated `stop()`;
  every chat write after the Stop reply carries the current generation.
- T9: Hypothesis stateful test over the busy owner token with real threads paused at generated
  points (auto-continue kickoff, `prompt.submit`, Stop, body end): at most one body runs and a
  running body always holds the current token.
- T5: Hypothesis stateful test with K emitting threads, a fake socket that can drop and
  reconnect, and a client model with a cursor: wire seqs strictly increase, and after every
  reconnect replay the client holds every stamped seq (or the replay says truncated).

## Coverage

Baseline 770108ef16: `gateway/session_ingress_burst.py`, `gateway/run_inbound.py`
(`_hm_admit_to_fifo`, `_hm_busy_preempt`, `_hm_stop_owner_turn`), `gateway/run_busy.py`
(`_resolve_busy_steer_or_redirect`, `_busy_stop_command`), `gateway/run_turn.py`
(`_run_agent_drain_pending`, `_run_agent_deliver_first_response`, `_run_agent_queued_followup`),
`gateway/run_agent_cache.py`, `gateway/run_notifications.py`, `gateway/platforms/base.py`
(`send_final_ledgered`), `agent/interrupt_control.py`, `agent/turn_finalizer.py`,
`agent/turn_iteration_prep.py`; `tui_gateway/session_auto_continue.py`, `methods_prompt.py`,
`prompt_turn.py`, `session_lifecycle.py`, `server.py` (`write_json`), `event_replay.py`;
`apps/shared/src/json-rpc-gateway.ts`.

Regenerate (from `formal/gateway_session/`, statechart from a scratch dir holding copies of the
spec, cfg, `view.mjs` and `formal/_lib/*.tla`, since the specs extend `Sequences`/`FiniteSets`):

```
formal/run.sh gateway_session
JAVA=... TLA2TOOLS=... statechart GatewaySessionNew.tla --config GatewaySessionNewChart.cfg --view view.mjs --out chart
JAVA=... TLA2TOOLS=... statechart TuiClaimNew.tla --config TuiClaimNew.cfg --view view.mjs --out chart-claim
JAVA=... TLA2TOOLS=... statechart EventSeqNew.tla --config EventSeqNew.cfg --view view.mjs --out chart-seq
JAVA=... TLA2TOOLS=... statechart GatewaySessionOld.tla --config GatewaySessionOld.cfg --view view.mjs --out chart-old
(likewise chart-old-stop, chart-old-claim, chart-old-claim-window, chart-old-seq, chart-old-seq-order)
```
