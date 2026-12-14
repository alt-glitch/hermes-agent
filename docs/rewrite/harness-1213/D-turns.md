# Theme D: steering and queueing (invariants 30-34)

Auditor key: D-turns. Read-only audit. Rewrite at `fbc89073df` (rewrite/first-principles), main at
`770108ef16` (`_refs/hermes-baseline`). Scratch, probes and the mutant copy are in
`_refs/tmp/harness-1213/D-turns/` (`probe/test_probe_steer.py`, `mut/src`). After the probes,
`git status --porcelain` in the rewrite is empty. One probe run used `uv run`, which reinstalled the
editable package in the repo's `.venv`. No tracked file changed.

## Summary

| # | Invariant | Status | Owner of the fix |
|---|---|---|---|
| 30 | Steering a running turn vs queueing the next one | partial | `apps/tui` (`run/settings.ts`), config schema view for the terminal |
| 31 | Queueing a message if the agent can't accept a steer (images in a steer) | **broken** | `hermes.agent` (session/turn), `hermes.rpc.live`, `hermes.gateway.inbound` |
| 32 | Preserving the order of rapid-fire corrections | partial | `hermes.rpc.live.sessions` (TurnHost), `hermes.cli.repl.host` |
| 33 | Keeping queued messages on hold after stop | **broken** | `hermes.rpc.live.sessions.Live`, plus every surface's Stop |
| 34 | Recovering a message the server accepted but never acknowledged | partial | `hermes.rpc.live.sessions` (recover), `hermes.rpc.events`/`methods` (typed outcome), `hermes.gateway.process.runtime` |

The problems that hurt users most (1-4 reproduced by probes; the gateway caption case in 1 and item 5 found by reading):

1. **A picture sent as a steer is lost without a word** (RPC: the terminal UI and gateway chats).
   `turn.send {mode:"steer", attachments:[png]}` during a tool returns `status:"steered"`. The
   stored steer row has no attachment part. The model's request carries only the words, with no
   "[The user attached an image" line, which an idle send with the same picture does carry. A
   gateway photo captioned `/steer …` or `/queue …` loses its photo whether the agent is idle or
   busy. That repeats bugs main already fixed (01c3262c4e, cb77a97eef).
2. **Stop does not stop the queue.** After a Stop, the next queued message starts at once over
   RPC (desktop, TUI, gateway) and in the classic REPL. A steer still waiting when the user hits
   Stop starts a turn the user never asked for. That repeats main's bug #159085, fixed there by
   34f2ce4cbd, 58d380ced5 and 833918ade8. It also undoes main's desktop queue hold (26f5606838,
   673cd76683, c8e16b4d52, e06a62a676). One e2e test asserts the auto-run, and the formal model
   specifies a third behaviour (cancel).
3. **Rapid corrections get split into separate turns.** Three steers sent during one tool all come
   back `steered`. Only the first joins the turn. The other two run as two separate turns, each
   answered on its own, so the model finishes the work on a correction the user had already
   replaced.
4. **A turn lost when the server dies is never recorded, and later messages run behind it.** After
   a SIGKILL mid-turn and a restart, the next queued message runs automatically. No server event,
   stored row or receipt marks the first turn as lost. Only an attached terminal UI shows a banner,
   client-side. Desktop shows a lost connection, and a gateway chat gets nothing. Resending the lost request answers `done`, the same
   answer a finished turn gets. Main pauses the queue behind a lost turn and tells the person
   (00acf2946a, `_hm_stop_owner_turn`).
5. **The terminal UI interrupts by default where main's TUI queued.** With no explicit
   `display.busy_input_mode`, a message typed mid-turn now redirects or interrupts the turn. Main's
   TUI queued it (`TUI_BUSY_DEFAULT = 'queue'`) because an unintended interrupt loses work.

Proofs and mutation results:

- Agent-level steer order (`tests/integration/test_agent_steer_lease.py::test_steers_taken_together_share_one_row_under_the_first_uid`)
  goes red when the join is reversed in a scratch copy, and green on HEAD.
- The RPC steer pump (item 30): with `_push_steer` made a no-op,
  `test_a_steer_sent_during_a_tool_joins_the_running_turn_under_its_request_id` goes red.
