# Bug classes: desktop-tui-state (Electron desktop, Ink TUI, tui_gateway, web dashboard)

Slice: 9,251 `fix(desktop|tui|tui_gateway|tui-gateway|dashboard|webapp|web|ui-tui)` commits, 2026-03-24..2026-12-10
(desktop 6,546, tui 936, tui_gateway+tui-gateway 354, dashboard 518, webapp 347, web 221, ui-tui 43).
Method: every 20th subject read across the full range, keyword clusters with counts (`/home/dev/workspaces/_refs/tmp/dts/C*.txt`), then diffs.
Repro scripts: `/home/dev/workspaces/_refs/tmp/dts/{py,forkA,forkB,forkC}/`. Bun = `/home/dev/ci-lab/.bun/bin/bun`.
To run forkA: `cd forkA && NODE_PATH=$PWD/nm2 bun --no-install --preload ./preload.ts <f>.ts`. To run forkC: `cd forkC && bun run.ts ./<f>.ts`.
Counts are subject-keyword matches, so treat them as approximate.
Cross-cutting finding: classes T1, T2, T3, T4 and D5 share one root cause. Identity is rebuilt from content (text, prefix, ordinal, bare id, wall clock) instead of being carried from end to end.

## T1: reply-once (one committed turn renders one prompt row and one reply, whatever path delivered it)
- Invariant: after any mix of live stream, page refresh, reconnect resume and switch-back hydrate, each submitted prompt shows once, and each settled turn shows exactly one reply holding that turn's final text.
- Recurrence: 24 fixes, 2026-07-23..2026-12-07. SHAs: 53bdcacf17 stop assistant reply rendering twice after a tool-call turn; 34f0427f7f stop a finished reply rendering twice after history catches up; b5f606f161 a committed turn renders once when the provider reuses tool-call ids; 3cf1b4197b a tool turn completing during the switch-back hydrate renders once; 43c66b85bb one reply renders once per turn, whichever path delivered it; fe75921073 a stored prompt delivered twice is one turn; ee4539b5b1 a refreshed page that holds a live turn whole draws it once; bc2eb2ca97 one answer bubble when a reconnect resume reads a tool turn's committed reply early; b07dd314c2 prevent duplicate user prompt when a single turn exceeds one transcript page.
- Root cause pattern: five delivery paths each rebuild one mixed array of stored and local rows. A live row has no stored identity, so each path pairs rows by text equality, prefix or role ordinal. Revert 0c06e8e6a6 admits that a content fold "hides output the agent genuinely repeated".
- Lives in: apps/desktop/src/app/session/hooks/use-session-actions/utils.ts:preserveLocalPendingTurnMessages (text-equality drop :780, prefix drop :834-844); optimistic-user-dedup.ts:optimisticUserMatchesCommitted; committed-reply.ts:pageReplyCommittingLiveRow.
- Property test: fast-check model-based. Prompts and replies come from a 2-word alphabet to force collisions. Commands: submit, delta, complete, persist, page snapshot taken at time t and delivered later, resume, switch away/back. Model: an append-only server log. Assert after every step: prompts appear once and in order, one reply per settled turn; at quiescence the screen equals the hydrated log.
- Formal model candidate: yes. Vars: serverLog, inflightPages(snapshot idx), liveRows, rendered, turnPhase[t].
- Counterexample in baseline: confirmed (`forkA/c1.ts`, real module). Turns 2 and 3 both reply "Done.". A stale page holds turn 3's prompt but not its reply. Before the refresh the screen ends `u:and once more | a:Done.`; after it the screen ends `u:and once more#5`. Turn 3's only copy of its reply is dropped by the :780 text match. The control run (turn 2 replies differently) keeps it.
- Design that removes it by construction: every row carries (submissionId/turnId, segment ordinal) from submit through stream, receipt and stored row. The transcript is a Map keyed by that identity in which committed wins, and no text is ever matched.

## T2: stream assembly (deltas plus message.complete yield the final text exactly once)
- Invariant: the rendered reply equals the final text once completion arrives, and is a prefix of it before then. No substring is drawn twice and no tail is lost.
- Recurrence: ~15 fixes, 2026-04-26..2026-11-16. SHAs: 6814646b36 (tui) avoid duplicating flushed stream text; 051d888e55 flush the buffered streaming tail at message.complete; 0eecdb02ec only flush the streamed tail when message.complete text lacks it; ad09bf3872 flush stream deltas from a timer, not an animation frame; 384e4a54f9 keep open stream across reordered running=false heartbeat; d9a6f25a55 settle a heartbeat-reordered complete onto its own bubble; fffccf56eb a reply settled during a reconnect's resume keeps its whole text; 23e5e79887 a live row that adopts the stored reply draws its late tail once; e87a591d9b an adopted reply drops its late tail by stream offset.
- Root cause pattern: deltas are appended by concatenation. When a stored body is adopted mid-stream, the code guesses which late deltas it already covers by text or offset match against the last part only. Gaps, tool boundaries and reasoning parts defeat the guess.
- Lives in: apps/desktop/src/lib/chat-messages/parts.ts:consumeStoredTail/appendAssistantTextPart; committed-reply.ts:adoptStoredReply/storedTailPast; ui-tui/src/app/turnController.ts:keepsStreamedTail (`completionText.includes(tail)`).
- Property test: fast-check. Generate a final text T with tool calls between segments, split into offset-stamped deltas, with a lost subset, a bounded permutation, an adoption point and an optional lost completion. Assert: with completion the text equals T; without it, the rendered text is a prefix of T; no duplicate substring.
- Formal model candidate: small, optional. Vars: liveText, coveredEnd[segment], queue.
- Counterexample in baseline: confirmed (`bun forkA/c2.ts`). Unstamped gap: live "Hello", stored "Hello world", " wor" lost, then "ld" gives `"Hello worldld"`. Stamped: stored [text "Checking.", tool, text "Done."] with live "Checking."; `storedTailPast` returns '' and the late deltas give `"Checking.Done.Done."`. The duplicate stays for good when the completion is lost, which is the very case adoption exists for.
- Design that removes it by construction: per-segment text indexed by offset. A delta writes at its offset (idempotent, gaps visible) and adoption records covered-through per segment.

