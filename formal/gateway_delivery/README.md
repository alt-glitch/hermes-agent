# gateway_delivery: inbound dedupe, ambiguous outbound writes and the bot-token lock

Bug classes: GD-04 and GD-11 (inbound dedupe across adapter replacement), GD-06 (ambiguous
outbound write), GD-13 (one process per bot token), with PM-01 / PID-1 (liveness judged from
file content). Reports: `notes/bugclasses/gateway-delivery.md`, `pm-update-install.md`,
`cron-time-misc.md`; arch survey `notes/arch/gateway-cron.md` §4.3.

## Invariant

- `MessageIdActsOnce` (`InboundDedupe*`): one platform message id starts at most one turn and is
  answered at most once, through a redelivery, an adapter replacement and a restart.
- `FinalShownExactlyOnce` (`OutboundWrite*`): once the turn counts its answer delivered, the chat
  shows every part of the answer exactly once: no part twice, no part missing.
- `OneHolderPerToken` (`TokenLock*`): at most one live process believes it holds a bot token's
  scoped lock. `CrashedHolderReclaimed` (temporal, checked on the new design): whenever no live
  process holds the lock, one eventually does, so a dead holder never keeps the token.

## Harm

- `MessageIdActsOnce`: a platform redelivery that lands while the turn runs gets the same answer
  posted twice in the chat (and, in the default `interrupt` mode once the agent is up, it
  redirects the running turn with the same text instead).
- `FinalShownExactlyOnce`: the user sees part of the answer twice, and nothing marks it as a
  possible duplicate (`delivery_uncertain=False`, `final_content_delivered=True`).
- `OneHolderPerToken`: two gateways serve one bot token at once, which is what the lock exists to
  prevent: both connect, poll and send with the same credential (two Telegram `getUpdates`
  pollers conflict with 409 and each sees only some updates).

## Old code ↔ actions

Paths are in the baseline at 770108ef16.

| Action | Old code | What it does |
|---|---|---|
| `AdapterDropsDuplicate` | `plugins/platforms/whatsapp_cloud/adapter.py:WhatsAppCloudAdapter._dedup_wamid` (790) | the instance's `_seen_wamids` (an `OrderedDict`, :213) has the id: dropped |
| `AuthorityAdmitsNewRow` | `_ingest_message` (837) → runner → `gateway/session_ingress.py:admit_message` (46) → `gateway/session_authority.py:_admit_native_write` (846) | cache miss; the row commits under `UNIQUE(principal_id, target_session_id, request_id)` (`persistence/sqlite/_schema_ddl.py:335`); the caller waits on it |
| `AuthorityJoinsLiveRow` | `gateway/session_ingress_media.py:reconcile_native_retry` (241), `session_ingress.py:87-88`, `:110` | a redelivery resolves to the queued/started row; `waiters.setdefault(admission_id)` adds a second caller awaiting the same reply |
| `AuthorityDropsSettledRow` | `session_ingress.py:84` | a redelivery of a terminal row returns None |
| `AuthorityPausesUnknownRow` | `session_ingress.py:106` | a redelivery of a row lost mid-run gets the pause notice |
| `DrainStartsTurn` | `persistence/sqlite/authority/admissions.py:claim` (86) | queued → started; the drain runs the turn |
| `TurnFinishes` | `gateway/platforms/base.py:send_final_ledgered` (4116), `gateway/platforms/base_delivery_ledger.py:ledger_bracket` (20) | every waiting handler sends the reply it got, on the CURRENT transport |
| `ReconnectReplacesAdapter` | `gateway/run_adapters.py:_handle_adapter_fatal_error_impl` (383), `_reconnect_failed_platform` (834, carry at 873), `_install_reconnected_adapter` (938); `gateway/platforms/helpers.py:carry_inbound_dedup` (79-90) | a NEW adapter is seeded only from predecessor attributes that are `MessageDeduplicator`s (:89) |
| `ProcessRestarts` | `gateway/session_authority.py:initialize_session_authority`, `admissions.recover` (1881) | memory gone; a started row of the old epoch becomes unknown |
| `PreviewSendLands` | `gateway/stream_consumer_transport.py:_first_send` (494, `_last_sent_text = text` at 523) | the preview's first send is acked |
| `FinalEditLands` | `_edit_existing` (535, :578) | the finalize edit is acked; `_last_sent_text` moves |
| `FinalEditTimesOutButLands`, `FinalEditDoesNotLand` | `_edit_existing` → `_on_edit_failure` (615) → `_enter_fallback_mode(self._visible_prefix())` (692) | any failed edit, timed out or refused, sets the seen prefix to the last ACKED text (`stream_consumer_fallback.py:_visible_prefix`, 81); only first sends treat a timeout as shown (`_hold_ambiguous_first_send`, 582) |
| `StripEditLands`, `StripEditDoesNotLand` | `stream_consumer_fallback.py:_try_strip_cursor` (520), called at transport :696 | edit the preview back to that prefix |
| `TailSendLands` | `gateway/stream_consumer.py:_finalize_edit_path` (1034) → `_send_fallback_final` (207) → `_continuation_text` (95), `_mark_final_delivered` (308) | send the answer after the prefix as a new message; the turn counts as delivered |
| `ReadsNoLock`, `ReadsEmptyLock`, `ReadsLiveHolder`, `ReadsDeadHolder` | `gateway/status.py:_acquire_scoped_lock_at` (1497, read at 1516); `gateway/status_scoped_locks.py:_scoped_lock_record_is_stale` (91) | read the JSON record: none / empty / live owner (return False, :1531) / dead owner |
| `UnlinksEmptyLock` | `status.py:1519` | "previous process died between O_EXCL create and json.dump()": unlink whatever is at the path |
| `TombstonesStaleLock` | `status.py:1538` | `os.replace(lock_path, tombstone)`, then unlink the tombstone |
| `CreatesLockFile`, `CreateFindsLock` | `status.py:_write_json_excl` (1046), :1541-1543 | `os.open(O_CREAT\|O_EXCL)`; FileExistsError returns False |
| `WritesRecord` | `status.py:1049`, :1544 | `json.dump` into the inode it opened, even if unlinked since; returns True |
| `RefusedRetries`, `Crashes` | the adapter's reconnect retry; SIGKILL/OOM | |