- The RPC rule that a steer must never jump a queued message is **unproven**. In the mutant,
  `TurnHost.take_steer` takes the first steer anywhere in the inbox. No test in these files goes
  red: `tests/e2e/test_rpc_conversation.py -k "steer or interrupt_stops"`,
  `tests/property/test_gateway_session.py`, `tests/property/test_rpc_turn_claim.py` (all 12 pass).
  The cause: the scripted agent in the gateway property never calls `host.take_steer`.

---

## 30. Steering a running turn vs queueing the next one

**Main.** Three busy modes (`display.busy_input_mode`: interrupt (default) / queue / steer) plus
`/steer` (alias `/s`, `busy_policy="dispatch"`, `hermes_cli/commands.py:151`) and `/queue`
(`:147`).

- Agent: `steer()` buffers text (`agent/interrupt_control.py:370`). It is delivered as its own
  user row after a tool batch (`agent/agent_runtime_helpers.py:3113`) or at the tool tail before
  the next API call (`agent/turn_iteration_prep.py:282`).
- `redirect()` (`interrupt_control.py:383`) cancels only the model request in flight and asks
  again with the correction. During tools it degrades to `steer()` and asks terminal workers to
  yield.
- Gateway routing: `gateway/run_inbound.py:838-900`.
- Ink TUI: `ui-tui/src/app/useSubmission.ts:274-330`.
- Classic CLI: `hermes_cli/cli_modern_layout.py:35`.

History: the intent is "never kill work to deliver guidance". Fixes include
f14699a137, bd6e94352b (a refused correction is re-queued, not dropped) and 848fc0ad8b.

**Rewrite at HEAD.** The same three modes on every surface:

- agent: `Session.steer` `src/hermes/agent/session.py:548`; `Session.redirect` `:557`;
  delivery only after tool results `src/hermes/agent/turn.py:402-426`; redirect
  `src/hermes/agent/redirect.py:97`
- RPC: `BusyMode` `src/hermes/rpc/types.py:40`; `Live.send` `src/hermes/rpc/live/sessions.py:325`;
  the steer pump at each `ToolFinished` `src/hermes/rpc/live/engine.py:612`
- REPL: `src/hermes/cli/repl/host.py:186`
- gateway: `src/hermes/gateway/process/runtime.py:413`; `/steer` and `/queue`
  `src/hermes/gateway/inbound/chat_commands.py:300-316`
- desktop: `apps/desktop/src/composer/busy.ts:38-50`
- TUI: `apps/tui/src/run/inputs.ts:241`; default mode `interrupt` (`apps/tui/src/run/settings.ts:28,54`;
  the config table default is `interrupt`, `src/hermes/core/config/table.py:567`)

**Tests.**

- `tests/e2e/test_rpc_conversation.py::test_a_steer_sent_during_a_tool_joins_the_running_turn_under_its_request_id`
- `tests/property/test_agent_steer.py::test_each_steer_is_delivered_once_or_handed_back`
- `tests/e2e/test_gateway_loopback.py::test_queue_mode_answers_both_in_order`, `::test_steer_reaches_the_running_turn_after_its_tool_call`
- `tests/property/test_gateway_session.py::test_interrupt_mode_redirects_the_running_turn`
- `tests/integration/test_agent_redirect.py` (5 tests)
- `apps/desktop/src/tests/e2e/queue.e2e.test.ts` ("queue a prompt, steer a running turn, redirect with Enter")
- `apps/tui/tests/integration/terminal.test.ts:202` (queue mode)
- the REPL screens differential against main (`tests/differential/test_cli_repl_vs_main.py`
  scenarios `busy-interrupt`, `busy-queue`, `busy-steer`)

**Default mode.** Main's Ink TUI defaulted to `queue` when `display.busy_input_mode` is not set
explicitly (`ui-tui/src/app/useConfigSync.ts:50-67`, `TUI_BUSY_DEFAULT`). The reason given: "in a
full-screen TUI you're typically authoring the next prompt while the agent is still streaming, and
an unintended interrupt loses work". Main's gateway repeats the rule for `source == "tui"`
(`gateway/session_setting_commands.py:25-41`, `gateway/session_busy_controls.py:58-66`). CLI,
desktop (`busy-submit-state.ts:46`) and messaging keep `interrupt`.

The rewrite's old TUI tree kept `queue` (`apps/tui/src/app/queue.ts:43`). The live tree switched to
`interrupt` in c844e9c8d1, calling it "main's default". It reads `config.get`, which fills the table
default, so it cannot tell "unset" from "interrupt". A redirect keeps completed work, but its
fallbacks (attachments, a turn between a reply and its tools) hard-interrupt.

