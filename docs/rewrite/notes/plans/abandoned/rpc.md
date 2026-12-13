# Plan: rpc (tui_gateway, acp_adapter, the wire contract, the shared session verbs)

Lead `rpc`. Worktree `/home/dev/workspaces/_refs/wt/rpc`, branch `rw/rpc`. Survey
`notes/arch/persistence-rpc.md` §2.10-2.11, §4.4, §5 R1-R8, §6-§9 (RPC half) and
`gateway-cron.md` §5 #2. Bug classes `bugclasses/desktop-tui-state.md` T5, T6, T9, T10-T14, T15-T17
(server side). Scratch and evidence: `/home/dev/workspaces/_refs/tmp/rpc/` (`methods.json`,
`callers.json`, `callers.py`, `drive_stdio.py`, `drive_gateway.py`).

## 0. What the code is today (evidence for the decisions below)

- ONE WebSocket server: `tui_gateway/ws.py:854 handle_ws`. The gateway mounts it
  (`gateway/run_api.py:404,442`) and so does the dashboard (`hermes_cli/web_routers/chat_ws.py:689`).
  With a session authority in scope it builds `gateway.session_controls.AuthorityConnection`
  (`ws.py:416-424`) and falls back to the legacy table on -32601 for non-session verbs
  (`ws.py:440-448`, `ws_legacy_fallback.py:53-62`); without one it runs `server.dispatch` only.
- TWO method tables, TWO session authorities: `AuthorityConnection.handlers()` (rebuilt per frame,
  `session_controls.py:279-357,428`) over `LiveSession`/`SessionAuthority`, and `server._methods`
  (268 legacy) over the untyped `server._sessions` dict (119 keys). The legacy authority is live in
  production where `dashboard.sessions: legacy` (default on Hermes Cloud agents,
  `hermes_cli/web_server_session_relay.py:10-13`), on attach-only hosts (`:206-230`) and for an old
  Desktop pool backend. Ink and Desktop speak canonical to the gateway
  (`ui-tui/CANONICAL_GATEWAY.md:3-7`); nothing in a product launches `tui_gateway.entry`
  (`entry.py:303-311`; only `apps/desktop/e2e/real-session-builder.ts:74` and
  `scripts/probe_active_session_exclusivity.py`).
- T5 confirmed by reading: legacy `write_json` stamps seq under `_replay_lock` and writes after
  releasing it (`server.py:565,574-575`); the gateway's `SessionEvents.publish` already stamps and
  enqueues under one lock (`gateway/session_events.py:159-199`). Both share the process ring
  `event_replay` (64 sessions, 64 MiB), so legacy traffic evicts gateway rings and vice versa.
- T6 (server side): legacy `session.create`/`session.branch` dedupe by `idempotency_key` in a
  process dict with a 300 s TTL (`server.py:117-121`, `methods_session.py:242-275`,
  `methods_session_branch.py:91-100`), keyed by the client key alone; legacy `prompt.submit` has no
  request id at all. Canonical submits are durable: `session_admissions UNIQUE(principal,target,request)`.
- T9: `session["running"]` is a bool written at 25 sites in 9 files.
- 92 files outside my paths import `tui_gateway`/`acp_adapter` (gateway 47, hermes_cli 26, agent 6,
  tools 5, scripts 4); list in §9.
- Measured today (one run each, warm cache): stdio boot to first reply 2.2 s (baseline) / 3.0 s
  (worktree); `session.list` 21 ms, `session.resume` 117 ms on the 2,000-session bench store.
  Real gateway attach + one canonical turn with the fake provider works (`drive_gateway.py`: attach
  12.9 s cold, 16 framed events, `message.complete` delivered).

## 1. Target shape

```
tui_gateway/
  rpc/                  transport-independent core (new; everything below imports only this + contracts)
    wire.py             frame codec, ErrorCode table, ok()/err(), parse once at the edge          ~200
    table.py            Method(name, params, result, handler, lane, scope, catalog) + TABLE;
                        @verb binds handler to its contract at import; lanes/scopes are fields   ~300
    dispatch.py         parse -> bind profile scope -> route lane -> handler -> check result      ~350
    events.py           EventLog per session: seq stamped, ring appended and peers enqueued under
                        ONE lock; since(cursor) gapless or snapshot_required; epoch per log        ~250
    claims.py           BusyClaim: acquire(kind) -> token; release only by the current token      ~80
    ledger.py           request-id ledger stored with the session record (no TTL)                 ~80
  verbs/                ONE implementation of each session verb, called by both servers           ~4,000
  handlers/<topic>.py   thin non-session handlers (pet, wake, vault, billing, projects, mcp, ...) ~7,000
  contracts/            Pydantic wire models = the table's param/result types (one catalog)       ~6,000
  ws.py stdio.py        transports                                                                ~800
acp_adapter/            gateway_server.py + content/permissions/tools/catalog helpers             ~2,500
scripts/gen_gateway_contracts.py  renders TABLE -> apps/shared/src/gateway-contract.generated.ts
```