## T3: refresh merge (a refresh never drops client-only rows or resurrects removed ones)
- Invariant: local notices, errors, unpersisted live tails and draft fallback rows survive a server refresh exactly once and in place; removed rows never come back.
- Recurrence: 8 fixes, 2026-07-13..2026-12-06. SHAs: 3615545bca keep draft fallback rows across autosave echo; 96ea97d422 keep unstored rows anchored in the stored-id refresh merge; ebf1be6527 keep a settled unpersisted live-tail reply across a stale refresh graft; 0e78b0144f keep client-local system notices across refreshes; 977e2530cb a local notice keeps its place across a short chat's refresh; 69839356c7 every sidebar refresh keeps the messaging rows Load more paged in; 3b5c5cc7fb keep a reasoning-only stream instead of hydrating over it.
- Root cause pattern: a refresh rebuilds from stored rows, then one re-graft pass per row kind re-derives local rows. "Already present" is judged by id or text, and each new row kind is missed until a bug is filed.
- Lives in: apps/desktop/src/lib/chat-messages/reconciliation.ts:preserveLocalSystemNotices (`nextTexts.has(text)` :790), preserveLocalAssistantErrors; utils.ts:preserveLocalPendingTurnMessages.
- Property test: fast-check. current = durable rows interleaved with local notices whose texts come from a small shared alphabet; refreshed = the same rows plus new ones, or a rewound suffix. Assert each local notice whose anchor survives appears once before that anchor; f(f(x)) == f(x); no removed row returns.
- Formal model candidate: no (pure function).
- Counterexample in baseline: confirmed (`forkA/c5.ts`). current `u:is the build green? | a:Yes. | s:Yes. | u:ship it`; refreshed `u:is the build green? | a:Yes. | u:ship it | a:Shipped.`. The /btw notice "Yes." is lost because a different row has the same text.
- Design that removes it by construction: client-only rows live in their own store keyed by (localId, anchorRowId), and the screen is stored rows merged with local rows by anchor.

## T4: pagination merge (pages merge to each row once, in order, with nothing lost)
- Invariant: merging older/newer/refresh pages into the held window gives rows sorted by rowId, none twice, and no live row once its durable copy is present.
- Recurrence: ~29 fixes, 2026-08-27..2026-12-07. SHAs: a24c12d14f gate transcript budget cap so Show earlier works; edff958060 only merge an older history page that actually touches the window; b230517b5d share one older-page reader for refresh overlap reads; 4a6521e293 keep all profile sessions across paged merges; bf16cb1b43 an older turn the newest page cuts draws once; 038010961b skip pages the store already holds; 8e893fc18b grow Show earlier from the rows a newer page held; f2f0e91f77 unify paged first-page merge and drop removed or gapped tails; 8b046cf622 reconcile capped messaging refreshes with paged-in rows.
- Root cause pattern: a page is placed by "shared anchor, else assume older" instead of by monotonically increasing row ids. Offset paging drifts while a turn persists, and live rows with no rowId cannot be matched.
- Lives in: apps/desktop/src/app/chat/transcript-backfill.ts:mergeOlderTranscriptPage (an anchorless page goes to index 0, :199), mergeNewerTranscriptPage, graftRefreshedTailOntoBackfill, walkToOlderRows.
- Property test: fast-check. A durable log 1..N; a held contiguous range plus live rows past its max; a page that is any contiguous range, including past the tail. Assert sorted, unique, no live row shadowed by its durable copy, idempotent.
- Formal model candidate: no.
- Counterexample in baseline: confirmed at function level (`forkA/c6.ts`, `c6b.ts`). Held 5-8 plus live m9/m10 with older page 7-10 gives `u:m5 a:m6 u:m7 a:m8 u:m9 a:m10 u:m9(live) a:m10(live)`. The live reply is not retired; whether a later pass removes it was not checked. A disjoint newer page 11-14 merges to `11,12,13,14,5,6,7,8`; that one is reachable only on the offset path (suspected end to end).
- Design that removes it by construction: cursor paging only (before_row_id). The window is a rowId-ordered map with sorted-union merges, and live rows carry their future rowId from the receipt.

## T5: event seq assigned outside the per-socket ordering lock (replay ring, client cursors)
- Invariant: for each session, a client that reconnects or replays receives every event frame exactly once in seq order, or is told to refetch (truncated). It is never left with a silent hole.
- Recurrence: ~22 fixes, 2026-08-19..2026-12-07. SHAs: 12c3d5c968 keep replay seq monotonic across ring eviction; 1ee55ac331 a frame stamped after teardown no longer rebuilds the replay ring; 6e9f6e862c a raising session teardown still frees the replay ring; 65bdcb34ec freeze event replay payloads within byte budget; 1a0b6ff786 hold a reconnect re-resume behind its runtime's replay; 4d58c3a84b re-check the replay barrier after a cold re-resume REST read; bb7788c626 let history reads proceed when the replay epoch changes; dab074852d a canonical reconnect replays the retained window to its epoch owner; 37e0ac0079 hold history reads behind reconnect replay.
- Root cause pattern: three orders (server `_replay_next_seq`, transport write order, client max-watermark `lastSeenSeq`) are assumed to agree, but no lock makes stamp and write atomic, and the client treats `seq <= cursor` as already seen.
- Lives in: tui_gateway/server.py:write_json (stamp :565, write :574, no lock spans both); tui_gateway/tool_progress.py:_emit_tool_lifecycle (stamp :279, write :282); tui_gateway/event_replay.py:_stamp_event/events_since; apps/shared/src/json-rpc-gateway.ts:recordSeq :690, dispatchIfNewer :1109, flushReplayHold :1169 (parked frames are flushed unsorted).
- Property test: Hypothesis RuleBasedStateMachine. emit(sid, thread) is split into separately interleaved stamp and write steps; other rules are disconnect, reconnect(events_since(cursor)), evict (cap of 2-3 frames), forget(sid). The client model is a 1:1 port of the TS cursor logic. Assert the delivered seqs, together with truncated ⇒ refetch, cover 1..latest_seq exactly once.
- Formal model candidate: yes. Vars: next_seq[sid], ring[sid], evicted_through[sid], wire, client_cursor[sid], hold[sid], epoch.
- Counterexample in baseline: confirmed by forced interleaving against the real `tui_gateway.event_replay` (`python3 -I /home/dev/workspaces/_refs/tmp/dts/py/replay_gap.py`). Thread A stamps message.complete as seq 1 and thread B stamps tool.progress as seq 2. B's write lands first and the socket drops before A's. Output: `stamped: 1 2 client cursor: 2` / `replay after reconnect: [] truncated: False` / `message.complete delivered: False`. A second path needs no disconnect: frames parked in a replay hold that arrive 2 then 1 are flushed unsorted, and dispatchIfNewer drops seq 1 (json-rpc-gateway.ts:1119).
- Design that removes it by construction: assign seq inside a per-session writer (stamp, append to ring and enqueue to the socket under one lock) so wire order == seq order. The client applies frames through a seq reorder buffer, not a max watermark.