**Mutation.** With `_push_steer` a no-op in a scratch copy, the e2e steer test goes red.

**Status: partial.** Both paths are on every surface and tests prove them (mutation above). The
terminal UI's default for unset config departs from main's intent.

**Design.** Owner `apps/tui` (`run/settings.ts`). Ask the server for the explicit value. One way:
`config.get` returns `explicit: bool` per key, or a typed `ConfigValue(value, source:
"default" | "profile")`. With no explicit value, use `queue` for the terminal UI. Test: an
integration run with no `busy_input_mode` key types mid-turn and the turn is not cut (red on HEAD).

---

## 31. Queueing a message if the agent can't accept a steer; images in a steer

**Main.** The agent's steer is text only, so main degrades rather than drops:

- the gateway queues a media-carrying steer: 01c3262c4e "queue a media-carrying /steer instead of
  dropping the photo"
- it keeps the photo on an idle `/queue` or `/steer` caption: cb77a97eef (docs 3bc76e78fc)
- a busy photo is always queued and never interrupts (`gateway/run_inbound.py:677`)
- desktop: `/steer` with attachments is refused with a pointer to `/queue`; `/queue` keeps the
  attachments (5f60810669)
- the Ink TUI falls back to the queue when a steer is rejected (`useSubmission.ts:278`)

A steer the turn never took becomes `pending_steer` and the host runs it as the next turn. The
one-shot reports it on stderr (`hermes_cli/single_query_steer.py`). The operator's note is that
main does not accept images in a steer and that steering must be better.

**Rewrite at HEAD.**

- Agent: `Session.steer(text: str, uid)` (`session.py:548`) takes text only. `_Inbox`
  (`session.py:869`) holds `(str, uid)`.
- A steer left unsent at turn end comes back in `TurnResult.unsent_steers` (`session.py:424-431`).
  That fallback to the queue holds, and the property test proves it at agent level.
- RPC, images: `TurnHost.take_steer` (`sessions.py:931-942`) returns `(entry.request, entry.text)`.
  The entry's `attachments` are dropped. `Relay._push_steer` (`engine.py:612`) passes only the text
  to `session.steer`. `steer_landed` then finishes the admission as `steered`.
- `turn.send` validation (`src/hermes/rpc/handlers/turns.py:43-68`) refuses a steer that carries
  instructions, a skill or context paths, but not one that carries attachments.
- `_redirect_locked` (`sessions.py:414`) guards attachments for interrupt mode. The steer path has
  no such guard.
- Who can hit it:
  - The live terminal UI sends `mode: this.busyMode()` with its attachments
    (`apps/tui/src/run/inputs.ts:236-243`), so a user with `busy_input_mode: steer` who attaches a
    picture mid-turn loses it. In the default mode (interrupt) the same send hits
    `_redirect_locked`'s refusal of attachments, so the running turn is **stopped** and the picture
    queued.
  - The gateway in steer mode sends photos as steers (`runtime.py:406-416`).
  - A gateway captioned command is never media-prepared (by reading; no probe): `admit` → `_process(command=True)` →
    `Commands.handle` → `_steer`/`_queue` → `_send(... rest, mode)` with no attachments
    (`runtime.py:311`, `chat_commands.py:306,316`). The photo is lost in idle and busy alike.
  - Desktop routes files to the queue (`busy.ts:38`, `canSteer` needs `files === 0`): parity with
    main, short of the operator's bar.
- Receipt honesty: `Live.send` answers `status:"steered"` (`sessions.py:370`) on admission,
  before knowing whether the running turn will reach a tool boundary. The gateway turns it into
  "⏩ Steered into current run. Your message arrives after the next tool call." (`runtime.py:542`).
  When the turn ends first, the "steered" message runs as a separate turn (probe 3 below), and the
  ack was untrue.
- Gateway interrupt mode with a photo: `_redirect_locked` refuses attachments, so the turn is
  **interrupted** and the photo queued. Main never interrupts for a photo (Telegram photo bursts).

**Probes** (`probe/test_probe_steer.py`).

- `test_probe_a_steer_with_an_image_keeps_the_image`:
  - Receipt `{'status': 'steered'}`.
  - Stored steer row `i-2` holds only the text part, no `attachment` part.
  - Provider request 1's steer row holds the words only: no "[The user attached an image: shot.png]"
    hint and no image part.
