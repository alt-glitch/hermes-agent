# held_queue: what a person's Stop held never runs by itself, across restarts

`HeldQueue.tla` models one conversation's inputs through `hermes.rpc.live.sessions.Live` and the request ledger
(`hermes.store.admissions`): send, a steer taken by the running turn at a tool boundary and landed, a person's
Stop (with or without holding the queue), the turn's end (the oldest input no Stop holds starts in the same step),
Resume, removal, a crash (memory gone, the database kept), boot (`Live.orphans`: started rows abandoned, queued
rows wait to be adopted, held as the stored holds say) and adoption (a host's resend, or `Live.recover`).

Each input is Queued (`inbox = "q"`), Held (`"h"`), Taken by the running turn (`"t"`), Sent (its turn started,
or it landed as a steer: `ledger` started/finished) or Dropped (removed: `ledger` finished, never run). The ghost
`stopHeld` is what a person's Stop held and no Resume or removal has released.

Invariants: `HeldNeverRuns` (a held input stays queued in the ledger and never starts a turn until released),
`RunsAtMostOnce` (across any number of restarts), `NothingLost` (an input waiting in the ledger is in this
process's queue or still to be adopted), `InboxIsLedger`.

| Config | Design | Verdict |
|---|---|---|
| `HeldQueue.cfg` | the rewrite after the fix below; a host that serves input between `orphans` and `recover` (the messaging gateway) | pass |
| `HeldQueueDesktop.cfg` | the RPC server (`hermes.rpc.assembly.start`: `recover` before anything is served) | pass |
| `HeldQueueOld_NoHold.cfg` | `main`'s terminal UI and classic CLI: a Stop holds nothing, the FIFO runs the next row | fail: `HeldNeverRuns` |
| `HeldQueueOld_Memory.cfg` | `main`'s desktop (`gateway/session_queue_hold.py`: "the hold is in memory: a gateway restart releases it") | fail: `HeldNeverRuns` |
| `HeldQueueGap_Taken.cfg` | the rewrite at 87288d4c0f: a steer the turn took is held only when the turn hands it back | fail: `HeldNeverRuns` |
| `HeldQueueGap_Orphans.cfg` | the rewrite at 87288d4c0f: a holds write stores the inbox's holds only, forgetting those of inputs not adopted yet | fail: `HeldNeverRuns` |

The two gaps were found by this model and reproduced on the real code before the fix
(`tests/property/test_rpc_stop_holds.py`: `test_a_steer_the_turn_took_stays_held_when_the_process_dies_while_the_turn_stops`,
`test_a_held_input_stays_held_when_another_is_taken_back_before_recovery`). The fix: a turn's taken steers live
on its `Claim` and are stored as held once a person stops it; `_holds_changed_locked` keeps the stored holds of
inputs not adopted yet; `recover` takes each orphan out as it adopts it.

Not modelled: `hermes pause` dropping a pausable input (its row finished `held`, the sender told), redirects,
notes and completions (never held), several sessions (each has its own queue and holds row).

The same rules on the real code: `tests/property/test_rpc_stop_holds.py` (Hypothesis machine over the real `Live`
and `state.db`: send, Stop, finish, take back, resume, restart with or without a resend).