## T6: cross-socket event dedupe by wall clock
- Invariant: each backend frame is applied once to its owner session, even when two sockets to one backend carry it, one of them lags, or one has not yet adopted the epoch.
- Recurrence: ~37 routing/dedupe fixes, 2026-07..2026-12. SHAs: 71b61884a4 deliver a gateway event once even when two sockets to one backend carry it; 3c71c45882 the frame that triggered owner reconciliation is delivered once routed; e97748b4d8 a held hidden request stays hidden when another chat is open; 7f53ad1741 route approval responses through the runtime event's exact owner; 5fc470e08a harden owner routing for aliased profiles, pin scopes, and same-id archives; 307dac202f a session routed onto a new socket re-attaches before it submits.
- Root cause pattern: the per-socket high-water mark was patched with a separate fan-in gate that keys "duplicate" on a 30 s window and a 2,048-entry cap. Its header (lines 22-28) cites seq resetting to 1, which 12c3d5c968 had already removed.
- Lives in: apps/desktop/src/app/gateway/gateway-event-dedupe.ts:createGatewayEventDedupe.admit (window :97-98, cap :106-114, `conn:<id>` key :53); called from hooks/use-gateway-boot.ts:1201 deliverGatewayEvent.
- Property test: fast-check. Backend frames {session, seq} monotonic per session; N sockets each deliver an in-order subsequence with arbitrary clock gaps (≥31 s included) and replay restarts from any cursor. Assert the admitted multiset equals the emitted set.
- Formal model candidate: yes. Vars: emitted[s], cur[k][s], admitted[s], epoch[k].
- Counterexample in baseline: confirmed at module level (`bun forkB/dedupe_cx.ts`): `(a) late replay copy: frames applied = 10 (expected 5)`, `(b) 2049-frame lag: frames applied = 2050 (expected 2049)`, `(c) epoch-less twin: frames applied = 2 (expected 1)`. End to end, (a) is suspected: it needs a secondary socket that lags more than 30 s while joined to the fan-out, a setup 71b61884a4 says is real.
- Design that removes it by construction: one high-water mark per (epoch, session) at the fan-in, with the server stamping the epoch on every frame. No clock, no cap.

## T7: a reply to a superseded request overwrites newer state
- Invariant: committed UI state always equals the response to the latest request issued for the current scope (profile, machine, route, reconnect generation), and pushed events beat older request replies.
- Recurrence: ~59 fixes, 2026-04-28..2026-12-10. SHAs: d0ac53e6a8 version update checks against channel saves to drop stale replies; 066cf4ba4d drop a superseded display.status reply instead of repainting stale runtime; 83bbf8a5a2 discard stale in-flight backend-update responses on profile switch; 1035610b93 discard stale-route reauth failures from superseded reconnects; 1772b3d5b1 fence the Screen pane's -32601 with its own request token; 2b3eb28b71 keep post-reconnect refreshSessions on its own request-id fence; bf407a79f9 only the still-current pick retries a stale fence; 49bcc43627 fence a stale session.info replay before it retires a Discard action; 63abf368e1 pin gateway boot generation across entire delta batch.
- Root cause pattern: there is no shared latest-wins primitive. apps/desktop/src has 144 distinct `*Generation|*Epoch|*RequestId|*Fence` identifiers used three or more times each (gatewayActivationEpoch 71, profileEpoch 36, flowGeneration 31, routeEpoch 21), and two of these fences fought each other in 2b3eb28b71.
- Lives in: scattered per store. Example: apps/desktop/src/store/updates-backend-check.ts:createUpdateCheckLane.
- Property test: fast-check. Generate overlapping requests with random completion order, rejections, scope switches and pushed events in between. Assert the committed value equals the latest issued request's reply for the current scope.
- Formal model candidate: yes, small. Vars: issued[], scope, committedGen.
- Counterexample in baseline: none found (the lane probed was fixed the day before the snapshot).
- Design that removes it by construction: one `latest(scopeKey)` helper (abortable, scope-bound) used by every async store.

## T8: busy/Stop/running state diverges from the backend after reconnect
- Invariant: after reconnect or lost events, every busy holder (Stop button, composer latch, running arcs, unread dot) equals the backend's running snapshot, and at every step the focused view equals the store.
- Recurrence: ~66 fixes, 2026-04-16..2026-12-07. SHAs: 4c5b9cdb87 reconcile stale running state and reply after mid-turn reconnect; 89f6c8d6b8 no duplicate reply or stuck Stop after a reconnect, keeping #159809; 616d6c5432 retire the composer busy latch on gateway reconnect; 4f64807f5d stale running arcs clear on gateway reconnect; 9ca29747d0 defer the unread dot on a reconnect reconcile until the snapshot confirms the turn ended; c0e07837c2 clear stale turn state after lost stream events.
- Root cause pattern: busy has four holders (wiring cache, `$sessionStates`, the focused `$busy`/`$awaitingResponse`, busyRef). It is inferred from edge events keyed by runtime ids, which a respawned backend re-mints, so the terminal `busy:false` never arrives. Each fix (89f6c8d6b8 repairs 4c5b9cdb87) starts the next regression.
- Lives in: apps/desktop/src/store/session-states.ts:reconcileBusyStatesOnReconnect (:1078-1118); store/reconnect-scope.ts:matchesReconnectScope.
- Property test: fast-check model-based. Commands: backend turns per runtime, socket drops, runtime-id re-mints, delayed resume replies, focus changes. Assert all holders equal the backend snapshot at quiescence, and focused `$busy` == `$sessionStates[focused].busy` after every step.
- Formal model candidate: yes. Vars: backendRunning[r], mirror[r], viewBusy, focused, socketUp, pendingResume.
- Counterexample in baseline: suspected. On primary reconnect, matchesReconnectScope spares a focused tagged runtime, which stays busy in `$sessionStates`, but :1110-1112 call setBusy(false) anyway. Until the resume runs, Enter takes the idle submit path instead of steer/queue. Untagged focused runtimes are still retired unchecked, the same blind spot 89f6c8d6b8 fixed only for tagged ones.
- Design that removes it by construction: a single busy value projected from the backend running snapshot and keyed by stored id; views hold no latch of their own.