- Control (`test_control_an_idle_send_with_an_image`): an idle send stores
  `{"kind":"attachment",...}` and the model gets
  "[The user attached an image: shot.png] [Examine it with the vision_analyze tool …]".

**Tests.** None covers a steer with attachments, on any surface. None covers the gateway
captioned command with media.

**Status: broken.**

**Design.**

1. *Stop the loss now (one rule, one owner).* In `Live.send`, a `mode == "steer"` send that
   carries attachments is admitted with the `queue` intent. Its receipt says `queued`. This is
   main's 01c3262c4e behaviour. `turn.send` never answers `steered` for something it will drop.
2. *Steers carry a whole user message.* This follows pi-mono's `Agent.steer(message: AgentMessage)`
   (`packages/agent/src/agent.ts:308`, images included) and opencode's inbox `MediaUser` payloads
   (`packages/schema/src/session-inbox.ts:11-29`).
   - `hermes.agent`: `Session.steer(message: UserMessage, uid)`, where `UserMessage.typed(text,
     uploads=…)` is the same value an idle turn takes. `_Inbox` holds
     `PendingSteer(message: UserMessage, uid: str | None)`.
   - `_deliver_steers` builds one row: `Note(Kind.STEER, lead)`, then each steer's typed words and
     uploads in order. The pictures go through `self._images.message(...)`, so route policy decides
     native image, description or hint, exactly as for an idle send.
   - A route that can take no pictures returns a typed refusal (`SteerRefused.NO_PICTURES`), and
     the registry keeps the entry queued.
   - `hermes.rpc.live`: `Host.take_steer() -> SteerInput | None`, where
     `SteerInput(request, text, attachments)` is a frozen dataclass and replaces `(RequestId, str)`.
     The engine resolves attachments as `run()` does (`engine.py:175-178`).
3. *An honest lifecycle on the wire.* The receipt for a steer becomes `queued` with
   `intent:"steer"`. Two events settle it later: `steer.landed {request}` (from `SteersLanded`), or
   `turn.started {request}` when it ran as its own turn. Desktop and TUI draw "steers at the next
   tool call", then "steered" or "sent as the next message". The gateway acks only on
   `SteersLanded`. Otherwise it says "will run after the current reply". t3code does the same: a
   declined steer is re-dispatched as a follow-up under the same message id, attachments included
   (`apps/server/src/orchestration-v2/EffectWorker.ts:398-440`).
4. *Gateway commands carry their media.* `Commands.handle` gets the `PreparedInput` from
   `media.prepare` (in `hermes.gateway.inbound.media`) for `/steer`, `/queue` and `/goal`
   captions, and `_send(..., attachments)`. A busy photo is never an interrupt (main
   `run_inbound.py:677`).
5. *Proof.*
   - e2e: a steer with a PNG during a tool. The provider's steer row carries the image hint or part,
     and the stored row has the attachment part.
   - Loopback e2e: a photo captioned `/steer` while busy, and `/queue` while idle, reaches the
     model.
   - Replay main 01c3262c4e and cb77a97eef as red tests.
   - Extend `test_agent_steer.py`'s generator with image steers.

---

## 32. Preserving the order of rapid-fire corrections

**Main.**

- Buffered steers join with newlines into one row (`_set_steer_parts`, `interrupt_control.py:128`),
  each with a ticket.
- Redirects join as `"{existing}\n\n[Additional user correction]\n{cleaned}"` (`:430`).
- The gateway's durable FIFO orders turns (`run_inbound.py:1333`). The admission FIFO pins order
  (`session_authority.py:784`).
- History: a5791587de (a leftover steer is delivered once, as literal text), d23579a1e5 (refuse
  cancelling steered rows), 20a53bdf54.
- The gateway session formal model (`formal/gateway_session/README.md`, GD-08) is built from
  main's reorder and loss bugs.

**Rewrite at HEAD.**

- Agent: `_Inbox` is a list (`session.py:869-903`). `_deliver_steers` joins in order under the
  first uid (`turn.py:415-426`). Redirects join in order with `ADDITIONAL` (`redirect.py:150-160`).
- RPC: one FIFO `SessionLive.inbox`. `take_steer` takes the head only when it is a steer
  (`sessions.py:937`), so a steer never jumps a queued message.