## Bounds

One message id, delivered twice, 2 adapter instances, one swap or restart. A two-part answer,
`MaxFaults = 2` writes without an ack. 2 processes, 1 crash, `MaxInodes = 3` lock files
(`TokenLockOld.cfg` sets `CHECK_DEADLOCK FALSE`: a racer that would need a fourth file stops at
the bound). `TokenLockNew.cfg` checks `CrashedHolderReclaimed` under weak fairness per process.
`formal/run.sh gateway_delivery`:

```
ok    gateway_delivery         InboundDedupeOld=fail:MessageIdActsOnce (33 states); InboundDedupeNew=pass (16 states); OutboundWriteOld=fail:FinalShownExactlyOnce (11 states); OutboundWriteNew=pass (23 states); TokenLockOld=fail:OneHolderPerToken (98 states); TokenLockNew=pass (56 states) 22s
```

## Left out

- Inbound: the busy policy itself (`interrupt`/`steer`/`queue`, owned by `formal/gateway_session/`);
  the model takes the path where the redelivery reaches `admit_message`. Cache loss by TTL expiry
  (`MessageDeduplicator`, 300 s) or FIFO eviction (5,000 wamids) during a long turn has the same
  shape as the swap and is not a separate action. Slash commands bypass the authority
  (`run_inbound.py:1309`) and are GD-10's; edited messages (`:edit:<rev>` request ids) and GD-05's
  digest conflicts are not modeled.
- Outbound: the old spec gives the first send and the tail send an ack every time. Their timeouts
  go through `_uncertain_send_fully_shown` and the delivery ledger's marked redelivery, which the
  old spec does not model; the new spec lets every write fail. Overflow splitting (GD-07), flood
  backoff, native/draft transports, cursor text and the gateway's own fresh-final fallback (not
  reached on these paths: the consumer reports the final delivered) are left out.
- Token lock: pid reuse and PID namespaces (PID-1, PM-01). The old model judges a recorded owner's
  liveness correctly, so the race needs no wrong verdict. Self-reacquire by own pid, `--replace`
  takeover and release are left out.

## Old design counterexample

