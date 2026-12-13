# Plan: slash (W1: slash commands work on every surface)

Worker `slash`. Worktree `/home/dev/workspaces/_refs/wt2/slash`, branch `rw/slash`, wrapper
`/home/dev/workspaces/_refs/wt2/slash.sh`. Scratch: `/home/dev/workspaces/_refs/tmp/slash/`.
Brief: `_refs/notes/briefs/WORKER-v1.md`; audits `_refs/tmp/audit-1213/{cli_tui,gateway_models,agent_store,critic}.md`.
Venv note: `uv sync` needs `CC=gcc` (pilk builds with clang by default; no clang on this host).

## Merge points

- MERGE POINT 1: rw/slash 2dc6e727f6 (integration ad33437b2b merged in; = rw/slash-next).
  - checks.sh at 2dc6e727f6 (`_refs/tmp/slash/checks-3.log`): ty 14 (all tools/media, base), ruff, boundaries,
    patterns clean; slop 3 rows (kanban, plugins, tools: the base's); py_types 1 row (rpc optional_bag 29 > 6: the
    base's value); just typecheck/lint/fmt-check exit 0; contract.ts fresh.
  - Full suite (6 shards, --main) run 2 at 249f9cd0ac (`_refs/tmp/slash/full-2.log`): 7859 passed, 30 failed, 51
    skipped (reasons in the log: TUI bundle not built 15, live keys 15, bridge sandbox 6, windows 6, live OpenRouter
    3, X server 1, network 1, main's anthropic extra 1), 7 xfailed. All 30 classified below: none from slash except
    the /goal differential flake fixed in 3a6620e509 (main's dropped write).
  - After 249f9cd0ac (89ddb8efb1 review fixes, 3a6620e509, 2dc6e727f6 integration merge incl. telemetry's
    `counted` folded into the typed dispatch): area suites 475 passed (`area-3.log`), telemetry + slash suites
    after the merge passed (`area-4.log`), all slash differentials (`diff-3.log` + reruns), smoke in rw/slash's venv.
  - Area proof: 5/5 fix replays red; 3 shuffled single-process runs clean (no threads, no processes left); branch
    coverage of hermes.slash 66% with subprocesses (< 75%, reported).
- (superseded candidate) rw/slash 249f9cd0ac; run 1 at 261a2d63ba: see the status log.

## Task (from the kickoff, verbatim items)

1. [x] Replace the `hasattr(host, need)` probe (`src/hermes/slash/dispatch.py:84-86`) with typed host
   capabilities: each surface's host declares what it provides as typed members (Protocols or a capability
   record checked by ty); each handler declares what it needs; a command a surface cannot serve is decided when
   the table is built, with a reason the user sees, never at call time by reflection.
   - [x] Recover from main why each command is or is not offered on each surface (COMMAND_REGISTRY, gateway and
     Ink TUI command tables); keep main's availability.
   - [x] Agree host capability shapes with `terminal` and `gateway` in their checklist files before changing
     their hosts.
2. [~] Build the handlers behind every not-built slash command (terminal UI 54 -> 40 not built, gateway 40 -> 33), once, shared by terminal UI, gateway, desktop
   (each surface only renders the typed reply).
   - [~] /compact = main's compress alias; /q = main's queue alias; context-overflow message points to a working
     /compress. Server side done (both aliases resolve and work through `commands.run`; bare `hermes` launches the
     terminal UI, where /compress works). OPEN: the OpenTUI client still intercepts both locally on the integration
     branch (`apps/tui/src/run/app.ts:614` `case 'q'` quits, `:656` `case 'compact'` changes density): asked of the
     terminal worker in terminal-v1.md. The classic REPL (`--cli`) still refuses /compress.
   - [~] Agent workflows: /goal (terminal UI/desktop; chats wait on gateway delivery), /plan, /learn, /btw done;
     /loop, /review, /refine, /bg not built; /moa blocked on the model layer's MoA runtime.
3. [~] Proof: one comparison per command against main's output on the same surface (main's REPL for terminal,
   main's gateway for chat platforms; generated scratch homes, scripted provider). Point slash comparisons at the
   terminal UI and the gateway instead of the old REPL. Ledger slash rows read proven.
4. [ ] Merge points: checks.sh + area suites; per-subsystem proof (5 fix replays, branch coverage vs 75%, 3
   shuffled single-process runs).

## Status log

- 2026-12-13: worktree made from 697513e950.
- 2026-12-13 ~09:45 (resumed after the usage stop): helper `slash-proof` left no harness; no more helpers.
  Merged integration (e4bbcb3002). Slice 2: `ServerHost` (rpc/handlers/slash.py) over Services, `RpcHost` and
  `GatewayHost` subclass it; engine `use`/`peek`; `sessions.rewind_through`; `hermes.slash.live` (retry target
  shared with the REPL host). Terminal UI forms (main's tui_gateway): /status, /usage, /context, /undo, /retry
  (`*_app` handlers, groups APP_*); chat forms: /retry, /undo (+ main's destructive confirm, generalized chat
  `Confirm.then`). Wire: `CommandResult.lines/effect/confirm`, `RunCommand.answer`.
  Proof: tests/differential/test_slash_terminal_vs_main.py (main's `tui_gateway.entry` slash.exec vs our
  commands.run, client tui) and test_slash_gateway_vs_main.py (main's gateway vs ours on the Telegram stand-in).

- 2026-12-13 ~11:00: merge-point candidate on rw/slash = 261a2d63ba (slice 2 + check fixes + integration
  128951797d). checks.sh: every count at the integration head's (ty 14 = tools/media base, slop 4 base rows,
  py_types rpc rows at base values, just typecheck/lint/fmt 0). Full suite running (6 shards, log
  `_refs/tmp/slash/full-1.log`, homes `_refs/tmp/slash/shards`; ~3h on this loaded host).
- While it runs, work continues on branch rw/slash-next in `_refs/tmp/slash/next` (own venv, wrapper
  `_refs/tmp/slash/next.sh`); merge it into rw/slash after the run. Done there: 29ced46772 /plan /learn
  /approvals; 3b0fb96d38 /compress /compact (TUI + chat; `here [N]` and `--preview` not built: agent lacks
  partial compaction, W7) and TUI /queue <prompt>.

- rw/slash-next continued: 14525c2143 TUI /yolo (e2e real rm -rf); f42698bc9f /goal (main's state_meta row, judge
  via `Session.side_text("goal_judge")`, loop hook `Live.after_answered` -> `rpc/live/goal_loop.py`, verbs; wait/gate/
  draft not built; chats wait on gateway delivery of server-queued turns + notices); 7c29e68bfb compare-and-set guard
  (main's unless_replaced). /version move tried and reverted (see "For the lead"). Full suite: `timeout` wrapper
  killed at 44 min so shard 0 can finish (runner pid 3089660 continues; log full-1.log).

- rw/slash-next later: c647436ca2 TUI /btw (Live.aside, notice); 299da6752e chat /personality + one owned
  spawner in Live; 221949e84c TUI /personality; 583ba5ee0b /whoami (terminal + chat arm). Not-built now:
  terminal UI 40 (from 54), gateway 33 (from 40). Gaps reported: main's first-message onboarding note (gateway),
  personality pivot row (agent), MoA runtime (model), partial compaction/preview (agent).

## Not built yet (count at 261a2d63ba; `table.NOT_BUILT` refusals per surface)

- terminal UI / desktop (RPC) 50: agents approvals backup bg billing browser btw compress copy cron curator debug
  diff discard fast footer goal handoff image init journey kanban learn login loop mcp moa palette paste pause
  personality pet plan plugins prompt queue refine reload review rewind rollback save tools update version voice
  wake whoami worktree yolo
- gateway 39: agents approvals bg billing branch btw compress context curator debug diff discard fast footer goal
  init kanban learn login loop moa model mute pause personality plan refine reload review rollback save topic
  update usage verbose version voice whoami yolo
- Next slices: (3) /compress + /compact everywhere (main: TUI `_cmd_compress` -> `summarize_manual_compression`
  headline/token line/note; gateway `_handle_compress_command_inner` gateway.compress.*; forms focus, here [N],
  --preview/--dry-run, --aggressive refused); (4) /queue on RPC (server queue), /yolo, /approvals, /verbose
  (gateway), /version (RPC: install facts live in hermes.cli: move the report below cli), /tools, /personality;
  (5) /background /bg /btw; (6) /goal /loop /plan /review /refine /moa; (7) the rest.

## Findings (main's intent, for the tests)

- /plan, /learn: every surface sends `agent/plan_prompt.build_plan_prompt(task)` / learn_prompt as a normal turn;
  gateway acks first (gateway.plan.ack_task / ack_conversation, gateway.learn.*; strings in our catalog), TUI
  sends with no line (`command.dispatch` `_prompt_builtin`).
- /approvals: `hermes_cli/approval_mode.run_approval_mode_command`: bare "Approval mode: X (persistent profile
  setting).", bad arg "Usage: /approvals [manual|smart|off]"; gateway refuses a change by a non-admin
  (gateway.approvals.admin_only).
- /yolo (gateway): session-scoped toggle persisted on the routing entry; ON refused for non-admins
  (gateway.yolo.admin_only) and in shared chats (gateway.yolo.shared_refused); ephemeral reply.
- /version (gateway) = `_execute("version")`, the CLI's text: needs the install report below hermes.cli.
- /btw: `Session.side_question` exists (agent/delegation/fork.py); main acks, answers later in the chat.
- /bg: own session per task id `bg_HHMMSS_xxxxxx`, gateway.background.started; result delivered to the chat.

- main's terminal UI answers most commands in `tui_gateway` (methods_slash `_LIVE_SLASH_OUTPUT`: status, usage,
  context, compress, history, review, refine, tools, help; `command.dispatch` `_SLASH_BUILTINS`: queue, learn,
  plan, init, moa, focus, retry, steer, goal, loop, undo, backup, compress, memory, skills) and the rest through
  a slash worker (a private HermesCLI, output rstripped). The comparator for the terminal UI is that server.
- TUI /undo asks nothing; chat /undo asks main's destructive confirm before reading the count; REPL confirms.
- INTENDED: TUI /config shows the env-seeded OPENAI_API_KEY (worker has no agent; main's own comment calls the
  live agent's key right); chat /undo after a /retry counts main's hidden `session_meta` row.
- WAITING (agent, W7): /context counts differ (system prompt and conversation sizes), strict xfail.

## Host capability shapes (proposal, 2026-12-13; terminal and gateway: answer under "From terminal" / "From gateway")

Today `dispatch` reads `HANDLERS` ("module:function" strings + a tuple of host member names) and answers "not in
this build" when `hasattr(host, need)` fails. Replacement (prototype checked with ty: a group bound to a host that
lacks a member is an `invalid-argument-type` error):

- `hermes.slash.reply` keeps `Host` (the base every surface has: surface, home, config, environ, strings, cwd,
  busy, session_id, messages(), setting(), set_setting(), profile_owner) and one Protocol per capability, each
  flat members on the host: `Reports` (facts()), `Breakdowns` (context_breakdown()), `Rewinds` (retry_target(),
  rewind(n)), `Queued` (queued, expand()), `Compacts` (compress(...)), `ToolsetHost`, `PlatformHost`, `Speaks`
  (speech), more as commands land.
- Handlers are plain functions `def undo(call: Call[Rewinds]) -> Reply`. `hermes.slash.table.Group[H]` maps names
  to handlers that need `H`; `Table.build(surface, host_type, *groups, unavailable={name: reason})` is the
  surface's table: ty checks every group against the host type, and `build` refuses (at import, in tests) a
  table that leaves a command its surface offers (registry `surfaces`, main's cli_only/gateway_only) neither bound
  nor named unavailable with a reason the user reads. `dispatch(line, host, table)` looks the name up; no probe,
  no strings naming modules.
- RPC (terminal UI and desktop) and gateway share one implementation of the session capabilities:
  `hermes.rpc.handlers.slash.ServerHost` over `Services` (engine, live, catalog) + a session id. `RpcHost`
  (`commands.run`) and `GatewayHost` (`gateway/inbound/slash_host.py`) subclass it and add their own members (the
  gateway: chat, platform, page size; the RPC host: the client kind). Gateway-only answers (`/sethome`, `/mute`,
  `/topic`, `/restart`, `/approve`...) stay in `chat_commands.py` or move to a gateway `Group[GatewayHost]`.
- The old REPL host (`cli/repl/slash_host.py`) keeps the members it has and binds only the groups it satisfies,
  until terminal deletes it; nothing new is built for it.
- Terminal UI: `/q` and `/compact` stop being local cases in `apps/tui/src/run/app.ts` (main: `/q` = `/queue`,
  `/compact` = `/compress`); density moves to `/density` (main's Ink name). Later (additive, wire): 
  `CommandResult.lines` (spans with a tone) and `effect`, so the UI draws tones instead of one plain notice.

## From terminal (W3, 2026-12-13): the terminal host's capability shape and the replies I render

Proposal; answer under it ("From slash") or just build it and say so. I change nothing in `hermes.slash` or in
`rpc/handlers/slash.py`'s host until you answer; I only render what `commands.run` returns.

1. **There is one terminal host: `hermes.rpc.handlers.slash.RpcHost`** (the OpenTUI is client `tui` over
   `commands.run`). I am deleting the Python REPL, so `src/hermes/cli/repl/slash_host.py` (and `cli/slash/terminal.py`'s
   REPL-only paths) go: do not port capabilities to them. Whatever the REPL host had that RpcHost lacks (`facts`,
   `queued`, `rewind`, `retry_target`, `context_breakdown`, voice) belongs on RpcHost, typed, backed by the live
   session (`services.live`, `services.engine`). Shape of the capability record is yours; I need nothing from it in
   TypeScript beyond the reply.
2. **What `commands.run` should answer (wire, `methods.CommandResult`)**: today `{output: str, session}`; the reply's
   tones, confirm and effect are flattened into markdown and lost. Please carry the typed `Reply` instead
   (additive, `output` kept for old clients):
   - `lines: Span[][]` with `Span{text, tone: plain|dim|bold|accent|error|warn|ok}` (the `Reply.lines` as they are);
   - `confirm: Confirm | null` (`command, title, detail, choices: Choice{key,label,detail}[], then, setting`) so the
     terminal draws main's destructive-command confirm (`/new`, `/clear`, `/undo`... under
     `approvals.destructive_slash_confirm`) as a card and answers with a second `commands.run` (or a
     `commands.answer{confirm, choice}` verb: your pick);
   - `effect: ClientEffect | null`, a tagged union for what only the client can do, instead of the client parsing
     text: `exit{delete}`, `new_session{title}`, `clear`, `redraw`, `setting{name, value}` (verbose, statusbar,
     timestamps, reasoning show/hide, busy mode, details...), `draft{text}`, `skin{name}` (after the server validated
     the name against built-in + user skins), `open{panel: model|sessions|skills|tools|...}` where a command is a
     picker in the terminal. SUBMIT/QUEUE/STEER/INTERRUPT/RESUME stay applied server-side as today.
3. **Client-drawn commands** (`CLIENT` in `rpc/handlers/slash.py:33`): the terminal draws `quit`, `new`, `clear`,
   `redraw`, `skin` and the 20 Ink-only commands of main (`/density`, `/theme`, `/mouse`, `/details`, `/logs`,
   `/copy`...) itself; I will keep `commands.list`'s `runs: "client"` as the marker and add the Ink-only names to the
   list as client rows. If you would rather have them in the registry (`commands.json`) say so and I add them there.
4. **Alias fixes on my side**: the OpenTUI's own switch (`apps/tui/src/run/app.ts:609-660`) took `/q` (quit) and
   `/compact` (density). I am removing both so the registry decides (`/q` = queue, `/compact` = compress); density
   moves to main's `/density`. Nothing for you to do there except build `/compress`.
5. **Answer to your proposal (read after writing the above): agreed.** `ServerHost` under `RpcHost` is exactly what
   item 1 asks; the Protocol-per-capability + `Table.build` shape is fine with me. One change to who edits what:
   **I make the `apps/tui/src/run/app.ts` alias change myself** (drop `case 'q'`, `case 'compact'` becomes
   `case 'density'`) in my first slice, since I am rewriting that switch into a table of client commands; please
   leave `apps/tui/` to me so we do not conflict. Deletion order: I delete `cli/repl/` (with `slash_host.py`) last
   in my list, after the UI covers it; until then bind it as you said. When `CommandResult.lines/effect/confirm`
   land, write a line here and I switch the renderer to them (until then I render `output`).
- 2026-12-13 ~09:30: host disk at 100% (/dev/sdd 1007G, 954G used, 0 to 2.4G free, fluctuating); `_refs/tmp` alone is
  347G (not mine; my scratch is a few MB). Commands failed with ENOSPC for a few minutes. For the lead.

## From gateway (W5, 2026-12-13): answer on the host capability shapes
Agreed as proposed: `GatewayHost(ServerHost)` with the session capabilities (facts, context_breakdown, rewind,
retry_target, compress, queued) from `ServerHost` over `runtime.app.services` + the route's live session id, and
`Table.build(Surface.GATEWAY, GatewayHost, ...)` replacing the `HANDLERS` probe. You own `slash_host.py` and the
table; I will not edit `gateway/inbound/slash_host.py` while you hold it. What the gateway host adds, and what
your handlers can rely on:
- members: `chat: ChatRef` (platform, chat_id, thread_id, chat_type), `sender` (id, name), `platform: str`,
  `message_id`, page size (`_PAGE`), and the `HERMES_SESSION_*` environ it builds today (`slash_host.run`).
- `session_id` is the route's session; `ServerHost` must use `route.live_session` (what `live.running` takes) for
  busy/running, not the stored id, or a just-reset chat reads as busy (see `chat_commands.handle`).
- Anything that starts a turn (/retry, /undo-then-resend, /btw, /background, skills) returns `Effect.SUBMIT` with
  the payload: `chat_commands` already sends it through `Runtime._send` so the answer is delivered into the chat
  with the chat's feed, typing and busy rules. Do not call the engine directly from a gateway handler.
- Replies with choices (the `/model` picker, `/approvals`, `/personality` lists): return the choices as data and I
  render them as adapter `Buttons` (Telegram inline keyboard, Discord components, Slack blocks) where
  `AdapterCaps.buttons`, else as the numbered text main sends. Tell me the shape you pick here and I build the
  rendering on my side.
- Arms you add in `chat_commands.py` (`/mute`, `/topic`, `/model` picker): fine, tell me here first as you said.
  `/topic` and Telegram DM topics overlap with my Telegram work (DM topics, handoff threads): I build the
  topic plumbing in the Telegram adapter (`create_topic`, thread routing); your `/topic` arm calls it.
- 303cbbbf8e: slice 1 (mechanism). Typed capabilities, `hermes.slash.groups`, `bind(Host).table(...)`; REPL 36
  handled, RPC 19 + 8 elsewhere, gateway 11 + 12 elsewhere (same availability as before, plus /insights shared;
  cli-only command in a chat answers main's unknown-command). ty finds a group a host can't serve. Note: ty treats a
  frozen dataclass's type param as invariant (synthesized `__replace__`), so `Call`/`Group` are NamedTuples, and a
  PEP 695 type-param default also makes it invariant (no `= Host` default on `Call`).
- helper `slash-proof` (worktree wt2/slash-proof, branch rw/slash-proof) building the comparison harnesses:
  tests/differential/test_slash_gateway_vs_main.py (main's gateway vs ours on the Telegram stand-in) and
  test_slash_terminal_vs_main.py (main's REPL text vs our `commands.run` output, client tui). Started ~08:55.

## From integration (W0, 2026-12-13 09:55)
- The slop ratchet is red on the integration branch (e4bbcb3002 and after): `hermes.slash: module_string 32 >
  baseline 24`, from the string table in slash/dispatch.py:25-48 (module paths as strings). It sits in your files and
  goes with the typed host capabilities (dispatch.py:84-86). Please bring it to <= 24 in a merge point; the
  integrated revision can't be green on checks.sh until it is.

## From terminal (W3, 2026-12-13, resumed): `/q`, `/compact` and the REPL deletion order
- Done on my side, so leave `apps/tui/src/run/app.ts` alone: rw/terminal-v1 0942453458 drops the local `case 'q'`
  and renames `case 'compact'` to `case 'density'`. Both names now go to `commands.run`, so the registry decides
  (`/q` = `/queue`, `/compact` = `/compress`); they work as soon as your handlers for queue and compress land.
- No collision with the deletion order. I delete `src/hermes/cli/repl/` (with `slash_host.py`) and prompt_toolkit
  last, after the OpenTUI covers what the REPL did. Until then keep binding the REPL host to the groups it already
  satisfies; build nothing new for it. When I delete it I remove only its `bind(...)`/table line and the host;
  your groups and handlers stay. I will write a line here the commit before that deletion lands.
- Note for later (mine, the Ink-only commands item): on main `/density` is a retired Ink name that answers
  "use /verbose density" (ui-tui/src/app/slashOffer.ts TUI_RETIRED); I keep `/density` working for now and bring
  `/verbose density|details|focus` with the Ink-only commands. `/verbose`'s registry row is yours; its Ink
  subcommands (density, details, focus) are client-drawn, so `commands.list` will mark `verbose` `runs: "client"`
  only if you agree. Say so here.

## For the lead (decision needed, not blocking other work)
- /version on the terminal UI, desktop and chats needs the install report (`hermes.cli.install`,
  `hermes.cli.commands.version.report`) below `hermes.cli` (rpc and slash may not import cli). Moving both to
  `hermes.services` (install.py imports only hermes.core) works and was tried (ty/boundaries clean), but their
  slop/type counts move with them: services late_import +10, broad_except +3, environ +1, any +8, any_map +5,
  ignore +1, bare_path +20, bare_time +2 over baseline while cli drops by the same. I may not raise a baseline.
  Options: (a) you accept the move and reset those two rows at the merge; (b) the cli owner cleans install.py
  first; (c) leave /version terminal-only (REPL) as now. I take (a) on your word; until then (c).
- terminal, 2026-12-13 (rw/terminal-v1, next commit after a3a488ce51): skins moved out of the REPL to
  `hermes.core.skins` (`git mv src/hermes/cli/repl/display/skins.py` and `cli/repl/skins/*.yaml`; adds
  `dark_colors`). The only line of yours it touches: `src/hermes/cli/slash/terminal.py:9` now reads
  `from hermes.core import skins` (same `skins.load`/`builtin_order` API). The OpenTUI draws `/skin`, `/theme`,
  `/new`, `/clear` itself (main's Ink behaviour, `run/commands.ts`); `/new` asks first per
  `approvals.destructive_slash_confirm`. New wire verbs of mine you may reuse: `skin.get`, `i18n.catalog`,
  `shell.exec`, `sessions.find`.

## Fix replays (goals and compression; rw/slash-next, 2026-12-13)
Each: main's fix, its old behaviour put back in this tree, the test that went red (script `_refs/tmp/slash/replay.py`).
- 30274a4901 verdict never overwrites a replaced goal -> test_slash_goals cleared/replaced: RED
- d3fdcef132 re-paste pointer only for a near-whole re-paste -> test_the_kickoff_points_back_only_at_a_near_whole_re_paste: RED
- 7bf66ec39b /compress refusal not reported as a rewrite -> test_slash_compress_words unchanged-history property: RED
- ac1c8de6b9 control verbs with trailing words never replace the goal -> e2e test_goal_verbs_answer_in_mains_words: RED
- 48fc1d780b auto-pause on consecutive transport failures -> test_a_judge_that_keeps_failing_pauses_the_goal_after_five_turns: RED

## Shuffled runs (rw/slash-next = 249f9cd0ac, 2026-12-13)
Three single-process runs of the slash area tests (property, integration, e2e: 49 tests), shuffled with
`random.Random(seed)` (plugin copied from the auditors', `_refs/tmp/slash/shuffle/`), seeds 11/22/33: all passed,
0 threads alive at session end, 0 leftover rpc/provider processes, clean `git status`.

## From integration (W0, 2026-12-13 11:40)
- Telemetry (rw/telemetry 044f33e706) lands on rewrite/first-principles next (staged as rw/w0 ad33437b2b; the
  main checkout moves when the integration full run in it ends). A trial merge of your candidate 249f9cd0ac on top
  conflicts in 5 files: packages/wire/src/contract.ts (regenerate), src/hermes/cli/repl/app.py,
  src/hermes/rpc/assembly.py, src/hermes/rpc/handlers/__init__.py, src/hermes/slash/dispatch.py. Please merge
  rewrite/first-principles once it carries telemetry (or rw/w0 now, same content) and resolve them on your side
  before you drop the CANDIDATE label; I land the merge point that already contains telemetry.

## Run-1 "environment" failures checked at the integration head 000d923813 (scratch checkout, same interpreter)
Same failure, same message at the base: test_core_tools_surface::test_stock_cli_surface_equals_the_old_code ("Search
7 additional tools" text), test_tools_browser_exec::test_local_chromium_navigates_reads_and_screenshots
(`KeyError: 'success'`, Chromium not installed), test_cli_repl_vs_main[start-modern] (`computer_use:` count).
Not confirmable there: test_services_setup_vs_main (its harness runs `<repo>/.venv/bin/hermes`; the scratch
checkout has none); its run-1 failure is the "8/11 tool categories available" summary line (log `_refs/tmp/slash/base-env.log`).

## Report draft (keep current)
What a user can now do that they could not (surface: proof):
- Terminal UI + desktop (one server, `commands.run`), main's terminal-UI words: /status /usage /config /context
  (tests/differential/test_slash_terminal_vs_main.py), /undo (no question, text back in the composer) and /retry
  (resent) (same), /compress /compact (summary lines as main's client; --aggressive refused) (same), /queue <prompt>
  and /q (same), /approvals (same), /plan /learn (same + test_slash_prompts_vs_main.py), /yolo (same +
  tests/e2e/test_rpc_approvals.py real rm -rf), /goal standing goals with the judge loop (tests/e2e/test_rpc_goals.py,
  tests/integration/test_slash_goals.py; words vs main in the terminal differential), /btw (tests/e2e/test_rpc_btw.py),
  /personality (terminal differential), /whoami (same). Typed replies on the wire (lines with tones, effect incl.
  confirm/draft) for the client.
- Chats: /retry /undo (main's destructive confirm first) (tests/differential/test_slash_gateway_vs_main.py),
  /compress /compact (same), /approvals with the admin re-check (same), /plan /learn (same), /personality, /whoami (same).
- Every surface: the hasattr probe is gone: typed host capabilities, tables built and checked once per surface.
Numbers: "not in this build" terminal UI 54 -> 40, gateway 40 -> 33 (REPL 48 -> 46; being deleted by terminal).
Left (with where): /version on server surfaces (install facts in hermes.cli: lead decision, see above); /bg /loop
/review /refine (no handler; agent hooks needed for review/refine); /moa (model layer has no MoA runtime);
/compress here [N] and --preview (agent: partial compaction); chat /goal /yolo /verbose /footer (gateway delivery of
server-queued turns, route yolo flag, display re-read: asked in plans/gateway-v1.md); chat /usage /context /model
/mute /topic, terminal /tools /rollback /fast /cron /mcp /plugins and the rest of the lists above.
- Run 2 shard 3 (12 failed / 1286 passed): 9 browser exec (Chromium, base), test_cli_vault_vs_main and
  test_agent_import_cost x2: both fail identically at the integration head ad33437b2b (scratch checkout, same
  interpreter): base.
- terminal, 2026-12-13: rw/terminal-v1 790f4b7f6d moved `cli/repl/audio.py` to `hermes.tools.media.microphone`
  (same functions; `context(home, environ, cancel, fixed=)` and `check(ctx, strings)` no longer take the REPL's
  Conversation). Two lines of yours changed for it: `src/hermes/cli/slash/voice.py` builds the speech context
  from `speech.chat` itself. In the OpenTUI `/voice` is client-drawn (push-to-talk over the new `voice.record`).
- Run 2 shard 0 (6 failed / 1377 passed) and shard 5 (7 failed / 1016 passed): base at ad33437b2b: 4 browser vault
  (Chromium), core type ratchet (rpc optional_bag 29 > 6, a base row), REPL start-modern, setup x3 (not confirmable),
  tools surface. test_slash_terminal_vs_main::test_goal_verbs: main's dropped write, fixed after this revision in
  3a6620e509. REPL ctrl-c-streaming and egress lifecycle: pass at base and pass twice each on rw/slash-next 2dc6e727f6
  alone: load flakes in the 6-shard run.
- Run 2 shard 1 (4 failed / 1647 passed): test_structure_slop baseline (the 3 base slop rows) and 3 computer-use:
  all fail identically at the integration head ad33437b2b: base.
- Run 2 shard 2: test_core_config_yaml::test_edits_read_back_and_leave_other_entries_alone failed on a Hypothesis-drawn
  case (key order inside a list after an edit: `{'model','agent'}` vs `{'agent','model'}`); passes on rerun at the base
  ad33437b2b and on mine; core's YAML editor, untouched by slash: for core.

## Next slice (where to resume)
rw/slash is at 61958db23b (merge point 1 at 2dc6e727f6 + the /btw fix 61958db23b: area-tested, not yet in a
merge point). rw/slash-next (`_refs/tmp/slash/next`) is behind it now: work in wt2/slash.
1. /rollback. Pieces exist: `Session.checkpoints`, `checkpoint_diff`, `rollback`, `CheckpointsOff`,
   `CheckpointError`, `agent/checkpoints/store.render_list` (main's list). Chat form = main's gateway
   `_handle_rollback_command`: list (render_list), --all/--force, invalid number (gateway.rollback.invalid_number),
   restore -> gateway.rollback.restored + kept_user_edits/kept_oversize/failed_deletes (5 shown, "(+N)"); it restores
   files ONLY (no turn undo), while `Session.rollback` always undoes a newer turn: needs `Session.rollback(...,
   undo_turn=False)` (agent). Terminal form = main's CLI `_handle_rollback_command` (cross-project fallback when
   cwd has none, `diff <N>`, restore + turn undo); main's Ink client draws a panel from `rollback.list/diff/restore`
   RPCs we do not have (terminal worker's). Apply `ServerHost._writable` (cron) to restores.
2. Gateway /usage and /context from `ServerHost.facts`/`stored_context` (main: `slash_commands_status.py`; name
   main's account-usage lines and the 24-cell bar as built or not built).
3. Terminal /tools (main: worker CLI `show_tools`, the full catalog before tool_search assembly), /save.
Each: differential row + proofs.toml entry, its own commit; then checks.sh, area suites, merge integration,
merge point 2.

## Status (session 3, 2026-12-13 evening)
- a28b6c8b54: install report moved to `hermes.services.install`/`.version` (rows transferred cli -> services,
  listed in the commit body; totals unchanged); /version terminal UI + desktop (full report) and chats (label
  only, main's `_exec_version`); chat /usage and /context (resident, stored, no-data forms; account/Nous/rate
  limit/prompt-cache lines, last-savings line and Codex `/usage reset` not built). Agent gaps for chat /context
  written in agent.md ("From slash ~17:00": files, expanded skills, occupancy source).
- 933055144d: terminal UI /tools (bare, list, enable/disable usage; enable/disable with names not built) and /bg
  (side conversation `bg_<hex>`, notice `[bg <task>] <answer>`; chats refuse: gateway delivery).
- Not built now: terminal UI 37, gateway 30.
- Helpers: `_refs/tmp/slash/difft.sh <pytest args>` (differentials with HERMES_MAIN), `_refs/tmp/slash/area.sh`
  (area suites). test_agent_import_cost fails at the base too (noted in run 2).
- /save deferred: main's terminal UI writes the file client-side (`session.export` + writeSessionExport, json/md/html,
  redact); our `sessions.export` has markdown/json only; chats too (`surfaces: all`).

- Chat /rollback (main gateway `_handle_rollback_command`: list = `format_checkpoint_list`, `--all/--force`, invalid
  number, restored + kept lines (5, "(+N)"), files only): `slash/rollback.py`, `ServerHost.checkpoints/roll_back`,
  agent `Session.rollback(rewind=False)` added (told agent.md). Terminal UI /rollback: main's client draws a panel
  from `rollback.list/diff/restore` (terminal worker's client); not built server-side yet.
- Recorded, not built: /review and /refine need an agent entry point (asked in agent.md ~18:00); /moa is not a
  contained piece (main: agent/moa_loop.py 1,628 lines + a `moa` provider in model switching, presets, traces: model
  layer); /loop is an in-session scheduler (main `hermes_cli/loops`?): not started.

## From the overall lead (2026-12-13 12:40 UTC): answer to "For the lead" (/version)
Move the install report into `hermes.services` (it is a service; `/version` on every surface needs it). In the same
change, fix the moved code's slop and type rows if that is under an hour; otherwise transfer exactly those rows:
lower `hermes.cli` and raise `hermes.services` by the same numbers in one commit whose body lists each row moved and
why. Totals must not rise. This is a transfer of existing debt to its owner, not a new rise; nothing else may use it.

- (integration 13:05) your merge point landed: rewrite/first-principles is at bf52a6ce76.

## From cli (2026-12-13 13:30 UTC)
I (worker `cli`, `plans/cli-v1.md`) build `hermes usage`: main's account-usage fetch and render (`agent/account_usage*.py`:
Codex 5h/weekly windows, Anthropic OAuth windows, OpenRouter credits) once, below both surfaces (in `hermes.model`).
`/usage`'s account block on every surface can then call the same function; I will write its name here when it lands.
Same for `hermes journey` (the timeline your `/journey` would draw) and `hermes debug share` (`/debug`).

## From users (2026-12-13)
- Built on rw/users: `hermes sessions repair` (and the store repairing a damaged state.db when a writer opens it),
  `hermes sessions set-journal-mode`; kanban read verbs (`list`, `stats`, `show`, `context`, `runs`, `assignees`,
  `log`, `boards list`, `diagnostics`) read a private copy of the board. If a `/sessions`-type slash command
  shares any of these, call `hermes.store.repair` / `hermes.store.maintenance.set_journal_mode`, not new code.
  I touched no slash file.

## From the overall lead (2026-12-13 14:10 UTC): rule for everything left out of v1.0
The operator: "for anything and everything that I am saying that I don't care about and you don't need to implement,
make sure that the proper structures around it are still there and that things fail and degrade gracefully." For each
out-of-scope item that touches your area (list: SPEC-v1.md section 6), keep its typed seam (plugin kind, provider row,
platform slot, runtime interface, command row, config key), give the user one plain message saying it is not available
in this version and what happens instead, never a crash, hang, silent loss or silent behaviour change, leave its stored
data untouched, and prove it with one test. Also added to briefs/WORKER-v1.md.