## T9: the tui_gateway `running` busy claim is a shared boolean with many writers
- Invariant: at most one turn body runs per session, and a busy claim is cleared only by the holder that set it (user turn, Stop, manual compaction, auto-continue, notification turn).
- Recurrence: ~25 fixes, 2026-04-29..2026-12-05. SHAs: 8e315d00b3 Stop during a manual compaction keeps the busy claim; 7b0d582498 a manual compaction releases only its own busy claim; c2c23f665c /compress --aggressive and --preview skip the busy claim; b5cd403040 a stop typed behind a running turn keeps that turn's busy state; 5babdc36f6 settle the turn before best-effort post-turn trim/TTS; a6578fcaa5 queue busy-mode follow-ups while compression is in flight; e06a62a676 an old Stop's answer leaves newer work alone; 673cd76683 make the Stop queue hold and its rollback race-proof.
- Root cause pattern: `session["running"]` is a plain bool written at 25 sites in 9 files (`grep 'session\["running"\] = ' tui_gateway/*.py`). Stop guesses the holder from side flags (`_manual_compress_active`, `_run_thread` liveness). Only notification turns use an identity token (`_notif_turn_claim`, session_notifications.py:159).
- Lives in: tui_gateway/session_lifecycle.py:_interrupt_session_turn (clears at :875-878); session_auto_continue.py (claim :105); prompt_turn.py (finally clears unconditionally :1272); methods_prompt.py (user claim :832).
- Property test: Hypothesis RuleBasedStateMachine over the real session-dict helpers with fake agents. Rules: user_submit, auto_continue_kickoff (split at its blocking lease check), notif_claim, compress start/end, stop, turn_finish. Assert live turn bodies ≤ 1 per session, and running ⇔ some holder is live.
- Formal model candidate: yes. Vars: running, holder∈{none,user,auto,notif,compress}, run_thread_alive, cancel_requested, live_turns.
- Counterexample in baseline: suspected, traced line by line.
  - Auto-continue sets `running=True` (session_auto_continue.py:105) in a worker started without `session=` (`_start_session_work(kickoff, ...)` :135), so `_run_thread` is not the claimer.
  - A Stop during its blocking `_ensure_active_session_slot` sees running, no live run thread and no compaction, so it clears running (session_lifecycle.py:875-878).
  - The next prompt.submit is admitted and resets `_turn_cancel_requested` (methods_prompt.py:832-834).
  - The kickoff then resumes into `_run_prompt_submit` (:130), which checks neither running nor the cancel latch. Result: two turns run on one agent.
- Design that removes it by construction: busy becomes an owned claim object (`claim = session.acquire(kind)`; `claim.release()` is a no-op unless the claim is current), and Stop targets the claim.

## T10: a send is delivered at most once and never silently lost
- Invariant: each user Enter yields exactly one owner admission or one restored draft, never both and never neither, across interrupts, window close, refusals and several windows draining one queue.
- Recurrence: ~11 fixes, 2026-09-01..2026-11-04. SHAs: 43686d1da6 an interrupted send is never sent twice through the saved draft or a busy retry; 4c333e0d49 a send that already landed is not offered again as the draft; d60507a6d5 a message sent right before closing the window is no longer lost; 8228bc0a1e never lose a refused or failed steer's text; bd6e94352b a correction refused before any agent saw it is re-queued, not dropped; ebdde89ea1 send a queued prompt once when several windows drain it.
- Root cause pattern: idempotency was retrofitted in client layers (outbox journal, draft retry id, a per-queue-key Web Lock, landed checks) instead of being minted once at Enter.
- Lives in: apps/desktop/src/store/composer-outbox.ts; store/composer-queue.ts:withQueueDrainClaim (:389); app/chat/composer/hooks/use-composer-queue.ts:522; server dedupe at gateway/session_controls.py:1012 (submission_id required).
- Property test: fast-check model-based. Commands: windows, close at any await, reload, refusal, drain. The model owner dedupes by submission_id. Assert exactly one admission or one restored draft per Enter.
- Formal model candidate: yes. Vars: outbox, queue, draft, admitted, pageLive[w].
- Counterexample in baseline: none found. Guess: the drain lock is keyed by the raw queue key, so a conversation queued under both its runtime id and its stored id gets two locks (untested).
- Design that removes it by construction: mint submission_id at Enter and journal it synchronously; the server dedupes on it; everything else is a projection of journal plus receipts.

## T11: draft ownership (a draft belongs to one key, is never lost, never revived)
- Invariant: after all windows sync, each draft key holds the text of the last user action on it; a sent draft never reappears unless the user types again.
- Recurrence: ~98 "draft" fixes, 2026-06-10..2026-12-07. SHAs: a950eff764 save the composer draft on the keystroke's clock and on window close; 3a818997d7 another window's draft save no longer deletes this window's image-only draft; 7c18f4893f drafts survive a clock jump back and a downgrade/re-upgrade; 512d8513b7 a draft another writer changed behind the window is no longer lost or revived; 042e925ea2 keep a newer new-chat draft from a late switch re-home; 88bbbbf6f2 re-home fresh drafts through the active lifecycle key; a4b48064b1 move the pre-session draft only when the fresh chat is re-homed; f657840e06 keep composer draft across compression tip rotation.
- Root cause pattern: each window holds a copy of a shared localStorage map and merges by timestamp. Deletion is a cleared marker with a 10-minute TTL, attachments live only in memory, and a fresh chat's key changes when its session is created.
- Lives in: apps/desktop/src/store/composer.ts:syncPersistedDrafts (:451-483); store/composer-draft-stash.ts:compactDraftStash (CLEARED_MARKER_TTL_MS :55).
- Property test: fast-check model-based over K windows. Commands: type, send, clear, clock jumps, compaction, storage events (each droppable or delayable per window). Assert last-action-wins per key and no revival.
- Formal model candidate: yes. Vars: mine[w], stored, pendingEvents[w], clock, actionLog.
- Counterexample in baseline: confirmed against the merge rule copied verbatim (`bun forkB/draft_cx.ts`). Window A saves "hello"; window B sends it and writes a cleared marker; A misses storage events for more than 10 minutes (a frozen tab); B's next save compacts the expired marker; A thaws and writes the text back. Output: `chat1 in stash after A thaws: {"at":1000000,"text":"hello"}`.
- Design that removes it by construction: per-key version counters with tombstones that do not expire while any writer may be stale, or a single draft store owned by the main process. Re-homing is an explicit key move.