One authority (end state, needs the gateway lead): the persisted store plus the gateway's live-turn
registry. tui_gateway keeps no session dict; a standalone process (legacy dashboard mode, Hermes
Cloud, attach-only host, stdio) composes the same `SessionAuthority` in-process, and the legacy
session-shaped verbs become translations over it.

## 2. Core types (data first)

```python
class Lane(Enum): SERIAL, POOL, CONTROL, READ, TREE, ANSWER     # replaces _LONG_HANDLERS, _WS_CONTROL_METHODS,
                                                               # _WS_CONCURRENT_READ_METHODS, _TREE_RPC_METHODS
class Scope(Enum): NONE, PROFILE, SESSION                      # replaces 5 scope wrappers (T15)

@dataclass(frozen=True, slots=True)
class Method:
    name: str; params: type[Params]; result: type[Result]
    handler: Callable[[Call, Params], dict]; lane: Lane; scope: Scope; catalog: Literal["legacy", "canonical"]

@dataclass(frozen=True, slots=True)
class Cursor: epoch: str; seq: int                              # a client's replay position

class EventLog:                                                 # one per session (legacy and canonical)
    def publish(self, frame: dict, deliver: Callable[[dict], object]) -> int   # stamp+ring+deliver, one lock
    def since(self, cursor: Cursor) -> Replay                    # events after cursor, or snapshot_required
@dataclass(frozen=True, slots=True)
class Replay: epoch: str; latest: int; events: tuple[dict, ...]; snapshot_required: bool

class BusyClaim: kind: ClaimKind; token: int                    # ClaimKind = USER | AUTO | NOTIFY | COMPRESS
```

## 3. Units (ordered; each lands as its own commit, checked before the next)

- [x] U0 This plan. Agree seams with `gateway` (§7) and `cli-core` (slash).
- [x] U1 (9fcda6f4e7) ACP: delete the in-process agent, dead in production (`acp_adapter/server.py:289-292`
  returns `GatewayACPAgent` whenever no `session_manager` is passed; the only production
  construction, `entry.py:207`, passes none). Goes: `server.py` body, `session.py` (keep the two cwd
  helpers gateway_server imports), `commands.py`, `events.py`, `tools.py` parts only the old agent
  used. Check: ACP e2e test (U9) + `hermes acp --help` contract.
- [ ] U2 Legacy methods with no caller (list §5): delete handler, contract and helpers only they
  reach; regenerate the TS contract. Check: generator `--check`, caller scan re-run, `tsc` on
  `apps/shared`.
- [ ] U3 Other dead code: `synthetic_turn.py` (reached only with `HERMES_ISO_CERTIFY_SYNTH_TURN=1`
  from `scripts/iso-certify.py`), test-only hooks in production modules (`reset_replay_state`,
  `_released_keys` finalizer path once U4 lands), the stdio sidecar publisher if nothing sets
  `HERMES_TUI_SIDECAR_URL` outside tests.
- [x] U4 (4dc1618e7e; landed in `event_replay.py` as `ReplayStore.publish`, no new module) T5: `rpc/events.py` `EventLog`. Legacy `write_json` publishes a session frame through the
  session's log, so stamp, ring append and transport write happen under one lock; `event_replay`
  keeps its function names for `gateway/session_events.py` (facade) on top of the same logs.
  Check: `tests/property/test_rpc_replay.py` (RuleBasedStateMachine: concurrent emitters split into
  stamp/write steps, disconnect, resume from arbitrary cursors, eviction; client = port of the TS
  cursor logic; assert gapless, duplicate-free, ordered or snapshot_required) + the confirmed
  counterexample `tmp/dts/py/replay_gap.py` as `@example`; broken variant = stamp outside the lock.
