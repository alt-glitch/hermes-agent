# Plan: gateway-bots (helper of the `gateway` lead)

Worktree `/home/dev/workspaces/_refs/wt2/gateway-bots`, branch `rw/gateway-bots` (from `rw/gateway` 27671dc9db).
Scratch `/home/dev/workspaces/_refs/tmp/gateway-bots/` (captures of `main` in `capture/`, broken variants in `broken/`).
Code: `src/hermes/gateway/bots/` (new subpackage). Kickoff: the gateway lead's brief to this helper (Bot Mode server side).

## Restatement

**For the user.** Someone running Hermes with several agents (profiles) drives them from the desktop's Agents view or
from cron. Each agent has one forever conversation, its *Bot Chat* (a session titled exactly `Bot Chat`). They rely on:
(a) a routine whose `deliver` is `bot-chat` or `bot-chat:<agent>` landing in that agent's Bot Chat as a message the agent
then answers, once per run, whether or not a desktop is open; (b) a routine whose `deliver` is `inbox` filing its run
into the profile's Inbox (unread until opened); (c) a routine whose `deliver` is `room:<id>[@profile]` posting one
message into a group chat; (d) agents messaging each other (`message_agent`: into the target's Bot Chat, signed, the
reply carried back); (e) their group chats (rooms: members, log, turns) continuing to exist and run.

**Inputs.** Cron results handed to the gateway's courier (`Target`, text) with the job and its execution id; a run's
session id; a sender agent's `message_agent` call; desktop calls on the rpc wire. **Outputs.** One admitted user turn in
the target profile's Bot Chat (rpc `turn.send` on that profile's live registry); a marked, unread run session; one
`message.user` event in `hosted_room_events`. **State.** `state.db` of each profile (`sessions` titles/hidden/
`model_config`/`last_read_at`, `session_admissions` for request ids, `hosted_rooms`/`hosted_room_events`), all
`main`'s formats. **Must never.** Admit one run twice (a retried delivery, a restarted gateway); create a second Bot
Chat when one exists or put a delivery into a session that is not the canonical one; deliver to a profile the gateway
does not serve and call it delivered; post to a room another gateway owns. **Hard.** Idempotence across restarts
(the request id must be a pure function of job, execution and target, and the store must remember it before the turn
runs); "once" vs. a Bot Chat that does not exist yet (creation and first admission race with a desktop creating it);
the room driver (member turns, rounds, holds, peers) is ~6k lines in `main` and its log is a durable state machine.

## References read (untrusted, read only)

- DeepSeek Harness `packages/schedule/schedule/src/types.ts` (`ScheduleTarget`, `ScheduleDeliveryReceipt`) and
  `runtime.ts` (`deliverNow`): a scheduled delivery's target is a tagged union (`session` / `new_once` reserved at
  creation / `new`), and the receipt means *durable admission into the session's inbox, not model completion*, keyed by
  a message id. Taken: a cron delivery's success = admitted (the rpc registry stored the request id), not "the agent
  answered"; the target is a typed union (`BotChat(profile)`, `Inbox`, `Room(id, profile)`) resolved once.
  Rejected: reserving a session id at job creation (the Bot Chat's identity is its title, `main`'s contract).
- DeepSeek Harness `packages/team/agent-team/src/{types,journal}.ts`: agent-to-agent messages as branded ids
  (`TeamMessageId`), per-lead serialized transactions (`transact`), "visible but persistence unconfirmed" as its own
  error. Taken: branded `DeliveryId`; one serialized door per target profile (the Bot Chat creation runs under one lock).
- pi-mono `packages/durable` (read by the gateway lead for slice 9; re-read `documents.ts` `addressId`): an address
  that names the current incarnation. Taken: the Bot Chat is addressed by (profile, title); the session id behind it is
  the incarnation, looked up at each delivery (a retired Bot Chat makes the next delivery create a new one).

## Interface table (`hermes.gateway.bots`, 368 lines)

| Name | One line |
|---|---|
| `DeliveryId`, `delivery_id(job, execution, target) -> DeliveryId` | `bot:<sha256(json([job, execution, target]))>`: one Bot Chat delivery, a pure function of the three; the rpc request id it is admitted under. |
| `cron_message(job_name, output) -> str` | `main`'s Bot Chat turn text for a routine's result. |
| `find(db) -> str \| None`, `ensure(db) -> str` | the session holding the `Bot Chat` title; `ensure` reserves the titled row (source `cli`) when none, the unique title settling a race. |
| `admit(app, request, text, cwd) -> Admitted(session, duplicate)` | `turn.send` with `notice=True` into the Bot Chat of `app`'s profile. |
| `file_run(db, session, job_id, job_name, output, now) -> str \| None` | the Inbox: marker + unread on the run's session (via `hermes.store.session_rows.file_in_inbox`). |
| `Address.parse`, `Post`, `RoomId`, `post(db, authority, item, now) -> (seq, repeated)`, `Refused`, `gateway_id(root)` | one `message.user` event in a room this install's gateway owns. |
| `Peers = Callable[[str], App \| None]`, `lanes(home, peers, cwd) -> dict[str, Lane]` | the three lanes the gateway's scheduler gets (`_assemble.start(peers=)`, `_host.Host._peer`). |

## Interfaces added for others

- `hermes.cron.deliver.Report` (job id/name, execution, run session, unwrapped output, failure) and
  `Courier.send(target, text, report)`; tokens `bot-chat[:p]`, `inbox`, `room:<id>[@p]` resolve to
  `Target(BOT_CHAT|INBOX|ROOM, ...)` (never part of `all`).