## T12: clarify/approval card lifecycle
- Invariant: visible cards equal the set of open request ids for the focused qualified session: one card per request, restored on re-entry/reconnect, never shown again once answered or withdrawn.
- Recurrence: ~136 clarify/approval fixes, 2026-04-17..2026-12-10. SHAs: 988d26b569 stop one clarify call from rendering as N identical live cards; 5d8cd4d56f restore pending clarify cards on session re-entry; 38b9005b95 replay pending approvals after reconnect; a3662bb32c answer the visible clarify card, not the first-mounted one; 1350c03b72 a withdrawn or stopped device consent card never comes back; 055e7ccfe2 send typed clarify answers in order so a failed one cannot strand the card; e4dac8415f demote unanswered clarify cards on Stop; f0d6d2151c publish pending clarify before transcript hydration; 01217c5fc2 (tui_gateway) withdraw an approval that ends before its settle hook attaches.
- Root cause pattern: the pending set is rebuilt from three sources (live server request, activate snapshot, transcript row), registration happens after awaits, and there is no per-request-id lifecycle (pending → answered | withdrawn).
- Lives in: apps/desktop/src/store/clarify.ts:setClarifyRequest/keyFor (:115-141); app/session/hooks/use-message-stream/gateway-event/server-requests.ts:parkClarify (:279).
- Property test: fast-check stateful. Commands: request open, answer, withdraw, Stop, replay of any past frame, activate snapshots, focus switches across sessions and profiles. Assert cards == open(focused), with no duplicates and no resurrection.
- Formal model candidate: yes. Vars: open:Set<(owner,reqId)>, answered, withdrawn, cards.
- Counterexample in baseline: suspected. `$clarifyRequests` holds one slot per bare sessionId (`''` when absent), and setClarifyRequest overwrites with no request-id or recency check, so a replayed older request overwrites a newer one. Equal session ids on two profiles share a slot.
- Design that removes it by construction: a map keyed by (owner, session, requestId) with a terminal-state latch; server events are the only writer.

## T13: identity keys not qualified by profile/machine
- Invariant: two owners whose session ids collide never interfere; each owner's projections equal its single-owner run.
- Recurrence: ~25 fixes, 2026-08..2026-12. SHAs: 85db7c3a68 a resume target is (profile, session), not the session id alone; 8507948c04 qualify lineage absorption members by profile; 8808a27955 a remembered group chat's agent is looked up on its own machine; 6d69fa8c55 count unified session totals once per backend install_id; 1b7619e5e4 qualify mutation keys by profile; 5fc470e08a same-id archives ("Session ids are only unique within a profile's store"); 3b45681c25 qualify group (you) by connection, not bare profile name.
- Root cause pattern: ids are local to a profile's state.db and to one backend, but renderer maps key by bare id; qualification is added one map at a time.
- Lives in: apps/desktop/src/store/clarify.ts:keyFor; store/composer-queue.ts:sidOf (:339); draft stash keys in store/composer.ts. Contrast gateway-event-dedupe.ts:sessionKey, which is epoch-qualified.
- Property test: fast-check non-interference. Two owners with deliberately colliding ids run the same operation set; assert each projection equals its solo run.
- Formal model candidate: no (type-level fix).
- Counterexample in baseline: suspected. Collisions need a restored or migrated store or two machines (`--clone-all` excludes state.db, hermes_cli/profiles.py:97), and then the three stores above merge two chats.
- Design that removes it by construction: a branded `SessionRef = {owner, sessionId}` as the only key type stores accept, with string keys derived in one function.

## T14: keys on a stored session id that compression rotates
- Invariant: after compression rotates a conversation's stored id, every reader and writer (transcript reads, queued rows, turn markers, subagent lists, preview tabs, drafts, in-flight journal, TTS dedupe) addresses the new tip.
- Recurrence: ~20 fixes, 2026-06-02..2026-10-01. SHAs: 02050859f3 preserve live session identity across compression; 39a93dc633 follow compression's stored-id rotation to prevent thread reload; f657840e06 keep composer draft across compression tip rotation; a62474c81c record the submit row's session, address every writer by it; 8ded06be29 address the rotated tip when reading the transcript; 0a6eaab83c re-resolve the queued row across an in-place compaction; 6406be0f97 subagent.list follows the conversation across UI-sid and compression rotation; ebba2ac735 migrate in-flight turn journal across stored-id rotation; 8bb014d6a9 resolve preview tab owners through compression rotation; 8b88c6b6c8 speak each assistant turn once across id rewrite.
- Root cause pattern: the conversation's identity is a mutable `session_key` copied by value into dozens of maps and closures, and each copy must be migrated by hand.
- Lives in: tui_gateway/session_compression.py and `_sync_session_key_after_compress`; tui_gateway/compute_host_bridge.py:_compute_host_adopt_frame_meta (:115); apps/desktop/src/lib/inflight-turn-journal.ts; store/transcript-tail-cache.ts.
- Property test: Hypothesis stateful (and a fast-check twin for desktop stores). Rules: submit, queue, open preview tab, set draft, compress (rotate), read transcript, close. Assert every lookup by logical conversation id finds its entry after any number of rotations.
- Formal model candidate: no.
- Counterexample in baseline: none found in the time box.
- Design that removes it by construction: a stable conversation id (lineage root) is the only key clients and maps use; the rotating stored id is resolved at the persistence boundary.

## T15: an RPC/hook runs under the launch profile instead of its owner's
- Invariant: every handler, hook and worker that reads config, secrets, state.db, media roots or skills for profile P resolves P's home, never the launch profile's.
- Recurrence: ~56 fixes, 2026-07-06..2026-12-09. SHAs: fa2dd28029 scope config.get/set RPC to params.profile; ae7126353f vault.* RPCs bind the launch profile's secret scope once the process multiplexes; 46d0801279 /save writes the transcript under the session's own profile; 5a6907154d legacy paste.collapse writes under the ticket's profile; 6dec4bfc88 install the parent profile's secret scope on session.branch; 816e761a6e run on_session_finalize plugins under the session's profile scope; e5947817be profiles.describe binds the profile scope; 84d826fad0 a plugin's register() runs under its profile's secret scope again; 0fcbd6561e (dashboard) provider device-login polls run in the session's profile.
- Root cause pattern: scope is opt-in per handler (`@_profile_scoped`, 61 of 201 handlers per `python3 -I /home/dev/workspaces/_refs/tmp/dts/py/scope_audit.py`), and ambient `get_hermes_home()`/`os.environ` silently answer with the launch profile.
- Lives in: tui_gateway/server.py:_profile_scoped (:476); tui_gateway/model_switch.py:_session_profile_runtime_scope (:108); tui_gateway/method_ctx.py:HandlerRegistry.install.
- Property test: Hypothesis over (registered handler, profile∈{launch,A,B}, params naming a profile or a session_id). Two temp HERMES_HOMEs hold sentinel config/secrets/media; `get_hermes_home`/`get_secret` are wrapped to record reads. Assert every recorded read names the requested profile.
- Formal model candidate: no.
- Counterexample in baseline: suspected. `session.delete` (tui_gateway/methods_session.py:1063) is not profile-scoped. `_profile_db` (server.py:364) opens B's store but binds no home, so `native_inputs_root()` at methods_session.py:1083 resolves the launch profile's native-inputs root. `hosted_document_references` (session_rules/media.py:35) retires only paths with `parent.parent == media_root`, so deleting a profile-B hosted chat leaves its retained documents on disk. Its live-session refusal (:1076) also compares session_key across all profiles.
- Design that removes it by construction: the dispatcher binds the owner scope for every request before the handler runs, and ambient `get_hermes_home()` raises outside a bound scope in a multiplexed process.