- **But it takes one entry per `ToolFinished`** (`engine.py:552`, `_push_steer`). Steers sent
  together in one tool window are split. The first joins the turn. The rest wait for another tool
  call or, when the model answers in text, run one by one as separate turns. Every receipt said
  `steered`.
- Interrupt mode: a second correction that arrives between requests gets `Live.redirect → False`
  (`redirect.py:97-114`). The registry then interrupts the whole turn (`sessions.py:366-367`),
  where main had the same fallback (legacy interrupt + queue).
- REPL vs RPC disagree on where an interrupt-mode message goes. The REPL puts it at the **front**
  (`host.py:197`, `pending.appendleft`). RPC appends it **behind** earlier queued messages
  (`sessions.py:368`).
- Gateway: per-chat `_later` chains (`runtime.py:338-352`) plus the per-session `order` lock
  (`:499`).

**Probe.** `test_probe_rapid_steers_in_one_tool_window_land_together`: three steers during one
`sleep 2` tool. The receipts read `steered` ×3. The turns that started were `['r-1', 'r-3', 'r-4']`.
`r-2` landed as a steer row. `r-3` "no, use c" and `r-4` "and log it" were stored as plain user
rows of separate turns, each answered separately.

**Tests and mutation.**

- Agent order: `test_steers_taken_together_share_one_row_under_the_first_uid` goes red when the
  join is reversed (mutant in `mut/src/hermes/agent/turn.py:424`), green on HEAD. Proven.
- Gateway turn order per chat: `tests/property/test_gateway_session.py` invariant
  `chats_run_in_arrival_order` (`:305`), and `tests/property/test_gateway_robust_order.py`.
- RPC head-only steer rule: **unproven**. With `take_steer` taking the first steer anywhere, no
  test in the three files above goes red. The property's scripted `Agent.run`
  (`test_gateway_session.py:69-128`) never calls `host.take_steer`.
- Batching of steers in one window: no test, and broken as shown above.

**Status: partial.** Order holds and is proven at agent level. At RPC level it holds but is
unproven. Batching and the honesty of the receipts are broken.

**Design.**

1. `TurnHost.take_steers() -> tuple[SteerInput, ...]`: every consecutive steer at the inbox head,
   in order. This is opencode's boundary plan, `Array.takeWhile(steers, isPrompt)`
   (`packages/core/src/session/inbox.ts:521-534`). The engine pushes them all. The agent already
   joins them into one row under the first uid and lists every uid in `SteersLanded`.
2. One owner of input order for in-process hosts too. The REPL `Host.pending: deque[str]` becomes
   the same typed inbox, `deque[Entry]` with `mode`, from one module shared with
   `hermes.rpc.live` (or the REPL drives `Live`). Interrupt-mode placement is decided once.
   Recommendation: the interrupting message goes ahead of messages held by a Stop, and behind
   messages queued while the turn ran, matching RPC.
3. Proof: a stateful property over the real `Live`. Its scripted agent reaches a tool boundary on
   a gate and calls `host.take_steers()`. The interleavings of `send(mode)`, `boundary`, `finish`
   and `stop` must satisfy two rules: delivered order = admission order, and all steers present at
   a boundary land in one row. Mutants (head-only removed, take-one) must go red.

---

## 33. Keeping queued messages on hold after stop