TLC: `Invariant MessageIdActsOnce is violated`, `Invariant FinalShownExactlyOnce is violated`,
`Invariant OneHolderPerToken is violated`. Shortest paths from `chart-old/*/report.md`:

`MessageIdActsOnce` (5 steps):
1. wamid X reaches A1: `_dedup_wamid` records it; `admit_message` commits a queued row.
2. The drain claims the row and starts the turn.
3. A1 fails; `_reconnect_failed_platform` builds A2; `carry_inbound_dedup` copies nothing (the
   cache is an `OrderedDict`).
4. The platform redelivers X to A2: cache miss; `reconcile_native_retry` finds the running row and
   `admit_message` adds a second waiter.
5. The turn ends: both waiting handlers send the reply. Answered twice.

`FinalShownExactlyOnce` (4 steps):
1. The preview send of part 1 is acked (`_last_sent_text` = part 1).
2. The finalize edit to the whole answer times out after it landed: fallback with prefix part 1.
3. `_try_strip_cursor`'s edit back to part 1 fails: the preview keeps the whole answer.
4. `_send_fallback_final` sends part 2 as a new message and marks the final delivered: part 2 is
   on screen twice.

`OneHolderPerToken` (7 steps):
1. P1 reads the lock path: no file.
2. P1 `os.open(O_CREAT|O_EXCL)` creates it, empty; P1 has not dumped its record yet.
3. P2 reads an empty file (`_read_json_file` → None, `exists()` True).
4. P2 unlinks it as a dead process's leftover.
5. P2 creates its own file with O_EXCL.
6. P1 dumps its record into its now-unlinked inode; `acquire_scoped_lock` returns True.
7. P2 dumps its record; `acquire_scoped_lock` returns True. Both serve the token.

## Replay on the real old code

```
V=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin
BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/gateway_delivery/home-$RANDOM \
  /home/dev/workspaces/_refs/b.sh $V/python formal/gateway_delivery/replay_old.py
```

