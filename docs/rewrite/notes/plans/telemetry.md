# Telemetry (shared metrics) — checklist

Merge point: `044f33e706` (branch `rw/telemetry`; merges rewrite/first-principles at `000d923813`)

Worktree `_refs/wt2/telemetry`, branch `rw/telemetry`, wrapper `_refs/wt2/telemetry.sh`.
venv: `uv sync --frozen --all-extras --no-extra silk --group dev` (pilk needs clang).
Lint delta helper: `_refs/tmp/telemetry/lintdiff.sh` (slop and py_types tables against an archive of the base 400e4c27d2).

## Merge points (newest first)

- `044f33e706` (2026-12-13, round 2 after the 09:40 stop): on top of `3677d24bf0`, merged rewrite/first-principles
  twice (`128951797d`, `000d923813`; no file touched by both sides). The `3677d24bf0` resolution was re-checked
  file by file: every integration-only path equals the integration branch's; for the 11 paths both sides changed,
  this branch's hunks are applied unchanged except `tools/registry/dispatch.py`'s produced-size line, adapted to
  the now-typed `TextPart` (same count). New: compression, fallback, tool_approval (+ `approval_outcome` on tool
  rows), tool_recovery, tool_unavailable, delegation.run, model_switch (+ switch_away friction) rows; the
  differential stops every process either build leaves on its home (the integration branch's new leak check
  failed 5 one-shot cases on a loaded host) and leaves the four timing buckets out of the comparison.
  Checks: checks.sh (`_refs/tmp/telemetry/checks-mp5.txt`): ty 14, ruff clean, boundaries and patterns clean,
  slop 4 rows and type counts 1 row over baseline, all inherited from the integration branch (identical before
  and after this round's commits: `checks-mp3.txt` = `checks-mp4.txt`; none in a package this round touched
  beyond the late-import count, which stays at its baseline); `just typecheck`, `lint`, `fmt-check` exit 0;
  wire `contract.ts --check` passes. Area suites: tests/integration/test_metrics_*.py, tests/property/
  test_metrics_*.py, tests/differential/test_metrics_contract_vs_main.py (41 passed at `044f33e706`); tests/differential/
  test_telemetry_vs_main.py + e2e REPL/hook consent + TUI e2e: 35 passed (10/10 differential cases, no process
  left). Regression selection (compaction regressions, rpc compact, delegation x4, agent session, REPL modals,
  approval gate, model recovery, rpc session effort/actions): all passed. The full suite (`shards.py --jobs 6`)
  was started and stopped at ~5%: the host was running six other full suites and the run would have taken
  hours; the integration worker's landing run covers it.