## T16: a slow handler blocks the RPC lane (hand-kept allowlists)
- Invariant: Stop, approval/clarify answers and pings are answered within the client deadline (30 s) whatever else is running on the same socket.
- Recurrence: ~18 fixes, 2026-04-21..2026-12-10. SHAs: 82faf8043e route approval.pending/received through _LONG_HANDLERS worker pool; 48f8244873 route skills.manage through the long-handler thread pool; c1a758d2a3 do not block approval.pending on a cold agent build; 7154128fe1 answer gateway.ping while a WS handler blocks dispatch; ebb81f10cb prevent WS disconnect under GIL pressure; 44a87e6284 (dashboard) file and system-stats routes do their blocking I/O off the event loop; 70ae41f8dc run the locked-root /api/fs read guard off the event loop; 38235caa7b keep the dashboard-client heartbeat write off the event loop; 089b5b243f keep the hub update check off the process-wide skills lock.
- Root cause pattern: dispatch is inline by default, and slowness is opted out through three hand-kept name lists (`_LONG_HANDLERS` server.py:189, `_WS_CONTROL_METHODS` ws.py:119, `_WS_CONCURRENT_READ_METHODS` ws.py:105).
- Lives in: tui_gateway/rpc_dispatch.py:dispatch (:55; inline unless listed :72); tui_gateway/ws.py lanes.
- Property test: Hypothesis. Generate a request mix in which one registry handler is made slow (blocking stub), followed by control verbs and request.answer; run it through the real lanes on a test loop; assert control/answer latency < 30 s. Add a rule check that any handler calling subprocess/network/agent-wait is pool-routed.
- Formal model candidate: no.
- Counterexample in baseline: suspected. `pdf.attach` (tui_gateway/methods_prompt.py:1101) runs `subprocess.run(pdftoppm…, timeout=120)` inline on the serial lane, and `request.answer`/`clarify.lock` (:1338, :1316) are serial-lane too, so an approval answer sent during a large PDF render waits up to 120 s against the 30 s client deadline. Found by `python3 -I /home/dev/workspaces/_refs/tmp/dts/py/long_audit.py`, which reports 4 inline handlers with direct blocking calls.
- Design that removes it by construction: every handler runs off the reader by default, with a per-session serial executor where order matters; the reader only parses and routes.

## T17: closed wire contracts vs hand-assembled payload dicts
- Invariant: every frame a producer emits (Python event or result, Desktop request) validates against the generated shared contract, and sibling builders of one payload carry the same required fields.
- Recurrence: ~12 fixes, 2026-09-16..2026-12-05. SHAs: ca62aed47b declare error_surface and code on ErrorPayload wire contract; 1056d48b31 declare plugins.list toolset default_platforms on the wire; 55c6fd01ac declare response_transformed on the message.complete contract; 35ade5719d report desktop_contract in all lazy session-info shapes; 5551a2c342 every Desktop producer fits the owner's closed contracts (class sweep); d22134b516 unknown methods answer -32601; eed57b0beb the client declares its terminal for image.render and pet.cells.
- Root cause pattern: `extra="forbid"` Pydantic contracts are checked only at emit time (a log in prod, a raise in tests), while payloads are dict literals built at many sites (18 `_emit("session.info"…)` sites).
- Lives in: tui_gateway/contracts/registry.py:check_result/check_payload (:179, :186); tui_gateway/server.py:_session_info (:1441); apps/shared/src/gateway-contract.generated.ts.
- Property test: Hypothesis. For each payload builder (`_session_info`, `_cwd_info`, lazy info, compute-host info), generate session dicts and assert `model_validate` passes with required fields present. Schemathesis-style: fuzz every OpenRPC method's params from the generated schema and assert no -32603/-32000.
- Formal model candidate: no.
- Counterexample in baseline: none found (all 18 session.info sites route through builders that set desktop_contract).
- Design that removes it by construction: typed per-event constructors generated from the schema the TS side uses, with no dict-literal path to the wire.

## T18: concurrent read-modify-write drops another writer's change
- Invariant: when N writers edit disjoint paths of a shared store (UI prefs, keybinds, plugins root, SSH owner tokens, drafts, notifier announcements), every edit survives.
- Recurrence: ~28 fixes, 2026-08..2026-12. SHAs: eaf0dd0970 config RMW handlers hold _CONFIG_MUTATION_LOCK; 5361867c6d stop Settings autosave from clobbering out-of-band config edits; 02036db5ed pending-submission tracking never drops another window's entry; 3a818997d7 another window's draft save no longer deletes this window's image-only draft; 74885f997b concurrent edits from a stale view keep other clients' changes; f1b5275ca8 serialize writers of the desktop-plugins root; 73bb426784 concurrent store writers keep each other's SSH owner tokens; 1ebd4e0f39 rebase concurrent UI preference JSON writes under lock; 089e4300eb preserve concurrent tab notifier announcements across queued writes.
- Root cause pattern: each store is a whole JSON blob written back from a cached view. Fixes add a lock or a 3-way rebase per store; the rebase is one level deep and compares values with key-order-sensitive JSON.stringify.
- Lives in: apps/shared/src/ui-preferences-merge.ts:rebaseWrite/rebaseRecord; callers apps/desktop/electron/ui-preferences.ts and apps/desktop/src/lib/ui-preferences/sync.ts.
- Property test: fast-check. A nested base plus two edit scripts on disjoint paths → rebaseWrite(base, theirs, mine). Assert both edits present, rebaseWrite(b,t,b) ≡ t, and invariance under key reordering. Stateful variant: N windows interleave through the outbox against a union-of-edits model.
- Formal model candidate: yes. Vars: store, base[w], pending[w], lockHolder.
- Counterexample in baseline: confirmed (`cd forkC && bun run.ts ./rmw.ts`). Keybinds base `{palette.open:[mod+k]}`, store `[mod+k,mod+p]`, stale window `[mod+k,mod+shift+k]` gives `nested {"palette.open":["mod+k","mod+shift+k"]}`: mod+p is lost. Key order only: base `{t:{a:1,b:2}}`, theirs `{t:{a:9,b:2}}`, mine `{t:{b:2,a:1}}` gives `keyorder {"t":{"b":2,"a":1}}`: theirs' a:9 is lost.
- Design that removes it by construction: one key per leaf path (or a CRDT map) written as ops, never as whole blobs; values compared by deep structure.