Real `GatewayRunner`, `SessionAuthority` and SQLite store, real `WhatsAppCloudAdapter`s built by
the runner's adapter factory, connected, failed and reconnected through the runner's own fatal
and reconnect code; real `GatewayStreamConsumer`; real `gateway.status.acquire_scoped_lock` in two
child processes. Patched (true externals only, listed in the script's docstring): the Graph API
behind the adapters' `httpx.AsyncClient` and the webhook socket bind; `GatewayRunner._run_agent`
(the model provider, which holds the first turn open until the redelivery is in); the platform's
send/edit answers for the stream consumer; a wait at the line between `os.open(O_EXCL)` and
`json.dump` in each lock racer. Output (inodes and pids vary):

```
MessageIdActsOnce (InboundDedupeOld, case inbound):
  busy_input_mode='queue', adapter cache type: OrderedDict
  1. X arrives and is admitted: A1._dedup_wamid records wamid.X (A1 cache=['wamid.X']); admit_message commits the row [('wamid.X', 'queued')]
  2. the turn starts: the drain claims the row [('wamid.X', 'started')]; _run_agent called 1x, the model has not answered yet
  3. the reconnect watcher installs a new adapter: A1's fatal error queued it and disconnected A1 (A1 http client=None); _reconnect_failed_platform built and connected WhatsAppCloudAdapter A2 (installed=True); carry_inbound_dedup(A1, A2) left A2 cache=[] (it copies only MessageDeduplicator attributes)
  4. the platform redelivers wamid.X: A2._dedup_wamid admits it (A2 cache=['wamid.X']); admit_message resolves it to the same row [('wamid.X', 'started')] and A2's handler waits on it (1 pending A2 task); _run_agent still called 1x
  5. the turn ends and its reply is sent: row [('wamid.X', 'terminal')]; _run_agent called 1x; Graph API received 'the answer to X' 2x (through ['A2', 'A2'])
FinalShownExactlyOnce (OutboundWriteOld, case outbound):
  1. PreviewSendLands: consumer calls adapter.send('alpha ') -> acked
  2. FinalEditTimesOutButLands: consumer calls adapter.edit_message(m1, 'alpha beta ', finalize=True) -> timed out after it landed
  3. StripEditDoesNotLand: consumer calls adapter.edit_message(m1, 'alpha ', finalize=False) -> refused
  4. TailSendLands: consumer calls adapter.send('beta ') -> acked
     chat shows ['alpha beta ', 'beta ']; final 'alpha beta '; final_content_delivered=True, delivery_uncertain=False
     shown more than once: ['beta']; missing: []
OneHolderPerToken (TokenLockOld, case lock):
  1. P1 finds no lock file: _read_json_file -> None (exists=False)
  2. P1 creates the lock file (O_EXCL): os.open made inode 24659909, P1 is about to json.dump; on disk: inode 24659909, empty
  3. P2 reads an empty lock file: _read_json_file -> None (exists=True)
  4. P2 unlinks the lock file: _unlink_quietly removed inode 24659909 ("previous process died between O_EXCL create and json.dump()")
  5. P2 creates the lock file (O_EXCL): os.open made inode 24660298; on disk: inode 24660298, empty
  6. P1 writes its record: json.dump into inode 24659909 (links=0); acquire_scoped_lock returned True in pid 2530900
  7. P2 writes its record: acquire_scoped_lock returned True in pid 2531082; on disk: inode 24660298, record pid 2531082
     both processes hold the telegram-bot-token lock for one token: True
REPRODUCED: MessageIdActsOnce
REPRODUCED: FinalShownExactlyOnce
REPRODUCED: OneHolderPerToken
```

Verdict: all three reproduced on the real code. Two corrections to the reports came out of it:

- GD-04's "confirmed" is adapter-level only. End to end, the session authority's durable row
  already dedupes a redelivered id: a redelivery after the turn settled starts no turn and sends
  nothing (`/home/dev/workspaces/_refs/tmp/formal/gateway_delivery/probe/dedupe_probe.py idle`:
  `_run_agent` called once, one answer), and the baseline's own
  `tests/gateway/test_native_redelivery_after_restart.py` shows the restart case answered once. So
  turns stay at one. The real harm is the second WAITER: a redelivery while the turn runs is
  answered twice. The retired adapter's disconnect does not mask it, because finals go out on the
  current transport (`ledger_bracket`), so both copies leave through A2.
- The replay sets `display.busy_input_mode: queue`. Under the default `interrupt`
  (`hermes_cli/config_defaults.py:815`) the same admission is reached while the turn is still
  being set up (`turn.agent` is the pending sentinel, `run_inbound.py:830`). Once an agent is
  registered, the redelivery instead redirects the running turn with the same text (`:834-837`).
  That redirect path is reasoned from the code, not replayed (it needs a live agent).

## Design rule

- Inbound: an inbound is admitted by inserting its keyed record (platform, bot, chat, message id)
  into the gateway's one store before dispatch. An insert that hits the key ends there, whatever
  the row's state, and no caller ever waits on another caller's row. The reply belongs to the
  admission: the drain sends it once, as an outbound write keyed by the admission id. Adapters
  hold no dedupe state, so a swap moves nothing. `InboundDedupeNew.tla` encodes this as
  `GatewayAdmitsNewKey` / `GatewayDropsKnownKey` and one `answers + 1` per `TurnFinishes`. This is
  ARCHITECTURE.md layer 4 ("session identity is carried end to end as ids"). It must add that the
  admission row, not the inbound caller, owns its reply.
- Outbound: every egress write carries an idempotency key and ends in exactly one of {acked,
  refused, unknown}. What the sender knows the chat shows moves only on an ack or a read-back. An
  unknown write is resolved by reading back the platform's state for its key (or re-issuing the
  same idempotent keyed write) before the next write is chosen, never by a write that guesses its
  fate. A keyed send never makes a second message for its key. `OutboundWriteNew.tla` encodes
  this as `known` plus the `ReadBack*` actions, with every write fallible. ARCHITECTURE.md layer 4
  must add a per-adapter `resolve(key)` contract: Matrix txn ids, Discord `nonce` with
  `enforce_nonce`, an edit to the same content as a probe for edits. An adapter that cannot
  resolve a key must say so, and its unknown writes fall back to GD-06's marked-duplicate rule.
  For those adapters exactly-once cannot be promised.