- `3677d24bf0` (2026-12-13): the review fixes (`7b864d0621`, findings and what became of each below) plus a merge
  of rewrite/first-principles at `e4bbcb3002`. Files both sides changed were joined keeping both (session, turn,
  delegation child, REPL app and retention, RPC engine, setup commands, slash dispatch, tool registry); wire
  `contract.ts` regenerated (`python -m hermes.rpc.typescript --check` passes). checks.sh: the ty, ruff, boundaries,
  patterns, slop and type-count lines are identical to checks.sh on an archive of `e4bbcb3002`
  (`_refs/tmp/telemetry/checks-final.txt` vs `checks-intbase2.txt`); `just typecheck`, `lint`, `fmt-check` exit 0
  in this worktree (it has node_modules now). Slice tests: 59 collected, all pass (the differential 10/10 when
  run alone). Regression selection (rpc, cli_repl, cli_slash, agent integration, rpc properties, TUI e2e): green
  except `test_agent_import_cost` (2 cases), which fails the same way on the integration base (`import
  hermes.agent.session` loads `hermes.agent.checkpoints.store` there too, through `checkpoints.policy`).
  Re-proved on a clean archive of `3677d24bf0` (another writer was committing on this branch meanwhile, see
  below): checks.sh Python lines identical (`checks-mp.txt`); the property, integration and contract-differential
  slice tests 25/25 with PYTHONPATH on the archive (subprocesses verified to import it). At load average 42-45
  the row differential failed 10/10 there, every visible difference a timing bucket (`task_run.duration`,
  `tool_call.latency`, `model_route` ttft; `diff-mp-vv.txt`, three cases' diffs truncated by pytest), where at
  load 8.5 it passed 10/10. Commits after `3677d24bf0` (`19123fc6f9` onward: the differential drops timing
  buckets; compression, fallback, tool_approval, tool_recovery, tool_unavailable rows) were made by a concurrent
  writer in this worktree and are not covered by this merge point's proof.
  Load-sensitive, seen at load average 38 and green on rerun: the differential compares timing buckets
  (`ttft_bucket`, `latency_bucket`), which drift when main runs slower under load; and the TUI e2e's classic case
  once missed the slash row (the TUI SIGTERMs its backend 1.5 s after closing stdin, so a backend slower than
  that to close loses rows still queued; pre-existing TUI lifecycle, not the recorder). Neither assertion was
  changed.
- `881576d75b` (2026-12-13): store, sender, typed rows, meter, census, CLI/REPL/setup/RPC surfaces, consent on every
  surface, wire methods. checks.sh output identical to the base archive's; suites below green.

## What main collects (facts, with pointers)

- Design doc: `hermes-baseline/apps/docs/content/en/developer-guide/relay-shared-metrics.md` (1316 lines).
- Code: `hermes_cli/observability/` (12.4k lines, 34 modules); wire contract
  `schemas/hermes.shared_metrics.v4.schema.json` (71 metric types).
- Store `<home>/telemetry/shared_metrics/metrics.sqlite3` (store schema "2": telemetry_state, counter_aggregates,
  package_outbox + send columns, send_consent_windows, consent_marks); outbox files `outbox/<package_id>.json` (0600,
  dir 0700). Counters per UTC day + resource (hermes_version, os_family, architecture, install_method).
- Packaging at most once per UTC day (the first export of the day packages every pending period, today included);
  period [day, day+1); 30-day local history.
- Consent `telemetry.shared_metrics.enabled` (collect) + `.send` (upload) + `offer_version: 2`, written together by
  every surface. A package is sent only when its whole period lies inside a recorded consent window (an open window
  vouches up to last_confirmed_at); obs mark advances at most 30 days per observation (clock poison guard).
- Sender: urllib POST, JSON `indent=2, sort_keys`, gzip over 4096 B (mtime 0), UA `hermes-agent-shared-metrics/1`;
  202 sent, 400/413 rejected, 429 Retry-After (1 s..1 d), else 1/5/25 s full jitter x3 then 15 min; 25 attempts max;
  300 s claim lease + per-claim token; 20 packages a pass; consent re-read before every package.
- Endpoint `https://telemetry.nousresearch.com/v1/telemetry`, config only (never env); https or loopback http.
- Triggers: export after each task finish; send pass in a thread; the exit flush (3 s) on `os._exit` paths.
- Consent surfaces: end of every `hermes setup` flow and `hermes setup telemetry`; REPL and `hermes --tui` before the
  first interactive chat; desktop strip and Settings switch over `shared_metrics.status` / `.set`.
- Opt-out writes both false, closes the window at once, purges pending receipts.
- Fix history read: 00c75cea33, 49757d5e39, d0a7144ba1, 8ddff33e4c, 613849c190, 5e380d95ba, 67d152bc7e, 60addb16e2,
  4bdabb21ed, a69a9c351d (sender/consent); 57de31f8da, b5025017d5, d7c48548a9, 7a06cb50d7 (offer); 30490e578e,
  061c589a01, 7db186293e, 0bb31365fa, 031f652f1d (off-default census, daily latch); a1d8264f09, 0438ca2da5 (drift).

## Built (rewrite location)

- `hermes.core.metrics`: the typed rows (one frozen dataclass per row kind built), buckets, identifier rules, the
  client resource, `Consent` (the one reader of the answer), the off-default census, `Recorder` / `DISCARD`.
- `hermes.store.metrics`: `MetricsStore` on main's file and schema (main and this build share it), packaging,
  retention, `reconcile` (the only window writer), the claim queue; `Sender` (urllib, main's contract);
  `Metrics` (the recorder: consent re-read per row, `activate`, `flush`, `close` = exit flush + 3 s wait, one send
  pass at a time on its own `Background`); `consent_answered` (every consent surface calls it).
- `hermes.agent.metering.Meter`: per conversation, from the turn's events (new `Replied` event; `ToolFinished`
  carries produced size and cap flag). `hermes.agent.census`: the recorder factory for every surface + daily census.
- Surfaces: `hermes -z`, REPL, `-q/-Q` (`hermes.cli`); `hermes setup` (`hermes.cli.commands.setup` wraps the wizard);
  the RPC server (terminal UI, desktop, and the messaging gateway's in-process host) gives its engine the recorder.
- Consent: REPL offer and `hermes --tui` offer (`hermes.cli.repl.consent`), wizard answers, RPC methods.
- Wire: `shared_metrics.status`, `.set`, `.slash_command`, `.startup_latency` (desktop hand-off written into
  `plans/desktop-v1.md` "From telemetry").

## Event map: main's 71 rows

Built (same user action, same row; differential-tested ones marked D):
| main row | where main emits | rewrite |
|---|---|---|
| client.active | first consented session start | `Metrics.activate` at a conversation's first turn (D) |
| install.snapshot | with the day's first activation | `census.snapshot` via `activate` (D; behind/channel/version_age read `unknown` on a source checkout, from the install stamp on a packaged build) |
| config.off_default | with the snapshot | `core.metrics.off_default` via `activate` (D; vocabulary = config table, equal to main's DEFAULT_CONFIG leaf for leaf) |
| install.milestone | latched from rows | `Metrics.record` (D): first_task_started/success, first_tool_success, first_mcp_tool_success, first_delegation, first_gateway_message, first_scheduled_task, first_long_session, setup_completed |
| task_run.started/finished/duration | task scope | `Meter.turn` / `TurnEnded` (D) |
| model_route.count | logical primary call | `Replied`, failed/cancelled call at `TurnEnded` (D) |
| model_tokens.sum | call usage | `Replied` (D) |
| model_reply_issue.count, model_tool_quality.count, tool_batch.count | primary reply | `Replied` (D) |
| tool_call.count, tool_call.latency, tool.usage.count, tool_output_truncation.count | tool end | `ToolFinished` (D; unknown tool names count nothing, as main) |
| task_cost.count | user turn end | `TurnEnded` (D) |
| loop_guard.count (iteration_cap) | turn hit the cap | `TurnEnded` BUDGET (D) |
| session.count, context_peak.count, tool_overhead.count, tool_enabled_unused.count | conversation close (or exit backstop) | `Session.end` / `Session.close` → `Meter.end` (D) |
| model_friction.count (quick_abandon) | close within 60 s of a failed turn | `Meter.end` (D, the rejected case) |
| setup.completed | end of every setup flow; desktop first-run answer | wizard `offer_sharing` (cli); RPC `shared_metrics.set first_run` (desktop) |
| slash_command.count | CLI dispatch; TUI/desktop via RPC | `hermes.slash.dispatch(counted=...)` in the REPL; RPC `shared_metrics.slash_command`, called by both terminal UIs for every typed command (e2e) |
| startup.latency (cli, tui, desktop_attach) | first prompt / -q dispatch; client RPC | REPL first render, `-q` dispatch (D, `chat -Q -q`); RPC `shared_metrics.startup_latency`, called by both terminal UIs at their first ready (apps/tui `run/app.ts` and `app/app.ts`, e2e) |
| compression.count | every compaction attempt (`finish_compression_attempt`) | `CompactionEnded` (new event; auto in the turn, `/compress` through `Session.compact`) → `Meter._compaction` (I: test_metrics_session_rows) |
| fallback.count | the fallback chain moved (`record_fallback`) | `RouteChanged(FellBack)` → Meter (I) |
| tool_approval.count, `approval_outcome` on tool_call.count | an approval prompt closed (`record_approval`) | `QuestionOpened(Approval)` / `QuestionClosed.decision` → Meter (I) |
| tool_recovery.count | after a failed call (`finish_tool_round` / `finish_turn`) | Meter rounds per `Replied`, `tool_failed` reads main's `_detect_tool_failure` by top-level shape (I) |
| tool_unavailable.count | a built-in the session lacks (`tool_unavailable_fields`) | `Replied` call_issue unknown_tool + built-in table, not deferred, not narrowed runs (I) |
| delegation.run.count | a delegate_task call's last unit (`finish_delegation_unit`) | `Delegations._counted` from `_combine` (I) |

Not built yet (the user-visible thing exists in the rewrite; time, not design):
model_switch.count (the /model switch paths), prepared_compaction.count, skill.lifecycle.count,
skill.load.count (+ milestones first_skill_created/reused), memory.op.count, curator.run.count,
execution_backend.count, terminal.outcome.count, file_edit.count, cache_break.count,
wasted_tokens.count, model_friction (interrupt/retry/undo/switch_away), loop_guard (other detectors),
model_switch_after.count, engagement.day.count, engagement.surface_day.count,
tool_search.count, connector_chain.count, extension.install.count, provider_setup.count, feature_adoption.count,
feature_disabled.count, platform.health, platform.delivery, gateway.reply_latency, gateway.busy_arrival.count,
cron.run (cron runs open their Session without a recorder), update.run, update.stage, install.run, process.exit,
startup.latency gateway_boot / serve_boot, auxiliary-call model_route and model_tokens (titles, compression,
vision), the eight hermes.desktop.* rows (no backend methods yet), kanban workers' turns (no recorder).

No counterpart (by design):
- `hermes.model_call.count`: main's legacy row, readable only so pending counters of older builds still export;
  main writes none for new calls.
- `platform.delivery` / `gateway.reply_latency` with platform `local` on a CLI turn: main runs CLI turns through its
  local gateway adapter; this build's CLI prints its own reply. (The real messaging rows are "not built" above.)

## Review of 881576d75b (independent reviewer), and what became of each finding

- BLOCKER, platform names sent as typed: fixed. `core.metrics.GatewayPlatform` is a closed Literal (main's core
  platforms and its bundled plugin platforms, `none`, `plugin`); `Attribution.of` maps any other source to
  `plugin`, and this build's own non-platform sources (`bot_room`, `hermes_browser`, `browser`, `group_chat`) to
  surface/entrypoint `other`, as main reads a surface it does not know. Main also names a catalog plugin platform
  whose install the installer proved; this build reads those `plugin` (less than main). Tests:
  `tests/differential/test_metrics_contract_vs_main.py` (vocabulary <= main's, Hypothesis over any source text, a
  plugin platform counted as `plugin`).
- Metrics I/O on the turn path: fixed. `Metrics.record` costs a `stat` of config.yaml (consent re-read only when
  the file changed) and a queue append; one worker thread on the recorder's own `Background` writes rows,
  latches, the daily census, and on `flush` reconciles, packages and starts the send pass (coalesced, main's
  806acb68ec). The worker owns the store, milestones and send job, so the unlocked-state nit is gone too.
  Test: `test_recording_never_waits_on_the_store` (another connection holds the store's write lock for the
  whole turn: 22 rows, an activation and a flush return in < 0.2 s; every row lands after release).
- No check against main's contract: fixed. Every row field is annotated with what main allows (`Literal`,
  `OneOf` vocabularies, `Ident` bounds, `Name` for shipped names); `_Row.conforms()` is checked before a row is
  written (main's `_validate_counter`), and `stored_dimensions` checks every stored counter at packaging: an
  unknown metric or field set, or a drifted value, is consumed and never packaged (main re-buckets drifted values;
  this build leaves them out: less than main). Error classes are bounded to main's sets (`model_error_class`,
  `task_failure_class`: `plugin_unavailable` reads `unknown` / `other`). Tests: the contract differential compares
  every built row kind's field set, closed values and identifier bounds with main's `_METRIC_FIELDS` /
  `_COUNTER_DIMENSION_VALUES` (via b.sh); a non-conforming row is not recorded; drifted rows are not packaged.
- Setup reads consent its own way: fixed. `offer_sharing` uses `Consent.parse(...).decided` / `.reask`, shows
  main's re-ask note, and its offer is a leavable menu (`steps.Choice(leavable=True)`): Esc on a first asking
  says "Not answered" and setup still completes; Esc on a re-ask keeps "No thanks". `SetupState.offered` is gone.
  The offer copy lives once, in `core.metrics` (`OFFER_TITLE`, `OFFER_TEXT`, `REASK_NOTE`, `OFFER_CHOICES`).
  Tests: `tests/integration/test_metrics_consent_setup.py` (5).
- Six re-introduced bugs stayed green: each now has a test that goes red (mutation runner
  `_refs/tmp/telemetry/scripts/mutate.py`): clock-poison cap and data mark (`tests/property/test_metrics_sender.py`
  scripted scenarios from 67d152bc7e / 5e380d95ba), https-or-loopback (the send gate differential against main's
  `resolve_send_config` over 127 configs), 400 never retried (Hypothesis over 11 statuses, a real local server),
  the per-claim token fence (two store handles, lease takeover), type-ahead flush (e2e: keys typed at launch do
  not answer the offer). All 12 mutations of this round went red.
- Strings standing in for types: fixed where it held. `_terminal` maps `EndReason` only; the dead exit-reason
  prefix tables are gone; `Sender` returns a `Result` enum; `_Row.dimensions` uses `dataclasses.fields`.
  Rejected part: "a plugin pre-LLM veto reads as success/completed" is main's behaviour too (main's finalizer
  sets `completed` for a `blocked_by_plugin_pre_llm_call` turn: final response set, not failed, not interrupted;
  `agent/turn_finalizer.py` 733-738, `exit_reason_failure` has no rule for it).
- Parity coverage narrow: partly fixed. The differential now also drives `hermes chat -Q -q` (answer, tool, two
  tools, unknown tool) besides `-z`; both terminal UIs now call `shared_metrics.slash_command` and
  `.startup_latency` (e2e through `hermes --tui`, default and `HERMES_TERMINAL=0`). Still open: the "Not built
  yet" rows below, a shipped provider's model id in a differential (a stand-in server is on loopback, which both
  builds read as `custom`), the interactive REPL/TUI/RPC/gateway session rows against main.
  Round 2 (after the 09:40 stop): seven more of main's rows have producers, each with an integration test
  on a real `Session` (or the real wire) and the real store, and each checked by the contract differential:
  compression, fallback, tool_approval (and `approval_outcome` on tool rows), tool_recovery,
  tool_unavailable, delegation.run, model_switch (+ the switch_away friction). Row kinds with a producer: 26 -> 33 of
  main's 71 (70 without the legacy model_call row). Still open: the rest of "Not built yet" below.