- [ ] U5 T6: request ids stored with the session. `session.create`/`session.branch`
  `idempotency_key` -> session record ledger, no TTL, scoped by principal; legacy `prompt.submit`
  dedupe by the canonical `submission_id` when a client sends one is the gateway's admission row
  (already durable); legacy submit keeps no id (wire unchanged). Check:
  `tests/property/test_rpc_idempotency.py` (repeated id at generated delays, including > 300 s on a
  fake clock, never builds a second session / runs a second turn); broken variant = TTL restored.
- [ ] U6 T9: `rpc/claims.py` `BusyClaim`; every `session["running"] = ...` writer acquires/releases
  through it; Stop targets the current claim. Check: `tests/property/test_rpc_busy_claim.py`
  (RuleBasedStateMachine: submit, auto-continue kickoff split at its lease wait, notify claim,
  compress start/end, stop, finish; assert <= 1 live turn body and running <=> a live holder);
  broken variant = today's unconditional clear.
- [ ] U7 One table: `rpc/table.py` `Method` with lane and scope fields; `@method` registration
  binds handler to its contract and fails import on a name without one; dispatch reads lane/scope
  from the entry (the four hand-kept name lists go); params parsed by the model once at the edge
  (unknown keys -> 4000 as today; domain codes for missing/invalid values stay the handlers'
  because clients branch on them). Check: `tests/property/test_rpc_table.py` (every method in the
  table round-trips generated params through parse and serialize; every lane-routed control verb
  answers while a SERIAL handler blocks).
- [ ] U8 Generator from the table, deterministic and checked in. Check:
  `tests/property/test_rpc_contract.py` (render twice -> identical bytes; rendered names equal the
  table; committed file equals a fresh render).
- [ ] U9 Integration and e2e (`tests/integration/rpc/`, `tests/e2e/rpc/`): real
  `python -m tui_gateway.entry` over stdio and a real gateway over WebSocket (`connect_gateway`),
  both with `tests/e2e/fake_provider.py` in a temp `HERMES_HOME`: full conversation, interrupt,
  resume after disconnect from a cursor, ACP session (`hermes acp` over stdio against the gateway:
  initialize, session/new, session/prompt with a permission request, session/cancel, session/load).
- [ ] U10 De-god-module: replace `method_ctx.bind_module` rebinding (52 modules executed in
  server.py's globals, `method_ctx.py:46-78`) with real imports over a bottom `state` module
  (`_sessions`, locks) and `rpc/wire`; delete `method_ctx.py` and the `server.py` import loop.
- [ ] U11 Shared session verbs (with `gateway` U4/U6): move the gateway's WS verb layer
  (§7 list) and the legacy duplicates into `tui_gateway/verbs/`, one function per verb over the
  authority; `AuthorityConnection` and the legacy table both point at it.
- [ ] U12 One authority (blocked on `gateway`: an in-process `SessionAuthority` that a standalone
  process can compose): legacy dashboard / Cloud / attach-only / stdio compose it; delete
  `session_registry/lifecycle/reaper/workdir/notifications/history/auto_continue`, `prompt_turn`,
  `methods_prompt`, `methods_session*`, `agent_factory`, `owner_forward`, `ws_legacy_fallback`.
- [ ] U13 Slash through the cli-core registry (blocked on cli-core U11): `slash.exec`,
  `command.dispatch`, `commands.catalog`, `complete.slash` call its dispatcher; delete
  `slash_worker.py` / `slash_worker_client.py` (the per-session headless `HermesCLI` subprocess)
  and every `from cli import ...` in my paths (5 sites).
- [ ] U14 Comment and docstring archaeology on what survives (9.6k comment/docstring lines today,
  17%): keep the why, drop history and issue numbers.
- [ ] U15 Old tests: delete `tests/tui_gateway` and `tests/acp_adapter` files whose imports are
  gone; port only suites that drive a public surface.
- [ ] U16 Measure (5+ alternating runs, both trees): stdio boot to first reply; `session.list`
  and `session.resume` round trip on the 2,000-session store; report median/range and limiter.
  Final loc rows, ruff, ty, contract check.

## 4. Contracts preserved and how each is checked

| Contract | Check |
|---|---|
| 59 canonical + 240 kept legacy methods, 80 events, 20 server requests, names and shapes | `gateway-contract.generated.ts` regenerated from the table; byte diff limited to the U2 cut list; `test_rpc_contract.py` |
| framing: NDJSON JSON-RPC 2.0 on stdio, one text frame per message on WS, subprotocol `hermes-gateway-v1`, parse error -32700 | U9 integration tests |
| error codes -32601, -32700, 4000, 4001, 4064, 5035, 5036 and handler domain codes | U9 tests assert codes on bad method / unknown key / missing profile |
| `gateway.ready` payload keys (`skin`, `replay_epoch`, `change_events`, ...) | U9 stdio test |
| event `seq` per session, `session.events.since` replay, `srq-` server-request replay on resume | U4 property test + U9 resume-after-disconnect |
| ACP 0.9.0: initialize/authenticate/session new/load/resume/cancel/fork/list/prompt/set_*, `session/update`, `session/request_permission`, `elicitation/create` | U9 ACP e2e |
| `hermes acp` / `hermes-acp` entry points, help text | contract check (`contracts/cli/hermes__acp.txt`) |

## 5. Legacy method decisions (evidence: `tmp/rpc/callers.py` over ui-tui, apps/desktop, web,
apps/shared, acp_adapter, Python outside tui_gateway; plus dynamic names `mcp.servers.oauth.${action}`
`apps/desktop/src/api/mcp.ts:105`, `session.foreign.${method}` `apps/desktop/src/app/session-import/api.ts:44`;
docs mentions outside the generated `gateway-methods` block)

