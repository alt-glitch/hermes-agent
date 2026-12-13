# Plan: gateway runtime (lead `gateway`)

Worktree `/home/dev/workspaces/_refs/wt/gateway`, branch `rw/gateway`. Survey
`notes/arch/gateway-cron.md` (section 2 = acceptance list, 5-7 = worklist, 9 = shape).
Bug classes `notes/bugclasses/gateway-delivery.md` GD-01..16 and `desktop-tui-state.md` T5, T6, T9.
GD numbers below follow the bug-class file (the kickoff's numbering is shifted by one or two:
its "GD-04 key collision" is file GD-03, "GD-06 dedupe across rebuild" is GD-04/GD-11,
"GD-08 duplicate tail" and "GD-09 ambiguous retries" are GD-06/GD-07).

## Paths and the split with other leads

Mine: `gateway/**` except the platform-adapter half of `gateway/platforms/`, plus
`gateway/platforms/api_server*.py` (the HTTP API server is mine by the kickoff), `bots/`,
root `session_keys.py`, `registration_lifecycle.py`, `process_identity.py`, tests under
`tests/property/test_gateway_*.py`, `tests/integration/gateway/`, `tests/e2e/gateway/`,
and the old `tests/gateway/` (deleted as the code it imports goes).

| Lead | Owns | Seam with me |
|---|---|---|
| platforms | `gateway/platforms/` except `api_server*`, `plugins/platforms/`, `scripts/whatsapp-bridge/` | imports `gateway/contract.py` (mine, landed f7c920453b). Adapter builds `Inbound`/`ChatRef` at its boundary (canonical ids, prospective Discord thread folded into `thread_id`+`THREAD`), calls the gateway sink; the gateway calls `send/edit/delete/typing` with `Outbound` and gets a `SendResult` per write. Splitting into parts and resume-at-first-unlanded-part move to the base (GD-07); busy guard, pending slots, dedupe caches leave the adapter (GD-04, GD-08, GD-11). |
| rpc | `tui_gateway/`, `acp_adapter/`, the one implementation of each session RPC verb | my WS server (`gateway/session_controls.py` table today) dispatches to their verb functions. Files I hand over or delete once their single implementation exists: `session_config.py session_tui_config.py session_ancillary.py session_shell.py session_tui_ops.py session_tui_side.py session_llm_oneshot.py session_images.py session_complete_path.py session_prune.py session_usage.py session_active_list.py session_onboarding.py session_stored_reads.py session_skin.py session_display.py session_picker_fields.py session_info_reads.py session_tui_reads.py session_history_mount.py` (to be confirmed against `plans/rpc.md`). |
| cron | `cron/` | `gateway/cron_fire.py` and the tick hook stay mine; delivery of cron output goes through my delivery API. |
| persistence | storage incl. `shared-state.db`, `state.db` schema | I call the store; schema unchanged. |
| cli-services | `hermes_cli/gateway*.py`, service install | `gateway restart` linger fix is shared; I own the gateway-side exit code. |
| kernel | `hermes_core` | token locks move onto `hermes_core.proc.Lease`, profile scope onto `hermes_core.home.Home` when it lands. |

## Core types (data first)

- `gateway/contract.py` (landed): `ChatRef`, `ChatType`, `Isolation`, `route_key()`,
  `key_profile()`, `Inbound`, `InboundKind`, `Media`, `Sender`, `ReplyRef`, `Outbound`,
  `Outcome = ok|failed|unknown`, `SendError`, `SendResult`, `AdapterCaps`, `LenUnit`, `Wait`.
- `SessionRuntime = Idle | Running(turn) | AwaitingPrompt(turn, prompt)`; `Turn(id, generation,
  admission_id, claim)`; the per-session FIFO is the durable `session_admissions` table, read
  through one `SessionQueue` per session; "busy" = a `Running`/`AwaitingPrompt` value in one dict.
- `Claim` (T9): an owned busy token; `release()` is a no-op unless it is the current claim.
- `WriteLog` (GD-06/07): per turn, each write `{ok, failed, unknown}`; what the user sees is
  derived from the log; any unknown write marks later re-sends "possible duplicate".
- `RouteGeneration` (GD-09): monotonic per route, bumped by `/stop` `/new`; checked at egress.
- `EventWriter` (T5): per session, stamps seq, appends to the replay ring and enqueues to every
  socket under one lock; frames carry the runtime epoch (T6).
- `AccessPolicy` (GD-14): built once from parsed config; `decide(principal, chat, profile)`.
- `ProfileContext` (GD-16): home, config snapshot, secrets, relay identity; a constructor value.
- `TokenLock` (GD-13): `flock` on a per-token file, released by the kernel at death.

## Modules (target lines; today's in parentheses)