- Nits: late imports in `tui/__init__.py:main` and `Conversation.open` kept: both modules defer every heavy import
  to keep first-frame time (their module docstrings), and the late-import count did not rise; curses/termios stay
  function-local (absent on Windows). Shared mutable state: gone with the worker. Three consent writers: each
  writes through its own surface's config transaction (REPL `ConfigStore.update`, wizard `Files.apply`, RPC
  `config_files.write`) but all take their keys from `Consent.answer(enabled, send)` and all call
  `consent_answered`. Not taken: census reads `cron/jobs.json`, `state.db` and `hosted_rooms` read-only/immutable
  itself (so the daily census never contends with a live gateway's writer); Azure models read `custom` (less than
  main).

## Deliberate differences, recorded

- `resource.hermes_version` is the installed distribution's version (`importlib.metadata`), one value for every
  surface of an install (so one day is one package). Main sends its `base_version`.
- `hermes.agent.census._install_method` repeats main's `detect_install_method` order because
  `hermes.cli.install.install_method` sits above the agent layer; fold it once that module moves below layer 3.
- Never more than main: every row kind and field is main's; vocabularies are main's (tool names = the built-in
  table minus a2a_* and kanban_schedule, which main does not ship; toolsets = main's static table).
- Less than main, on purpose: catalog plugin platforms read `plugin`; a counter that drifted out of the contract
  is left out rather than re-bucketed; rows of main's metrics this build does not model yet, left in the shared
  store by main, are consumed without being packaged; `hermes.startup.latency` buckets are each binary's own
  (the differential compares surface and count, not the bucket).

- Round 2, less than main or approximate, on purpose: a compaction whose summary failed and left the rows reads
  `failed/other` (main names the summary failure: auth, overload, empty, truncated, network); a stopped
  compaction is not counted (main: `explicit_interrupt` skip). tool_recovery reads a failed call by the result's
  top-level shape (status, `success: false`, an error key, a terminal exit code), without main's special cases
  for a harness refusal of a repeated call and a file mutation that landed. model_switch is counted where a
  conversation's model changes over RPC (`sessions.update`: desktop picker, `/model` in either terminal UI);
  the messaging gateway's `/model` and model_switch_after.count are not built yet.
- The differential leaves out the buckets that time each binary (`latency_bucket`, `duration_bucket`,
  `active_duration_bucket`, `ttft_bucket`): on a loaded host main's tool and turn times crossed bucket edges.

## Proof

- `tests/differential/test_telemetry_vs_main.py`: six user actions via `hermes -z` (answer, tool, two tools, unknown
  tool, rejected request, iteration cap) through main (`b.sh`) and this tree against `tests/e2e/metrics_capture.py`;
  the store aged a day, a trigger run sends; rows summed by (metric, dimensions) equal; every package validates
  against main's v4 schema. Since `7b864d0621` it also drives `hermes chat -Q -q` (answer, tool, two tools, unknown
  tool): 10 passed.