## T19: Electron quit/close/tray/relaunch ordering
- Invariant: the app never exits while live work is unconfirmed, never lingers with zero surfaces (non-mac), `quitInProgress` is false whenever the app is not quitting, and a relaunched process inherits no launcher fds or env.
- Recurrence: ~99 fixes (46 relaunch, ~20 on 2026-10-26 alone), 2026-04-23..2026-12-07. SHAs: 38413a36a8 exit on window close and restore window on second instance; 41ffe047f4 base last-chat-window quit fallback on quitInProgress state; bd54e94d97 clear quitInProgress when a re-entered quit is held; e6dccfcf37 decide last-window close guarding in quit-guard; 67d502a1d4 run last-surface quit fallback when the last Browser pop-out closes; cb326e32c7 activate a tray-hidden window when anything but the tray restores it; 1177cfef4c clear a stale Linux SingletonLock instead of silently exiting; 5ef8f65458 no self-relaunch carries the launcher's ready-pipe fd; 1887a5015b the --no-sandbox relaunch restarts Hermes, not an AppImage it inherited APPIMAGE from.
- Root cause pattern: quit state is spread across loose module flags in a 17,489-line main.ts (quitInProgress, appQuitting, quitPromptOpen, quitConfirmedWithActiveWork, managedUpdateQuitWaitDone, isQuittingForHandoff), several Electron events re-enter before-quit, and the relaunch env is scrubbed by a denylist (app-relaunch.ts:23).
- Lives in: apps/desktop/electron/main.ts before-quit handler (~:17339), heldQuitForActiveWork (:17231), quitIfNoSurfaceLeft (~:17299), active-work IPC (~:15776); quit-guard.ts:shouldGuardWindowClose; main-window-lifecycle.ts:shouldQuitOnLastChatClosed.
- Property test: fast-check `fc.commands` against a pure reducer extracted from main.ts. Commands: openWindow, closeWindow, trayHide, reportWork(w,n), reloadWebContents(w), quit, dialogAnswer, secondInstance, updateWaitDone. Assert the invariants above.
- Formal model candidate: yes (TLA+). Vars: windows{visible,hidden,closed}, activeWork[w], promptOpen, confirmed, quitPhase, updateWait.
- Counterexample in baseline: suspected. `lastActiveWorkSeen` (main.ts:15776) is one global, overwritten by whichever window reported last. Window A reports {count:1}, idle window B reports {count:0}, A's entry drops on reload (the case the :17242 comment cites), the user quits, and mergeActiveWork sees 0, so the app quits mid-turn without asking.
- Design that removes it by construction: one explicit quit reducer that main.ts only drives, active work kept per window with no global fallback, and the relaunch env built from an allowlist.

## T20: spawned children outlive their owner
- Invariant: after an owner (session, gateway, app) tears down, no child it spawned (slash worker, PTY, timed git, terminal command, AIAgent) is still alive or holding FDs.
- Recurrence: ~78 fixes, 2026-04-20..2026-12-09. SHAs: 6da970f15d close AIAgent on session teardown to prevent FD leak; ae94ed1728 reap leaked slash_worker sessions on disconnect; bd5257d263 close agents orphaned during session build; 17a137d8a3 a SIGTERM-ignoring command no longer survives the gateway's SIGTERM exit; 4daeec7f2c kill timed git commands at app quit; f336141022 reap PTY sessions whose child process died without EOF; f3ebdfadbd the slash worker's process group dies with the gateway (orphans_after_30s 1 -> 0); ed9b775b4c a reused exec id cannot orphan a running device command.
- Root cause pattern: ownership lives in maps keyed by ids that `set()` silently overwrites, and each spawn site picks its own detach/reap policy (44 raw `Popen(` calls in tui_gateway and hermes_cli next to `hermes_cli/process_identity.py:spawn_owned` :1095).
- Lives in: hermes_cli/process_identity.py:spawn_owned; tui_gateway/session_registry.py:_init_session (unconditional `_sessions[sid] = {...}` :362); apps/desktop/electron/user-device/authority.ts; hermes_cli/pty_session.py.
- Property test: Hypothesis RuleBasedStateMachine with fake Popen. Rules: create/resume/branch/close with reused ids, kill owner, child ignores SIGTERM. Assert live children == registered owners' children, and no children remain after owner teardown.
- Formal model candidate: no.
- Counterexample in baseline: none confirmed. Suspected: `_init_session` overwrites an existing sid without closing its agent or worker; the callers checked guard with `_find_live_session_by_key`.
- Design that removes it by construction: one owned-spawn primitive (process group, parent-death guard, registry) whose `set` refuses an existing id, plus a lint against raw Popen.

## T21: markdown preprocessing rewrites text inside code
- Invariant: preprocessing never changes the content or count of inline-code, fenced or indented code nodes.
- Recurrence: ~35 fixes to apps/desktop/src/lib/markdown-preprocess.ts (108 slice subjects match), 2026-04..2026-12. SHAs: ddb56d0aa1 keep URLs inside Markdown code un-chipped; 2708ee4dba keep Markdown link destinations un-chipped; 612d8e44a2 a fence character inside a code listing no longer ends the block; 826e40c1b3 trim wrapper parens from raw URL autolinks; c882636db2 raw-URL autolinker steps over markdown links; 08453d7800 inline math closed after an escaped backslash stays shielded; 9ab86e6584 keep source-anchored citation markers through markdown preprocessing; 25381c17d8 escape lone tildes and unknown html-like tokens.
- Root cause pattern: about 10 sequential regex passes each carry their own notion of "where code is". `splitFencedCode` knows only fences at the start of a line, and `INLINE_CODE_SPLIT_RE` (:38) misses double-backtick spans.
- Lives in: apps/desktop/src/lib/markdown-preprocess.ts:preprocessMarkdown (:1377), escapeCurrencyDollarsPreservingMath (:1003), splitFencedCode.
- Property test: fast-check. Generate markdown mixing prose with 1-3-backtick spans, fences (inside `>` and `-`, tilde fences, longer closers) and indented blocks containing URLs, `$n`, `[n]`, `~`, `<tag>`. Parse input and output with remark and assert the code node values (as a multiset) and their count are unchanged.
- Formal model candidate: no.
- Counterexample in baseline: confirmed (`cd forkC && bun run.ts ./md1.ts`, real module with a math stub). ``"run `$HOME/bin` and `$5 and $6`"`` → ``…`\$5 and \$6` ``, which shows literal backslashes in code. ``"x ``a ` https://e.com b`` y"`` → ``"x ``a ` <https://e.com> b y"``, with the closer deleted and the code autolinked. ``"```\nfoo\n````\nbar\n```"`` → ``"```\nfoo\n```\nbar"``. ``"list:\n- ```\n  code https://x.com\n  ```"`` → the fence markers are lost and the body is autolinked.
- Design that removes it by construction: parse once into mdast and apply the prose rewrites only to `text` nodes.

