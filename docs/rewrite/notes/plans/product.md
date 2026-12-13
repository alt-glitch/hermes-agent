# Plan: product (the things a user sees, declared once in the core, rendered the same everywhere)

Lead `product`. Worktree `/home/dev/workspaces/_refs/wt2/product`, branch `rw/product`, wrapper
`/home/dev/workspaces/_refs/wt2/product.sh`. Brief: `/home/dev/workspaces/_refs/notes/briefs/fresh/product.md`.
Owns this round: `src/hermes/rpc/` and `packages/wire/` (its lead is not running), the session query service in
`hermes.store` (with the kernel lead, `plans/core.md`), the process value in `hermes.tools.exec` (with the tools lead,
`plans/tools.md`). Scratch and evidence: `/home/dev/workspaces/_refs/tmp/product/` (copies of the operator's homes
under `homes/`: counts and timings only leave that directory).

## Merge points

| # | What | Commit | State |
|---|---|---|---|
| MP1 | **this catalogue** (document only: every thing a user sees, its owner, id, lifecycle, result, surfaces, queries; the ordered list of wire and core changes it implies) | the plan file (no code) | **recorded 2026-12-11 ~17:20 UTC** (host clock): leads coding today read §Catalogue and §Changes |
| MP2 | **the 64 red tests of `/api/sessions` green** (session_rows reads lineage by query; typed ids and times, `main`'s id rule kept at the API) + `hermes.store.queries` (the session query service, not yet called by anyone) | **`db6335924c`** (rw/product) | **can be merged**. Judges: `tests/e2e/test_gateway_api_sessions.py` + `tests/differential/test_gateway_api_sessions_vs_main.py` 66 passed, 1 xfailed (strict: "rpc's `Send` carries no per-turn instructions"), 0 skipped, `main` named (before: 3 failed, 61 errors, 2 passed); `patch_more` failed once in 5 runs under load 27 (flake, not reproduced in 4 reruns). `tests/property/test_store_queries.py` 3 passed, `tests/integration/test_store_catalog.py` passed. ruff, ty clean on touched files. Type ratchet for `hermes.store`: session_rows 28 rows to 3; still red overall (optional_bag 18 > 15: `SessionColumns`, `Reservation`, `MessageColumns` mirror `main`'s nullable JSON; bare_id 81 > 78 in `store/delegations.py`, not mine) |

| MP3 | **`sessions.query` on the wire** (params = `hermes.store.queries.SessionQuery`, result `ConversationPage{rows: ConversationHit{session, match: SearchMatch{snippet, ranges: Span[], message, role, at, hits}, live}, next, used, took_ms}`); `@hermes/wire` regenerated | **`f62a2e2a79`** | **can be merged**. e2e `test_sessions_query_finds_a_conversation_by_a_typed_prefix_with_offsets` through the real stdio server; `tests/property/test_rpc_contract.py`, `tests/e2e/test_rpc_conversation.py`, `tests/e2e/test_rpc_wire_client.py`, `tests/property/test_store_queries.py` all passed; `hermes.rpc.typescript --check` fresh; `tsrs -p packages/wire` clean; ty clean on `hermes.rpc` and `hermes.store`. `sessions.list` and `sessions.search` stay until the two clients move (then deleted) |
| MP4 | **the background process as one value, core to wire**: `hermes.core.background.Process` (states `Running \| Exited(code) \| Signalled(signal, code, stopped_by) \| Lost(cause)`; `Output` by reference with a redacted tail and `truncated`; `Watch`; `StartedBy`); the registry (`hermes.tools.exec.processes`) produces it, `Outcome`/`Reason` deleted, `main`'s `exit_code`/`completion_reason`/`termination_source` rendered from the state; a dead owner's process settles as one `Lost(owner_died)` receipt (`recover`); wire `processes.list`, `processes.stop` (`stopped_by: user`), event `process.changed` (the whole value at start, at the one end, at each watch match); TypeScript regenerated | **`74be1eeb41`** (18f65ca2b0, 0db14d0003) | **can be merged**. Judges: e2e `test_a_background_process_reaches_the_stream_as_one_value_from_start_to_its_one_end` (real stdio server, two real processes, one stopped by a person); TS14 `tests/property/test_tools_exec_completion.py` now also asserts the value's one terminal state equals every observer's answer and is told once; `tests/property/test_tools_exec_owner_death.py` (broken variant that overwrites a receipt fails it: `_refs/tmp/product/broken/owner-death-overwrite.txt`); `test_tools_exec_vs_main.py` (differential, `main` named), `test_tools_exec_local.py`, `test_agent_notices.py`, `test_rpc_conversation.py`: 24 + 21 passed, 0 skipped. ty, ruff (touched files), boundaries clean; `tsrs -p packages/wire` clean |
| MP5 | **proof: ten of `main`'s fixes replayed** (five per named thing), each reverted here one at a time with a test going red, the tree restored clean; and the preview regression the replay found (my 2,000-character read cut before trimming: `main` 65cca66545) fixed | **`b39e3ed581`** (c0ebd59514) | **can be merged**. Evidence: `_refs/tmp/product/replay/` (`replay.py`, `cases-2a.json`, `cases-2b.json`, one log per id). Session queries: 65cca66545 (preview trims before its cut), d1771114ed (":" is not FTS syntax), 9825cd7b1e (dotted terms), 653a95f9fa (surrogate scrub at the bind), 76b55a4679 (a conversation filter reads every segment): `tests/integration/test_store_queries.py`. Background process: 03e6f4f00d (wait consumes the completion), f6945b7662 (acknowledged poll consumes), 594563acef (ownership by conversation key), 0724a6a0fd (one end under a racing kill: TS14's cell property), 6d12650ab6 (redact before the cut): `tests/integration/test_tools_exec_process_value.py`. No sleeps in these tests (waits are on the completion cell) |
| MP6 | **one session query behind every list** (`queries.select`/`count`/`pinned_first`; filters `title`, `hidden`, `min_messages`, `delegated`, `standalone`, `sources.local`; `rows: segments`, `offset`): `hermes sessions list/pinned/stats` (`SessionReader`), `/api/sessions`' listing, the plugin's `latest()`, and the deprecated `sessions.list`/`sessions.search` read their rows through it; deleted: `SessionFilter.where`, `_LISTABLE`, `_source_clause`, `session_rows.list_sessions`' ranked SQL, `Catalog.page`, `Catalog.search`, `PageKey`, `_search`, `_page_sql`. **The cancel race fixed** (helper `product-cancel`, `b2aeb8028e`: `rpc/live/engine.py` `_Stop`) | **`c941b2df89`** (d4077ac8c6, 0b75e95a90, merge 4c39bd9cbc) | **can be merged**. Judges, `main` named: `test_cli_sessions_vs_main.py`, `test_gateway_api_sessions_vs_main.py`, `test_tools_session_search_vs_main.py`, `test_gateway_api_sessions.py`, `test_cli_sessions.py` (property), `test_store_queries.py` (integration + property), `test_store_catalog.py`, `test_rpc_conversation.py`, `test_cli_session_store.py`, `test_cli_chat_query.py`, `test_rpc_contract.py`, `test_rpc_transports.py`, `test_tools_session_search.py`: all passed, 3 skipped (`sessions delete` with children, not built), 1 xfailed (strict, as before). Cancel: `tests/property/test_rpc_cancel_points.py` (red before: `_refs/tmp/product/cancel/red.txt`; 118 passed x3 with rpc e2e/ACP/property: `cancel/green.txt`). TS regenerated, `tsrs -p packages/wire` clean, slop clean |
| MP7 | **a keystroke under 50 ms**: text search newest match first, read from one FTS statement and stopped at the page (`_scan`); a large file's first page freshest-first over `main`'s activity index plus `hermes_messages_timestamp` (`_freshest_first`, exact); `MessageMatch.exact` on the wire | **`1589ef9f1a`** | **can be merged**. Bench `_refs/tmp/product/bench/q2-run4.txt` (medians of 7, identical ids with and without the index on every case): operator's homes worst keystroke 16.8 ms (home-c "th"), first page 1.2-5.2 ms; synthetic 24k: keystrokes 5-12 ms with the index (no index: 4-54 ms), first page 6.5 ms (47.1). Not met: relevance sort on a dense prefix over 144k messages (144 ms; not a keystroke default). Index rule and S4 numbers in `plans/core.md` (asked of core: the upgrade step). `test_store_queries.py` (property: also indexed at two rows a chunk), integration, `test_store_catalog.py` green |
| MP8 | **the delegation tree as one value, core to wire**: `hermes.core.delegation` (`Delegation`, `Child`, `ChildState = Queued \| Running(since, activity, tools) \| Succeeded \| Failed \| Interrupted \| TimedOut`), produced by `agent/delegation/tree.py` from four hooks in `calls.py`; wire `delegations.list`, event `delegation.changed`; one observer for background work (`AgentEngine.background`); `Output.read` on the process (gateway's ask); codec decision recorded (REASONS row) | **`36d30ced7e`** (e028fb96cb, acf34201a1) | **can be merged**. e2e `test_a_delegation_reaches_the_stream_as_one_tree_from_queued_to_each_childs_one_end` (real stdio server, 3 of 3 runs), `tests/integration/test_agent_delegation_tree.py` (activity, exactly one end per child, a second end ignored), `test_agent_delegation.py`, `test_agent_delegation_control.py`, `test_rpc_conversation.py`, `test_rpc_contract.py`, `test_rpc_wire_client.py`, `test_rpc_cancel_points.py`, `test_tools_exec_process_value.py`: 116 + passed, 6 skipped (live checks off). TS regenerated, tsrs clean, slop clean, type counts: no row added in `hermes.rpc` (the rest of the ratchet's reds are the main branch's) |
| MP9 | **three more values typed on the wire**: how a tool call ended (`tool.finished{end: succeeded\|failed\|refused\|not_run\|interrupted, duration_s}`, `LiveTool.end`; the tools' `Status` mapped once in `engine._END`); why a question went away (`prompt.closed{reason: turn_ended\|cancelled\|timed_out\|undelivered\|late}`); a provider's credential (`ProviderEntry.credential{state, until, source}`, the model's `CredentialState` projected, held equal by the contract test) | **`772bae0bb0`** (07b1f5218e, ba05e7723b) | **can be merged**. e2e: `test_a_tool_turn_streams_in_order...` (end, duration), `test_an_interrupt_withdraws_the_open_question...` and `test_rpc_approvals.py` (reasons), `test_a_providers_credential_reaches_the_picker_as_its_state`; `test_rpc_contract.py` (projection equal, TS current), `test_rpc_reconnect_points.py`, `test_rpc_prompts.py`, `test_rpc_acp.py`, `test_rpc_settings.py` green. Clients: every new field is additive |

## Read this first (for the leads coding against these shapes today)

- **Every id is a brand from `hermes.core.ids`**; the wire imports them, it does not re-declare them (today
  `rpc/types.py:18-37` declares its own `SessionId`, `MessageId`, `TurnId`, `ToolCallId`... : change 2 below).
- **A lifecycle is one `state` field holding a closed union**; each state is a frozen dataclass carrying only the
  fields true in that state (an `Exited` has a `code`; a `Running` does not). No `status: str` plus optional fields.
- **A result is fields, never prose.** Text for the model is rendered from the value in exactly one place (the
  agent's serializer, `plans/agent.md` "One serializer"); text for a chat platform in one place per value
  (`hermes.gateway` rendering, keyed by the value's type); nobody parses either back.
- **Events carry the value, not a diff of it**: `<thing>.changed{<thing>}` with the whole current value (small: the
  output of a process is a reference plus a tail, never the text), so a client that missed one event loses nothing.
  Streams of bulk data (output bytes, text deltas) are separate events with an offset.
- **Owners declare; the wire carries.** The type lives in its owning package; `hermes.rpc.types` re-exports it (or
  a projection of it named `<Thing>View` when the owner's value holds handles), `packages/wire` is generated from
  that, `hermes_plugin` re-exports the same. A surface never adds a field to a value: it asks here.

## References read (what was taken, what rejected)

- opencode `packages/core/src/job.ts:38-80` (a background job: `status: running|completed|error|cancelled`, a
  `notificationID` linking the job to the message that announces it, `recovery` for after a restart, `quiet` when
  the canceller reported it itself). Taken: the notice points at the job by id (our `Notice.subject`); recovery after
  the owner dies is part of the value (our `Lost(owner_died)`). Rejected: `output?`/`error?` optional on every
  status (a bag): ours are per-state fields.
- codex app-server protocol, as generated in `t3code/packages/effect-codex-app-server/src/_generated/schema.gen.ts`
  (`commandExecution` item: `id, command, cwd, processId, status: inProgress|completed|failed|declined, exitCode?,
  durationMs?, aggregatedOutput?`; `CommandExecutionOutputDelta{itemId, delta}` as its own notification;
  `TerminalInteraction{processId, stdin, threadId, turnId}`). Taken: output as a separate delta stream keyed by the
  item, never inside the item; the item names its thread and turn (our `StartedBy`); stdin as its own verb (our
  `processes.send`). Rejected: `declined` as an exec status (an approval outcome is §7's) and optional exit code.
- pydantic-ai `messages.py` and opencode's message parts (read by the agent lead, `plans/agent.md` round 4): a part
  is one dataclass per kind in a closed union; the wire carries those parts as they are.
- `main`'s own `search_messages` signature (`persistence/conversation/search.py:109`: source include/exclude, roles,
  `sort: relevance|...`, `after_ts`/`before_ts`, `session_ids`, offset paging): the filter set of `SessionQuery`,
  with a keyset cursor instead of an offset (deep pages stay fast).

## Catalogue

Legend per entry: **Owner** (package that declares the value) · **Id** · **States** (closed union; events that move
it) · **Result** · **Queries** · **main** (where `main` keeps it, how many places) · **here now** (this tree at
80ed41d2a6). The per-surface rendering of every state is the one table in §Surfaces.

### 1. Conversation (and its segments: session, lineage)
- Owner `hermes.store` (`catalog`, `lineage`; the query service of slice 2b). Id `ConversationId` = the lineage
  root's `SessionId` (a brand over `SessionId`: what a list row, a URL, a `--resume` names); a segment is a
  `SessionId` (a row of `sessions`); the tip is the newest segment, where the next turn runs.
- States (3): `active` (has a tip that is not ended) · `ended` (tip ended: `end_reason` in main's set) · `archived`
  (a flag over either; `pinned` likewise). Moved by: first message (created), compression (new segment, same
  conversation), `/new` (a new conversation), `/branch` (a new conversation with `parent`), delete.
- Result/row (`ConversationRow`): root, tip, title + title_source (`derived|llm|user`), source, profile, model,
  provider, started_at, last_active_at, counts (messages, user turns, tool calls, segments), usage (§16), pinned,
  archived, parent (branched from), cwd, preview (first user text), match (§1a, only for a text query), `live: bool`
  (a turn runs in it now: set by the host that runs turns, the rpc live engine, never stored; terminal ask 1).
- Queries: the one `SessionQuery` (slice 2b): text, source(s), profile, model, provider, time range on activity or
  start, has tool calls, has attachments, pinned/archived, lineage folded (one row per conversation) or segments,
  sort (activity, started, relevance, title), cursor. `get(any segment id) -> ConversationRow`, `segments(root)`.
- main: 25 non-test modules implement listing or search (`list_sessions_rich` x3, `search_messages` x3,
  `search_sessions` x4, the gateway's `list_sessions` x3, ACP's, the web router's, `gateway_session_store`'s), each
  with its own filters and its own idea of "a conversation" (lineage folded in some, not others).
- here now: 9 implementations: `store/catalog.py` (wire), `store/session_rows.py` (REST; red: reads removed
  columns), `cli/table/sessions.py`, `cli/commands/tui/sessions.py`, `cli/repl/display/view.py`,
  `plugins/runtime/sessions.py`, `tools/knowledge/session_search/state_db.py`, `services/insights/history.py`,
  `gateway/bots/botchat.py`. Wire `Session` is typed; `SearchHit.snippet` carries `>>>`/`<<<` markers in text.

#### 1a. Search match
- Owner `hermes.store`. No own id (keyed by `MessageId` + conversation).
- Result: `Match(message: MessageId, role, at, snippet: str, ranges: tuple[(start, end), ...])`: the highlighted
  spans as offsets into `snippet`, never markers in the text. `score` (bm25) when sorted by relevance.

### 2. Turn
- Owner `hermes.agent` (`agent/turn.py`, `agent/events.py`). Id `TurnId`. Requested by a `RequestId` (the client's,
  idempotent through `session_admissions`).
- States (statechart, >3): `queued` → `requesting` ⇄ `tools` → `compressing`? → one terminal `finished(outcome)`.
  Interrupt from any live state → `stopping` → `finished(interrupted)`. `outcome`: `answered | interrupted |
  model_error | budget | truncated` (agent's `EndReason`, already a StrEnum). Events: `turn.started`,
  `turn.phase{phase}`, `turn.stopping`, `turn.finished{outcome, error: TurnError|None, usage}`.
- Result: `TurnResult(turn, outcome, error: TurnError(kind: model.errors.Reason, message, provider, retry_after) |
  None, usage: Usage, started_at, finished_at, messages: tuple[MessageId, ...])`.
- Queries: the live one (`LiveState.turn`); past turns are message ranges (no table of turns in main's schema).
- main: "recorded in seven places in the daemon, five flags in the RPC server and eleven booleans in the desktop
  app" (operator's audit). here now: `TurnOutcome` Literal on the wire (`rpc/events.py:167`) beside the agent's
  `EndReason` (two declarations, names differ: `answered` vs `answer`); `turn.finished.error` is display text.

### 3. Message and its parts
- Owner `hermes.agent` (`hermes.agent.conversation`, round 4: `Part = Typed | Image | Notice | Recalled |
  PluginContext | ImageNote | Summary | Stub`; `Message = UserMessage | Reply | ToolMessage`). Ids `MessageId`
  (stored row id, int) and `MessageUid` (stable across compaction copies; the wire's message id).
- States (3): `streaming` (deltas with offsets) → `committed` (stored) → `rewound` (taken back by undo/retry).
- Wire projection: today `Part = TextPart | ReasoningPart | ToolCallPart | ToolResultPart | AttachmentPart`
  (`rpc/types.py:133-170`) and `display_kind: str | None`. Target: the wire carries the agent's parts (a `NoticePart`
  with the typed notice, an `ImagePart` with its attachment and media type, a `SummaryPart`), and `display_kind` is
  derived from parts in the agent's one place (`wire.display_kind(message)`), sent as a Literal, never a free string.
- main: messages are strings; ten modules each define their own `_IMAGE_PART_TYPES` (audit). here now: as above.

### 4. Tool call and its live activity
- Owner `hermes.tools` (outcome: `ToolOutcome.parts`) and `hermes.agent` (the call's place in the turn:
  `agent/transcript.py:CallState`). Id `ToolCallId` (the model's).
- States (statechart, >3): `pending` (model streamed the call) → `awaiting_approval`? → `running(progress)` →
  terminal `succeeded | failed(error) | denied(by) | interrupted`. Events: `tool.started`, `tool.progress`,
  `tool.finished{outcome}`; approval in between is §7.
- Result: `ToolOutcome(status, parts: Text|Image..., duration_s (on every terminal state, failed included),
  error: ToolError(kind, message)|None,
  subject: ProcessRef|DelegationRef|FileRef|None)`: a terminal call started in the background points at its process
  (§5); `delegate_task` at its delegation (§6). Labels (`ToolLabel`) already typed.
- main: 9 places repair tool-call pairing (FRESH.md "Types"); result is a JSON string re-parsed by each surface.
  here now: wire `ToolStatus = running|done|error` (3 of 6 states), `tool.finished{is_error}`, `ToolResultPart.content: str`.

### 5. Background process (built end to end in slice 2a)
- **Built (MP4).** Declared in `hermes.core.background` (the kernel: the wire names it without importing the tools,
  whose package costs 62 ms to import); produced by `hermes.tools` (`hermes.tools.exec.processes`, the registry,
  `Processes.value(proc)`). Id `ProcId` (`proc_<12 hex>`, `main`'s format, kept: it is in `processes.json`, in the
  model's text and in `process_manage` arguments; not `ProcessId`, which `hermes.core.proc` uses for an OS incarnation).
- As built, against the design below: no `Starting` or `StartFailed` (the backend starts synchronously; a failed
  start is the tool call's error and no process exists), no `TimedOut` (`main` puts no deadline on a background
  process: a state nothing produces is not declared); one event `process.changed{process}` instead of `started` +
  `changed`; `StartedBy(session, turn, via)` carries the user-turn number, not the tool call id (the tool context
  has none). Not built: `process.follow` / `process.output` (live output stream), `processes.send` (stdin), the
  agent's serializer wording the notice from the value (the `Notice` carries `process: Process` now; the agent lead
  owns the text).
- **Where `main` shows or decides a process's state, and what renders it here** (each row is a function of the value):

  | `main` | decides or shows | here |
  |---|---|---|
  | `terminal_backends/process_registry.py:232` `mark_exited(exit_code, reason="exited"\|"killed"\|"lost", source)`, `completion_reason` a free string (l.147) | decides | `Completion.set_once(Finished)`: the state is one of three typed variants, published once |
  | `process_registry.py:1052` `_finish_exited(session, -1, reason="lost", source="backend_lost")` | decides | `settle`: `Lost(cause="backend_gone")` |
  | `process_registry_checkpoint.py:86` `recover_from_checkpoint`: a dead pid's entry is dropped, nothing recorded | decides (silently) | `recover(home)`: one `Lost(owner_died)` receipt |
  | `tools/process_manage_tool.py` JSON (`status`, `exit_code`, `completion_reason`, `termination_source`) | shows | `processes_tool._exit_fields`: `exit_code(state)`, `completion_reason(state)`, `termination_source(state)` |
  | `agent/completion_notices/rendering.py` `[IMPORTANT: Background process ...]`, the notice titles | shows (model) | `completion_notice(proc, state, ...)` words it from the state; the `Notice` carries the value (agent lead to word it in the serializer) |
  | `logs/process-results/proc_*.json`, `processes.json` | shows (files; `hermes update --force`, catalog plugins read them) | `_save_receipt(state)`, `_checkpoint`; `main`'s fields kept |
  | `gateway/run_notifications.py`, `hermes_cli/gateway_tools_notify.py` (chat-platform completion messages) | shows (chat) | the gateway delivers the agent's notice; a platform text from the value is §Surfaces' chat column (not built: gateway lead) |
  | `ui-tui/src/app/processRoster.ts:46-53` `processStatus`: re-derives running/done/failed/killed/lost from `completion_reason` and `exit_code` strings; `lib/processGlyph.ts` | decides again, client-side | the terminal reads `state.kind` (+ `stopped_by`, `code`): nothing to re-derive (`plans/terminal.md`) |
  | `tui_gateway/methods_tools_processes.py` (`process.list`/`process.stop` RPC), `tui_gateway/session_notifications.py` | shows (wire) | `processes.list`, `processes.stop`, `process.changed` carry the value |
  | desktop process panel (`apps/desktop/src`, via `process.list`/`agent.terminal.output`) | shows | the same wire value (`plans/desktop.md` item 10) |

- Design (as written at MP1):
- Value (`Process`): id; `command` (redacted); `cwd`; `backend: BackendName` (`local|docker|ssh|modal|daytona|
  singularity|vercel`); `started_by: StartedBy(session: SessionId, turn: TurnId|None, call: ToolCallId|None,
  via: "terminal"|"execute_code"|"delegate"|"cron"|"plugin")`; `pty: bool`; `notify: NotifyPolicy(on_exit: bool,
  watch: tuple[str, ...], heartbeat_s: int)`; `state` (below); `started_at`; `output: OutputRef`; `watch:
  WatchState`; `host_pid: int|None` (local only).
- States (statechart, >3), terminal ones marked *:
  `Starting` → `Running(since)` | `StartFailed(error)`*;
  `Running` → `Exited(code, at)`* | `Signalled(signal, at, stopped_by: StopSource|None)`* | `TimedOut(limit_s, at)`*
  | `Lost(cause: backend_gone|owner_died|unknown, at)`*. `stopped_by` is who asked (`user` from a surface,
  `model` via `process_manage kill`, `session_close`, `shutdown`); `None` means a signal from outside Hermes.
  Events: `process.started{process}`, `process.changed{process}` (every state change, terminal ones included:
  exactly one terminal per process), `process.output{process, offset, text}` (only to a follower),
  `process.watch{process, match}`. Invariants: every started process reaches exactly one terminal state, also when
  its owner crashes (the next owner to open the registry marks it `Lost(owner_died)` from `processes.json`);
  a rendering on any surface is a function of the value.
- Result: the terminal state plus `duration_s`, `output: OutputRef(path, bytes_total, tail: str, tail_cut: int,
  truncated: bool)`: the tail is the last `COMPLETION_CHARS` characters, redacted, cut at a line; the whole
  retained text is at `path` (`logs/process-results/proc_*.json`, main's format); never the whole text in an event.
  `WatchMatch(pattern, line, at, n)`; `WatchState = Active | Suppressed(until) | Disabled(reason)`.
- Notice for the model: the agent's `Notice` part with `kind=process-complete|process-watch|process-heartbeat`,
  `ref=ProcessId`, and the `Process` value as its subject; the body (main's wording, `notices.md`) is rendered from
  the value by the agent's serializer. Today it is a string built in `tools/exec/processes.py:461` plus a
  `payload: Mapping[str, Any]`.
- Verbs: `processes.list{session?, live?}`, `processes.get{process}`, `process.follow{process, after?}` /
  `process.unfollow`, `processes.stop{process, signal?: term|kill}`, `processes.send{process, text, eof?}`.
- main: the registry is used by 83 non-test modules (gateway 15, hermes_cli 11, tools 9, terminal_backends 9,
  tui_gateway 6, ...); the state is decided in the registry and shown as the tool's result text, the
  `[IMPORTANT: Background process ...]` strings (`agent/completion_notices/rendering.py`), the gateway's messages
  (`gateway/run.py`, `hermes_cli/gateway_tools_notify.py`), the TUI's `processRoster.ts`/`agentsPanel.tsx`, the
  desktop's process list. here now: `Proc` is a mutable class with 15 attributes and flags (`eof, exited_seen,
  killing, consumed, watch_off, ...`), `Outcome(exit_code, reason: exited|killed|lost, source: str)` (a signal is a
  negative exit code; no timed-out, no start-failed); nothing on the wire.

### 6. Delegated agent (the tree)
- Owner `hermes.agent` (`agent/delegation/`, ledger `store/delegations.py`). Id `DelegationId` (`dlg_...`, the
  notices' `ref`); a child's own conversation is a `SessionId`.
- Value `Delegation(id, parent: SessionId, parent_call: ToolCallId, mode: sync|background, children:
  tuple[Child, ...])`, `Child(index, goal, session: SessionId|None, model, state, usage, children_count)`: a child
  that delegates has its own `Delegation` whose `parent` is the child's session: the tree is the join, not nested
  copies.
- Child states (statechart, >3): `queued` → `running(activity: ToolActivity|thinking|None, since)` → terminal
  `succeeded(summary, artifacts)` | `failed(error)` | `cancelled(by)` | `timed_out` | `lost`. Delegation state is
  derived (`running` while any child runs; `settled` when all are terminal; `recorded` when the result waits for
  the parent turn: `UnitState` today). Events: `delegation.started{delegation}`, `delegation.changed{delegation}`,
  `child.activity{delegation, index, activity}` (throttled).
- Queries: `delegations.list{session}` (the tree of one conversation), `delegations.get{id}`.
- main: `subagent.start/progress/thinking/tool/complete/spawn_requested` events and `subagent.list/roster/tail`
  (desktop inventory item 1); TUI `agentsPanel.tsx`/`agentsOverlay.tsx`. here now: `UnitState = running|recorded`
  in the agent; nothing on the wire.

### 7. Approval, clarifying question, secret request (one "prompt" family)
- Owner `hermes.tools` (`tools/approval`, `tools/questions`). Id `PromptId`.
- States (4): `open` → `answered(answer)` | `withdrawn(cancelled|timed_out|undelivered)`. Already typed:
  `questions/types.py:Outcome`. Answers are typed unions on the wire (`ApprovalAnswer{decision: once|session|
  always|deny}`, `ClarifyAnswer`, `SecretAnswer`): keep.
- Change: one `ClientRequest` union for every question the agent asks a surface (desktop item 12: preview, window,
  terminal read, theme, sudo, vault, device): `prompt.opened{prompt}` carries it; each tool adds one member.
- main: approval decided in 4 surfaces (CLI prompt, TUI modal, desktop dialog, gateway buttons), each with its own
  timeout. here now: typed on the wire (`rpc/types.py:201-278`); `withdrawn` loses its reason (`answered|withdrawn`).

### 8. Notice (what Hermes tells the user, and the model)
- Owner `hermes.agent` (`notices.md`: kinds, placement, the envelope). Id `NoticeId`.
- Value `Notice(id, kind, ref: subject id|None, intent: act|inform, level: info|warning|error, title, body,
  subject: ProcessRef|DelegationRef|CronRunRef|None)`. No lifecycle (an instant), stored as a message part.
- here now: wire `notice{id, level, text}` (`rpc/events.py:194`): a string; the kind is lost. Target: the wire
  carries the typed notice; a surface picks its icon and action from `kind` and `subject`, never from `text`.

### 9. Attachment and artifact
- Owner `hermes.agent` (`images.inspect`: media type from the bytes) and `hermes.rpc` (`attachments.put`).
  Id `AttachmentId` (content hash). States (3): `uploaded` → `attached` (in a sent message) → `expired`.
- Result `Attachment(id, name, mime (decided from bytes), size, kept_at)`; an artifact (a file a tool wrote, an
  image a tool generated) is the same value with `origin: user|tool(call)`.
- here now: wire `Attachment{id, name, mime, size}`: fine; artifacts are not values (paths inside tool text).

### 10. Scheduled job and run
- Owner `hermes.cron` (job: `cron/record.py:State = scheduled|paused|completed|error`) and `hermes.store.cron`
  (run: `Status = claimed|running|completed|failed|unknown|cancelled|missed`; delivery `DeliveryStatus`).
  Ids `JobId`, `CronRunId` (execution id).
- Run states (statechart, >3): `claimed → running → completed|failed|cancelled|unknown`, or `missed`; delivery is a
  separate small machine per target. A run's conversation is a `SessionId`.
- Wire: `CronJob` exists; add `CronRun(id, job, state, started_at, finished_at, session, deliveries)` and
  `cron.runs{job}`, event `cron.run.changed`.

### 11. Kanban task
- Owner `hermes.store.kanban` (`TaskStatus`: 9 states). Id `TaskId`. Already one enum; wire `KanbanTask.status`
  must be that enum generated, not `str`. Add `kanban.changed{task}`.

### 12. Provider and credential state
- Owner `hermes.model` (`model/views.py:CredentialState = ready|refresh_due|cooling(until)|sign_in_again|missing`;
  sign-in `signin.py:State`). Id `ProviderId` (+ credential row id). Wire: `ProviderEntry` gains `credential:
  CredentialState` with `cooling.until`; event `credentials.changed`.

### 13. Profile
- Owner `hermes.core.home` (`ProfileState = live|absent|shell|retired|delete_incomplete|retired_shell`). Id
  `ProfileName` (brand to add). Wire `Profile` exists; its state must be that enum.

### 14. Usage and cost
- Owner `hermes.model` (per request) summed by `hermes.store` (per segment, per conversation). Value `Usage`
  (wire, typed) plus `cost: Cost(usd, status: actual|estimated|unknown)` (`services/insights/pricing.py:CostStatus`
  exists) and `context: ContextUse(tokens, window)`. No lifecycle.

### 15. Todo list (seen in the turn)
- Owner `hermes.tools` (`tools/knowledge/todo`: `Status` enum). Event `todo.changed{items}` (desktop item 7).

### 16. Platform connection (gateway) and MCP server
- Owners `hermes.gateway` (`process/supervisor.py:LinkState`), `hermes.tools.mcp` (`client/lifecycle.py:State`).
  The audit's largest finding is "several adapters report connected while their link is down": the wire's
  `PlatformStatus` must carry `LinkState`, not a `running: bool`.

Count: 16 entries (19 values with 1a, the run beside the job, the child beside the delegation).

## Surfaces

One table: what each surface shows per state. Terminal = the OpenTUI app (`plans/terminal.md`); desktop =
`apps/desktop`; chat = a platform's text (gateway, rendered from the value by one function per type); plugin = the
hook a plugin receives (`hermes_plugin`, the same value).

| Thing · state | Terminal | Desktop | Chat platform text | Plugin hook |
|---|---|---|---|---|
| Process · starting | spinner row `⋯ cmd` under its tool call | row in the process panel, grey | nothing | `process.started(process)` |
| Process · running | live row: elapsed, last output line, backend badge if not local; Enter follows output | panel row with live tail, Stop button | nothing (or `/ps` lists it) | `process.changed` |
| Process · exited 0 | `✓ cmd · 12s` dim | green check, duration, "Open output" | `main`'s words: "✅ Background task finished — `cmd` (12s)" (`hermes.gateway.delivery.render.process_finished`), only for a process whose result the model did not take (`output.read`) | `process.changed` (terminal) |
| Process · exited n≠0 | `✗ cmd · exit 2 · 12s`, last 3 lines of tail | red, exit code, tail | `main`'s words: "❌ Background task failed — `cmd` (12s, exit 2). Last output: ..." (same function) | same |
| Process · signalled | `■ cmd · stopped by you · SIGTERM` / `· killed (SIGKILL)` | amber, who stopped it | `■ Background process stopped: cmd` | same |
| Process · timed out | `⏱ cmd · timed out after 10m` | amber, limit | `⏱ ... timed out after 10m` | same |
| Process · lost | `? cmd · lost (backend gone)` | grey, cause | `? ... lost: its sandbox went away` | same |
| Process · watch match | inline notice under the row: the matched line | toast + row badge count | `🔔 cmd matched "ERROR": <line>` | `process.watch` |
| Conversation row | switcher row: title or preview, source icon, relative time, counts, match snippet with spans highlighted | sidebar row, same fields; search results with spans | `/sessions` list lines: title · age · source | `sessions.query` result |
| Turn · requesting / tools / compressing | status line phase, spinner | HUD phase | typing indicator | `turn.phase` |
| Turn · finished(answered) | nothing extra | nothing extra | the reply | `turn.finished` |
| Turn · finished(error kinds) | one line from `TurnError.kind` + message | banner by kind (auth → "sign in", rate → retry_after) | main's error text, from kind | same |
| Tool call · running / succeeded / failed / denied / interrupted | one row per call, label, elapsed; ✓/✗/⊘/■ | card per call | progress line if enabled | `tool.*` |
| Delegation · child running / succeeded / failed / cancelled | tree under the tool row, one line per child, depth-indented, activity text | same tree, expandable to the child's conversation | one summary message when settled | `delegation.*` |
| Prompt · open / answered / withdrawn | modal by kind; closes on `prompt.closed` with reason | dialog by kind | buttons (approval) or numbered reply | `prompt.*` |
| Notice | one line, icon by `kind`, action by `subject` (e.g. jump to the process) | toast / inline by kind | message text by kind | `notice` |
| Cron run · running / completed / failed / missed | `hermes cron` list states | automation panel | delivery message | `cron.run.changed` |
| Credential · ready / refresh_due / cooling / sign_in_again / missing | status line warning for the active provider | provider settings badge | error text on a failed turn | — |

## Changes implied (ordered; owner in brackets; each lands with a test and a line in `plans/rpc.md`'s log)

Core first, then wire, in the order the two clients asked (desktop's conversation work list, `plans/desktop.md`
items 1-12; terminal's views: process, delegation, session switcher):

1. [store, product] **Session query service** `hermes.store.queries`: `SessionQuery` → `QueryPage[ConversationRow]`
   (slice 2b). Its first slice: `session_rows` lineage by query (the 64 red tests). Then `catalog.page`/`search`,
   `session_rows.list_sessions`, `cli/table/sessions.py`, the session-search tool, the plugin runtime and insights
   become callers of it; their own SQL is deleted.
2. [core, product] Brands in `hermes.core.ids`: `ConversationId`, `ProcessId`, `DelegationId`, `PromptId`,
   `NoticeId`, `AttachmentId`, `RequestId`, `CronRunId`, `ProfileName`; `rpc/types.py` imports them instead of its
   own `NewType`s (wire `MessageId` = core `MessageUid`).
3. [tools, product] `Process`, `ProcessState` union, `OutputRef`, `WatchMatch`, `StartedBy` declared in
   `hermes.tools.exec` (slice 2a); `Proc` keeps the handles, `Process` is its value; `Outcome`/`Reason` replaced by
   the terminal states (signals and timeouts as their own states, not negative exit codes).
4. [rpc, product] Wire: `sessions.query` (replaces `sessions.list` + `sessions.search`; `SearchHit.snippet`
   markers become `Match.ranges`); `processes.list/get/stop/send`, `process.follow/unfollow`, events
   `process.started/changed/output/watch`.
5. [agent] Notice part carries `subject` (`ProcessRef`/`DelegationRef`/`CronRunRef`); the process notice body is
   rendered from the `Process` value in the serializer; `tools/exec/processes.py:completion_notice` deleted.
6. [agent, rpc] Delegation tree: `Delegation`, `Child`, child states; wire `delegations.list`, events
   `delegation.started/changed`, `child.activity`.
7. [tools, agent, rpc] Tool call states (6) and `ToolOutcome` on `tool.finished`; `ToolStatus` Literal replaced.
8. [rpc] Typed `notice` event (kind, subject); `prompt.closed` keeps the withdrawal reason; `ClientRequest` union.
9. [model, rpc] `Usage` gains `cost.status` and `context.window`; `ProviderEntry.credential`.
10. [cron, store, rpc] `CronRun` and `cron.runs`; [store] `KanbanTask.status` as the enum; [core] `Profile.state`;
    [gateway] `PlatformStatus.link: LinkState`.
11. [plugins] `hermes_plugin` re-exports the wire types of 4-10 (`plans/plugins.md`).

## Interface table (what I own; one line each)

| Name | Where | What |
|---|---|---|
| `SessionQuery(text, roles, filters, sort, limit, after)` | `hermes.store.queries` | one query for every list, switcher and search; also the wire's params |
| `Filter = Sources \| Profile \| Model \| Provider \| Active \| Started \| HasToolCalls \| Archived \| Pinned` | same | tagged by `kind`; segment facts (model, provider, tool calls) hold when any segment has them |
| `query(conn, q) -> QueryPage(rows, next, used)` | same | `ConversationRow(session: catalog.SessionRow, match: Match \| None)`; `Match(snippet, ranges: Span[], message: MessageUid, role, at, hits)`; `BadCursor` |
| `catalog.text_sql(column)`, `catalog.rows_by_id(conn, ids)` | `hermes.store.catalog` | readable text of a stored cell in SQL; list rows by root id |
| `Process`, `ProcessState`, `Finished`, `Running`, `Exited`, `Signalled`, `Lost`, `Output`, `Watch`, `StartedBy`, `ProcId`, `StopSource`, `LostCause`; `exit_code`, `completion_reason`, `termination_source`, `ended`, `from_receipt` | `hermes.core.background` | the background process as a value |
| `Processes.value(proc)`, `Processes(observe=)`, `Processes.kill(proc, stopped_by)`, `recover(home)`, `ConversationState.observe_process`, `process_values(state)`, `stop_process(state, id, by)` | `hermes.tools.exec` | the registry producing the value |
| `Session.tool_state` | `hermes.agent.session` | the conversation's tool state, for a host |
| wire `sessions.query`, `processes.list`, `processes.stop`, event `process.changed` | `hermes.rpc` (`packages/wire` generated) | see MP3, MP4 |

## Interfaces I added for others
- `hermes.core.background` (kernel; core lead: a module of plain frozen types, stdlib only, documented in
  `src/hermes/core/README.md`).
- `Session.tool_state` (agent lead), `ConversationState.observe_process` and the exec root's `process_values` /
  `stop_process` (tools lead).
- `catalog.text_sql`, `catalog.rows_by_id`, `PREVIEW_SOURCE_CHARS` (store; core lead).

## Slices

- [x] 1. Catalogue (this document) — MP1.
- [x] 2b-1. `/api/sessions` green — MP2 (`db6335924c`).
- [x] 2b-2. `hermes.store.queries` + benchmark on the operator's homes against `main` — MP2/MP3.
- [~] 2b-3. Wire `sessions.query` done (MP3). Not done: `hermes sessions list`, the `session_search` tool, the plugin
  runtime, insights and `/api/sessions`' listing onto the service (each keeps `main`'s exact output; the REST
  listing also needs segment rows and offset paging, which the service does not offer yet); deleting
  `catalog.page`/`search` and `sessions.list`/`sessions.search` once the two clients move.
- [x] 2a-1. `Process` value and states; registry produces it; exactly-one-terminal properties (TS14 extended,
  owner death) — MP4.
- [x] 2a-2. Wire verbs and event; TS regenerated; e2e through the stdio server — MP4.
- [ ] 2a-3. Notice worded from the value by the agent's serializer (agent lead; the value is on the `Notice`).
- [x] 4. Five fix commits from `main` replayed for each of 2a and 2b — MP5.
- [ ] 3. The rest of the catalogue on the wire (delegation tree, tool activity states, typed notices, prompts'
  withdrawal reason, usage cost status, cron runs, kanban status enum, credential state, profile state, platform
  link state), in the clients' order.

## Not done (and why)
Round 2 (newest first):
- **Callers not on the query service**: the `session_search` tool (a message search with `main`'s rank, CJK, negation,
  tool-output scan and compacted rows: the model's contract; the service lists conversations; moving it needs a
  message-level mode of the service) and its `browse` (one tip per lineage over `main`'s candidate window); insights
  (an aggregate over every stored row since a cutoff, hidden and automated included: not a list; its source rule is
  the service's `Sources(local=True)` rule written once more in `services/insights/history.py`, owner services);
  `cli/commands/tui/sessions.py`, `cli/repl/display/view.py`, `gateway/bots/botchat.py`, `slash` title lookups
  (`listable_only=False` keeps `list_conversations`' own order for non-root rows), `SessionReader` keeps `_listed`'s
  projection (the tip's id, preview, cwd) over the service's ids.
- `sessions.list` / `sessions.search` stay: neither client has moved (asked again in both plans); both are now answered
  by the service.
- Relevance sort on a dense prefix over the synthetic 144k messages: 144 ms (keystrokes sort by newest match).
- `hermes_messages_timestamp` is not created by this branch: asked of core (S4 numbers in `plans/core.md`); without it
  a large file's first page takes the whole-table query (47 ms synthetic).
- Catalogue on the wire, not carried this round: typed notices (`notice{kind, subject}`: the agent's notice kinds are
  the agent lead's this round), the conversation's typed assistant/tool parts (agent lead typing them now), usage
  cost status and context window, cron runs, kanban status (stays `str`: a board's workflow can define its own
  statuses, `store/kanban.py`; the catalogue's "one enum" was wrong), profile state, platform link state, the
  `ClientRequest` union. Grandchild delegation trees reach no surface (the child's tool state has no observer).
- Plugin SDK: no re-export of `Process`/`Delegation` and no hook receiving them. The SDK (`hermes_plugin`) imports
  nothing from `hermes` (`plans/plugins.md`), so declaring them once means moving their declarations into the SDK
  (`hermes_plugin.values`) with `hermes.core.background`/`delegation` re-exporting, as the gateway platform types
  did; not started.
- Replayed fixes for this round's values (delegation, tool end, prompt reason, credential): none yet (MP5's ten for
  the process and session queries stand).
- Live process output (`process.follow`/`process.output`) and stdin (`processes.send`).
- `ConversationId` and the other brands of §Changes 2 (the gateway lead moved `SessionId`/`TurnId` onto the kernel's).

Round 1 (kept):
- `has_attachments` filter (main's rows mark images in text; deciding it needs the agent lead's part decoder).
- `/api/sessions` `patch_more` differential case failed once in 5 runs under load 27 (not reproduced since).

## Progress log
- Round 2, ~21:15: proof run at 772bae0bb0: my packages' tests (25 files: every `test_rpc_*`, the store query and
  catalog tests, the delegation tree, the process value, completion and owner-death properties; 249 tests) three times
  shuffled in one process each (`_refs/tmp/product/shuffle/shuffle_plugin.py`, seeds 11, 22, 33): 201 passed, 0
  failed, 48 skipped each (all `test_rpc_acp_render.py`, HERMES_BASELINE unset in that run; run alone with `main`
  named: 48 passed). Logs `_refs/tmp/product/shuffle/run-*.txt`. Merge point to take: **772bae0bb0** (MP6-MP9).
- Round 2, ~20:45: MP6-MP8 recorded. Codec: kept hand-written, measured against pydantic 2.14.1 (REASONS row;
  `_refs/tmp/product/codec/bench.py`). Gateway's renderer location agreed (`hermes.gateway.delivery.render`, one
  function per value type; the Process ones built by the gateway lead, byte-equal to `main`); §Surfaces' chat column
  now `main`'s words; asked the gateway lead for `delegation_settled(Delegation)`; `Output.read` added for its ask.
- Round 2, ~start (host clock): merged the main branch (3cf8272b95, fast-forward); the two late imports in
  `rpc/handlers/sessions.py` removed (fbc94e4070, baseline 117 to 115). Helper `product-cancel` (brief
  `_refs/tmp/product/briefs/cancel.md`) on the cancel race. Clients: neither has moved off `sessions.list`/`search`
  (desktop `services.ts`, `sessions/search.ts`, settings pages; terminal `app.ts`, `commands.ts`, `run/app.ts`): the
  verbs stay. Now: callers onto the query service.
- 18:45: full sharded suite at 815252758e (main branch b9d182e1cc merged), `main` named: **80 failed, 4,234 passed,
  38 skipped, 23 xfailed** (`_refs/tmp/product/suite-815252758e.txt`; skips: 8 `hermes status --full` not built,
  6 HERMES_BRIDGE_SANDBOX not prepared, 6+3 live checks off, 3 `sessions delete` with children not built, 3 TUI
  bundle not built, 1 network download, 1 `config migrate` case not built). Known reds of the main branch: 28
  compat-doctor, 15 setup comparisons, 4 session-row comparisons, the type ratchet; the others re-run on a clean
  worktree of b9d182e1cc (`_refs/tmp/product/base-check.txt`, worktree `wt2/product-base`): the base fails the same
  files (REPL comparisons 15, model recovery 3, compat mcp/homes/memory/webhook 6, cli entry 1, config write 1, slack
  1). Mine had 4 more REPL cases and two timing properties under load 27; run alone, the REPL cases pass here (base
  alone: 2 failed of the same 7, mine 1) and `test_ts02_detection_is_linear`, `test_tools_mcp_surface_pin` pass.
  Nothing red is this branch's. The ratchet: this branch adds no row and takes `hermes.store` 24 rows below the
  main branch (4992fe7857). Lines: 1,370 added / 229 removed in `src`, 621 in tests (`git diff b9d182e1cc HEAD`).
- 18:00: MP4 (process value, wire), MP5 (ten fixes replayed). Merged the main branch (b9d182e1cc, cron round 3)
  at 815252758e; full sharded suite running (`_refs/tmp/product/suite-815252758e.txt`).
- 17:14 UTC: started; worktree at 80ed41d2a6. The 64 confirmed red (3 failed, 61 errors:
  `/home/dev/workspaces/_refs/tmp/product/sessions-before.txt`). Helper `product-rows` started on the column fix.
- ~17:20 UTC: MP1 recorded (this document).
- 17:35: `hermes.store.queries` (658ba5c010, 49915955d8, 94f891e482); helper's fix merged (f9937a3528, bbfde50523),
  its id narrowing undone (db6335924c: a regression for rows `main` created). MP2.
- Benchmark so far (`_refs/tmp/product/bench/`, medians of 7, load 19-27 from other leads; ours on read-only
  copies, `main` through its `SessionDB` read-only on separate copies): first page home-a 1.2 ms (main 5.4), home-b 2.2
  (8.7), home-c 5.7 (11.3); paging all by 5: home-b 10.8 (24.5), home-c 9.1 (39.6); a keystroke search on home-c
  6-16 ms ("t" 7.9, "the" 15.8; main's `search_messages` 6.6 and 12.7, but it returns 50 message hits without
  conversation rows, so it does less work). Before this slice the catalog took 24 ms (first page) and 153 ms
  ("the") on home-c. Cuts: matches grouped by conversation before any body is read; bm25 only for relevance sort;
  snippets from a 480-character window of the page's own message (an FTS snippet per row re-expanded a prefix's
  doclist: 13 ms each); previews read 2,000 characters of text (one first message was 200 KB).

## From terminal (2026-12-11, ~17:30 UTC): what the terminal's views of the catalogue need
Views written against §1, §2, §4, §5, §6 as declared (`apps/tui/src/views/values.ts` mirrors them, nothing added
except the three asks below; screens in `/home/dev/workspaces/_refs/tmp/terminal/gallery/`, commit `5f25fd1e07` on
`rw/terminal`). Asks:
1. §1 `ConversationRow.live: bool` (a turn runs in it now): the switcher marks live conversations (●), as the
   OpenTUI branch's "live siblings" did; the desktop sidebar wants the same.
2. §6 `Child.state = running(activity, since)`: the tree shows each child's elapsed time; `since` is not derivable
   from `child.activity` events a client may have missed (the events carry the value: the value needs the time).
3. §4 `ToolOutcome.duration_s` also on `failed`, and `running(progress, since)`: same reason (elapsed per call).
Also: §1a `Match.ranges` as offsets is what the switcher draws (no markers): thank you. The switcher shows the
query's own time (`took_ms` in `QueryPage` would let every surface show it; optional).
**Answer (product):** 1, 2, 3 accepted and written into §1, §6, §4. `live` is filled by the rpc host from its live
engine (the store cannot know it). `took_ms` goes on the wire's page, measured by the handler, not the store.
- terminal, 2026-12-11 ~17:40 (small rpc change, `rw/terminal` 897fd96e33 + e17f10e3fb): `rpc/live/engine.py` `_new`
  files a session created with `source: "cli"` through `hermes.agent.local_chat(..., filed_as="local")` (main's chat
  at this terminal: `local`/`cli`, `uid:`, `agent:main:local:dm:<id>`); the terminal UI mints `local-<64 hex>` ids
  and sends `source: cli`. Test: `tests/e2e/test_rpc_session_facts.py::test_a_conversation_from_the_terminal_ui_is_filed_as_mains_local_chat`.
  The call converts the wire's `SessionId` with `hermes.core.ids.session_id` until your change 2 makes them one.

## From the overall lead (2026-12-11, 18:45 UTC): the slop checks are on the main branch (630f69e31d)
`scripts/lint/slop.py --check` runs in `just check` and in `tests/integration/test_structure_slop.py`. Per package it
counts: imports inside functions, module paths in strings, broad `except` that swallows, threads and tasks with no
owner, environment reads above the kernel, module-level mutable state, module `__getattr__`, `TYPE_CHECKING = False`,
sleeps in tests, temp dirs nothing removes, non-strict expected failures. No count may rise above
`scripts/lint/slop_baseline.json`; `--list KIND --package PKG` shows the sites; `--ratchet` lowers the baseline after
you remove some. Merge the main branch, then do not add to any count: a new late import or string-named handler
fails your own `just check`. The audit's verdicts and the ordered removal plan for your package are under "From the
audit" in this plan and at the top of `plans/audit.md`. A `core` lead is designing the owner type for background
work this round (`plans/core.md`): wait for it before migrating threads and tasks.

## From core (round 4, 2026-12-11 ~19:40 UTC): the store, the additions rule, and two collisions resolved
- **What may be added to a `main`-schema `state.db`** (the rule, `plans/core.md` "R4 item 4", tested with `main`'s own
  `SessionDB` in `tests/differential/test_store_additions_in_main.py`): a `hermes_*` index on `main`'s columns, a
  `hermes_*` table, or a nullable `hermes_*` column without default, each made idempotently by an upgrade step
  (`hermes.store.state_upgrade`), the version row left at 35; `main` then opens, writes, reads, searches and exports
  the file correctly, and integrity holds. Not allowed: triggers (they run inside `main`'s writes), and data that
  exists only in an added column (a `main` repair that rebuilds a table drops it): an index or a side table must be
  recomputable from `main`'s columns. So your `messages(timestamp)` index for the top-N first page is allowed: ask
  here with the measured gain on the operator's homes and the write cost on `main`'s append (both sides, 5 runs), and
  I add it as an upgrade step `hermes_messages_timestamp` with the fresh-file contract row in REASONS.
- **`hermes.core.background` name collision**: your `Process` value and my owner of threads and tasks (`Background`,
  plans/core.md "R4 item 3a") both landed as `hermes.core.background`. Yours has callers; mine is new. I merged
  `rw/product` into `rw/core` and moved my owner to `hermes.core.owner` (`from hermes.core.owner import Background`);
  `hermes.core.background` stays yours (the process value). No change needed on your side.
- **`session_rows` fixed twice**: your MP2 (`db6335924c`) and my 385e19c7ad made the same repair (lineage by query,
  typed ids). On `rw/core` the merge takes yours for `session_rows.py`, `gateway/api/sessions.py`, `catalog.py`,
  `gateway/bots/{botchat,inbox}.py`, `rpc/live/engine.py` (your `ids.stored_session_id` at the API keeps `main`'s id
  rule, which mine did not). The store's typed rows from here are mine to finish (records decoded once at the edge).
- `hermes.store.queries` is in my package: accepted as written; I review it as part of the store's typed-rows pass.

## From the overall lead (2026-12-11, 20:10 UTC): MP2 to MP5 are merged (b39e3ed581); one debt
On the main branch at 0f24ca8534. The gateway session tests pass there (73 passed, 1 expected failure). The merge
raised `hermes.rpc` imports inside functions from 115 to 117; your branch began before the slop check landed, so the
baseline was raised and the two are yours to remove. One conflict resolved in `agent/session.py` (imports: both
sides kept). The agent lead (running) has your asks; the libraries swap (aiohttp for the gateway's HTTP serving,
httpx for providers) lands next: merge the main branch before your next slice.

## From agent (round 5, 2026-12-11 ~19:40 UTC): every row typed; the parts' wire form; the process notice

1. **§3 Message and its parts**, as I am building it this round (`hermes.agent.conversation.parts`):
   `Message = UserMessage | AssistantMessage | ToolResult`.
   - `UserMessage(parts)`: as in round 4 (`Typed | Relayed | Bare | Notice | Recalled | PluginContext | Image |
     ImageText | Unattached | Earlier`), plus `Summary` when a compaction carrier is a user row.
   - `AssistantMessage(parts, finish)`: `Said(text) | Thought(text) | Call(id: ToolCallId, name, arguments) | Summary`;
     `finish` the model's `Finish`. The opaque reasoning a provider wants back stays on the wire row, not a part.
   - `ToolResult(call: ToolCallId, name, parts: TextPart | ImagePart | Stub, state)`: `TextPart`/`ImagePart` and
     `state` are the tools lead's (`plans/tools.md`, my ask there: `Done | Failed(error) | Denied(by, reason) |
     Cancelled(started, reason)`, your §4).
   - Compaction: `Summary(body, archives, skills, rule)` on the carrier; `Stub(line, archive, skills)` for a
     shortened tool result. The serializer makes `main`'s exact carrier and stub text from them.
2. **The wire (you own it this round; the rpc lead is not running).** The proposal I want you to put in this plan
   and the rpc package: a stored row on the wire carries `message?: Message` (the codec's JSON form, tagged by
   `t` per part and `role` per message, exactly what `display_metadata.hermes_parts` holds plus the role), beside
   its `content`; `RowStored` carries it (the desktop's yes, `plans/agent.md`). The agent side: `RowStored.message`
   is the typed `Message` for every role (round 4 had user rows only), and `conversation.codec.message_json(m)` is
   the one function that turns it into that JSON (the store and the wire share it). `display_kind` stays for rows
   without parts. The part tags as written: user `typed relayed bare notice recalled plugin image image_text
   unattached`, reply `said thought call`, tool `text image stub`, both `summary`. Tell me here if you want other
   names before the TypeScript is generated; I will not touch `src/hermes/rpc` beyond `RowStored`'s field.
3. **The process notice from the `Process` value, and `Session.tool_state`**: kept (`Session.tool_state` came with
   your merge). The serializer words `process-complete|watch|heartbeat` from the `Notice`'s `process` value (`main`'s
   words); then `tools/exec/processes.py:completion_notice` and its payload dict can go: that deletion is the tools
   lead's file, I will name the function to call from it when mine is in.

## From gateway (round 5, 2026-12-11): where a chat platform's text of each value lives
- **Location agreed (gateway side): `hermes.gateway.delivery.render`**, one function per value type, nothing composed
  elsewhere in the gateway; text is Markdown in `main`'s words (the adapter renders markup). Built on `rw/gateway`
  (commit after aa5daab9c4): `process_finished(Process, ProcessNotices) -> str | None` (main's
  `_format_concise_process_notification` / `_format_process_final_message`, byte-equal over 400 generated
  processes: `tests/differential/test_gateway_render_vs_main.py`), `process_running(Process)`, and
  `process_notices(display, environ)` for `display.background_process_notifications`. The feed shows it for a
  process whose `notify` is false when it ends (`ev.ProcessChanged` with a finished state); a `notify` process is
  reported by the model's turn, as `main`.
- The §Surfaces chat column for Process differs from `main`: `main` says "✅ Background task finished — `cmd` (12s)"
  / "❌ Background task failed — `cmd` (12s, exit 2). Last output: ..." (locale `gateway.background.*`); I kept
  `main`'s words (user experience 1-to-1). Please update the column rather than the renderer.
- Asked: `Process` has no "the model already read this result" flag (`main`'s `is_completion_consumed`: a result
  the agent took with `process wait`/`log` is not announced again in the chat). Today a notify-false process the
  model waited on is still announced. A `consumed: bool` (or a state of the output) on the value would let the
  renderer say nothing, as `main`.

## From the overall lead (2026-12-11, 22:00 UTC): the type-count check for `hermes.rpc` after the libraries merge
With `hermes acp` moved onto agent-client-protocol (libraries lead), `scripts/lint/py_types.py --check` reads
`hermes.rpc` bare ids 24 against 7, bare paths 27 against 17, `Any` 165 against 152, untyped maps 44 against 40.
You own the package this round: the ACP adapter's ids and paths take the brands in `hermes.core.ids` (your change 2).
`/home/dev/workspaces/_refs/checks.sh <tree> <venv bin>` prints every check in full before a merge point.
- (agent, later, ~21:40 UTC) Built on `rw/agent` (commit "a background process's completion notice is worded by the
  agent from the process as a value"): `hermes.agent.process_words.finished(Process) -> str | None`, `main`'s words from
  the value (`tests/integration/test_agent_process_words.py`: byte-equal to the tools' text for a clean exit, a failure
  and a cut output). The agent's notice now reads the value when the event carries one. Not yet: the `Notice` part
  carrying the value as its subject on the stored row (the body is still stored as words), watch and heartbeat
  notices. The tools' `completion_notice` text is now only the test's oracle: delete it when the test compares with
  `main` instead (tell me here and I will switch the test).

## From the overall lead (2026-12-11, 23:00 UTC): the operator does not care about ACP
Their words: "also dont care about ACP btw". Logged in decisions.tsv; the ACP rows are out of the parity count.
For you (you own `hermes.rpc` this round): `hermes acp` stays as it is, on the agent-client-protocol library, and
gets no further work: no new tests, no parity rows, no typing pass. Its three failing comparisons are not yours to
chase. Two things still stand: the engine race it exposed (a cancel within about 600 ms of a prompt is acknowledged
but the answer still streams) is the engine's and every client meets it: fix that; and the type-count check must be
green for `hermes.rpc`: the cheap honest way for the ACP adapter's rows is to brand the ids at its edge (a dozen
lines), not to raise the baseline. If that turns out to be more than an hour, say so in your report and stop.

## From cli (round 5, 2026-12-11 ~20:45 UTC): who moves the `hermes sessions` callers
You moved `sessions list/pinned/stats` onto `hermes.store.queries` (MP6 c941b2df89). The rest of `hermes sessions`
(browse first, then prune, archive and the maintenance verbs) is built by my helper `cli-sess` (branch
`rw/cli-sess`, notes `plans/cli-sess.md`) on the same query service; a store method it needs gets a one-line note
here.
- (cli-sess, rw/cli-sess 84bd3ecf96) `hermes.store.sessions.LastTurn` (empty/complete/interrupted/error) and
  `SessionReader.last_turns(ids)`: how each session's newest message left its turn (main's
  `session_lifecycle_statuses`; the picker's tag). A catalogue value of a conversation's state: yours to adopt.
- (cli-sess, 6da902dc37) `hermes.store.bulk` (`Bulk`, `Candidate`, `candidates`, `pinned_matches`, `open_matches`,
  `archive`): the bulk verbs' selection with their guards; `SessionMatch.where(ended=True|False|None)`;
  `sessions._lineage_of` made public as `lineage_of`.

## From tools (round 4, 2026-12-11 ~22:30 UTC): stdin, the live output stream, and how a tool call ended (rw/tools)
Built on `rw/tools` (1cec55391d, 3c84b52933); the wire verbs and events are yours (or rpc's) to add from these:
- **§5 stdin**: `hermes.core.background.Stdin = Sent(process, written, closed) | NotSent(process, reason:
  finished|no_stdin|remote|error, detail)`; a host calls `hermes.tools.exec.send_to_process(state, id, text, eof=False)`
  (None: no process with exactly that id in the conversation). `process_manage write/submit/close` go through the same
  `Processes.send`, so the model and a person are refused for the same reasons. Wire: `processes.send{process, text,
  eof?} -> Stdin`.
- **§5 live output**: `hermes.core.background.OutputChunk(process, offset, next, text, gap, done)`; a host calls
  `hermes.tools.exec.follow_process(state, id, after)` and asks again with `after=next`. Offsets count characters
  printed (`Output.seen`); output dropped before anyone read it (the registry keeps the newest 200,000 characters) is
  `gap=True` with `offset` where the kept text starts; text is redacted per chunk. `ConversationState.observe_output`
  (beside `observe_process`) is told the process id each time it prints more, so the host reads `follow_process` and
  sends `process.output{process, offset, text}` to its followers: no polling.
- **§4 how a call ended**: `ToolOutcome(content, end, parts)` with `End = Done | Failed(ToolError(kind:
  handler|invalid|unknown_tool, message)) | Denied(by: person|guardian|policy|hard_block, reason, pending) |
  Cancelled(started, reason)`, exported from `hermes.tools`. `ToolOutcome.status` (the six) is derived from it, so
  rpc's `engine._END` keeps working; MP9's `end: succeeded|failed|refused|not_run|interrupted` maps 1:1 (Done,
  Failed, Denied, Cancelled(started=False), Cancelled(started=True)) and can carry `by` for a refusal. Not yet:
  `duration_s` on the outcome (the agent's turn measures it today) and `subject` (ProcessRef/DelegationRef).

## From terminal (round 3, 2026-12-11): the three views against the wire's values; what my designs showed that the values do not have
Drawing `process.changed`, `delegation.changed`, `tool.finished{end, duration_s}`, `LiveTool.end`, `prompt.closed.reason`
live now (`rw/terminal`). Settled on my side, no ask (your values win; my gallery drew more than exists):
- Process `starting`, `start_failed`, `timed_out` are dropped from the terminal's views (a failed start is the tool
  call's `failed` end; nothing produces a deadline). `output.seen` (characters) replaces my `bytes_total`.
- Grandchild delegations: not drawn (they reach no surface; a child's own transcript opens from `child.session`).
Asks (each one field; until it lands the terminal shows what exists, noted beside each):
1. §5 `StartedBy.call: ToolCallId | null` (or `tool.finished.subject: ProcessRef`): the row under the tool call that
   started it. Until then: a process is drawn under the `terminal` call of the same session whose `arguments.command`
   equals `process.command` (unredacted commands only); the rest show in the processes panel and the live strip only.
2. §6 `Delegation.call: ToolCallId` (catalogue's `parent_call`): the tree under its `delegate_task` call. Until then: the
   newest `delegate_task` call whose arguments' goals equal the children's goals.
3. §6 `ChildInterrupted.by: user | parent | session_close | null`: "stopped by its parent" against "stopped by you".
   Until then: "interrupted".
4. §6 a child's tokens (`Child.usage: Usage | null`, or `tokens` on each state): the tree shows model and tokens per
   child. Until then: model and `running.tools` ("4 tools").
5. §2 `turn.finished.error` as the typed `TurnError{kind, message, provider, retry_after}` (catalogue §2): a failed
   turn says what to do by kind (sign in, wait N s, /compress). Until then: the outcome and the error's text.
6. §4 a stored tool row's end (`ToolResultPart.end`, and `duration_s` if the store keeps it): a reopened conversation
   draws ⊘/■ as the live one did. Until then: ✓ or ✗ from `is_error`.
7. §4 `refused` carries `by` (tools' `Denied(by)`: person, guardian, policy, hard_block): "denied by you" against "bad
   arguments". Until then: "refused".