| Module | Job | Budget |
|---|---|---|
| `contract.py` | adapter contract | 400 |
| `app.py` + `locks.py` | lock claim, boot phases in parallel, signals, drain/restart via control socket, exit codes 0/1/2/75/78, systemd notify (21.2k lifecycle + 2.9k status/locks) | 1,800 |
| `config.py` | typed gateway/platform config per profile, no env bridge (4.3k) | 900 |
| `inbound/` | admission, `AccessPolicy`, pairing, durable dedupe, chat mute (6.7k) | 2,400 |
| `session/` | routing on `sessions`, `SessionRuntime`, FIFO, recovery, event writer (8.0k store + 10.1k authority) | 6,000 |
| `turn.py` | agent cache, executor, interrupt/steer/redirect, one follow-up drain (14.3k) | 2,500 |
| `stream.py` + `delivery.py` | stream consumer on the write log, egress gate, dead targets with TTL, ledger, mirror (3.5k + 1.7k + outbound 1.1k) | 2,600 |
| `commands/` | chat slash commands (5.7k) | 3,500 |
| `notify.py` | notices, watchers (4.1k) | 1,000 |
| `api_server/` | one SSE writer per protocol, one turn body, one idempotency store (10.0k) | 4,500 |
| `relay/` | per-profile credentials (6.4k) | 3,000 |
| rooms + bots + kanban watchers (10.9k + bots 5.9k) | | 6,000 |
| remaining `session_*` not handed to rpc (21.3k) | | 6,000 |

Target for my paths: about 52k from 149.4k (35%).

## Units (ordered; tick as they land)

- [x] U0 `contract.py` + GD-03, GD-12 property tests (f7c920453b). Broken variants: no escaping
  fails GD-03 on the Matrix/Slack examples; no clamp fails GD-12 (`inf`, OverflowError).
- [ ] U1 Boot and lifecycle (agent A). Measure both trees alternating; remove the measured
  limiters (unfiltered adapter registry resolve, aiohttp via cron_fire, `git` in the pid claim,
  plugin-catalog parse, bundled-manifest YAML parse, turn warmup importing run_agent/mcp/fastapi,
  import-time env bridge, fixed sleeps, env probe); fix `READY=1` without watchdog; then fold
  lifecycle into `app.py` + `locks.py` with `TokenLock` on flock (GD-13 property test). Check:
  boot bench, contract check, `hermes gateway run|status` e2e.
- [ ] U2 Stream + delivery (agent B). `WriteLog`, egress generation gate, stream consumer
  rewrite, dead-target TTL, `typing_indicator` in the one typing loop. GD-06, GD-07, GD-09,
  GD-15 property tests. Deletes streaming TTS and the test-only `stream_events.py`.
- [ ] U3 API server (agent C). `gateway/api_server/` package; routes, SSE shapes, headers and
  `response_store.db` unchanged; integration tests boot the real gateway with the fake
  provider and drive turns over HTTP.
- [~] U4 Session machine (me). Landed: `gateway/sessions/slots.py` TurnSlots (7fb7b56c0a) with the T9/GD-09
  state machine; the real-gateway harness (loopback platform + fake provider, 1d59d9159f) and the
  real-gateway session state machine (efcfb5aedc). Open: move the runner's busy stores onto TurnSlots
  (waits for U1/U2 to release run.py and run_turn*.py). `SessionRuntime` + `Claim` + one FIFO path; the 8 busy and 7 queue
  stores collapse; one turn-exclusion scheme. Property: `RuleBasedStateMachine` over inbound,
  interrupt, steer, stop/new, restart, reconnect with a scripted agent (GD-08, GD-09, GD-10, T9).
- [~] U5 Inbound (me). Landed: GD-10 `gateway/inbound/ledger.py` CommandLedger (efcfb5aedc), counterexample
  reproduced on the baseline through the real gateway (redelivered /new ran twice). Open: Durable dedupe on `(platform, bot, message id, edit rev)` with the digest
  over provider fields only (GD-04, GD-05, GD-11); `AccessPolicy` (GD-14); `ReplyTarget` (GD-15).
- [ ] U6 Event writer (me). Seq under the write lock, epoch on frames (T5, T6).
- [~] U7 Profile scope by construction (GD-16). Done: `_pre_agent_fallback_notice`, `_reasoning_config`,
  `_show_reasoning` runner slots removed (returned per turn / read per source). Open: relay creds,: `ProfileContext`; relay credentials per profile
  (no `os.environ` writes); remove the runner-wide `_pre_agent_fallback_notice` and
  `_reasoning_config` slots (per-turn values).