Cut (27; no product caller, no hand-written docs mention): `config.show`, `connectors.catalog`,
`connectors.policy.get`, `connectors.policy.set`, `connectors.tools`, `display.stop`,
`gateway.capabilities`, `insights.get`, `machine.facts`, `mcp.catalog`, `mcp.servers.add`,
`mcp.servers.list`, `mcp.servers.remove`, `mcp.servers.set_api_key`, `project.facts`,
`projects.archive`, `projects.for_cwd`, `projects.get`, `projects.remove_folder`,
`projects.set_primary`, `request.answer`, `session.set_hidden`, `tools.list`, `toolsets.list`,
`usage.bars`, `verification.status`, `voice.tts`.

Kept despite no TS caller: `command.resolve` (hand-written list,
`apps/docs/content/zh-Hans/developer-guide/programmatic-integration.md:49`), `session.events.stats`
(prose `apps/docs/content/en/developer-guide/programmatic-integration.md:86`), `plugins.list`
(`hermes_cli/gateway_plugin_commands.py:176,456`), `mcp.servers.oauth.cancel/poll` and
`session.foreign.*` (dynamic callers above). Kept: the other 240 legacy (each has a non-test
caller in `callers.json`). The 59 canonical methods are all kept (served by the gateway; Python
clients in agent/, cron/, bots/, hermes_cli/). Re-run the scan after `tui-web` makes ui-tui
canonical-only: ui-tui's legacy `session.activate/branch/close/compress/delete/title/undo/usage/status`
calls (refused -32601 on every gateway socket today) would then have no caller.

## 6. Bug classes encoded