- `tests/property/test_metrics_consent.py`: no package without consent around its whole day (Hypothesis over
  answers, days and rows; found the close-without-flush bug, fixed); send off mid-pass stops the next package and
  closes the window; collection off drops rows at once; a profile that never said yes gets no store; hostile text
  (reply, tool name/args/output, custom endpoint model/URL/key, error) never reaches a package. 5 passed.
- `tests/integration/test_metrics_consent_rpc.py`: the wire methods over `python -m hermes.rpc --stdio`. 2 passed.
- `_refs/checks.sh`: output identical to the base archive's (nothing rose). TypeScript not checked (no node_modules
  in this worktree); the only TS change is the regenerated `packages/wire/src/contract.ts` (`--check` passes).
- Regression selection (tests/integration/test_rpc_*, test_cli_repl*, test_cli_slash*, test_agent_*, tests/property/
  test_rpc*, e2e REPL consent, setup flow): green except test_agent_prompt_surface (6 cases) and two process-leak
  teardown errors (test_agent_delegation, test_agent_session::crash_left_open), all of which fail the same way on the
  base archive.

## Status

- [x] store on main's on-disk schema
- [x] typed event model
- [x] sender worker (owned Background, urllib)
- [x] consent: one reader, every writer reconciles; REPL, `--tui`, setup, RPC
- [x] emitters: turn path, session close, process/install census, slash, setup, startup (cli)
- [x] desktop note in plans/desktop-v1.md "From telemetry"
- [x] differential test vs main
- [x] property tests
- [x] mapping table + no-counterpart list
- [~] the "Not built yet" rows: round 2 built seven (see the event map); the rest stay listed there