- [ ] U8 Subtraction: dead code (survey 5 #13 #14 #16), `gateway.run` patch hub local imports,
  class-level test defaults, `getattr(self, ...)` guards, comment archaeology, old tests.
- [ ] U9 Commands, notifications, relay, rooms/bots consolidation (second wave of agents).
- [ ] U10 Final: loc rows, contract check, ruff/ty, alternating boot bench, report.

## Contracts preserved and how each is checked

| Contract | Check |
|---|---|
| session-key bytes | `test_gateway_route_key.py`: golden keys + differential vs the original builder for colon-free ids |
| `hermes gateway *` help, exit codes | `scripts/contracts/capture.py check`; e2e boot/stop test asserts exit codes |
| HTTP routes, SSE frames, headers | integration tests over real HTTP with the fake provider |
| RPC verbs/events used by TUI/Desktop | rpc lead's contract registry; my WS server keeps the table |
| state.db / response_store.db / gateway files | unchanged schema; integration tests read them back |
| config keys and legacy env names | config parse property test over both spellings |

## Decisions

- D1 Session keys escape `%` and `:` inside ids. Every key whose ids hold neither keeps its
  bytes (differential test). Keys with colon-bearing ids (Matrix rooms/users, Teams
  conversation ids) change: declared break, migrated once from `origin_json` when routing moves
  onto the `sessions` table (U4). The thread-vs-participant slot order is kept for byte
  compatibility; it is unambiguous because no platform issues a thread id equal to a member id.
- D2 `Wait` clamps to [0, 86400] s; `inf`/huge become the cap, NaN and non-times are `None`.
- D4 GD-14 (AccessPolicy) is not built in this run: the platforms lead keeps the adapters' early
  gates (their plan, GD-14 row "later"), so one policy object would still have N parsers beside it.
  The runner's gate stays the one function `_is_user_authorized`; recorded as skipped.
- D5 T6 server half already holds: every `SessionEvents` frame carries `replay_epoch` and seq is
  stamped under the session lock (T5 tests). The fan-in dedupe is the desktop lead's.
- D6 GD-08: the confirmed counterexample is the adapter's one-slot merge (`base.py`, platforms').
  Through the real gateway the runner routes busy follow-ups to the durable FIFO; the session state
  machine asserts no loss, per-chat order and exactly once in queue mode.
- D3 Subagents work in this worktree on disjoint file lists and commit their own paths; no
  branch merges besides `rewrite/first-principles`.

## Misaligned behavior fixed (filled as units land)

- A redelivered command message ran again (any platform; only Telegram /restart had a guard): now at
  most once per (platform, bot, chat, message id, edit revision), durable across restarts.
- GD-05: a redelivery differing only in chat title, sender display name or topic was refused as
  "a different message under this message id" (confirmed on the baseline end to end): the committed
  labels stand in for the same chat and sender ids (7511de7224).
- `/reasoning show|hide` in one chat flipped a runner-wide default that every other platform and
  profile without its own override then used until restart; `/reasoning` status in a Desktop session
  did the same. The default is now read from the profile's config per source.
- The pre-agent provider-fallback notice and the reasoning config lived in runner-wide slots any
  concurrent turn could overwrite; both are per-turn values now (returned, never stored).

## Facade kept for other subsystems

Names imported from outside `gateway/` today (counts of import lines): `gateway.status` 205,
`gateway.session_context` 93, `gateway.config` 46, `gateway` 44, `gateway.warning_notifications`
41, `gateway.webapp_listener` 40, `gateway.platform_registry` 37, `gateway.control_socket` 30,
`gateway.runtime_ownership` 25, `gateway.run` 21, `gateway.hosted_rooms` 20, others under 15.
Each unit keeps the names other subsystems import working and lists them here when it moves them.

## Outside my paths

## Log

- INCIDENT 2026-12-10 12:35Z: I ran `scripts/run_tests.sh` without the worktree wrapper. Its env
  bootstrap wrote under `~/.hermes` before failing on the hypothesis pin: created
  `~/.hermes/installs/207284c1a1067bae/` (475 MB, born 12:35:25), wrote
  `~/.hermes/logs/update_receipts/pm_20261210T123624Z-sync-1920091-*.json`, replaced
  `~/.hermes/logs/update_receipts/latest.json` and `~/.hermes/tools/facts.json`, touched
  `~/.hermes/cache/uv`. Not deleted (deleting under `~/.hermes` is the user's call). Tests run only
  through `wt/gateway.sh .venv/bin/python -m pytest` from here on.

- 778e5fbd06 T5 tests; 7511de7224 GD-05 fix + GD-04 restart test; 91aef712ac old guard tests dropped.
- f7c920453b contract + GD-03/GD-12; 7fb7b56c0a TurnSlots + T9; 1d59d9159f loopback harness;
  efcfb5aedc CommandLedger (GD-10) + real-gateway session machine.