- Token lock: the lock is a `hermes_core.proc` `Lease`: an exclusive non-blocking `flock` on a
  per-token file that is opened with O_CREAT and never unlinked or renamed. The kernel releases it
  when the holder dies. The `ProcessId` record (pid and start time) is written while holding the
  flock and is diagnostic text only; no decision reads it. `TokenLockNew.tla` encodes this as
  `flock` (granted to one process, freed by `Crashes`), and checks `OneHolderPerToken` and
  `CrashedHolderReclaimed`. ARCHITECTURE.md lists `Lease` in `hermes_core.proc`. It should state
  that a `Lease` is a kernel lock on a never-unlinked file, and that `ProcessId` serves
  diagnostics and signalling, never lock validity.

## New design chart

`chart/InboundDedupe/chart.mmd`:

```mermaid
---
title: "Gateway delivery at the platform boundary"
---
stateDiagram-v2
  direction LR
  state "At the same time" as all {
    state "Message X" as r0 {
      s0: not received
      s1: queued
      s2: turn running
      s3: answered once
      s4: lost mid-turn, paused
      [*] --> s0
      s0 --> s1: X arrives and is admitted
      s1 --> s2: the turn starts
      s2 --> s3: the turn ends and its reply is sent
      s2 --> s4: the gateway restarts [when first adapter]
    }
    --
    state "Receiving adapter" as r1 {
      s5: first adapter
      s6: replacement adapter
      [*] --> s5
      s5 --> s6: the gateway restarts or the reconnect watcher installs a new adapter
    }
  }
```

`chart/OutboundWrite/chart.mmd`:

```mermaid
---
title: "Gateway delivery at the platform boundary"
---
stateDiagram-v2
  s0: Streaming: preview shows nothing
  s1: Preview sent: preview shows part 1
  s2: Preview send unknown, reading back: preview shows nothing
  s3: Preview send unknown, reading back: preview shows part 1, believed nothing
  s4: Answer delivered: preview shows the whole answer
  s5: Edits over, tail pending: preview shows part 1
  s6: Final edit unknown, reading back: preview shows part 1
  s7: Final edit unknown, reading back: preview shows the whole answer, believed part 1
  s8: Tail send unknown, reading back: preview shows part 1
  s9: Answer delivered: preview shows part 1, a second message shows part 2
  s10: Tail send unknown, reading back: preview shows part 1, a second message shows part 2
  [*] --> s0
  s0 --> s1: the preview send is acked
  s0 --> s2: the preview send times out and was lost
  s0 --> s3: the preview send times out but landed
  s1 --> s4: the final edit is acked
  s1 --> s5: the final edit is refused
  s1 --> s6: the final edit times out and was lost
  s1 --> s7: the final edit times out but landed
  s2 --> s0: read back the preview's key
  s3 --> s1: read back the preview's key
  s5 --> s8: the tail send times out and was lost
  s5 --> s9: the tail is sent as a new message
  s5 --> s10: the tail send times out but landed
  s6 --> s1: read back the preview's content
  s7 --> s4: read back the preview's content
  s8 --> s5: read back the tail's key
  s10 --> s9: read back the tail's key
```

`chart/TokenLock/chart.mmd`:

```mermaid
---
title: "Gateway delivery at the platform boundary"
---
stateDiagram-v2
  s0: Lease free, both gateways starting
  s1: Lease free, one gateway dead, the other starting
  s2: One gateway holds the lease, writing its record, the other starting
  s3: One gateway holds the lease, serving the token, the other starting
  s4: One gateway holds the lease, writing its record, the other dead
  s5: One gateway holds the lease, serving the token, the other dead
  s6: One gateway holds the lease, writing its record, the other refused
  s7: One gateway holds the lease, serving the token, the other refused
  s8: Lease free, one gateway dead, the other refused earlier
  [*] --> s0
  s0 --> s1: the gateway without the lease dies
  s0 --> s2: a gateway takes the flock
  s2 --> s3: the holder writes its record
  s2 --> s1: the holder dies, the kernel frees the lease
  s2 --> s4: the gateway without the lease dies
  s1 --> s4: a gateway takes the flock
  s3 --> s1: the holder dies, the kernel frees the lease
  s3 --> s5: the gateway without the lease dies
  s2 --> s6: a gateway finds the flock taken
  s4 --> s5: the holder writes its record
  s3 --> s7: a gateway finds the flock taken
  s6 --> s2: the refused gateway retries
  s6 --> s7: the holder writes its record
  s6 --> s8: the holder dies, the kernel frees the lease
  s6 --> s4: the gateway without the lease dies
  s7 --> s3: the refused gateway retries
  s7 --> s8: the holder dies, the kernel frees the lease
  s7 --> s5: the gateway without the lease dies
  s8 --> s1: the refused gateway retries
```