- `hermes.rpc.methods.Send.notice: bool = False` (wire: `notice?: boolean`).
- `hermes.store.session_rows.INBOX_MARKER`, `file_in_inbox(db, session_id, marker)`.

## Edits in files owned by others

- `hermes.cron.deliver` (cron): the three non-chat tokens, `Report`, `Courier.send(..., report)`: lanes need the
  run's identity and unwrapped output, not the chat text.
- `hermes.cron.run`, `hermes.cron.scheduler.Outcome`, `hermes.cron.host` (cron): the run's session id and execution id
  carried to delivery (the Inbox files the session; the execution makes a delivery's identity).
- `hermes.rpc.methods.Send.notice`, `hermes.rpc._live` (rpc): a notice's turn is stored in the admissions ledger before
  it starts (`_hold_locked` takes the lease first), so a stop in between runs it at the next start, and its payload
  digest carries `notice` (a user input's digest unchanged); `hermes.rpc._agent`: a notice's user row is
  `display_kind = internal_notification`. `packages/wire/src/contract.ts` regenerated.
- `hermes.agent.session.Session.run_turn(display_kind=)`, `hermes.agent._turn.run_turn(display_kind=)` (agent): the
  user row's display kind passed through.
- `hermes.store.session_rows.file_in_inbox` (store): the Inbox write (marker at the tip, `last_read_at = 0.0` over the
  lineage).
- `scripts/test/shards.py` (overall lead): a path may name a test file.

## Progress log

- Start (2026-12-11): read the briefs, the gateway plan Run 4, cron and rpc plans, `main`'s bot-mode doc, cron delivery
  (`scheduler_delivery.py`, `scheduler_delivery_room.py`, `inbox.py`), `bots/live_delivery.py`, `gateway/session_bot.py`
  (the deliver door), `gateway/session_inbox.py`, `tools/message_agent_tool.py`, `hosted_room_context.py`.
- Restart r4b (2026-12-11): branch reset onto `rw/gateway` 2b82f8ce82 (the kickoff's head); the draft 42f231c522 read
  (cron `Report` passed to lanes, `Send.kind = notification`, Bot Chat title at creation). Re-capturing `main` next.
- 12:30 capturing main (bot-chat, bot-chat:work, inbox) into capture/c1
- Capture c1 (`capture/c1/dump.json`): `main` with jobs bot-chat, bot-chat:work, inbox. Bot Chat created in each
  profile's own state.db: source `local`, created_source `cli`, title `Bot Chat` (title_source `user`), cwd = $HOME;
  user row `[Cronjob "<name>" output — scheduled job, not the user. Review it, act on anything that needs action, and
  summarize for the chat.]\n\n<output>` display_kind `internal_notification`, then the agent's answer. Inbox: the
  run's session gets `model_config.cron_inbox = {job_id, job_name, delivered_at, preview}` and `last_read_at = 0.0`.
  All three executions `delivered`.
- Capture c2 (`capture/c2/dump.json`): room + bot-chat:ghost. Room post = one `hosted_room_events` row: kind
  `message.user`, event_id `cron-post:<sha256(room\0job\0execution\0False)[:40]>`, actor `{display_name: job name, id:
  "cron:<job>", kind: user}` (notice: `cron-notice:`), payload `{text: raw output, thread_id: "cron-<digest[:24]>"}`,
  epoch = room's; room row next_seq/event_bytes/updated_at advance. Only into a room whose owner key
  (`state_meta` `gateway.hosted.owner.v1:<room>`) is in the profile's state.db and whose authority is
  `install:<root/install_id>`. bot-chat:ghost: `delivery_failed`, `no delivery target resolved for deliver=bot-chat:ghost`.
- 12:39 code for all three lanes committed (untested); next: e2e tests/e2e/test_cron_gateway_bots.py
- 12:40 running e2e test_cron_gateway_bots.py (first run)
- 12:40 e2e green (runs/e1.txt), committed
- 12:42 broken variant recorded (broken/delivery-id-nonce.{diff,txt}: integration test fails); running main_bots --rewrite for the differential
- 12:43 offline compare of capture m1 (main) vs r1 (rewrite): all same; running the differential under pytest
- 12:44 running shards: test_cron_*, test_gateway_*, test_rpc_*, my new tests (runs/shards1.txt)
- 12:45 Send.kind renamed Send.notice (kind is the wire's tag field; tsgen made it required); contract.ts regenerated
- Judge so far: e2e `tests/e2e/test_cron_gateway_bots.py` green (`runs/e1.txt`); integration
  `tests/integration/test_gateway_bots_once.py` green (`runs/i1.txt`), red on the broken variant
  (`broken/delivery-id-nonce.{diff,txt}`); differential `tests/differential/test_gateway_bots_vs_main.py` green with
  HERMES_BASELINE (`runs/d1.txt`; offline compare of `capture/m1` vs `capture/r1` all same).
- 12:50 shards1 ran across my mid-run rename (invalid); re-running as shards2
- Shards2 (`runs/shards2.txt`, logs `shards2/`): test_cron_*, test_gateway_*, test_rpc_* + my two new tests, 61 files
  with HERMES_MAIN/HERMES_BASELINE set: 511 passed, 1 failed, 1 skipped, 1 xfailed (counted from the progress dots:
  this shards.py drops pytest's summary line). The failure, `test_rpc_acp.py::test_cancel_during_a_slow_step_answers_cancelled`,
  fails the same on the lead's worktree (cd0f77bea8): not this slice.
- Not done: inbox fallback to the origin chat for a run with no session; bot-chat failure notices muted/suppressed
  as main's `diagnostic` category; redaction of lane payloads (cron's chat lane lacks it too); room driver.