| Class | Test | Status |
|---|---|---|
| T5 seq outside the write lock | `test_rpc_replay.py` RuleBasedStateMachine + replay_gap counterexample | U4 |
| T6 time-window dedupe (server side) | `test_rpc_idempotency.py` | U5 |
| T9 shared busy bool | `test_rpc_busy_claim.py` | U6 |
| T16 slow handler blocks the lane | `test_rpc_table.py` lane rule | U7 |
| T17 contract drift | `test_rpc_table.py` round trip + `test_rpc_contract.py` | U7/U8 |
| T14 compression id rotation | skipped until U12 (the rotation is the authority's) | - |
| T15 profile scope per RPC | dispatcher binds the scope from the table entry (U7); property test after U10 | - |
| T10-T13 | client-side (desktop/tui leads); server half is T6's ledger | - |

## 7. Seams with other leads

- `gateway`: the WS server is mine (`tui_gateway/ws.py`); the authority (state, FIFO, admissions,
  `LiveSession`) is theirs. I take the WS verb layer: `session_controls.py` (`AuthorityConnection`
  dispatch, not `SessionAuthority`), `session_config.py session_tui_config.py session_ancillary.py
  session_shell.py session_tui_ops.py session_tui_side.py session_llm_oneshot.py session_images.py
  session_complete_path.py session_prune.py session_usage.py session_active_list.py
  session_onboarding.py session_stored_reads.py session_skin.py session_display.py
  session_picker_fields.py session_info_reads.py session_tui_reads.py session_history_mount.py`
  (their list, confirmed) plus `session_busy_controls.py session_queued_controls.py
  session_commands.py session_discovery.py session_hello.py session_listing.py`. Event log: the
  ring/seq/epoch primitive (`rpc/events.py`, today `event_replay.py`) is mine because both servers
  use it; their U6 `EventWriter` is `SessionEvents` over one `EventLog`. Until U11, nothing in
  `gateway/` changes on my branch except imports of names I move.
- `cli-core`: slash registry stays in `hermes_cli/commands.py` with a pure `resolve(name)`
  (their proposal, accepted); U13 calls their dispatcher once it lands.
- `tui-web`, `desktop-*`: consume `gateway-contract.generated.ts`; I keep its exported names.
- `kernel`: `launch_profile_policy.py` (imported by gateway, agent, cron, plugins) is profile scope;
  it moves onto `hermes_core.home.bind()` when the kernel lands; I keep its names until then.

## 8. Decisions

- D1 Legacy methods are cut only on the evidence in §5; the other 240 keep identical shapes.
- D2 Turn isolation (`dashboard.turn_isolation`, compute host, 2.8k lines) stays: it is an opt-in
  feature users may have enabled; removing it is a product call, not dead code.
- D3 The stdio entry stays a server (the kickoff's integration test drives it); it is not turned
  into a bridge to the gateway until U12 decides the standalone owner.
- D4 Param parsing at the edge keeps today's split: unknown keys -> 4000 at dispatch, missing or
  invalid values -> the handler's documented domain code (clients branch on 4006/4063/...).
- D5 OpenRPC JSON stays generated (desktop tests read it, `apps/desktop/src/api/canonical-*.test.ts`).

## 9. Facade kept for other subsystems

(full table with path:line: agent report in this session, summarized)
`tui_gateway.server`: `_sessions`, `_sessions_lock`, `_broadcast_global_event`, `broadcast_session_info`,
`refresh_plugin_sessions`, `install/clear_tui_message_injector`, `install_exit_flush_signal_handlers`,
`_resolve_session_platform`, `_build_project_tree`, `_completion_cwd`, `_path_completion_items`,
`_history_to_messages`, `_consume_typed_stop_phrase`, `_stage_*_attachment`, `_project_info_for_cwd`,
`_load_enabled_toolsets`, `_load_disabled_toolsets`, `_current_session_steer_authority`, `_hermes_home`,
`_profile_home`, `_launch_home`, `_methods`, `dispatch`, `handle_request`, `_run_state`, skin helpers.
`tui_gateway.launch_profile_policy`: all public names (16 importers). `event_replay`: `_stamp_event`,
`events_since`, `is_truncated`, `latest_seq`, `release_key`, `STREAMING_EVENT_TYPES`.
`transport.FanoutTransport`; `contracts.registry` (`METHODS`, `CANONICAL_METHODS`, checks);
`ws.handle_ws`; hosted-room service/driver/peer names; `tool_progress`, `stream_segments`,
`prompt_attachments`, `command_discovery`, `git_probe`, `connector_*`, `mcp_*` helpers listed by the
agent report. `acp_adapter.edit_approval.*`, `acp_adapter.entry.main`, `gateway_commands.ROUTES`, and
the modules `hermes_agent/compat/required_names.py:32-40` requires.

## 10. Misaligned behavior fixed (filled as units land)

- T5: a session event is numbered, ringed and written under the session's order lock
  (`event_replay.publish`); the transport is resolved under it too. WS writes fix their wire
  position under the lock (`WSTransport.post`) and wait after it. Broken variant (old
  stamp-then-write) fails both `test_rpc_replay.py` tests, the `REPLAY_GAP` example included
  ("dispatched seq 3 after 1").

## 11. Outside my paths (filled as needed)

- `tests/gateway/test_session_events_release.py`, `tests/gateway/test_authority_events.py` read
  `event_replay` internals that no longer exist (`_replay_buffers`, `_replay_lock`, patched
  `_REPLAY_BUFFER_MAX`); not edited (gateway lead's tests). The public names gateway code uses
  (`_stamp_event`, `events_since`, `is_truncated`, `latest_seq`, `release_key`,
  `STREAMING_EVENT_TYPES`) are kept.
- Docs: `apps/docs/content/{en,zh-Hans}/developer-guide/acp-internals.md` describe the deleted
  in-process agent; to rewrite for the gateway path (pending).
- Worktree venv: added the `acp` extra (`uv sync --frozen ... --extra acp`) so ACP runs; no lock change.

## Log