## T22: dashboard post-login/redirect/path validation by string prefix
- Invariant: any path accepted as a post-login target, once resolved by a browser (dot segments removed, decoded once), is same-origin and outside the denied prefixes (/api, auth routes).
- Recurrence: ~25 fixes in this subfamily (107 subjects match next/authority/redirect/loopback/path), 2026-09..2026-12. SHAs: 03a854563a reject real tab/CR/LF in post-login next, keep spaces; 8a0dfcf29f reject malformed URL authorities; ce814c8c89 re-check the media proxy allowlist on every redirect hop; e32547de4f reject raw Windows NT namespace save paths; 47e8a4971a check link-chain hops with a canonical parent; cb837e10a5 stop trusting fixed dev-server ports for CORS and WebSockets; f7e55b1a1e exchange the dev sign-in ticket only with a loopback peer.
- Root cause pattern: checks run on the raw string, and the browser normalizes it differently later.
- Lives in: hermes_cli/dashboard_auth/request_utils.py:is_safe_next_path (:105, deny prefixes :17); hermes_cli/dashboard_auth/routes.py:_validate_post_login_target (:160).
- Property test: Hypothesis. Paths come from an alphabet of `/ . %2e %2E \ tab ..` plus segments, randomly percent-encoded. Assert is_safe_next_path(p) ⇒ the WHATWG-resolved `urljoin("https://h/", p)` is same-origin and outside the deny prefixes.
- Formal model candidate: no.
- Counterexample in baseline: confirmed on a verbatim copy (`python3 -I forkC/nxt.py`). `/x/../api/keys`, `/%2e/api/keys` → `/./api/keys`, and `/./auth/logout` are all accepted, and browsers resolve them to /api/… and /auth/logout. The redirect stays same-origin; this is SECURITY.md §3.2 hardening, not an origin escape.
- Design that removes it by construction: canonicalize first (resolve against a fixed origin, remove dot segments, decode once), then check origin and path on the parsed URL.

## T23: TUI composer chips located by label text
- Invariant: the text sent to the model equals the on-screen draft with every chip expanded in on-screen order, across pastes, sibling pastes, backtrack, key bursts and CSI-u input.
- Recurrence: ~131 tui composer/paste/key fixes, 2026-04-17..2026-12-09. SHAs: 10ad7006b6 use paste timeout when rearming paste watchdog; 81805a97ef drop a pending key-burst flush when an external value replaces the draft; c9fe50f39d keep stale own-echo flushes from rewinding composer keystrokes; f511fbaba3 keys after a CSI-u Enter in the same read edit the next draft; 7813406be7 an armed backtrack edit keeps its paste chips and images; a776809ad8 a paste or attach in flight survives a sibling paste landing first; 220659d8fa chips on an earlier continuation line survive the next keystroke; 02d4197de3 an image restore stops when the session or draft changes.
- Root cause pattern: a chip's identity is its label, found by `indexOf` in the plain draft. Tokens are kept in insertion order rather than text position, and equal labels are paired by list order.
- Lives in: ui-tui/src/app/useComposerState.ts (:616 `setComposerTokens(prev => trimTokens([...prev, token]))`); ui-tui/src/domain/attachments.ts:expandTokens (:46); ui-tui/src/domain/pasteExpand.ts:tokenChips.
- Property test: fast-check model-based. Commands: type(pos,s), paste(pos, text with a forced shared edge), expand, collapse, backtrack, submit. The model is a segment list {text|chip(id)}. Assert expandTokens(tokens)(value) == the model's concatenation.
- Formal model candidate: no.
- Counterexample in baseline: confirmed (`cd forkC/tui && bun t.ts`, verbatim copies). Two 6-line tracebacks that share their first 16 and last 28 characters produce equal labels. Paste A at the end, then B at the start: the screen shows B before A, but the sent prompt has A's body first (`B first in sent? false`).
- Design that removes it by construction: store the draft as a segment list (or with unique sentinel characters) keyed by chip id, and never search for a label.

Dropped: i18n key drift (~58 fixes). It is already enforced by apps/desktop/scripts/i18n-keys.test.mjs plus the catalog/overlay completeness tests, and it causes CI churn, not user-visible bugs. One latent risk without a counterexample: `flattenKeys` is not injective for dotted literal keys (en.ts :592, :3635).

## Summary

| class | recurrence | test tool | counterexample |
|---|---|---|---|
| T1 reply-once | 24 | fast-check model | confirmed (c1.ts) |
| T2 stream assembly | ~15 | fast-check | confirmed, function level (c2.ts) |
| T3 refresh merge | 8 | fast-check | confirmed (c5.ts) |
| T4 pagination merge | ~29 | fast-check | confirmed, function level (c6.ts) |
| T5 seq/replay ordering | ~22 | Hypothesis stateful + TS port | confirmed, forced interleaving (replay_gap.py) |
| T6 cross-socket dedupe | ~37 | fast-check | confirmed, module level (dedupe_cx.ts) |
| T7 stale response fence | ~59 | fast-check | none found |
| T8 desktop busy resync | ~66 | fast-check model | suspected |
| T9 gateway busy claim | ~25 | Hypothesis stateful | suspected (auto-continue + Stop) |
| T10 send exactly-once | ~11 | fast-check model | none found |
| T11 draft ownership | ~98 | fast-check model | confirmed, merge rule (draft_cx.ts) |
| T12 clarify/approval cards | ~136 | fast-check stateful | suspected |
| T13 unqualified identity keys | ~25 | fast-check non-interference | suspected |
| T14 compression id rotation | ~20 | Hypothesis stateful + fast-check | none found |
| T15 profile scope per RPC | ~56 | Hypothesis | suspected (session.delete media root) |
| T16 RPC lane blocking | ~18 | Hypothesis | suspected (pdf.attach inline 120 s) |
| T17 wire contract drift | ~12 | Hypothesis / schema fuzz | none found |
| T18 lost update on shared stores | ~28 | fast-check | confirmed (rmw.ts) |
| T19 Electron quit/relaunch | ~99 | fast-check commands / TLA+ | suspected (lastActiveWorkSeen) |
| T20 child orphans | ~78 | Hypothesis stateful | none confirmed |
| T21 markdown into code | ~35 | fast-check + remark | confirmed (md1.ts) |
| T22 next-path validation | ~25 | Hypothesis | confirmed, §3.2 hardening (nxt.py) |
| T23 TUI chip order | ~131 | fast-check model | confirmed (t.ts) |