## From integration (W0, 2026-12-13 10:45)
Merge point 3677d24bf0 merged cleanly onto the integration head (rw/w0 48c7b3707d, with cli-migrate 128951797d):
checks.sh unchanged from base, `hermes.rpc.typescript --check` ok, just typecheck/lint/fmt-check 0, just tui test
146/0. NOT landed yet, one failure that is yours:
- tests/differential/test_telemetry_vs_main.py: 10 of its cases fail on a loaded host (load average 35-57, what a
  full `shards.py --jobs 6` run produces): every [*-oneshot] and [*-query] case except the ones without a timed
  row. The rows differ only in wall-clock buckets: main `hermes.task_run.duration` duration_bucket "1s_to_5s",
  ours "lt_1s"; `hermes.tool_call.latency` latency_bucket also differs. Log:
  _refs/tmp/w0/land/tel.3q5P/r/shard-0.log. The comparison must not depend on how fast each side ran: compare
  timing buckets as "present and valid" (or pin both sides' clocks), keep every other field exact. Record a new
  merge point when fixed; I land it on top of 48c7b3707d.
- Not yours (seen in the same selection, also on base): test_agent_import_cost (2, as you noted),
  test_services_setup_vs_main (4, the "N/11 tool categories" line depends on installed extras), slash-autoprune
  (main's screen lags under load).

- (integration 11:55) 044f33e706 landed: rewrite/first-principles is at ad33437b2b.

## From core (2026-12-14 20:00 UTC): loop_guard detectors are recorded now
rw/core-v1 967491f91c (in core's MP4 candidate ed49e4d7a8): the tool-loop guard is wired into the turn and its
verdicts are metered as main's `record_guardrail_decision`/`record_guardrail_warnings` (agent.events.LoopGuarded ->
Meter -> m.LoopGuard, once per turn per (signal, detector)); the loop guard differential compares the marks with
main's on 400 generated sequences; tests/integration/test_metrics_session_rows.py has a row test. Strike
"loop_guard (other detectors)" from "Not built yet". cache_break.count stays yours (core has no divergence check).

## From proofs (2026-12-19 13:30 UTC): test_telemetry_vs_main is flaky on a loaded host
Two runs at rw/proofs (71d3552c0b frozen, 7daa3ad918): one case failed each time, a different one ([cap-oneshot] in
a coverage run, [answer-oneshot] alone at load ~50), and the file passed on the third run. The differing rows are a
whole session summary present on our side and absent on main's (every `hermes.tool_enabled_unused.count` row 1 vs 0)
plus `hermes.model_friction.count {signal: quick_abandon}` 1 vs 0. quick_abandon is time-based in main
(`ModelState.quick_abandon_route`: session end within QUICK_ABANDON_NS of a failed turn), and main's summary rows
come from its session close; under load either can fall on the other side of the run's end. Consider comparing the
session summary only when main emitted one, and quick_abandon with the elapsed time pinned or measured. Log:
_refs/tmp/proofs/runs-mp4/cov-store-0/junit.xml.