**Main** (four different behaviours; the operator: "they often never come back, or end in broken
states").

- **Desktop** (Dec 5, HADESK-57). Stop holds the owner's FIFO:
  - `session.interrupt {hold_queue}`; the drain claims no held row
    (`gateway/session_queue_hold.py`)
  - `queue_held` in snapshots; Resume = `prompt.resume_queue`
  - only *new* input (decided by the admission write's `created` flag) releases the hold; an edit
    of a held row stays held
  - send-now does not hold
  - commits 26f5606838, 673cd76683, c8e16b4d52, e06a62a676; docs promise "Stop pauses the queue"
- **Gateway chats.** `/stop` cancels every queued `messaging:*` row silently
  (`gateway/run_inbound.py:690`, `_hm_stop_owner_turn`; e69cda137a), except behind a lost turn.
- **Ink TUI** (canonical). `session.interrupt` without `hold_queue`, so the FIFO runs the next row.
  Double-Enter is force-send (`turnController.ts:374-455`).
- **Classic CLI.** Queued items run after an interrupted turn (6aef475bd2, 1f9aa6ab6e, 71d9f19508).
- **Leftover steer after the user's Stop.** Issue #159085: it started a new turn. Fixed by
  34f2ce4cbd (Stop during the model call), 58d380ced5 (Stop during cleanup), 833918ade8 (ACP/CLI
  late Stop). Main drops the steer (or ACP shows it), never auto-runs it. Soft interrupts still
  hand it back (`interrupt_control.py:354-368`).

Recovered intent: a person's Stop ends the turn and nothing they typed starts a turn by itself
afterwards. Queued and unsent words stay visible and editable until the person resumes, sends new
input, edits or deletes them. A send-now (interrupt mode) is not a Stop.

**Rewrite at HEAD.**

- RPC: `Interrupt` has no hold (`src/hermes/rpc/methods.py:820-823`). `_interrupt_locked`
  (`sessions.py:459`) cancels and withdraws prompts. `_finish` (`sessions.py:740-778`) starts
  `live.inbox[0]` at once. `steers_returned` (`sessions.py:956-964`, called at `engine.py:223`)
  puts the stopped turn's unsent steers at the inbox head, so **they start the next turn**.
  `Session.run_turn` returns unsent steers whatever the reason (`session.py:424-431`).
- Desktop: no paused state (`apps/desktop/src/composer/queue-panel.tsx`). This undoes main's hold.
- Gateway: `/stop` → `live.interrupt` (`chat_commands.py:113-118`), so the queue runs next. That
  is neither main's cancel nor a hold.
- REPL: `Host.settle` → `pending.extendleft(unsent_steers)` (`host.py:173`). The pump auto-submits
  on any `TurnEnded` (`app.py:715-716`), so queued text and leftover steers run after Ctrl+C.
- **The code disagrees with its own spec.** `formal/gateway_session/GatewaySessionNew.tla:108-116`
  `StopAccepted` *cancels* the inbox with notice. The code keeps it and runs it.
- `tests/e2e/test_rpc_conversation.py::test_interrupt_stops_the_turn_and_a_queued_follow_up_runs_next`
  asserts the auto-run. `tests/property/test_gateway_session.py` requires "at rest every message
  sent has run exactly once" across `/stop`.

**Probe.** `test_probe_a_steer_left_over_at_stop_does_not_start_a_turn`: a steer sent during a
model call (no tool), then `turn.interrupt`. Events: `turn.finished x-1 interrupted` →
`queue.changed []` → `turn.started x-2` → `turn.finished x-2 answered`. The user's Stop is followed
by a turn they never started, which is main's #159085 again. The probe covers a steer never
taken from the inbox (it goes through `_finish`). The path where the agent took the steer and handed
it back (`steers_returned` → inbox head → `_finish`) is established by reading.

**Status: broken.**

**Design** (owner `hermes.rpc.live.sessions.Live`; the REPL host and the gateway apply the same
rule).

1. Types:
   - `@dataclass(frozen=True) class Hold: stopped: TurnId; requests: frozenset[RequestId]`, held as
     `SessionLive.hold: Hold | None`.
   - `Interrupt(session, turn, hold: bool = True)`: Stop, Esc, Ctrl+C and `/stop` hold. The
     registry's own interrupt for an interrupt-mode send passes `hold=False`.
   - `QueueChanged(queue, held: bool)`.
   - New `turn.resume {session}`.
2. While held, `_finish` starts nothing. A stopped turn's returned steers join the head of the
   held queue, in order. They are never run by themselves and never dropped.
3. New input lifts the hold, and the FIFO then runs the held rows first. "New input" means a
   ledger write that created a row; a duplicate or a lost-receipt retry never releases
   (c8e16b4d52). An edit of a held row stays held. An empty hold is never set.
4. Persist `held` on the admission rows (`hermes.store.admissions`). Otherwise `Live.recover()`
   (`sessions.py:588`, called at boot `src/hermes/rpc/assembly.py:200-202`) runs the held rows
   after a restart. Main kept the hold in memory; the rewrite should not.
5. Surfaces:
   - desktop panel: "Paused" with Resume / Send now / Edit / Delete
   - TUI strip: "paused · Enter on an empty composer resumes · ↑ edits"
   - REPL: `Host.held` set by the user's interrupt; `_next_pending` only when not held;
     `/queue resume`
   - gateway `/stop` reply: "Stopped. 2 queued messages are on hold: /queue resume (or any new
     message) runs them, /queue clear drops them."
   Reference designs: opencode's `RunCoordinator.interrupt` claims the recorded wakes so settle
   starts no "dead-intent successor" (`packages/core/src/session/run-coordinator.ts:157-176`).
   pi-mono restores every queued steer and follow-up to the editor on abort
   (`modes/interactive/interactive-mode.ts:5069-5087`).
6. Proof:
   - Change `StopAccepted` in `GatewaySessionNew.tla` to hold, and add `Resume`. Invariants:
     `NoTurnAfterStopUntilResumeOrNewInput`, and `AtRest => every arrival delivered, held, or
     removed by the user`.
   - Replace the e2e test above with stop → nothing starts → `turn.resume` → it runs.
   - Add `stop`/`resume` rules to `test_gateway_session.py`.
   - Keep the leftover-steer probe as a test.
   - Replay main 34f2ce4cbd, 58d380ced5 and 26f5606838 as red tests.

---

## 34. Recovering a message the server accepted but never acknowledged

**Main.**

- Clients mint submission ids. The admission ledger answers a resend with the first receipt.
- Desktop: the composer journal and Retry (43686d1da6 "an interrupted send is never sent twice",
  8d079fbd28).
- Ink TUI: the pending-input journal (`lib/pendingInputs.ts`).
- A person's turn lost across an unclean restart is fenced `unknown` and **pauses the session's
  FIFO** with a notice. Queued followers stay saved, and `/discard` or resume is the way out
  (`gateway/run_inbound.py:712-716`, 00acf2946a "warn at startup about conversations blocked
  behind a lost turn", d4220ab522 for automation).

**Rewrite at HEAD.**

- Wire identity: `Send.request` is the stored message uid (`methods.py:787-790`).
  `_duplicate_locked` (`sessions.py:425-452`) and the ledger's `retry` mean a resend never runs
  twice.
- TUI (live tree): the journal is written before the composer clears, and the send goes through
  `deliver` (`apps/tui/src/run/inputs.ts:225-259`). Reconnect calls `reload` → `triage` against
  the queue and stored rows (`run/app.ts:327,405`). Alt+K retries the same request. The UI says
  "the running turn was lost with the backend · ↑ then enter sends your message again"
  (`run/app.ts:297-305`, `state/session.ts:156-170`).
- Desktop: `recoverSends` persists the exact wire request (`apps/desktop/src/session/recovery.ts`).
  A send whose reply is lost becomes `unknown` and is retried under the same id only on click
  (`session/live.ts:286-311`).
- Gateway: the platform message-id ledger (GD-04). `recover()` replays admitted inputs at start
  (`runtime.py:428-468`).
- **Lost turn at the server.** `Admissions.abandon_started` marks `started` rows `unknown`
  (`src/hermes/store/admissions.py:215`). `_adopt_locked` finishes a stored one as `unknown` but
  answers `Receipt(status="done")` (`sessions.py:602-604`). `_receipt` collapses everything but
  queued and started into `done` (`:807-811`). `TurnOutcome` has no lost value
  (`src/hermes/rpc/events.py:181`).
- `recover()` adopts and runs the session's queued followers at boot with no pause and no notice.
  The gateway chat is never told.

**Probe.** `test_probe_a_turn_lost_with_the_server`: `l-1` running (4 s delay), `l-2` queued,
SIGKILL, new server on the same home.

- After the restart the follower ran by itself: `reset`, `turn.started l-2`, `turn.finished l-2
  answered`.
- The transcript holds `l-1 user "Slow one."`, then `l-2 user "Follower."`, then the follower's
  answer. Nothing marks `l-1` as lost.
- Resending `l-1` gives `{'status': 'done', 'duplicate': True}`, the same as a finished turn.

**Tests.**

- Resend idempotence: `tests/e2e/test_rpc_conversation.py::test_a_tool_turn_streams_in_order_with_carried_ids_and_a_resend_runs_nothing`
- Reconnect from a cursor: `::test_a_client_that_drops_mid_turn_resumes_from_its_cursor_with_nothing_lost_or_doubled`
- TUI live tree: `apps/tui/tests/property/terminal-inputs.test.ts:230` "a lost send receipt keeps
  text and file ids together and requires one deliberate retry", and `:321`
- TUI journal property: `apps/tui/tests/property/journal.test.ts:106`. It imports the old `src/app`
  tree, and the shared `app/journal.ts` is what the live tree uses.
- Desktop: `apps/desktop/src/tests/e2e/composer-recovery.e2e.test.ts:21`
- Gateway: `tests/property/test_gateway_session.py` (restart and replay rules, GD-04 example
  `test_redelivery_while_running_answers_once`)
- Lost-turn handling: no test.

**Status: partial.** Recovery on the client and the wire is proven. A turn lost at the server does
not degrade gracefully: it is not typed, not shown, and its followers are not held.

**Design.**

1. Typed values:
   - `TurnOutcome` gains `"lost"`.
   - `Receipt.status` gains `"unknown"`, so a resend of an unknown request answers `unknown`. It
     never re-runs, because the side effects of the lost turn are unknown.
   - A typed `turn.retry {session, request}` mints a new request id linked to the original (a
     `retry_of` column on the admission).
2. At boot (`Live.orphans`/`recover`): for each `unknown` admission of a person, store one notice
   row (`display_kind="lost_turn"`, typed, not text-matched). Emit
   `turn.finished {request, outcome:"lost"}` to followers. Hold the session's queued followers
   with the #33 `Hold`, reason `Lost` (main's FIFO pause).
3. Surfaces render it from history, so a client that was not attached still sees it:
   - desktop and TUI: "Hermes stopped while answering this. Retry · Discard · Resume queue"
   - gateway: one chat message, "Your message '…' was interrupted when Hermes stopped. Reply
     /retry to run it again; your 2 later messages are waiting (/queue resume)."
   - classic REPL: in-process. Its "lost" case is the agent thread dying, already
     `TurnEnded(MODEL_ERROR)` (`host.py:149-152`). Nothing extra.
4. Provider side ("sent but no response", theme C #26) feeds the same `lost`/`failed` outcomes. Do
   not invent a second vocabulary.
5. Proof: the kill-9 e2e above becomes a test asserting `outcome=="lost"`, the follower held,
   resend → `unknown`, and `turn.resume` runs it. Add a crash rule to `test_rpc_turn_claim.py`.
   Replay main 00acf2946a's behaviour as a red test.

---

## Reference designs used

- **pi-mono** (`packages/agent/src/agent.ts:149-190, 308-341`; `agent-loop.ts:183-317`):
  - separate steering and follow-up queues of full `AgentMessage`s, images included
  - steering polled after every assistant turn, so a steer arriving during a final answer
    continues the same run instead of becoming a new turn
  - `one-at-a-time | all` drain modes
  - on abort every queued message goes back into the editor (`interactive-mode.ts:5069`)
- **opencode** (`packages/core/src/session/inbox.ts`, `run-coordinator.ts`):
  - a durable inbox with `delivery: steer | queue`, where a steer lands before the next model call
  - typed `Boundary = Control | Promote | Parked | Empty`
  - `plan()` promotes consecutive steers together and parks queued prompts mid-work
  - interrupt claims pending wakes, so nothing auto-starts after a Stop; new admissions wake normally
- **t3code** (`apps/server/src/orchestration-v2/EffectWorker.ts:367-440`, `EffectOutbox.ts:60-90,403-409`):
  - a steer is a durable effect naming a message (with attachments)
  - a declined steer, or one whose turn completed, is re-dispatched as a follow-up under the same
    message id with its attachments
  - a steer the interrupt overtakes is requeued unread

## Scratch artefacts

- `_refs/tmp/harness-1213/D-turns/probe/test_probe_steer.py`: the e2e harness copied from
  `tests/e2e/test_rpc_conversation.py`, plus the probes:
  - `test_probe_a_steer_with_an_image_keeps_the_image` (fails: no attachment part, no image hint)
  - `test_control_an_idle_send_with_an_image`
  - `test_probe_a_steer_left_over_at_stop_does_not_start_a_turn` (fails: `x-2` started)
  - `test_probe_rapid_steers_in_one_tool_window_land_together` (fails: `r-3`, `r-4` started)
  - `test_probe_a_turn_lost_with_the_server` (prints; the follower auto-runs, resend says `done`)

  Run from the repo with
  `n.sh .venv/bin/python -m pytest -c pyproject.toml --rootdir=$PWD <probe> -s -k <name>`.
- `_refs/tmp/harness-1213/D-turns/mut/src`: the copy of `src/hermes` used with
  `PYTHONPATH=…/mut/src`. It now carries the `_push_steer` no-op mutation (re-rsynced from HEAD before it). Re-rsync it before reuse.