Steps not drawn: the end-state no-ops (`Quiet`, `Delivered`, `HolderServes`, hidden by the view).
These steps stay inside one chart state: a redelivery dropped at the stored key
(`GatewayDropsKnownKey`); refused writes that are retried and read-backs that time out
(`PreviewSendRefused`, `TailSendRefused`, `ReadBackTimesOut`); `OpensLeaseFile`.

## Property test

- GD-04 / GD-11: Hypothesis `RuleBasedStateMachine` against the rewrite's gateway ingress with a
  recording fake transport, parametrized over every adapter class. Rules: `deliver(id)`,
  `redeliver(id)` (at any point, including while the turn runs), `swap_adapter()` (fatal error →
  reconnect), `restart()` (new gateway on the same store), `advance(dt)` past every cache TTL,
  `turn_finishes()`. Invariant: per message id, turns started ≤ 1 and answers posted ≤ 1.
- GD-06: Hypothesis over the egress delivery state machine with a fake chat that honours
  idempotency keys and answers read-backs. Generate delta lists, a max length in {60, 120, 4096},
  and an outcome script per write and per read-back in {acked, refused, unknown_landed,
  unknown_lost}. Invariant: once the delivery is settled, the visible concatenation equals the
  final exactly once, and "delivered" implies it is visible. The baseline shrink
  (`["alpha ", "beta "]`, `[acked, unknown_landed edit, refused edit]`) is a pinned example.
- GD-13: Hypothesis stateful test with real files and real child processes calling
  `Lease.acquire(token)`. Rules: `start(p)` paused at generated points (open, flock, record
  write), `kill(p)` with SIGKILL, `retry(p)`. Invariant: at most one live process holds an
  acquired lease, and after the holder is killed the next `acquire` succeeds. The baseline
  interleaving (P1 created, P2 read-unlink-create, P1 dump, P2 dump) is a pinned example.

## Coverage

Baseline 770108ef16: `gateway/platforms/helpers.py:carry_inbound_dedup`;
`plugins/platforms/whatsapp_cloud/adapter.py:WhatsAppCloudAdapter._dedup_wamid`,
`_ingest_message`, `connect`, `disconnect`, `send`; `gateway/run_adapters.py:_handle_adapter_fatal_error_impl`,
`_reconnect_queue_entry`, `_reconnect_failed_platform`, `_install_reconnected_adapter`;
`gateway/session_ingress.py:admit_message`; `gateway/session_authority.py:admit_native`,
`_admit_native_write`, `initialize_session_authority`; `gateway/session_ingress_media.py:reconcile_native_retry`;
`gateway/platforms/base.py:send_final_ledgered`; `gateway/platforms/base_delivery_ledger.py:ledger_bracket`;
`gateway/stream_consumer.py:_finalize_turn`, `_finalize_edit_path`;
`gateway/stream_consumer_transport.py:_first_send`, `_edit_existing`, `_on_edit_failure`,
`_hold_ambiguous_first_send`; `gateway/stream_consumer_fallback.py:_visible_prefix`,
`_continuation_text`, `_send_fallback_final`, `_try_strip_cursor`;
`gateway/status.py:acquire_scoped_lock`, `_acquire_scoped_lock_at`, `_write_json_excl`;
`gateway/status_scoped_locks.py:_scoped_lock_record_is_stale`.

Regenerate (from this directory, `JAVA` and `TLA2TOOLS` as in `formal/run.sh`):

```
../run.sh gateway_delivery
rm -rf chart chart-old
for m in InboundDedupe OutboundWrite TokenLock; do
  statechart ${m}New.tla --config ${m}New.cfg --view view.mjs --out chart/$m
  statechart ${m}Old.tla --config ${m}Old.cfg --view view.mjs --out chart-old/${m}Old
done
```
