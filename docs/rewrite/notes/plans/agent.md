# Plan: agent (`hermes.agent`)

**ROUND 5 (2026-12-11), where it stands.** Details under "Round 5: design" and the merge points below.
- Done: the debts (fa22a22151); every row typed and compaction on typed rows; the memory-provider comparison green
  (8ed94a88ed, 11 of 11); `main` resumes a session this build wrote (cause and fix: REASONS row "a chat at this
  terminal ... its sessions row", helper `rw/agent-compat` merged 652335f348, test `test_agent_main_resumes_ours.py`);
  resume keeps the session's model (`setup.resumed`; test red without it); a long resumed session is measured by
  `main`'s usage anchor and compacted before its first request (`usage_anchor.py`; test red without it);
  `Session.switch(route)` (`/model`); `ContextBreakdown.context_files` (equal to `main`'s list over 80 trees); the
  process completion notice worded from the `Process` value (`process_words.py`); `codec.message_json` and
  `RowStored.message` for every role (the agent side of the wire).
- Not done: `skills.auto_load` (needs the skill-block renderer `main`'s `/skill`, `-s` and auto-load share,
  `agent/skill_commands._build_skill_message`: not in this build; whoever builds `/skill` should expose it, then
  the prompt section is small); a cron job's session refusing a typed message (decision below); the process notice
  carrying the value on the stored row; the tools/product answers to the unions; the lazy package roots.
- S6, decided (not built): `main` resumes a cron job's session and refuses the turn ("⚠️ This chat belongs to a
  scheduled job and only runs that job, so your message was not run. Start a new chat to send it.", exit 1, no
  request). Building it needs a typed refusal every host shows (`EndReason.REFUSED` with `TurnResult.notice`, or an
  exception the CLI, gateway and rpc catch): a new `EndReason` value changes the rpc wire's `TurnOutcome` mapping, so
  it waits for the product lead (who owns the wire this round) to add the outcome.

**MERGE POINT (round 5): `rw/agent` ca4568dd80** (contains main 3cf8272b95 and `rw/agent-compat` 762f6161c1). Every row
typed and compaction on typed rows; `main` resumes this build's sessions; resume keeps the model; a long resumed
session measured by `main`'s usage anchor; `Session.switch`; `ContextBreakdown.context_files`; the process notice from
the `Process` value; `codec.message_json`. Judges at ca4568dd80 (`_refs/tmp/agent2/r5/judge-ca4568dd80/`): turns MATCH
40 of 40; package tests (property, integration, the one-shot e2e) 0 failed, 174 passed, 6 skipped (live, opt-in);
agent differentials with `main` named (`test_agent_*_vs_main.py`, the new `test_agent_main_resumes_ours.py`, `test_model_recovery_vs_main.py`): 0 failed, 136 passed, 1 skipped, 4 xfailed (`r5/diff-ca4568dd80/`); ty, ruff, boundaries, patterns,
slop and the type counts clean (hermes.agent Any 254 -> 231, dict[str, Any] 217 -> 194). Touches outside the package:
`hermes.store` (`StoredSession.provider`, `.usage_anchor`: two columns read; noted for the kernel lead), one line in
`cli/repl/conversation.py` (noted in `plans/cli.md`), the tools debts (noted in `plans/tools.md`).

**MERGE POINT (round 5, debts): `rw/agent` fa22a22151** (= main a074b78d0b + the debts recorded against b06d51cf54).
Counts before -> after (`scripts/lint/slop.py`, `py_types.py`): hermes.agent ruff 5 -> 0 (started 1); hermes.tools
late imports 157 -> 149 (started 149: the vision imports at the top of `browser/handlers/exec.py` and
`mcp/result_images.py`, as rw/tools does it) and swallowing excepts 99 -> 93 (started 95: `pixels.unreadable(packages)`
names what Pillow raises on bytes it cannot read; `vision.analyze` releases its reservation in a `finally`); test
sleeps (tests.integration) 169 -> 165 (started 167: pidfd waits for a process to end, Xvfb `-displayfd` for a display
to be ready, one polled wait for xmessage's window); hermes.agent bare_time 12 -> 9 (started 11: delegation frames on
`EpochSeconds`/`Seconds`), optional_bag 11 -> 9 (started 10: `Setup.providers`/`Family.providers` are the table,
never None). Baselines lowered (hermes.agent's type rows only; slop rows by `--ratchet`). Judges at fa22a22151
(`_refs/tmp/agent2/r5/judge-fa22a22151/`): turns MATCH 40 of 40; package tests 1 failed, 169 passed, 6 skipped: the
failure is `test_undo_names_the_files_the_undone_turns_changed` (timestamps under load, known since round 4). Not
named as debts but raised by the same merge and still above their pre-merge counts: hermes.agent late imports 57
(33), module strings 139 (2), module `__getattr__` 4 (0): my lazy package roots (round 3); the audit's removal row 3
("package roots without PEP 562 maps"); not done this round.

**MERGE POINT (round 4, latest): `rw/agent` b06d51cf54** = e2df0d664f + the package docstring + main 29b812dc21
(model round 4; conflicts: `units.seconds` beside the typed parts in `compacting.py` and `images.py`; the guardian's
and sampler's side-call timeouts typed). Judges at b06d51cf54: turns 36 of 36, MATCH 40 of 40
(`r4/capture-b06d51cf54.txt`); package tests 0 failed, 165 passed, 6 skipped (`r4/unit-b06d51cf54/`); ty, ruff,
boundaries, patterns clean. Full suite at e2df0d664f (`scripts/test/shards.py --main`, 6 shards, load ~19;
`_refs/tmp/agent2/r4/full-e2df0d664f.txt`, logs `r4/shards-e2df0d664f/`): 86 failed, 61 errors, 4,197 passed, 38
skipped (8 `hermes status --full` not built, 6 bridge sandbox, 6+3 live opt-in, 3 TUI bundle, 3 sessions delete with
children not built, 2 config migrate not built), 24 xfailed. By owner: the main branch's known reds (gateway
`/api/sessions` 61 errors + 3 e2e, 4 session-row comparisons, the type ratchet, 28 compat doctor, 15 setup); cli REPL
screens 20 (fail the same on the main branch 29b812dc21: checked `[text-turn]`, a title in the status bar); model
recovery 3 (model lead); compat mcp/homes/webhook/memory 6, cli entry 1, cli config write 1, setup first reply 1, cron
bots 2 (the `lineage_root_id` red, per the cron lead); mine 1: the memory-provider compaction differential (red since
step 0, analysed below). Nothing failing was made red by this round.

**MERGE POINT (round 4): `rw/agent` e2df0d664f** (contains main b9d182e1cc, the cron round). Since
b15d0b8ea0: media type by Pillow (REASONS row), `scripts/lint/patterns.py` + `patterns.toml` (re only on declared
boundaries, a ratchet), memory providers shown `Transcript.written()`, `Image` source a closed union, `RowStored.message`
(the desktop lead's yes), the store-boundary property (`test_agent_rows.py`), the five replayed `main` fixes (helper,
merged 1be1ad411c). Judges at e2df0d664f (`_refs/tmp/agent2/r4/judge-e2df0d664f/`, in `wt2/agent-test`): turns 36 of
36, MATCH 40 of 40; package tests 0 failed, 165 passed, 6 skipped (`test_agent_live.py`, opt-in live checks); ty,
ruff F/I001/TID251, boundaries, patterns clean; type ratchet at the step-0 point's counts (nothing added). Agent
differentials at 8330fcdbea: see "Differentials against `main`" below.

**MERGE POINT (round 4, slice A, typed user messages): `rw/agent` b15d0b8ea0** (on f4403e2fae): a user message
is typed parts (`hermes.agent.conversation`: `parts`, the one serializer `wire`, `codec` on
`display_metadata.hermes_parts`, the store decoder `rows` + `legacy`); `run_turn` takes a `UserMessage` (`display_kind=`
gone: a `Relayed` part; rpc's engine edited in one line); images, redirect, steers, budget, continuation built as
parts; replay of stored pictures from `Image` parts; undo/rewind/delivery/joined-users ask typed messages; reading
notices back from text lives only in `conversation.legacy`. Judges (`_refs/tmp/agent2/r4/judge-b15d0b8ea0/`, run in
`wt2/agent-test`): turns 36 of 36, MATCH 40 of 40; package tests 1 failed, 151 passed, 6 skipped: the failure is
`test_agent_checkpoints::test_undo_names_the_files_the_undone_turns_changed` (timestamps under load ~26; passes alone 2
of 2); ty and ruff F/I001/TID251 clean.

**MERGE POINT (round 4, step 0, the conversion): `rw/agent` f4403e2fae** = round 3 (aa6029bfa8) brought across
P dd8480d7dc (notices envelope beside round 3), the codemod (2623ea145d), `-s ours` CONV, main 8cec459d75
(5668fc1075), the lazy roots resolving the submodules the codemod declares in `__all__` (the import-cost test was red
on `hermes.agent.review.fork`), and main **f1f9c6375a** (conflicts: `__init__` keeps the lazy root and gains
`local_chat`; `Session.open`'s row keeps the parsed `sid` beside `record_cwd`/`filed_as`; the LINE picture test takes
main's assertion; `run_turn` keeps both `ahead` and `display_kind`). Judges at f4403e2fae: turns 36 of 36, MATCH 40 of
40 (`_refs/tmp/agent2/r4/capture-f4403e2fae.txt`); package tests (property + integration + e2e oneshot) 0 failed,
148 passed, 6 skipped (`r4/unit-f4403e2fae/`); `ty check src` and `ruff check src --select F,I001,TID251` clean; the
codemod run again changes nothing. Tools lead: you merge this one (`plans/tools.md` had no conversion merge point).

**ROUND 4 (2026-12-11): the conversation as typed parts. Where it stands (~18:20 UTC).** Step 0 done (f4403e2fae);
step 1 design below ("Round 4: design"); step 2 slice A done for user rows (merge points above; slice log and the
patterns left in "Round 4: slices and patterns left"); step 3 proposals written (`plans/rpc.md`, `desktop.md`,
`terminal.md`, `gateway.md`; desktop said yes: `RowStored.message` done, the wire's `parts?` is the rpc lead's); step 4
done (five `main` fixes replayed, below). Not done: compaction on typed rows (assistant and tool rows typed, `Summary`
and `Stub` parts: design under "Next slice"); the memory-provider compaction differential's summary budget; the
context breakdown's skills block; step 5 (round-3 leftovers) untouched. Full suite at e2df0d664f with `--main`:
`_refs/tmp/agent2/r4/full-e2df0d664f.txt`. Scratch `_refs/tmp/agent2/r4/`.

**MERGE POINT (round 3, resumed, latest): `rw/agent` aa6029bfa8.** Full judges at 5724c2edd9 (`--main`, so every
comparison ran; `_refs/tmp/agent2/r3b/full-5724c2edd9.txt`, shard logs `r3b/shards-5724c2edd9/`): 151 failed, 3,573
passed, 34 skipped (reasons in the summary: not-built commands, live opt-in, sandbox, TUI bundle), 10 xfailed; main's
own run at 6b35754420 had 155 failed. Failing here and not in main's run: ts02 detection timing and matrix format,
toolsets algebra (pass alone, load), the LINE picture assertion (fixed in aa6029bfa8, the picture now reaches the
turn), and cli `first-run-consent` (status-line width depends on start-up timing; fails about half the runs since
c04400fe12, noted in `plans/cli.md`). Fixed against main's run: `test_agent_compaction_vs_main[sampled-input]`
(534ddd114c). Turns 36/36, MATCH 38 of 40 (`r3b/capture-5724c2edd9.txt`). After 5724c2edd9: 181247ea2f (sampler,
its test), 534ddd114c (compaction differential 6/6), aa6029bfa8 (LINE 6/6); `ty check src`, `ruff check src --select F`
clean at aa6029bfa8.

**MERGE POINT (round 3, resumed): `rw/agent` 15b580dd28** = `rewrite/first-principles` 6b35754420 merged into
679808dd7c (memory-provider hooks, tool results with pictures, continuation, trigger estimate, live checks). Judges
at 15b580dd28 (`wt2/agent-test`, `_refs/tmp/agent2/r3b/`): full Python suite in 6 shards: 18 failures, 10 of them
fail the same way on main's tree (`main-failed-check.txt`: cli slash registry/table/completion/entry, type
ratchet, line picture, ts02 timing), 7 pass when rerun alone (load ~45: redact cost, acp cancel, cron gateway,
gateway profiles, bluebubbles, matrix format), 1 is the cli differential `slash-report` whose turn footer appears
only for a turn slower than the cli's threshold (load). Turns 36/36, MATCH 38 of 40 (the 2 missing db files of the
base). Agent differentials with `HERMES_MAIN` (`r3b/diff-15b580dd28.txt`): 112 passed, 3 xfail, 1 failed = the
model's recovery backoff jitter (`connection reset every time`, as at 679808dd7c). Shard logs
`r3b/shards-15b580dd28/`, `full-15b580dd28.txt`. Next judged head: 5724c2edd9 with `--main`.

**WHERE ROUND 3 STANDS (resumed after the 5-hour usage stop, 2026-12-11 ~12:00 UTC).** `rw/agent` 679808dd7c is 5
commits past the merge point (timg 60b4516973 + 243d4f1fb2 merged 097102369c; mem ee7610f4b3 merged 679808dd7c).
Judges at 679808dd7c: unit pass; turns 36/36, MATCH 37 of 40 (known 3 db files); differentials 112 passed, 3 xfail,
1 failed = `test_model_recovery_vs_main.py` "connection reset every time" backoff gap 4.49 s vs `main`'s 2.42 s
(jittered backoff, ratio 1.85 against the test's 1.65; model lead's timing test, not agent code).
- Item 1 done (d34f18a157, on main).
- Item 2: bound: gateway redirect + photos (d34f18a157, loopback), plugin hooks `turn.start`, `model.*`, `subagent.*`,
  person-asked `approval.*` (6377a9db2c), model lead's three asks (6377a9db2c, 5db31b9301), tool results with
  images (097102369c; the type is the tools lead's, settled as `ToolOutcome.parts` on rw/tools, which merged
  097102369c), memory-provider hooks + unavailable notice (679808dd7c), `skill_manage` (tools lead's, rw/tools
  8023344a2d). Still unbound: guardian/policy approval hooks (tools gate), MCP hub never reaches a `Session`,
  `<untrusted_tool_result>` wrapper, memory `on_session_switch`.
- Item 3: one-shot `local-<sha256>` names done (6377a9db2c); trigger estimate done (c69d9bfb0b: exact on 4
  conversations, three turn-start figures within 0.33%).
- Item 4: live runs done (eda856480f, six pass; evidence `_refs/tmp/agent2/r3/live/`).
- Item 5: 12,487 lines at 9db60e69fa; re-measure after the merges below.
- This resume's order: merge main (rpc r4 patches, plugins r2 provider table, core ids), import-time regression,
  structure codemod when named, then what is unbound in item 2, item 5's count.
- Done this resume (details below): merge 15b580dd28; child routes see plugin providers; import cost behind first use;
  tools' asks (async_delivery, state.close, guardian, sampler); types back to baseline except two counts owned by
  others' shapes; compaction differential's review race; LINE test's stale assertion. Structure codemod: not named
  yet in `plans/structure.md` (nothing run). Item 5: 13,305 of 17k, no file over 800.
- 15b580dd28 merged `rewrite/first-principles` 6b35754420: conflicts `_open.Setup` (the memory notice and the
  plugins' `providers` table, both fields), `setup()` (plugins' table + route explanation, and the memory provider's
  `joining` notice), REASONS.md (every row). Agent unit suite green on it (`_refs/tmp/agent2/r3b/unit-merge-main.txt`);
  ty + ruff F clean. Full judges running in `wt2/agent-test` (`_refs/tmp/agent2/r3b/judge.sh`, logs
  `r3b/{full,capture,diff}-15b580dd28.txt`; the full suite now runs as shards, which covers the seam suites).
- Review of plugins' provider-table edit (owner): right everywhere a route is resolved from the session's setup
  (route, titles, vision side call, caller); missing in `delegation/routing.child_route` (a `delegation.provider`
  naming a plugin provider cannot resolve): fixing.
- Tools lead's open asks of me (`plans/tools.md`): `state.close()` on `Session.close`, `async_delivery=False` for
  one-shots, `ToolContext.guardian` from `auxiliary.approval` (`approvals.mode: smart` escalates every flagged command
  to a person today). Process-completion delivery is the notices lead's (`Session.notices`/`deliver`), not mine.
  MCP hub to sessions: the tools lead took it.
- d65da78936 child routes take the parent's provider table (integration test with a plugin provider; broken:
  `_refs/tmp/agent2/r3b/broken/child-plugin-provider.txt`).
- Import time (rpc lead's 57 -> ~150 ms). Machine load ~45 all along, so measured as CPU time, old and new
  interleaved, min of runs (`_refs/tmp/agent2/r3b/{inc,sub}.py`). What `hermes.rpc._agent` adds after the rpc server's
  own imports: 206 modules before round 2 (20473b26b4), 221 at 15b580dd28 (+27 of mine: checkpoints 6, review 7,
  memory, images, context_usage, compaction media/sample/skills, ...), about +20% CPU. The rest of the ~140 ms
  (self time, load) is spread: model credentials + login flows ~12, core config ~7, tools skills/toolsets/types ~13,
  rpc's own `_agent` 12, agent prompt 5; the tools root fix (139 -> 5 ms) is on rw/tools, not main yet. Mine, put
  behind first use: lazy roots (`hermes.agent`, `.compaction`, `.checkpoints`, `.review`), the compaction engine
  loads when a compaction runs, the checkpoint store when checkpoints are on (default off; `Limits` moved to
  `checkpoints/limits.py`), the review fork when a review is due, delegation at the first `delegate_task` or result
  (the open-time recovery of dead units checks the ledger first). `import hermes.agent.session` after the shared
  layers: 49 -> ~22 ms CPU under load, 46 -> 25 modules; in rpc's context +5 modules over the pre-round-2 tree.
  Judge `tests/integration/test_agent_import_cost.py` (module sets, not timing; 4 of 8 fail at 15b580dd28:
  `_refs/tmp/agent2/r3b/broken/import-cost-at-15b580dd28.txt`). Committed c04400fe12.
- 5771ba543f tools lead's asks: `ToolContext.async_delivery` False for a one-shot, cron (`detached_results=False`) or
  child; `Session.close` runs `state.close()` (background commands stop). Judge `tests/integration/test_agent_tool_state.py`
  (broken: `_refs/tmp/agent2/r3b/broken/tool-state.txt`). REASONS row: `-z` says notify is unsupported where `main`'s
  `-z` promises a notice that never comes.
- 0e748dd155 `ToolContext.guardian` (`_open.guardian`): `approvals.mode: smart` reviews with the `approval` side
  model. Judge `tests/differential/test_agent_guardian_vs_main.py` (3 cases vs `main`'s `_smart_approve` in-process,
  `main_guardian.py`: the reviewer's request body equal, verdicts and who is asked equal; unwired: all 3 fail,
  `_refs/tmp/agent2/r3b/broken/guardian-unwired.txt`). Approval hooks for the guardian's decisions stay the tools gate's.
- Types (operator's rule; core's starting counts 259/217/46/16/11/10): the merge brought hermes.agent to any 284,
  any_map 233, ignore 4, bare_id 54, bare_time 12, optional_bag 11. 251bb91ecc + 4901f06b91 (memory provider ABI on
  `JsonMapping`/`JsonObject`, the scrubber typed, no `type: ignore` left, lazy roots return `object`), 5724c2edd9
  (`SessionId` inside the package: parsed once at `open`/`resume`, an id that cannot be one is `SessionNotFound`;
  `_open`, `_hooks`, compaction's `Place`/archive, `Memory.delegated`). Now at or under baseline except bare_time 12
  (the tools `ToolHooks` protocol's `duration_ms`, noted in `plans/tools.md`) and optional_bag 11 (`Setup` gained
  plugins' `providers`; `Family` its copy). Not done: `MessageUid` through the transcript and turn (~11 params),
  `ToolCallId`, config views.
- a797a4c7ae: `from __future__ import annotations` (banned today) dropped from the files added this round.
- 181247ea2f `ToolContext.sampler` from `auxiliary.mcp` (main's `SamplingHandler` request: system first, tag
  characters removed, the named model). Test in `test_agent_tool_state.py` (unwired: fails).
- Tools lead's edits in my package wait on rw/tools (MCP hub `_open.mcp_hub`, plugin skills, `<untrusted_tool_result>`
  at `Transcript.add_result`): one-line conflict expected in `_open.tool_context`.

**MERGE POINT (round 3, 2026-12-11): `rw/agent` d34f18a157** = `rewrite/first-principles` merged at e2b3421d26
(seven conflicts resolved, see "Round 3") + the gateway's stop race fix and two loopback tests. Judges at
e2b3421d26 (the same agent code): agent unit pass (2 xfail); turns 36/36, MATCH 37 of 40 (the 3 known db files);
differentials 95 passed, 1 xfail (`budget_warning`); `ty check src` and `ruff check src --select F` clean;
model/tools/plugins/rpc/gateway/cli-slash suites: only the two `test_cli_slash_registry` failures `main` already has
(a plugin lookup with `home=None`, `plans/cli.md`) and one load-timing flake (`test_ts02_detection_is_linear`,
passes alone). Logs: `_refs/tmp/agent2/r2/resume/*-e2b3421d26.txt`, `_refs/tmp/agent2/r3-seams-e2b3421d26.txt`.

Lead id `agent`. Worktree `/home/dev/workspaces/_refs/wt2/agent`, branch `rw/agent`, wrapper
`/home/dev/workspaces/_refs/wt2/agent.sh`. Brief: `notes/briefs/FRESH.md` (+ COMMON.md), predecessor plan
`plans/core.md` (its decisions D1-D9 stand). Scratch: `/home/dev/workspaces/_refs/tmp/agent2/`. A fresh agent
resumes from this file plus `git log rw/agent`.

I own `src/hermes/agent/`, `tests/**/test_agent_*.py`, `tests/integration/test_agent_session.py`. Small pieces
I add in `hermes.tools` / `hermes.store` until their leads arrive are listed under "Interfaces I added".

## Round 5: design (every row typed; compaction on typed rows)

**Restatement.** Round 4 typed the user's row; the assistant's and the tool's rows stayed wire dicts, and
compaction (the one subsystem that rewrites rows) still finds what it wrote earlier by reading the text back: a
summary carrier by its prefix and end lines (`row_kinds.is_carrier`, `prior_content`, `strip_prefix`,
`summary_body`), a shortened result by its stub line and pointer (`stubs.is_stub`, `has_pointer`, `is_demoted`),
a skill that left by its `[SKILL_PRUNED: ...]` marker (`skills.marked`), a steer it restated by its envelope. A row
`main` wrote must still be read from its text (once, at the store's boundary); a row this build wrote never needs
to be. So: every row has a typed message from the moment it exists (`Transcript.typed` total), compaction writes
typed parts (`Summary` on its carrier, `Stub` on a result it shortens), the serializer makes `main`'s exact text from
them, the store keeps them (`display_metadata.hermes_parts`, the digest rule unchanged), and the text forms live in
`conversation/legacy.py` only.

**The unions** (`conversation/parts.py`; agreed in `plans/tools.md` and `plans/product.md`, round 5 notes):

    Message   = UserMessage | AssistantMessage | ToolResult
    AssistantMessage = AssistantMessage(parts: tuple[Said | Thought | Call | Summary, ...], finish: Finish | None)
    ToolResult= ToolResult(call: ToolCallId, name: str, parts: tuple[TextPart | ImagePart | Stub, ...], state)
    Summary   = compaction's carrier: the summary as written (prefix, body, archive list, rule), its body alone
                (what the next compaction updates), where it sits (own row, ahead of a kept row, merged into one),
                the kept row's own text, a request restated after it, and the raw text when read from `main`'s row
    Stub      = a shortened tool result: its text, the archive it names (or none), the skills it marks, how it
                came (stub, demoted, duplicate, archived, picture removed), whether the call had failed

`TextPart`/`ImagePart`/`state` are the tools lead's (no copy here); until their state union lands, `state` is their
`Status`. Compaction works on `Entry(row, message)`: the wire row for what the walk prices and the roles it
counts, the message for every question about what a row is.


**As built (round 5).** `conversation/parts.py`:

    Message          = UserMessage | AssistantMessage | ToolResult
    UserMessage      (parts: Typed | Relayed | Bare | Notice | Recalled | PluginContext | Image | ImageText
                      | Unattached | Earlier | Summary | Restated)
    AssistantMessage (parts: Said(text) | Thought(text) | Call(id, name, arguments) | Summary, finish: Finish | None)
    ToolResult       (call, name, body: Output(content) | Stub, state: hermes.tools.Status)
    Summary          (text, body, layout: OWN_ROW | AHEAD | MERGED, prior, prior_kind, restated, archives, skills, raw)
    Stub             (kind: STUB | EXCERPT | DEMOTED | DUPLICATE | ARCHIVED | CLEARED | NO_PICTURES, content,
                      archive, skills, failed, ruled)

- `Transcript.typed` is total (every row its message); `RowStored.message` carries every row's message;
  `conversation/rows.decode(record)` decodes every role (`user`, `reply`, `result`); `rows.reply_of`/`result_of` read
  a wire row nothing typed (a test's, a caller's) once.
- One serializer: `wire.carrier(summary)` makes `main`'s three carrier shapes (and the restated request);
  `wire.restated(task)`. Stub text is written where the stub is made (`compaction/stubs.view_stub`, assembly).
- Stored: a user carrier's parts as before (`codec.encode`); an assistant carrier's summary (`codec.carried`) and a
  stub (`codec.stubbed`) in `display_metadata.hermes_parts`, the digest rule unchanged; read back by
  `codec.decode_summary`/`decode_stub` only when the text still matches (and, for a summary, re-serializes to it).
- `codec.message_json(message)`: a typed row as the JSON a client is given (role, parts tagged by `t`).
- Compaction works on `compaction.row_kinds.Entry(row, message)`; `read(rows)` reads untyped rows at its edge,
  `rows_of(entries)` gives the wire rows. `is_carrier`, `prior_content`, the previous summary, stubs, skill
  markers, the in-flight request and the uid carry-over all ask the message. Patterns (`scripts/lint/patterns.py`):
  `compaction/stubs.py` 6 -> 2 (archive names in outside text, a file name made safe), `row_kinds.py` 2 -> 0,
  `context_usage.py` 1 -> 0, `memory.py` `unfenced` deleted, `conversation/legacy.py` 9 -> 15 (the carrier and stub
  forms moved there: the store boundary), `summary.py` 13 -> 14 (the snapshot heading of the model's reply).
  Left own-text: `compaction/skills.py` 5 (the `/skill` turn's header, which `hermes.slash` builds: a typed part
  from the command line ends it).
- Properties C6 (a carrier this build writes, stored with or without parts, is read back as the same summary) and
  C7 (a stub keeps its kind, archive, skills, verdict; edited text is not trusted).

**Agreement status.** Proposed in `plans/tools.md` (the tool row; the state union `Done | Failed | Denied |
Cancelled` and typed facts) and `plans/product.md` (every row typed; the wire form `message?: Message` from
`codec.message_json`; the process notice). Neither lead had answered when this round's work was merged into
`rw/agent`; `ToolResult.state` is the tools' `Status` until their union lands (one place to change).

## Round 4: design (the conversation as typed parts)

**Restatement.** A conversation is what the user said, what Hermes said around it, what the model answered and
what its tools returned. Hermes keeps it for three readers: the model (every request repeats the one before it byte for
byte: the prompt cache; and each provider takes its own wire shape), the store (`state.db`, which `main` must keep
reading and whose old rows, `main`'s strings, this build must keep reading), and Hermes itself (compaction, titles,
memory, delegation, the turn loop deciding what a row is). Today one representation serves all three: the wire dict,
whose `content` is model-facing text. So every internal reader re-derives what a row is by matching that text
(`notices.recognise`, `user_typed`, `_images._HINT`/`_MARKER`, `memory._RECALLED`/`_FENCED`, compaction's stub and
skill markers). That is the bug class: a forged or merely similar string is read as structure, and each new reader
copies the pattern. Inputs: the user's text and attachments, Hermes' notices, recalled memory and plugin context, the
model's replies (parsed by `hermes.model`), tool outcomes (`hermes.tools` `ToolOutcome.parts`), compaction's
rewrites, stored rows. Outputs: request messages, stored rows, events. It must never: change a byte of a prefix
already sent; let outside text become anything but text; lose a stored conversation (old or new); store something
`main` cannot show. Hard: byte-equality with `main` across surfaces and resume (images replayed as pictures, old forms);
`main` editing a row this build wrote (its edits must not be shadowed by our structure).

**References read.** pydantic-ai `pydantic_ai_slim/pydantic_ai/messages.py` (every part a dataclass with a
`part_kind` literal; `ModelRequestPart`/`ModelResponsePart` are tagged unions, `ModelMessage` discriminated by
`kind`; `BinaryContent` carries `media_type`; `CompactionPart` holds what a compaction produced and is "only sent back
to the same provider"): taken: one dataclass per part, a closed union, compaction as a part, media type on the
image. Rejected: pydantic models for the in-memory parts (frozen dataclasses suffice; the JSON form is ours, one
codec). opencode `packages/core/src/session/runner/to-llm-message.ts` (the session's typed messages become LLM
messages in one function; images by mime set, attachments as text there): taken: one serializer at the model edge.
pi-mono `packages/agent/src/types.ts:195-240,358-374` (`AgentMessage` = LLM messages plus app messages such as
notifications; `convertToLlm` turns them into LLM messages once per call, filtering UI-only ones): taken: harness
messages are their own variants until that one conversion; a UI-only row (our failed-turn boundary) is never sent.
inspect_ai `src/inspect_ai/_util/content.py` (`Content` union tagged by `type`: text, reasoning, image, ...) and
`model/_chat_message.py` (content `str | list[Content]`): rejected the `str | list` duality: a message here is always
parts. codex is not cloned.

**The types, as written** (`src/hermes/agent/conversation/parts.py`, frozen dataclasses, `match` + `assert_never`):

    Part = Typed(text) | Relayed(text) | Bare(kind, text) | Notice(kind, body, ref, intent)
         | Recalled(text) | PluginContext(text)
         | Image(source: Kept(path, media_type) | Linked(url) | Inline(media_type), data, detail, shown_as)
         | ImageText(path, text, shown_as, on_row) | Unattached(shown_as)
         | Earlier(sent, shown, kind, by_person, unrecalled, pieces, ref)
    UserMessage(parts)   .words .kind .user_typed .about .images .without_recall()

- `Typed`: words from outside Hermes (the person, a platform, a child's brief); escaped when sent, stored raw.
- `Relayed`: outside words a surface writes into the chat (`internal_notification`), never a notice.
- `Bare`: Hermes' own words in `main`'s unenveloped form (the legacy steer marker where a pinned prompt names it).
- `Notice`: the notices lead's type unchanged; `POLICY[kind].placement` decides model copy only or stored.
- `Recalled`, `PluginContext`: the model's copy only.
- `Image`: `Kept` bytes under the profile, media type read by Pillow (`images.inspect`); `data` the URL sent, None
  once read back (the replay reads the kept bytes again); `Detail.UNNAMED` is `main`'s plain `[screenshot]`.
- `ImageText`: a picture described or referenced instead of sent; `Unattached`: a file only referenced (desktop).
- `Earlier`: a row stored without parts, as `legacy` read it once: sent and shown byte for byte, the kind its form
  names, whether a person typed it, where its pictures stood (`pieces`), the delegation id `main`'s frame names.
Assistant and tool rows are not typed yet (next slice, with compaction).

**One serializer** (`conversation/wire.py`): `request(messages) -> tuple[JsonObject, ...]` (what a provider is sent)
and `stored(message) -> (content, api_content)` (what `main`'s columns hold). The envelope's angle brackets
(`notices.render`), `main`'s hint lines, `[screenshot]` markers, the recall's placement, the forgery escaping of outside
text and the image replay window all live there. Property: appending messages never changes the serialized prefix.

**Two decoders.** (1) The store boundary (`conversation/rows.py`, `decode(record) -> Message`): a row this build wrote
carries its parts as JSON in `messages.display_metadata` under the key `hermes_parts` (`{"v": 1, "parts": [...],
"digest": sha256 of content and api_content}`): decoded by a typed JSON codec, no patterns. A row without it, or
whose digest no longer matches (`main` edited it), is decoded from its text by `conversation/legacy.py`, the one
module that knows `main`'s and earlier builds' forms (the notices lead's `LEGACY` table, hint and marker lines, the
memory fences). (2) The provider's response: `hermes.model` (unchanged).
Why `display_metadata`: it is `main`'s column (schema unchanged, `db` judge stays), a JSON object `main` reads only by
named keys (`delegation_id`, `delivery_notice`, `completion_admission`, model-only, queued, withheld, error) and
merge-patches keeping other keys; `content` keeps `main`'s string, so `main` shows and resends such a row as before.
What `main` does with one, tried (`_refs/tmp/agent2/r4/probe/main_inproc.py`, `run1/main_inproc.txt`): `main`'s
`SessionDB.get_messages_as_conversation` and `get_messages` give the row with `content` as shown, `api_content` as
sent, and `display_metadata.hermes_parts` passed through as a dict like its own keys; `export_session` exports it
the same way. `main` acts on no key it does not name, so it shows and resends the row exactly as before. (A full
`main -z --resume` of a session this build wrote fails with `storage_unavailable` with or without the key, control
run `probe/control/`: a compat matter, not this one.) Built as: `MessageRecord.display_metadata` (store reads and
writes the column; `hermes.store` is the kernel's: noted in `plans/core.md`), `RowMeta.metadata`, `codec.encode`.
On decode the parts are trusted only when the digest matches AND re-serializing them gives the row's own
`content`/`api_content` back (`rows.decode`): a serializer changed in a later build can never alter what a resumed
request repeats; such a row is read from its text (`legacy`) instead.

**Forgery.** Outside text is a `Typed` (or a tool's `Text`) part and can never become a `Notice`; the serializer
escapes the tag's spelling in it (`notices.neutralise`) because a model reads text. No reader parses text for notices.

**`run_turn(display_kind=...)` does not survive** (the gateway's round 4 added it beside the notices' `ahead`). A
surface writing a row into the chat itself (a routine's result, another agent's message: `main`'s
`internal_notification`) passes a `Relayed(text)` part: outside words (escaped like `Typed`, never a notice), whose
row label the serializer derives from the part (`DisplayKind.INTERNAL`). No caller names a label; a label is a fact
about a message's parts, read in one place (`wire.display_kind(message)`). `ahead` becomes leading `Notice` parts of
the message (`UserMessage(parts=(Notice(CRON, ...), Typed(text)))`). The entry point becomes
`run_turn(message: UserMessage | str, ...)` (a `str` is `UserMessage.typed(text)`, kept so every host's call stands);
rpc's live engine passes `UserMessage((Relayed(job.text),))` for `job.notice` (one-line edit there, told in `plans/rpc.md`).

**Images in a message.** `Image(path, media_type, detail)` is a picture the user attached, kept under the profile;
`media_type` from Pillow's decode of the bytes (`images.inspect`), never the suffix or a platform's label. The model's
copy, the stored text (`[Image attached at: ...]` + `[screenshot]`, or the desktop's `@image:` references) and the
replayed pictures of a resumed row are all made by the serializer from the parts and the message's `surface`; the
replay window counts `Image` parts, it never splits text at marker lines (only `legacy.py` does, for old rows).

## Round 4: slices and patterns left

| Slice | Commit | What |
|---|---|---|
| step 0 | f4403e2fae | across the conversion, onto main f1f9c6375a (merge point above) |
| A1 | 74d8f3e4ef | `conversation.parts`, `wire`, `codec`; `run_turn(UserMessage)`; images, redirect, steer, budget, continuation as parts; `display_metadata` stored |
| A2 | a101840a01..b15d0b8ea0 | `rows` + `legacy` decoders; replay from `Image` parts; undo/rewind/delivery/joined users on typed; notices parsing moved to `legacy` |
| A3 | ddf661a511 | media type by Pillow; `scripts/lint/patterns.py` + `patterns.toml` (ratchet, `tests/integration/test_agent_patterns.py`) |
| A4 | 8330fcdbea | memory providers get `Transcript.written()` (typed `without_recall`), session's last-message recall on typed |

Properties: `tests/property/test_agent_conversation.py` (C1 requests only append, any parts; C2 outside words never a
notice; C3 codec round trip and refusing an edited row; C4 a person's row is their words). Probe of `main` reading our
rows: `_refs/tmp/agent2/r4/probe/`.

Patterns before (19 files, ~81 uses: `_refs/tmp/agent2/r4/patterns-before.txt`) and now (`scripts/lint/patterns.py
--list`): notices 7 -> 3 (ref validation, neutralise), images 7 -> 1 (`@image:` quoting), new `conversation/legacy.py`
9 (the store boundary), the rest unchanged. Each surviving module's boundary and reason is one line in
`scripts/lint/patterns.toml`. Still reading Hermes' own text (`own-text`, to move next): `compaction/stubs.py` (6:
the pointer and demotion lines of a shortened tool result; `exit_code`/`total_count` read from tool JSON by pattern),
`compaction/skills.py` (5: skill markers), `compaction/row_kinds.py` (2: carrier sections) and `memory.unfenced`
(used only by compaction's `as_written`), `context_usage.py` (1: the skills block found in the prompt's text). These
need compaction to work on typed rows (a `Summary` part with what it replaced, a `Stub` part): the next slice.

**Step 4, five fix commits of `main` replayed** (helper `rw/agent-replay`, merged 1be1ad411c; evidence: each file
starts with the revert diff, then the red run, `_refs/tmp/agent2/r4/replay/<id>.txt`):
- c1b4b62a49 (a rebuilt turn sent `[screenshot]` instead of the picture): `Images.replay` made a no-op -> red
  `test_agent_images::test_a_resumed_session_sends_the_newest_pictures_again_unless_switched_off` (existing); its
  digest half (a file changed since stays text): `_kept`'s digest check off -> red, new assertion in
  `test_agent_image_replay` (8a5f840809).
- 50e93f23f2 (a prose line opening with the recall tag was eaten): `RecallScrubber._opening` without the
  newline condition -> red, new hypothesis test `test_agent_memory_hooks::test_only_an_echoed_block_is_dropped_...` (e73ca3da26).
- 837acdc91d (case-sensitive forgery list): `_NAME` without IGNORECASE -> red `test_agent_notices::test_nt2_...` (existing).
- a7800e13f5 (a steer placed after a tool row anywhere): `_deliver_steers` on any tool row -> red, extended
  `test_agent_steer` generator and check (b7910e81bf).
- 7dc796463d (the unanswered-user merge folded a prompt into a stored steer): `was_typed` dropped from
  `_joined_users` -> red, new property C5 in `test_agent_conversation` (161f9ef700).

**Differentials against `main` at 8330fcdbea** (`_refs/tmp/agent2/r4/diff-8330fcdbea/`, `HERMES_MAIN` set): 4 failed,
129 passed, 1 skipped, 4 xfailed. Not this round's: 3 of `test_model_recovery_vs_main` (model lead's: backoff timing
at load, a key bench row, a reset time in the words). One mine, red since step 0 (same at f4403e2fae:
`r4/memprov-diff-f4403e2fae.txt`): `test_agent_memory_provider_vs_main::test_a_compaction_and_each_session_end_...`:
its first difference was `main`'s `<memory-context>` vs the notice (fixed: the test now compares through
`as_intended`, e2df0d664f); the second is the summarizer's budget line ("Target ~7200 tokens" in `main`, ~6000 here:
a different cut of the same conversation: `main`'s summarizer gets turns 1-5, ours turns 1 to 2's request: we keep
turns 2-10 as the tail, `main` 6-10; `r4/memprov_rows.py`). Narrowed: on the session's 31 rows at the post-tool
check (turn 8's call and result last) `plan` returns window (3, 5) (`r4/memprov_cut3.py`); on the request's 29 rows
it returns (3, 21), `main`'s cut. Likely: `plan` walks the tail on the pruned rows (`tail_cut(working, ...)`), and
with turn 8's round pending the older tool results are pruned to ~1.4k tokens each, so the 12.8k soft ceiling holds
turns 2-8 (measured, `r4/memprov_cut4.py`: older tool rows price 24 tokens after `prune`, the two newest ~5.8k; on
29 rows the same walk stops at row 21). Red since the notices round's compaction changes came in at step 0 (10fe929300,
1cdebcd8d6: 442 lines in `compaction/`); first thing of the compaction slice.

**Next slice (not started): compaction on typed rows.** Compaction (2,650 lines, 41 call sites of text readers:
`is_carrier`, `prior_content`, `strip_prefix`, `summary_body`, `is_stub`, `has_pointer`, `_is_steer`, `as_written`,
`is_scaffold`, `quoted_user`) works on wire dicts and finds its own carriers, stubs and skill markers again by their
text. Plan: the transcript's entries become `(row, message)` for every role (`UserMessage` now; `Reply` and
`ToolMessage` next, the tool result's `TextPart | ImagePart` from `hermes.tools` as its parts), compaction takes and
returns entries, and writes typed parts: `Summary(body, archive, prior: tuple[Part, ...])` on the carrier (user or
assistant role, as `main` merges), `Stub(tool, chars, pointer)` for a shortened result, `SkillMarker(name)`. The
serializer makes `main`'s exact carrier text from them (the compaction differential and `main_compressor.py` stay the
judge, byte for byte); `legacy` reads `main`'s and earlier carriers (the frame strings in `compaction/texts.json`).
Coordinate with the tools lead first (`ToolOutcome.parts` on a tool row, their round-4 image parts in `turn.py`).

## Interface table

Import from the package root only (`from hermes.agent import Session`). Everything below is in the root's
`__all__`. A sink must ignore event kinds it does not know: kinds are added, never changed.

### Run a conversation (for `rpc`, `cli`, `gateway`, `cron`)

| Name | One line |
|---|---|
| `Session.open(home, *, environ, cwd, options=SessionOptions(), packages=None, session_id=None, ask=None) -> Session` | New conversation in *cwd*: resolves the route, syncs bundled skills, pins tools[] and the system prompt. Nothing is stored until the first message. *ask* answers questions tools put to the user (below); None means nobody can. |
| `Session.resume(home, session_id, *, environ, cwd=None, options=SessionOptions(), packages=None, ask=None) -> Session` | Continue a stored session with its pinned prompt and tools[]. Raises `SessionNotFound`. |
| `Session.run_turn(text: str \| Notice \| UserMessage, on_event=None, *, uid=None, images=(), ahead=()) -> TurnResult` | Round 4: a `UserMessage` of typed parts (`hermes.agent.UserMessage`, `Typed`, `Relayed`); the row's label follows from its parts (no `display_kind=`, no `parts=`). | Blocks until the model answers, fails, hits its budget or is interrupted. One turn at a time per conversation across every process (6e61c21daa: a kernel lease per session id under `<home>/state/turns/`, none for a one-shot; `SessionBusy`). *uid* is the user row's `messages.message_uid` (minted when None). *images* (774c2c2788, `rw/agent-img`): local files the user attached, sent as `main` sends them on this session's platform (native parts on a vision route, else the vision side call's description or path references), stored as `main` stores them (`[screenshot]` + `[Image attached at: ...]`, bytes under `native-inputs/<sha256>/`); a resumed session resends the newest `vision.replay_recent_images` (3). Events `ImagesAttached(attached, skipped)`, `ImageNoted(path, note)`. A turn that ends without an answer and leaves its request last stores `main`'s boundary notice (`display_kind = failed_turn`, shown on reopening, never sent; not for an overflow or a policy refusal), 7df7ab755f. |
| `Session.steer(text, *, uid=None) -> bool` | 6e61c21daa. From any thread: delivered once right after the next tool results, or handed back in `TurnResult.unsent_steers`. Steers taken at one boundary share one row joined by newlines (as `main`), stored under the first *uid* with `display_kind = steer`; `SteersLanded(uids)` follows its `RowStored`. False when no turn runs or *text* is blank (rpc can drop `_adopt`). |
| `Session.redirect(text, *, uid=None) -> bool` | 87e3777c3b. From any thread, `main`'s redirect: during a model request only that request is cut (its shown words stay as the reply row, else a hidden placeholder row), *text* is stored as the user's row under *uid* (`content` = the words, `api_content` = what the model is sent with the interruption's context), the same iteration asks again; two redirects before the retry join ("[Additional user correction]"); while tools run it is `steer(text)`. False: no turn, blank, the turn stopping, or between a reply and its tools (run it as the next turn). Past `agent.api_max_retries` restarts the turn ends INTERRUPTED and the text comes back in `unsent_steers`. Judge: `tests/differential/test_agent_redirect_vs_main.py` (4 cases vs `main`'s `AIAgent.redirect`), `tests/integration/test_agent_redirect.py`. |
| `SessionOptions.context: str`, `Session.set_context(text)` | 98c84fc9df. The host's context, sent with each request after the pinned prompt and ahead of the personality (`main`'s ephemeral system prompt: `system + "\n\n" + context + "\n\n" + personality`), never stored. The gateway renders `main`'s session-context block (`gateway/session.py:build_session_context_prompt`) and channel prompt into it and pins the bytes per session as `main` does (answer to "Asked by gateway" 2: the gateway renders, it owns labels, PII hashing and pins). |
| `SessionOptions.user_id`, `SessionOptions.chat: ChatColumns(session_key, chat_id, chat_type, thread_id, display_name, origin)` | 98c84fc9df. Written to the `sessions` row when the conversation is first stored. |
| `Session.interrupt(reason="interrupted") -> bool` | From any thread: cuts the stream, kills the running command, cancels an open question, ends the turn `INTERRUPTED`. |
| `Session.close()` / `with Session...` | Interrupts, then closes the store. |
| `Session.end(reason) -> bool` | `sessions.end_reason` (`cli_close`, ...); first reason wins; `resume` clears it, as `main`. |
| `Session.rewind(turns=1, *, through=None) -> Rewound(turns, text, rows, uid) \| None` | 79cf6a64a8. `/retry`, `/undo`, a client editing an earlier message: the newest *turns* user turns (as many as there are), or the user message stored under uid *through* and all after it, leave the conversation (inactive rows, with any failed-turn notice after them). `SessionBusy` while a turn runs. |
| `Session.undo(turns=1) -> (text, rows) \| None` | `/undo N` and `/retry`: the newest N user turns leave the transcript (inactive rows, `rewind_count`); returns the oldest removed message for the composer. `SessionBusy` while a turn runs. |
| `Session.set_personality(name) -> str` | `/personality`: the overlay sent with each request from now on; never stored. |
| `Session.id`, `.route`, `.surface`, `.transcript` | Id, `Route` (read-only property, 79cf6a64a8: the route the next call takes; the fallback a turn ended on until the next turn restores the primary), pinned `ToolSurface`, `Transcript` (`.uids`: each row's message uid). |
| `Session.title(text) -> (title, source) \| None` | Owned from rpc (79cf6a64a8): one side call to `title_generation` with `main`'s request (`response_format`, 512 tokens, the task's timeout, the session id, unstreamed on chat), judged as `main` judges; equals `main`'s captured `custom-local` request (`tests/integration/test_agent_titles.py`). `titles.derive(text)` is the instant title. `Session.cwd`, `TurnResult.notice` (`failures.*`, `main`'s words) kept as they are. |
| `SessionOptions(source, platform, oneshot, model, provider, reasoning, toolsets, skills, usage_file, yolo, accept_hooks, pass_session_id, checkpoints, ignore_user_config, ignore_rules)` | How to open (unchanged from core). |
| `EventSink = Callable[[Event], None]` | Called one event at a time, in order (the session serializes calls; a parallel tool's events come from its worker thread). |
| `Event` = `MessageStarted(uid)` \| `TextDelta(text)` \| `ReasoningDelta(text)` \| `ToolStarted(call)` \| `ToolProgress(call, text)` \| `ToolFinished(call, status, content)` \| `QuestionOpened(question)` \| `QuestionClosed(id, outcome)` \| `Retrying(reason, delay, attempt)` \| `UsageReported(usage)` \| `RowStored(row, message_id, uid)` \| `Compacted(tokens_before, tokens_after, rows_summarized)` \| `TurnEnded(result)` | `MessageStarted` before each model request (the uid the reply row is stored under); every `ToolStarted` gets its `ToolFinished`; every `QuestionOpened` gets exactly one `QuestionClosed`, before its call's `ToolFinished`; `RowStored` after each commit; `TurnEnded` last, once. |
| `TurnResult(reason, text, error, api_calls, unsent_steers)`, `EndReason` | How a turn ended. |
| `SessionNotFound`, `SessionBusy` | Errors of the calls above. |
| `run_oneshot(prompt, home, options, *, environ, cwd) -> int` | `hermes -z`. 228796a871: `--usage-file` writes `main`'s JSON report (always, even on failure), `--checkpoints` honored; exit codes as `main` (0 answered, 1 empty, 2 failed or capped, 130 interrupted). Still refused (exit 2): `--skills`, `--accept-hooks`. |
| `SessionOptions.memory: MemoryProvider \| None`, `MemoryProvider` | eedbb5339e. An external memory provider instance (subclass `hermes.agent.MemoryProvider`, override any of `system_prompt_block`, `tool_schemas`, `handle_tool_call`, `on_turn_start`, `prefetch`, `queue_prefetch`, `sync_turn`, `initialize`, `shutdown`, `is_available`). Loading one by `memory.provider` from a plugin directory or entry point is the plugin host's (services) job: it passes the instance here. As `main`: block after the memory blocks and tools after the built-ins where the `memory` toolset is on; recall fenced onto the turn's message for the model only; sync in the background; a child never gets it. Not yet: `on_memory_write`, `on_pre_compress`, `on_delegation`, `on_session_end`, the unavailable notice, egress redaction, echoed-recall scrubbing. Judge `tests/differential/test_agent_memory_provider_vs_main.py`. |
| `Session.on_review(listener \| None)`, `ReviewSaved(phrases)`, `Phrase`, `SessionOptions.background_review` | 6808b3c5f4. `main`'s background memory/skill review after an answered turn (`memory.nudge_interval`, `skills.creation_nudge_interval`, `auxiliary.background_review.enabled`; never one-shots or children; `background_review=False` for cron-like hosts). The listener gets a `ReviewSaved` from the review's thread only when something was saved; `summary(lookup)` is `main`'s "💾 Self-improvement review: a · b" (`display.memory_notifications` off/on/verbose), each `Phrase` a `display.review.*` key + fields for the host's catalog. The next turn cancels a running review. cli, rpc and gateway must call `on_review` to show anything. |
| `TurnResult.exit_reason` | 228796a871. `main`'s `turn_exit_reason` (`text_response(finish_reason=stop)`, `max_iterations_reached(N/N)`, `interrupted_by_user`, `redirect_restart_limit_exceeded`; "" for a failed call). `TurnResult.text` already carries `main`'s turn-completion explainer ("⚠️ No reply: ...", `display.turn_completion_explainer`) and, 495c37439d, the file-mutation verifier footer (`display.file_mutation_verifier`): print `text` as is. |
| `Session.context_breakdown() -> ContextBreakdown(categories: tuple[ContextCategory(id, tokens)], estimated_total, context_max, context_used, context_percent, source, model, .estimated)` | 4ca576b5b0, for `/context` (cli, gateway): ids in display order `CONTEXT_CATEGORIES` (system_prompt, tool_definitions, rules, skills, mcp, subagent_definitions, memory, conversation; zero ones left out except conversation); `source` is `main`'s `provider_usage` / `provider_usage_plus_estimate` / `local_estimate`. Labels, glyphs, the grid and `/context all`'s tables are the host's (`main`'s `gateway.context.*` strings, `render_context_*`). Not yet: the prompt-cache line and the `/context all` details. Judge `tests/differential/test_agent_context_vs_main.py`. |
| Plugin hooks (6377a9db2c) | With an enabled plugin declaring them (`hermes.plugins`, `Setup.plugins`): `turn.start` (its text joins the model's copy of the turn's message after the memory recall, never stored), `model.request` / `model.response` around every model call of a turn (`purpose` `main`; a child's under its own session id), `subagent.start` / `subagent.end` around each delegated task (outcome `completed` / `interrupted` / `failed`), `approval.request` / `approval.response` for a command a person is asked to allow (`decided_by` `person`; the guardian's and policy's decisions are the tools gate's to fire), plus the plugins lead's `session.start`, `turn.end`, `session.end`. |
| Stopped-short replies (6377a9db2c) | A reply cut by the output cap or a stream that ended early is continued with `main`'s nudges (up to 4 replies) and `TurnResult.text` is the parts joined; still cut after 4: `EndReason.TRUNCATED` with the partial text (a one-shot prints it and exits 2, as `main`). |

### Error ladder: who owns each step (agreed with the `model` lead, same table in `plans/model.md`)

| Step | Owner | Where |
|---|---|---|
| RETRY, REFRESH, ROTATE, REPAIR, FALLBACK (`hermes.model.CALLER_STEPS`) | model | `hermes.model.Caller.complete` (the turn calls it through `Turn.call`); notices reach the sink as `Retrying` (plain backoff) or `RouteChanged(notice, text)` |
| COMPRESS, ABORT (`hermes.agent._turn.AGENT_STEPS`) | agent | `_turn._request`: `agent_step(classified.ladder)`, the ladder's first step of ours (ABORT when it names none): COMPRESS goes to the compactor, ABORT ends the turn with `failures.model_error(...)` |

Judged by `tests/property/test_agent_error_ladder.py` (the owners partition every ladder; through a real session each
resend is explained by exactly one owner's notice; three broken variants, `_refs/tmp/agent2/r2/evidence/ladder-broken.txt`)
and `tests/differential/test_model_recovery_vs_main.py` (model steps vs `main` through `hermes -z`) plus the compaction
differential's `overflow` case (COMPRESS vs `main`). ea7ca38174.

### Model calls (round 2, ea7ca38174)

Every request carries `session_id` (the session's id) and `system_prefix` (the pinned prompt's stable tier; a resumed
session has none); a reply's `reasoning`, `reasoning_content`, `reasoning_details` ride on its row, are stored
(`messages.reasoning_content`, `reasoning_details` JSON) and restored on resume, and each wire sends back its part.
Judge: `tests/differential/test_agent_model_calls_vs_main.py` (signed reasoning through a resume; the OpenCode affinity
header). `CompactionPolicy` takes the route's window (`context_window(...)`, `cached_windows(home)`).
`MessageRecord` gained `reasoning_content`, `reasoning_details`, `api_content`, `display_kind`; `RowMeta.shown`
(stored `content` when it differs from what the model is sent, which goes to `api_content`) and `RowMeta.display_kind`.

### Checkpoints (`rw/agent-ckpt`, merged c6477e3962; spec `_refs/tmp/agent2/r2/checkpoints-spec.md`)

| Name | One line |
|---|---|
| `Session.checkpoints(*, everywhere=False) -> list[Checkpoint]` | This directory's snapshots, newest first (`everywhere`: every project's, each with `workdir`). Raises `CheckpointsOff`. |
| `Session.checkpoint_diff(target) -> CheckpointDiff(stat, diff)` | *target*: a list number or a hash. Raises `CheckpointsOff`/`CheckpointError` (`main`'s text). |
| `Session.rollback(target, *, file=None, everything=False) -> Rollback(restored: Restored, turn_undone)` | Restores (keeping the user's hand edits unless *everything*), then takes back the newest turn when it made or followed the snapshot, as `main`. `SessionBusy` while a turn runs. |
| `Session.undo_changes(turns=1) -> list[str]` | Before `undo(turns)`: the files those turns changed (the `/undo` hint). |
| `hermes.agent.checkpoints`: `CheckpointStore.of(home, environ, limits)`, `CheckpointPolicy.from_config(config, flag=)`, `render_list`, `resolve_ref`, `status`, `prune`, `auto_prune`, `clear`, `clear_legacy`, `footprint_notice` | For `/rollback` and `hermes checkpoints` (cli lead): strings `cli.commands.rollback.*`, `gateway.rollback.*`, `shared.undo_rollback.*`. |

Snapshots are taken through `hermes.tools.ToolContext.mutations` (`Mutation(tool, path, command)`, `Mutations.before/landed`),
called by `write_file`, `patch`, `terminal`. Judges: `tests/differential/test_agent_checkpoints_vs_main.py` (2),
`tests/integration/test_agent_checkpoints.py` (8), `tests/property/test_agent_checkpoints*.py` (broken variants in
`_refs/tmp/agent2/ckpt/broken/`). Intended difference: an unreadable agent-write ledger keeps every changed file on a
safe restore (`main` overwrote hand edits; `_refs/tmp/agent2/ckpt/ts04_main_repro.txt`, REASONS.md). 1,409 lines.

### Questions to the user from inside a turn (`ask`)

| Name | One line |
|---|---|
| `Ask = Callable[[OpenQuestion], None]` | The host's callable, passed to `open`/`resume`. Called on the asking tool's thread right after `QuestionOpened`. Answer inside it (a blocking prompt) or later from any thread (`turn.respond`); it must not raise (a raise closes the question `UNDELIVERED`). |
| `OpenQuestion(id, question, call)` | One open question: `id` unique in the session, the `Question`, the `ToolCall` asking. |
| `OpenQuestion.answer(reply) -> bool` | First call wins and wakes the tool; False when already answered or closed (late, duplicate, after an interrupt). A host times out by answering `NoReply(Outcome.TIMED_OUT, notice)`. |
| `Question` = `Approval(title, detail, choices)` \| `Clarify(questions: tuple[ClarifyQuestion(id, question, choices, multi_select), ...])` \| `Secret(name, description)` | What is asked. Clarify carries 1-5 questions (`q0`...). |
| `Reply` = `ApprovalReply(decision)` \| `ClarifyReply(answers: {qid: str \| tuple[str, ...] \| None})` \| `SecretReply(value)` \| `NoReply(outcome, notice)` | What comes back; a missing qid is "unanswered", a qid mapped to None "skipped". |
| `Outcome` (`answered`, `cancelled`, `timed_out`, `undelivered`) | How a question closed (`QuestionClosed.outcome`). Interrupt -> `cancelled`; no *ask* or a raising *ask* -> `undelivered`. |

Tools reach it through `ToolContext.ask(question) -> Reply` (None when the session has no *ask*) and report
progress through `ToolContext.progress(text)`. Which commands need approval is the execution lead's decision;
today's tools ask nothing except `clarify`, which now runs (as in `main`: without an *ask* it answers "Clarify
tool is not available in this execution context.").

### Transcript and compaction (for compression, memory, delegation)

| Name | One line |
|---|---|
| `Transcript(system, sink=None)` and its appends (`append_user`, `append_assistant`, `start`, `add_result`, `close_open`, `restore`, `replace`, `wire`, `messages`, `pending`) | Unchanged from core: the one owner of pairing. |
| `CompactionPolicy.from_config(config)` | `compression.*` parsed once (`main`'s threshold, lean tail budget, soft ceiling, summary budget). |
| `Session.compact(focus=None) -> CompactionReport` | Manual `/compress [focus]`: forced (skips cooldowns and the breaker), refuses under 4 rows; `outcome` compacted / fallback / nothing / aborted / grew. |
| Events `CompactionStarted(tokens, threshold, trigger, lines)`, `CompactionWarning(notice, text)`, `Compacted(...)` | What `main` prints around a compaction (status lines, blocked / aborted / fallback / grew warnings, in `main`'s words). |

Grows (in this order): `Session.compact(focus=None)` (manual `/compress`), memory providers, delegation
(`SessionOptions.parent`), checkpoints (`Session.undo`, `Session.rollback`), titles.

### Delegation (for `cli`, `rpc`, `gateway`, `cron`)

`delegate_task` needs nothing from a host while a turn runs. A one-shot session, a child, and a session opened
with `detached_results=False` join children inside the call; any other session runs them in the background and
the host feeds their results back between turns.

| Name | One line |
|---|---|
| `SessionOptions.detached_results` (default True) | The host takes background results between turns; False (cron, workers) joins children in the call with `main`'s note. |
| `Session.completions() -> list[str]` | Between turns: claims every recorded background result of this conversation (exactly once, also against another process on the profile) and returns the user message text `main` sends for each; run each as a turn, oldest first. |
| `Session.on_completion(listener \| None)` | `listener(CompletionReady)` is called from the delegation's thread when a result is waiting (also sent to a running turn's sink). |
| `CompletionReady(delegation_id)` | Event: a background unit's result is recorded and waits for `completions()`. |
| `Session.close()` | Also stops every background unit; each still records its `interrupted` result (partial output) before `close` returns. A unit whose owner process died is recorded `unknown` on the next `open`/`resume` of any session in the profile. |
| `Session.side_question(text) -> str` | `/btw`: one answer from a fork of the conversation (the parent's next request byte for byte plus the fork prompt), tools denied, at most 3 requests; nothing stored. |
| `ChildSpec` (`SessionOptions.child`) | Internal to delegation: what makes a session a child (overlay, blocked toolsets, budget, lineage). |

## Judges

- `python3 scripts/contracts/capture.py check --only turns,db --hermes '/home/dev/workspaces/_refs/wt2/agent.sh /home/dev/workspaces/_refs/wt2/agent/.venv/bin/hermes'`: turns 36/36 and `db/state.db.sql` stay.
- `pytest tests/property/test_agent_* tests/integration/test_agent_* tests/e2e/test_core_oneshot.py`.
- Differentials: `HERMES_MAIN=/home/dev/workspaces/_refs/hermes-baseline HERMES_BASELINE="/home/dev/workspaces/_refs/b.sh
  <baseline venv>/bin/python" agent.sh .venv/bin/pytest tests/differential/test_agent_*.py tests/differential/test_model_recovery_vs_main.py`
  (without the two variables 16 tests skip silently; the venv is `oneshot.MAIN_BIN`'s).
- Compaction: one long scripted conversation through `main` and through `Session` with `fake_provider.py`, requests compared (`tests/differential/test_agent_compaction_vs_main.py`).
- Prompt surfaces: `contracts/fixtures/prompt_surface/` rendered through `hermes.agent.prompt` (`tests/integration/test_agent_prompt_surface.py`).

## Slices

| # | Slice | Judge | Budget | Done |
|---|---|---|---|---|
| A1 | `ask` channel, `QuestionOpened/Closed`, `ToolProgress`, `MessageStarted`, row uids; `clarify` handler | property (open once, close once, interrupt cancels), session integration, turns 36/36 | 500 | 49bc351ff6 |
| A2 | compaction to `main`: typed turns to the summarizer, appendices, iterative summary, fallback summary, cooldowns, notices, manual `/compress`, resumed compressed session | differential vs `main` on one long conversation; AC10/AC11 | 1,500 | 7a425eab40, f0657eb5b4, f08d4bfb86 (merged d458d9de72): 3/3 differential cases, AC10/AC11 + 3 broken variants; 1,497 lines + `_compacting.py` 224 |
| A3 | prompt context: context files, memory store + `MemoryProvider`, personalities, surface variants | 9 prompt surfaces match | 2,500 | partly: surfaces ac1307bb8c (9/9 prompts, 8/9 tool lists), personalities + context files vs main 91d5ab7bf5; `MemoryProvider` not yet |
| A4 | delegation: `delegate_task`, children, exactly-once delivery (CAS row), background, resume; fork for `/btw` and review | AC14 state machine | 3,000 | ledger 84afffd14d; `rw/agent-dlg`: join a20d0dd026, background 41fc260015, actions 539a0ab4ce, `/btw` fork f4d962d86c (review fork, groups, timeouts not done) |
| A5 | checkpoints (`/undo`, `/rollback`), iteration budget, queued input, titles, end-of-session | e2e per feature vs `main` | 2,500 | budget summary 7f041e397c; `Session.end`/reopen 35752ffdd5; `Session.undo` 40d7d2ef3e |

## Decisions

| # | Decision | Why |
|---|---|---|
| G1 | Questions are a handle (`OpenQuestion.answer`) given to one host callable, not a blocking call that returns the answer. | One shape serves a blocking REPL (answers inside the call) and an RPC server (answers later from `turn.respond`); an interrupt can close the question without the host's cooperation. |
| G2 | The question types live in `hermes.tools` (re-exported here). | Tools ask; `tools` sits below `agent` in the layer order. |
| G3 | The session serializes its sink. | A parallel round's tools report progress and ask from worker threads; the "one at a time, in order" promise must still hold. |
| G4 | The prompt names its host through an input (`prompt.types.Host`), probed when not given. | The snapshot surfaces were rendered on a non-WSL Linux host; a test passes that host instead of patching. |
| G5 | Messaging platforms' prompt hints are data (`prompt/platform_hints.json`, dumped from `main`'s adapter registry). | The text is the adapters' product content; the gateway lead's adapters can read the same file. |
| G6 | A personality is an overlay appended to each request's system message (`Transcript.overlay`), never stored. | `main` does the same (`ephemeral_system_prompt`); switching it changes no stored byte. |
| G7 | The skills index hides `teams-meeting-pipeline` outside teams/cron on every surface (intended difference from the snapshot, `contracts/intended/REASONS.md`). | Every real `main` session applies the channel gate; only the snapshot script skips it. |
| G9 | Delegation is rebuilt in `wt2/agent-dlg` (branch `rw/agent-dlg`) from `_refs/tmp/agent2/delegation-spec.txt`; delivery rides on `hermes.store.delegations.DelegationLedger` (84afffd14d): one row per unit, delivered by one compare-and-set (AC14 property, two broken variants). | Exactly-once by construction; the ledger is the shape `main`'s `async_delegations` table already has. |
| G8 | Compaction is rebuilt in a sub-worktree (`wt2/agent-cmp`, branch `rw/agent-cmp`) from the spec `_refs/tmp/agent2/compaction-spec.txt`, then merged. | It is the largest slice and independent of the rest. |

`Session.set_personality(name) -> str` (raises `UnknownPersonality`), `personalities(config)`: the overlay
the CLI's and gateway's `/personality` switch. `EndReason.BUDGET` now carries `TurnResult.text`: the answer
the model gave when asked to wrap up at `agent.max_turns` (print it like an answer).

For `rpc`'s `TurnHost` (rpc.md "Interfaces I need from core"): `message_started` is `MessageStarted.uid` (the
agent mints it; the reply row is stored under it, so `RowStored.uid` matches); `text`/`reasoning` are
`TextDelta`/`ReasoningDelta`; `tool_started`/`tool_progress` are `ToolStarted`/`ToolProgress`; `stored` is
`RowStored(row, message_id, uid)`; `ask` is the `Ask` callable (publish `prompt.opened` from `QuestionOpened`,
keep the `OpenQuestion` by `id`, `turn.respond` calls `answer(...)`, publish `prompt.closed` from
`QuestionClosed`); a user row's uid is `run_turn(..., uid=)`. A `Clarify` holds up to 5 questions where
`ClarifyPrompt` holds one: send one prompt per `Clarify` with its questions, or widen the wire type.

## Interfaces I added for others

- `hermes.tools.ask` (re-exported from `hermes.tools` and `hermes.agent`): the question and reply types.
- `hermes.tools.ToolContext.ask` / `.progress`: how a handler asks and reports (for the execution lead's approval gate).
- `hermes.tools.clarify:clarify`: the `clarify` handler (main's result shape and wording).
- `hermes.tools.SurfaceContext.assume_available`: an inspection build where every availability check passes.
- `hermes.tools.registry.PLATFORM_TOOLSETS`: default toolsets for every platform `main` knows (data).
- `tests/e2e/fake_provider.py`: `measured=True` / `--measured` usage, `--aux-text`.
- `hermes.store.delegations.DelegationLedger` (dispatch, complete(state), record_partial, running, pending, claim, claim_all, record_subagent, subagent) over `async_delegations` / `resumable_subagents`.
- `hermes.tools.ToolContext.delegate` and `hermes.tools.delegate:delegate_task`: the tool hands its call to the conversation's delegation.
- `hermes.model` accumulator keeps a valid call's argument text as the model wrote it (the agent resends `canonical_arguments`; handlers read the written key order).
- `tests/differential/routed_provider.py`: one script per conversation (children), `$SUBAGENT` in a step; `oneshot.run` takes such a mapping.
- `hermes.store.SessionStore.rewind`, `.reopen`.
- `tests/differential/oneshot.py`: run one `-z` conversation through `main` and through this tree.
- `hermes.store.MessageRecord.display_metadata` (read and written by `SessionStore`): a user row's parts (round 4).
- `hermes.agent.UserMessage`, `Typed`, `Relayed`: what `Session.run_turn` takes besides a `str` (round 4).

## Line counts

| After | agent |
|---|---|
| start (4016b2e6db) | 2,934 |
| after merges (d458d9de72) | 6,544 (compaction 1,497, delegation 1,554) |
| A4 delegation (f4d962d86c) | +1,554 in `agent/delegation/` (+120 lines of `texts.json`), ~60 in session/_open/_turn/events |
| round 2 before the restart (79cf6a64a8) | 9,507 |
| round 2 after the restart (6808b3c5f4) | 12,137 (+2,995 / -259 since 79cf6a64a8: review 627, compaction leftovers ~720, delegation leftovers ~490, memory provider, context breakdown, one-shot report, verifier) |
| round 3 resumed (6fe434b8e8) | 13,305 of the 17k budget (`wc -l` over `src/hermes/agent/**/*.py`): +818 since 9db60e69fa (memory hooks, tool pictures, guardian, lazy roots). Largest `session.py` 753, `checkpoints/store.py` 644, `_turn.py` 553, `memory.py` 552: none over 800, nothing to split. |
| round 3 (9db60e69fa) | 12,487 of the 17k budget (`main` branch's copy of the package: 7,036). No file over 800 lines (largest `session.py` 725, `checkpoints/store.py` 653, `_turn.py` ~535): nothing to split; `session.py` is the one to watch (memory wiring goes to `memory.py`). |

## Progress log

- Start: merged `rewrite/first-principles` (4016b2e6db).
- 49bc351ff6 A1: ask channel, events, uids, clarify; property test with two broken variants (`_refs/tmp/agent2/broken/`).
- ac1307bb8c prompt surfaces; 91d5ab7bf5 personalities + context files differential (80 trees); 7f041e397c budget summary differential (3 cases).
- Compaction spec from `main` written to `_refs/tmp/agent2/compaction-spec.txt` (runs in `_refs/tmp/agent2/runs/`).
- A4 in `rw/agent-dlg`: join path a20d0dd026 (differential vs main, 4 cases, every request equal), background +
  completions 41fc260015 (frame equal to main's literal; AC14 through the real loop, broken variants in
  `_refs/tmp/agent2/dlg/broken/`), list/steer/stop/continue 539a0ab4ce, `/btw` fork f4d962d86c.

## Round 2 (2026-12-11): progress

- c8c1ba8ed4, a63c3f6b8a item 1, AC10 `TWICE`: a request whose only copy rides on the summary row (merged after
  the end marker, `_place`'s forced layout) was summarised away by the next compaction of the turn. `main` loses it
  too (run on `main`'s compressor: `_refs/tmp/agent2/r2/probe/main_twice_probe.{py,out}`; merged and steer layouts
  lose it, the framed one keeps it); recorded in `contracts/intended/REASONS.md`. Fix: `_assemble._in_flight` reads a
  request carried on a summary row, a steer never stands for its turn's request, the restatement goes after the end
  marker ahead of a carried steer (or, after an assistant summary, ahead of the steer row). Generator widened (steers
  sent while a round runs, an overflow on a turn's first call, up to 4 rounds); pinned `THRICE`, `STEERED`,
  `STEERED_LATE` (found by the widened generator), `FAILED_FIRST`; broken variants `_refs/tmp/agent2/r2/broken/`.
- d52c61edf7 merged `rw/model` (its run 3 changed my call site: `Caller`, `RouteChanged`, reasoning on rows).
- ea7ca38174 item 2 (see "Model calls" and the ladder table). Found and fixed in `hermes.model.wire.chat`: the chat
  stream dropped `reasoning_details` deltas (merged as `main` merges fragments). For the model lead: with no effort
  configured, `main` sends AI Gateway no `reasoning` object where the model layer sends `{"enabled": true, "effort":
  "medium"}` (the differential pops it); `main`'s OpenCode affinity key for a gateway-hosted conversation is
  `gwk_<hash of the gateway session key>`, ours the session id (opaque either way, normalized).
- Run differentials through the wrapper (`agent.sh`): its PATH decides the prompt's toolchain line and deferred tools.
- Helpers: `rw/agent-ckpt` (checkpoints, spec `_refs/tmp/agent2/r2/checkpoints-spec.md`, merged c6477e3962),
  `rw/agent-img` (attachments, spec `_refs/tmp/agent2/r2/attachments-spec.md`, merged 774c2c2788), `rw/agent-dlg2`
  (delegation leftovers), `rw/agent-cmp2` (compaction leftovers, `budget_warning_ratio`).
- 87e3777c3b redirect (differential vs `main`'s `AIAgent.redirect`, 4 cases; `main_redirect.py` drives `main`
  in-process). Found in `hermes.model.client`: a cancel could not cut a stream whose response took the socket over
  (`Connection: close`): the turn waited for the stream to end (evidence `_refs/tmp/agent2/r2/evidence/redirect-cut-broken.txt`).
- 98c84fc9df host context + chat columns; 7df7ab755f uids kept through compaction (`Catalog.messages` now reads
  `active = 1 OR compacted = 1`, summaries excluded; rpc can show archived history), failed-turn notice (differential
  vs `main`, 3 cases), COMPRESS adopts a window the provider states (`main`'s `_adopt_provider_context_limit`, kept in
  `context_length_cache.yaml` via `hermes.model.remember_window`); 6e61c21daa steer uids + turn lease; 774c2c2788
  images; 79cf6a64a8 titles, rewind, route.
- For the rpc lead: pass `uid=` to `steer` and drop `_adopt`; read `SteersLanded`; `redirect` is real; show the
  `failed_turn` row (it arrives as a `RowStored` assistant row); call `run_turn(..., images=)` with staged paths.
  For the gateway lead: render the session-context block into `SessionOptions.context` (or `set_context`), pass
  `SessionOptions(user_id=, chat=ChatColumns(...))`. For the cli lead: `Session.rewind` replaces the descending
  `undo` loop; print `ImagesAttached`/`ImageNoted` lines; `/rollback` and `hermes checkpoints` calls (checkpoints table).
- Not matched yet (noted): `main` merges a failed turn's request with the next one before sending (ours sends two user
  rows); a redirect does not ask a running foreground command to yield; compaction copies lose `display_kind`.
- 02:47 host restart. Resumed: items 1, 2, 3 are all committed (last 79cf6a64a8). `rw/agent-cmp2` and `rw/agent-dlg2`
  were created at 02:46 from 79cf6a64a8 and never committed (no work lost on disk; their item-4 slices restart from
  zero). `rw/agent-ckpt`, `rw/agent-img` have nothing ahead of `rw/agent`. Fresh run of every judge at 79cf6a64a8
  before merging main: logs in `_refs/tmp/agent2/r2/resume/pre-*.txt`.
- 461a8e25d2 merged `rewrite/first-principles` (5 files, none in `hermes.agent`, no lock change). Helpers restarted
  from it: `rw/agent-dlg2` (independent_completions, child_timeout_seconds, routing keys, images to children; from
  `delegation-spec.txt`), `rw/agent-cmp2` (sampling over 160K, skill markers, images in compaction,
  `budget_warning_ratio`; from `compaction-spec.txt`). Mine meanwhile: `-z --usage-file` / `--checkpoints` (cli ask),
  then the `MemoryProvider` seam.
- **GREEN, mergeable: 461a8e25d2** (= 79cf6a64a8 + main; no `hermes.agent` file differs). Fresh runs after the
  restart: property + integration + e2e oneshot all pass (2 xfail); differentials `tests/differential/test_agent_*.py`
  all pass, `test_model_recovery_vs_main.py` 15/15 with `HERMES_MAIN`, context files with `HERMES_BASELINE`
  (both env vars, else they skip: see Judges); compaction 3/3, delegation all cases; 36 of 36 scripted turns (MATCH
  37 of 40, the 3 missing db files are the known base). AC10 `TWICE` fixed in c8c1ba8ed4 (+ a63c3f6b8a),
  `ac10_repro.py` shows the request restated after the end marker. Logs `_refs/tmp/agent2/r2/resume/pre-*.txt`.
- 228796a871 `-z --usage-file` (main's report), `-z --checkpoints`, main's turn-completion explainer
  (`TurnResult.exit_reason` = main's `turn_exit_reason`; a capped one-shot exits 2 as main). Judge
  `tests/differential/test_agent_oneshot_vs_main.py` (7). Found while judging, not yet built: main's
  "File-mutation verifier" footer (a failed `write_file`/`patch` named under the reply); main names a one-shot
  session `local-<sha256>` (persistence's local binding), ours a timestamp id; the model layer's `Usage` has no
  cache-write count and no price table (cost reported "unknown" as main does for an unpriced model).
- 495c37439d main's file-mutation verifier footer (differential cases in `test_agent_oneshot_vs_main.py`, MF1 property
  with 2 broken variants). **GREEN, mergeable: 495c37439d**: unit 92 + 2 xfail, 36/36 turns, every agent differential
  52/52 with `HERMES_MAIN`/`HERMES_BASELINE` set (log `_refs/tmp/agent2/r2/resume/diff-495c37439d.txt`, run in a
  separate worktree `wt2/agent-test` so edits cannot leak into the run).
- 4ca576b5b0 `Session.context_breakdown()` (cli's `/context` ask). Found: `main` prices rows as it holds them in
  memory (`reasoning: None`, `finish_reason`, `call_id`, `response_item_id`, tool `name`/`tool_name` in each repr);
  our compaction trigger's whole-request estimate (`rough_rows` over our rows) prices less than `main`'s for the
  same conversation (about 20% on short rows). Only the no-reading path is affected; next round (compaction).
- Model lead's Bedrock title note: waits for rw/model fcbb994bec to reach main (`complete(stream=False)` raises on
  Bedrock before it); then `stream=route.api_mode in (ApiMode.ANTHROPIC, ApiMode.RESPONSES)` in `_open.title`.
- `MemoryProvider` spec from `main`'s code: `_refs/tmp/agent2/r2/memory-provider-spec.md`.
- eedbb5339e the `MemoryProvider` seam (core hooks; the rest listed in the interface table as not yet).
- c72df585d9 the first "not matched" item: after an unanswered turn the next request joins the two typed messages as
  `main` does (`test_agent_unanswered_vs_main.py`). Still not matched: a redirect does not ask a running foreground
  command to yield; compaction copies lose `display_kind`.
- From tools/model (section below), waiting on rw/model reaching main: `AssistantTurn.partial` continuation stubs,
  `on_delta=None` where nothing displays the stream (one-shot). Multimodal tool results wait on a `ToolOutcome`
  parts field from tools (yes, add it first).
- c72df585d9 broke AC3's "compaction is the only rewrite" on purpose (main rewrites the unanswered request when it
  joins it): property and the failed-turn test updated, 80d68f9cb3.
- b28b246b19 merged `rw/agent-dlg2` (15d98091d4 independent_completions, bc89d24505 child_timeout_seconds,
  0304f4b1c5 child routing keys, 49965732b9 images to children; judges: `test_agent_delegation_background_vs_main.py`,
  `test_agent_delegation_routing_vs_main.py`, `-z` cases `budget_warning` / `images_native`, properties
  `test_agent_delegation_groups.py`, `test_agent_delegation_window.py` with broken variants under `_refs/tmp/agent2/dlg2/`).
  Its notes for later: after a fallback `main` rewrites the prompt's `Model:` line, we do not; `browser_exec`'s
  description changes on a vision route in `main`; no session sends 1h cache markers or `max_tokens` yet (children
  must drop 1h to 5m when that lands); not done: `delegation.request_overrides`/`api_mode`/`backend`, main's
  refusal when a named provider ignores `base_url`, the image read guard, a mid-stream stall heartbeat.
- Helper `rw/agent-rev` (review fork) started from b28b246b19.
- b91e908913 merged `rw/agent-cmp2`: 28391e6f3a summariser input sampled to 160K, c757e5aa44 skills through
  compaction (`[SKILL_PRUNED: ...]`), 79e2b4803f pictures through compaction (flat per-route image price, newest 3
  screenshot results kept), eca61556d1 `agent.budget_warning_ratio`. Judges: conversations through `main` and
  `Session`, `main`'s compressor in-process (`tests/differential/main_compressor.py`, 8 cases), the budget
  differential (6 cases), four properties with broken variants under `_refs/tmp/agent2/cmp2/broken/`. Intended
  difference (REASONS.md): a skill stranded on a merged summary row keeps its marker (`main` drops it;
  `_refs/tmp/agent2/cmp2/ghost/main_repro.txt`). Not done: learned image price vs `main`, kanban-worker budget
  defaults, image eviction of tool results on the way out, reusing an archive read back; the whole-row trigger
  estimate still omits keys `main` counts (same finding as 4ca576b5b0).
- 856d420112 merged `rewrite/first-principles` again (cli round 3, tui, desktop; no `hermes.agent` file, no lock change).
- Open: the delegation differential's `budget_warning` case fails here on `rw/agent-dlg2`'s own head too: `main`'s
  child is never warned (no steer in its second request, none in its live log, 33 s and 45 s replies), ours is.
  Marked xfail with the reason (192245e341); evidence `_refs/tmp/agent2/r2/bw/`. Instrumented `main`
  (`_refs/tmp/agent2/r2/bwprobe/`): in the `-z` process `ChildRun.wait_liveness_aware` is never entered for this
  child, so `main` runs it elsewhere (a worker) or skips the window there. Next: find that path before claiming
  the warning matches `main` anywhere.
- **GREEN, mergeable: 192245e341** (main 856d420112 + dlg2 + cmp2 merged): unit pass (2 xfail), 36/36 turns,
  differentials 84 passed + 1 xfail (`budget_warning`, open above), logs `_refs/tmp/agent2/r2/resume/*-192245e341.txt`.
- 6808b3c5f4 merged `rw/agent-rev` (0a1d003039 the background review, a94ca33ba7 RV1-RV3 + integration): judge
  `tests/differential/test_agent_review_vs_main.py` (6 cases vs `main`'s `AIAgent` in-process; the skill write xfail
  until a `skill_manage` handler exists), properties RV1-RV3 with broken variants `_refs/tmp/agent2/rev/broken/`.
  Three long scripted tests now set `auxiliary.background_review.enabled: false` (the default-on review would take
  their scripted replies, as in `main`). Not done: routed review model, usage to the parent, pending memory writes
  (`/memory pending`; refused fail-closed instead), the summary request at the fork's cap.
- **GREEN, mergeable: 6808b3c5f4** (everything above): unit pass (2 xfail), 36/36 turns, differentials 90 passed +
  2 xfail (`budget_warning` open; the review's skill write waits for a `skill_manage` handler), logs
  `_refs/tmp/agent2/r2/resume/*-6808b3c5f4.txt`. Judge script: `_refs/tmp/agent2/r2/judge.sh` (runs in `wt2/agent-test`).
- Next round: the open `budget_warning` path in `main`; memory provider's remaining hooks; the whole-row estimate
  keys `main` counts (trigger); `Turn.call` `on_delta=None` for one-shots and partial-reply continuation once
  rw/model lands; multimodal tool results once tools adds parts; Bedrock title streaming; `/context all` details
  and the prompt-cache line; after a fallback `main` rewrites the prompt's `Model:` line.
- Review fork spec: `_refs/tmp/agent2/r2/review-fork-spec.md` (`main`'s background review is on by default, every
  10 user turns / 10 tool iterations; next helper).

## Round 3 (2026-12-11, restarted after the usage stop): progress

- e2b3421d26 merged `rewrite/first-principles` into 6808b3c5f4. Conflicts, each kept both intents:
  `_open.py` (plugins on `Setup` beside the memory provider and the child route; `prompt()` takes both the
  memory-provider block and `plugin_sections`), `prompt/build.py` (`Extras` has both; order skills, memory, memory
  provider, plugin sections, as `main`'s `system_prompt.py:826`), `session.py` (`_hook_turn` beside `_recalled`
  and the lease; plugin `session.end` fires before the memory provider's shutdown), `tools/types.py` (`mutations`
  and `hooks`), `model/client.py` (the model lead's cut and `stream=` parameter win; mine was the same fix),
  `tools/exec/terminal.py` (the tools lead's rewrite; the checkpoint hook runs once the start directory is known,
  identical to rw/rpc's e9cb7764e7 resolution), REASONS.md (every row of both, the four duplicated rows once).
  Found by ty after the merge: `rpc/_agent.py`'s `**({"images": ...})` call against the new `parts=`; now
  `images=images`. rw/rpc holds two fixes in my area (ffb2561379 `_turn._redirected` uid; c7faa9c75d
  `Catalog._SHOWN`): not merged here, a trial merge takes both cleanly, noted in `plans/rpc.md`.
- d34f18a157 the gateway's `/stop` race (a stopping turn counted as running, so `/new` right after `/stop` skipped
  the confirmation; `main` clears it at once): `Commands.stopping`. Loopback tests: interrupt mode now redirects
  (gateway D6), a chat photo reaches a vision route as an image part (fails with no images passed:
  `_refs/tmp/agent2/r3/broken/photo-broken.txt`). **MERGE POINT.**
- Helpers started from d34f18a157: `rw/agent-est` (item 3b, the trigger estimate; spec
  `_refs/tmp/agent2/r3/estimate-spec.md`), `rw/agent-timg` (tool results with images; spec
  `_refs/tmp/agent2/r3/tool-images-spec.md`). Next helper when one returns: memory-provider hooks
  (`_refs/tmp/agent2/r3/memory-hooks-spec.md`).
- Mine, in the worktree, being judged: plugin hooks `turn.start` (context on the model's copy after the recall),
  `model.request/response` (`_hooks.Fired`, around `Turn.call`), `subagent.start/end` (`delegation.calls._entry_of`),
  `approval.request/response` (person-asked only, from `Asking`; guardian/policy decisions are the tools gate's);
  Bedrock titles unstreamed; one-shot `on_delta=None` (children still stream); length continuation
  (`_turn._continue`, `joined`); one-shot sessions named `local-<64 hex>` with `main`'s chat columns.
- 6377a9db2c item-2 bindings committed (unit suite green on the worktree; full judges running in `wt2/agent-test`,
  log `_refs/tmp/agent2/r3/judge-6377a9db2c.txt`). Next: item 4 live runs (`tests/integration/test_agent_live.py`,
  opt-in `HERMES_LIVE=1`; evidence `_refs/tmp/agent2/r3/live/`), models `deepseek/deepseek-v4.1-flash`,
  `rekaai/reka-edge` (16K window) from OpenRouter's public list.
- eda856480f item 4, live (OpenRouter, `deepseek/deepseek-v4.1-flash` and the 16K `rekaai/reka-edge`; evidence
  `_refs/tmp/agent2/r3/live/*.json`, no key in it): all six pass. Parallel: two `read_file` calls in one reply,
  answered "42"; event order RowStored(user), MessageStarted, ReasoningDelta..., RowStored, UsageReported,
  ToolStarted x2, (RowStored, ToolFinished) x2, MessageStarted, ...; usage arrives once per reply after its row is
  stored (as the fake script does); no empty text deltas reach the sink. Reasoning: shown as `ReasoningDelta`,
  stored (`reasoning`, `reasoning_content`, `reasoning_details` all set) and sent back on the next request; "391"
  then "392". Interrupt after the first text delta: the turn ended INTERRUPTED 14 ms later and the next turn
  answered. Two children: one `delegate_task` call with two tasks, both words came back. Compaction (window 24K,
  threshold 0.5): one real compaction (estimate 21,329 -> 14,738; the provider then counted 14,718), the vault code
  from the first turn answered after it. Overflow: the provider's 400 classified `context_overflow`, COMPRESS tried
  twice (a single huge message cannot shrink), the turn ended with `main`'s "grown too long" words and the
  failed-turn notice. What the fake script differs in: call ids `call_1` vs real `call-<uuid>` (nothing depends on
  the shape); real tool-call replies carry reasoning and no text; real usage reports `cache_read_tokens` from the
  second request on (the fake reports it only with `measured=True`). Nothing in the code needed changing.
- 5db31b9301 continuation ceiling: no nudge left unanswered; a one-shot prints a still-cut reply and exits 2 with
  `main`'s report flags. `test_agent_continuation_vs_main.py` 5 cases vs `main` (drop-text, drop-text-reset,
  dropped call, output cap once, output cap every time). Broken variant: the code before 6377a9db2c printed only
  "Half an ans" (`_refs/tmp/model/r4/drop-text.txt`).
- c69d9bfb0b merged `rw/agent-est` (c41eea7590, item 3b): the trigger prices rows as `main` does (`as_main()`,
  `request_tokens(sent=True)`, `Gauge.reading(turn_start)`); exact on 4 conversations except three turn-start
  figures within 0.33% (`main` prices the provider's argument text, we the canonical form); judge
  `tests/differential/test_agent_trigger_estimate_vs_main.py` (fails on the old pricing:
  `_refs/tmp/agent2/r3/est/old-pricing-test.txt`). Not matched: stale reasoning on routes that drop it (no route
  facts in the estimator). Helper `rw/agent-mem` started from c69d9bfb0b (memory-provider hooks).
- Line count after c69d9bfb0b: see "Line counts" (item 5).
- Judges at 6377a9db2c (`wt2/agent-test`): unit pass; turns 36/36, MATCH 37 of 40 (known 3); differentials 98
  passed, 1 xfail (`budget_warning`), including `test_model_recovery_vs_main.py` with the one-shot's
  `on_delta=None` (logs `_refs/tmp/agent2/r2/resume/*-6377a9db2c.txt`). After it: 5db31b9301, c69d9bfb0b (est),
  439904a06b (`/context` uses `as_main`, context + estimate differentials 6/6), 409b81dbd9 (nudges hidden),
  9db60e69fa (continuation differential: 4 pass + the dropped-call xfail).
- Merging `rw/agent-timg` (60b4516973 agent side: `ToolOutcome.parts`, `ToolContext.pictures`/`turn_images`, the
  turn decides per row as `main`'s `_tool_result_content_for_active_model` and remembers a refusal;
  `vision_analyze` native path; 243d4f1fb2 computer_use, browser_exec and MCP return pictures; judge
  `tests/differential/test_agent_tool_images_vs_main.py`, vision and text routes equal `main` incl. resume; MCP
  case strict xfail). Conflicts in `_turn.py`/`session.py` (`Turn` fields): both kept. Open from it: MCP hub never
  reaches a `Session` (`ToolContext.mcp` unset: MCP tools are absent from conversations; tools/agent seam); no
  `<untrusted_tool_result>` wrapper anywhere (`main`'s `agent/tool_dispatch_helpers.py:561-584`, needs an owner);
  `vision.max_calls_per_image` default 3 in children; computer_use on a non-vision model (side description);
  dropping history images on overflow (`turn_overflow.py:283`); only the chat wire compared.
- 097102369c merged `rw/agent-timg` (unit suites + loopback green on the merge). Merging `rw/agent-mem` (ee7610f4b3):
  `on_memory_write` (single and batched, patch as replace, never a refused/staged write; from the turn's tool
  hooks, so never the review fork or a child), `on_pre_compress` (`main`'s "MEMORY PROVIDER CONTEXT" block,
  redacted, 6000 chars), `on_delegation`, `on_session_end` then `shutdown`, the unavailable notice as a new
  `MemoryUnavailable` event (once per home and process, `<home>/state/memory_notices.json`), redaction of what a
  provider gets, an echoed `<memory-context>` scrubbed from the reply and deltas. Fixed on the way: the summariser
  got the recall fence (`main` sends the typed words); `on_turn_start`'s turn count restarted on resume. Judge
  `test_agent_memory_provider_vs_main.py` 11 passed; each hook unwired fails its case (`_refs/tmp/agent2/r3/mem/unwired/`).
  Two REASONS rows (one-shot calls `on_session_end`; the notice's once-per-home file). Not built: checkpoint API v2
  of `on_pre_compress`, `on_session_switch`, `sync_turn(messages=, turn_author)`, `/skill` scaffolding stripped from
  the query. For cli/rpc/gateway: print `MemoryUnavailable(text)`.
- 679808dd7c merged `rw/agent-mem` (unit suites green on the merge; one timing flake in
  `test_undo_names_the_files_the_undone_turns_changed`, git's whole-second snapshots under load, 4/4 on rerun).
  Seam suites at 679808dd7c: only the two `test_cli_slash_registry` failures `main` has
  (`_refs/tmp/agent2/r3-seams-679808dd7c.txt`). Full judges running in `wt2/agent-test`
  (`_refs/tmp/agent2/r3/judge-679808dd7c.txt`, `r2/resume/*-679808dd7c.txt`).
- Open for the next round: `budget_warning` (round 2's xfail); the dropped-call nudge names the call id (model lead
  ask); approval hooks for the guardian's and policy's decisions (tools gate); MCP hub never reaches a `Session`;
  `<untrusted_tool_result>` wrapper; memory `on_session_switch`, `on_pre_compress` checkpoint v2; hosts print
  `MemoryUnavailable`; history hides `display_kind = hidden` rows (rpc); `hermes chat` sessions' chat columns (cli);
  after a fallback `main` rewrites the prompt's `Model:` line; `/context all` details and the prompt-cache line.

## Asked by gateway (run 2, 2026-12-10)

Two things the messaging gateway needs from `hermes.agent`; the gateway and rpc side are built against them
(`hermes.rpc` `Job.redirect`, `Receipt.status == "redirected"`) and fall back to today's behavior until they land.

1. `Session.redirect(text) -> bool`, from any thread, `main`'s `AIAgent.redirect` (`agent/interrupt_control.py:383-443`):
   - False when no turn runs, the text is blank, or an interrupt is already pending (the host then interrupts and
     queues the text as the next turn, which is what the gateway does today).
   - While a tool runs: same as `steer(text)` (lands after the tool results; `main` also asks a foreground terminal
     command to yield to the background registry).
   - While a model request streams: cancel only that request (not tools, not children); keep committed messages;
     the partial text is dropped (partial reasoning kept as context in `main`); append *text* as a real user row
     (a second redirect before the retry appends `"\n\n[Additional user correction]\n" + text` to the same row);
     the loop requests again in the same turn. The turn's `TurnResult` and its final reply belong to that turn.
   - The user row's uid: take it as an argument (`redirect(text, uid=)`) like `run_turn(uid=)`, so rpc stores the
     redirect under its request id (today `_adopt` patches steer rows afterwards).
2. The messaging session-context block (`main`'s `build_session_context_prompt`, `gateway/session.py:393-480`;
   judge `contracts/fixtures/prompt_surface/` telegram and discord surfaces) as a `SessionOptions` input. The
   gateway will pass a frozen value: `SessionContext(platform, chat_name, chat_type, thread_id, user_name, shared,
   connected: tuple[str, ...], homes: tuple[(platform, chat_id, name)])`; the agent renders the lines in `main`'s
   words and pins them in the prompt snapshot. If you prefer the gateway to pass the rendered text, say so here and
   the gateway renders it (it owns the platform labels).
- d458d9de72 merged compaction (rw/agent-cmp) and delegation (rw/agent-dlg; fast-forward d997c71f20). Stored tool-call arguments are now the provider's text; requests send the canonical form (matches `main`).
- Not done (next): `MemoryProvider` seam (prefetch fenced into `messages.api_content`, sync_turn, provider tools, on_pre_compress); checkpoints (`checkpoints/store` shadow git, `/rollback`); titles (instant derived + aux upgrade; needs `max_tokens`/`response_format` on `ChatRequest` from the model lead); background review fork; delegation leftovers (independent_completions, child_timeout, routing keys, images to vision children); compaction leftovers (sampling over 160K, skill markers, images); `budget_warning_ratio`; busy-input modes are host policy (interrupt/queue/steer over `Session`).
- 724b75012a: differential suite at HEAD: 11/11 (`tests/differential/test_agent_*.py`, log `_refs/tmp/agent2/final-diff.txt` before this fix: 10/11, the one failure a test normaliser); capture turns 36/36, MATCH 37 of 40 (3 db files MISSING, known base).
- Sub-worktrees `wt2/agent-cmp` and `wt2/agent-dlg` are fully merged; they can be removed.
3. Images a chat user sends arrive as `Send.attachments` (rpc stages them under `<home>/attachments/<id>/`, the
   gateway saves the original in `cache/images/`). `main` sends them to a vision model as image content in the user
   message (`agent.image_input_mode: auto|native|text`; `text` and non-vision models get `vision_analyze`'s
   description, `gateway/run_inbound.py:1940-1985`). Today `hermes.rpc._agent.AgentEngine.run` ignores
   `job.attachments`, so the model never sees a chat's image: `Session.run_turn(text, ..., images=)` (or an
   attachment list) is what the gateway needs.

## From the overall lead (2026-12-10, after merging rw/agent, rw/model, rw/rpc onto main)
- `_compacting.py` built its summariser route with `Route` fields the model lead removed (fixed on main; see plans/model.md).
- rpc round 3 added `titles.py`, `failures.py`, `failures.toml`, `Session.title`, `Session.cwd`, `TurnResult.notice` in your
  package: they are yours now. Open: compaction's kept tail must keep each row's original message uid (history shows it twice),
  store the failed-turn notice row, `Session.redirect(text)` and the messaging session-context block for the gateway,
  chat columns at session creation, `steer(text, uid=)`.
- **FIRST for the next agent round: a real counterexample.** `tests/property/test_agent_compaction.py` AC10 with
  `@example(turns=TWICE)` fails on main and on `rw/agent` alike ("the request is gone"): a first compaction restates the
  turn's request at the end of the summary row; a second compaction in the same turn (answering a context-overflow 400)
  summarises that row away without restating it, so the request leaves the conversation and the summary ends "respond to
  the message below" with nothing below. Check what `main` does in this exact case (repro: `_refs/tmp/ac10_repro.py`);
  a lost request is a defect either way, so fix it and record it if `main` has it too.

## From cli (round 3, 2026-12-11)
- `-z --usage-file`: main honors it (JSON usage report, `hermes_cli/oneshot.py` `_write_usage_file`, written even on
  failure); `hermes.agent.oneshot` refuses it (exit 2). The cli passes the flag through.
- `/context` waits for a read-only breakdown from the session (main's `agent/context_breakdown.py`: prompt tiers
  without the skills index and memory blocks, tool/subagent schema tokens, the usage-anchored reading, context files).
- `Session.redirect` (busy-interrupt scenario); main stores chat sessions as `source='local'` (created_source `cli`).

## From model (round 2, after the restart, 2026-12-11)
- Session titles (`_open.title`, 79cf6a64a8): the request matches what `main` sends on 9 of 10 routes
  (`tests/integration/test_model_title_wire.py` builds it the same way). Bedrock does not: `main`'s side client calls
  non-streamed `/converse`; `stream=route.api_mode is not ApiMode.CHAT` streams it (`/converse-stream`). Use
  `stream=route.api_mode in (ApiMode.ANTHROPIC, ApiMode.RESPONSES)`; `complete(..., stream=False)` takes Bedrock since
  rw/model fcbb994bec (it raised ValueError before).
- Since fcbb994bec `auxiliary_request(config, task, main)` gives "auto" side tasks the conversation's own model, as
  `main` does (it gave the provider's cheap side-task model). Titles take the cheap one only with
  `auxiliary.title_generation.prefer_fast_model: true`. Compaction's summarizer route changes with this.

## From tools (2026-12-11, `rw/tools` c484f8152b, not yet on rewrite/first-principles)
- Multimodal tool results: `main`'s computer_use, MCP image results, vision/browser screenshots return
  `{"_multimodal": True, "content": [text, image_url], "text_summary"}` and the tool message carries the image. Here
  `ToolOutcome.content` is text only, so the model gets a screenshot path, not the image. Needs a `ToolOutcome` parts
  field (tools) and `Transcript.add_result` + store + model wire support (agent/model). Not started; say if you want
  tools to add the field first.
- `ToolContext.guardian`, `state.close()`, `exec.completions(state)` asks from the earlier round still stand.
- Partial replies (rw/model, next commit after 1a44f7b74f): `AssistantTurn.partial` is True when the stream ended
  before the reply did (`main`'s partial-stream stub): `finish` is LENGTH, `text` is what arrived, `tool_calls` is
  empty and an unclosed call is named in `truncated`. `main` then continues: it stores the partial assistant row
  and sends a user row `session_rules/turns.py` `_LENGTH_CONTINUATION_NETWORK_STUB` ("[System: The previous response
  was cut off by a network error mid-stream — ..."; for a dropped call the `_LENGTH_CONTINUATION_DROPPED_TOOLS_PREFIX`
  variant; for an output-limit LENGTH `_LENGTH_CONTINUATION_OUTPUT_LIMIT`), and the final answer is the parts joined
  ("Half an ans\nhello there" at a stand-in; `_refs/tmp/model/r4/drop-textm/main/requests.jsonl`). Today the turn
  ends on the partial text, and a partial with `truncated` takes the truncated-call restart.
- `Turn.call` passes `on_delta=self.emit` always; the model layer now counts text as on the reader's screen when
  `on_delta` is given (a broken stream is then not resent, it would repeat the text). `main`'s `-z` has no live
  display, so there it resends; pass `on_delta=None` where no display streams (oneshot) to match.
- New notices: `Dropped` (a `Waiting` subclass: buffered like a backoff) and `Rebuilt` (shown at once, `main`'s
  "🔁 Transient ... rebuilt client, waiting Ns before one last primary attempt.").

## From desktop-ui (round 2, 2026-12-11)
- **Stored failed turn:** a turn that fails or is interrupted leaves nothing in the transcript, so after a reload (or
  for a second window) the failure text and the "Response stopped" marker are gone; main stores a `failed_turn` row
  that its desktop draws. Asked: a stored row (role `system` or a part kind) the rpc can page like any message.
- **Attachments into the turn:** the desktop attaches files through rpc (`attachments.add_path`/`put`), but nothing
  hands them to `Session.run_turn`; main's desktop wrote `@file:<path>` references that the agent's context references
  inlined. Either accept attachments on `run_turn` or implement `@file:`/`@image:`/`@url:` context references.

## From rpc (round 4, after the usage stop, 2026-12-11): what of `rw/agent` is on `rw/rpc`, and how

- One merge, no cherry-picks: e9cb7764e7 merged `rw/agent` at **192245e341** into `rw/rpc` (everything through
  `Session.rewind`, `steer(uid=)`, `redirect`, failed-turn rows, uids kept through compaction, images). Not on `rw/rpc`:
  your four later commits (0a1d003039, a94ca33ba7, 51df2c6289, 6808b3c5f4: background review) and your round-3 merge
  e2b3421d26. My resolutions in that merge (against main c4491cc3a2, older than yours): `model/client.py` kept the model
  lead's cut; `tools/exec/terminal.py` runs the checkpoint hook once the start directory is known
  (`_before(ctx, command, cwd)`); `REASONS.md` both tables. **Yours win**: when your merge is on main I merge main
  and take your side of those files.
- My own edits in your area and the stores/tools packages, after that merge (each applies cleanly onto `rw/agent`
  e2b3421d26, checked with `git apply --check`; patches in `_refs/tmp/rpc/r4/patches/`):
  1. `agent-redirect-uid.patch` (ffb2561379, `_turn._redirected(..., uid)`): the reply a redirect cut is stored under
     the uid its `MessageStarted` announced (a client merging by id showed it twice). Judge:
     `tests/e2e/test_rpc_history.py::test_a_redirect_keeps_the_cut_replys_identity` (broken variant
     `_refs/tmp/rpc/r4/broken-redirect-identity.txt`). Please take it into `rw/agent` (yours to own).
  2. `store-catalog-shown.patch` (98ae8354dc + c7faa9c75d + ad558dab84, `hermes.store.catalog`): `StoredMessage.display_kind`,
     and `Catalog.messages` shows each uid once at its first row (`_SHOWN`; a compaction's carried copy sits later
     and may be a stub). Judge: `tests/e2e/test_rpc_history.py::test_history_after_compactions_shows_each_message_once`
     (broken `_refs/tmp/rpc/r4/broken-history-order.txt`).
  3. `tools-approval-timeout.patch` (98ae8354dc, `hermes.tools.ask.Approval.timeout`, the gate fills it from
     `approvals.timeout`): not in your seven files.
- Nothing else of mine touches `hermes.agent` or `hermes.store`. Any further fix there comes as its own small commit,
  listed here. I merge main only after the overall lead has landed your merge point.
- Asked (from the desktop lead through rpc): a failed turn's structured cause on `TurnResult` (the model layer's
  error as `main`'s error card reads it: layer, code, provider, provider label, model, auth kind, resets_at), so
  `turn.finished` can carry `failure{...}` beside the text. And: rpc will call `Session.on_review` once your merge
  is on main (a `notice` with `ReviewSaved.summary`).

- compat (2026-12-11, from doctor on real homes): compaction ignores `auxiliary.compression` (a real home sets it).
- compat (2026-12-11): `Session.open` lets `SchemaMismatch` from `open_state` escape as a traceback (every real home:
  state.db v34). Core is adding the upgrade; a one-line refusal naming the file would be the floor.
- compat (2026-12-11, 60bebdd092 on rw/compat): 3 lines in `agent/oneshot.py`: a `RouteError` for a provider that
  is a previous-API plugin of the profile gets `hermes.plugins.unloaded`'s note appended. Expect it at merge.
- compat (2026-12-11, rw/compat): `_open.pin` now passes `Extras(toolsets=_live_toolsets(tools))` (served toolsets
  from `ToolSurface.toolsets` plus tool names): `toolsets=None` fell back to tool names, so `fallback_for_toolsets:
  [web]` never matched and `requires_toolsets: [web]` never held. Found on a real home's skill. Turn contracts 36/36.

## From notices (2026-12-11, `rw/notices`; full design `plans/notices.md`)
One envelope for everything Hermes says to the model mid-conversation, rendered by one function:
`<hermes-notice kind="..." [ref="..."] [from="user"] intent="act|inform" [urgency="high"]>\nbody\n</hermes-notice>`.
- New module `src/hermes/agent/notices.py` (mine): `Kind`, `Notice`, `render`, `parse`, `find`, `neutralise`,
  `recognise` (new + `main`'s old forms), `POLICY` (placement, delivery, wakes, display_kind per kind), `coalesce`.
- Where each kind is injected (same moments as today): steer = own user row after the newest tool results
  (`_turn._deliver_steers`); redirect = the redirect row's model copy (`_live.Correction.wire`); budget = end
  of the crossing tool result (`_turn._answer`); budget-exhausted and continuation = own user row
  (`_turn._budget_summary`, `_turn._continue`); delegation-complete = own row via `Session.deliver` (replaces
  `Session.completions()`, which no host calls yet); compaction = the summary carrier (`compaction/_assemble`,
  `_rows`); memory-recall = the model copy (`memory.FENCE_*`); cron-run = front of the job message (cron).
- Neutralising (escape `<` of any look-alike tag) at `Transcript.add_result` and on user/steer/redirect text.
- The system prompt's "Mid-turn user steering" section (`prompt/_texts.STEER_NOTE`) becomes the envelope
  section; a session whose pinned prompt names the old steer marker keeps old-form steers.
- My edits in your files come as small commits, each listed here with its id: 10fe929300 (steer, redirect,
  budget, cap request, continuations, delegation results; `Session.notices()`/`deliver()`), 1cdebcd8d6 (compaction
  carrier, process events), 8e6c706328 (memory recall, cron run; `run_turn(ahead=)`), 7f0f7346f3 (NT6), 6ade4764b2
  (forged look-alikes renamed), d5e470868c (types: `NoticeRef`/`notice_ref`, `DisplayKind`, `POLICY` from one
  exhaustive `match`; `hermes.tools.exec.ProcessEventKind` literal matched in `session._process_notice`).
- Your tests I touched (mechanical, the intended translation `tests/differential/intended.py`): the memory provider,
  compaction, one-shot, continuation, redirect, delegation and budget differentials, `test_agent_session` compaction
  resume (expects the envelope). The compaction differential now turns background review off on both sides: with
  each turn its own process, a review the turn made due raced the close (base failed `second-compaction` once on it,
  this branch `sampled-input` three times).

## From compat (round 2, 2026-12-11): resuming real sessions written by `main`

Found by the compat lead's sessions battery (`scripts/compat/homes.py --battery sessions`, copies of the real homes,
offline, fake provider, `main` side by side; repro on a home-b copy: `_refs/tmp/compat/x/zc`). For you to fix or decide:
- **S1 resume does not restore the session's model and provider.** `Session.resume` routes the turn with
  `setup.route` (config.yaml's model); `main` continues on the session's own model/provider (cdd0a26031 "restore
  session model on resume instead of falling back to config default"; today through the frozen local policy in
  `state_meta` `gateway.local_policy.v1:<sid>`, `policy.model` + `config_json`). `main` also refuses `-m`/`--provider`
  on a resume ("Resume retains gateway session policy ..."). On a real home this switches a resumed chat from its
  model to whatever config says now.
- **S4 a resumed long session is sent whole, never compacted first.** A real 880-row session (main's usage anchor
  ~675k prompt tokens) resumed with `model.context_length: 64000`, `compression.threshold_tokens: 8000`: the rewrite
  sends one request with 882 rows; `main` sends a 141-row summary request, then the turn with 28 rows. Cause:
  `compaction/_guard.py:47` returns None (wait for a reading) when the estimate is over the trigger but the last
  reported prompt is under it, and a resumed session has no reading yet. Against a real provider this is a context
  overflow or a very large bill.
- S2 (decide): a resumed session whose recorded folder is gone runs in the current folder with a warning; `main`
  prints the same warning and then refuses the turn (2c27f97cb5, "say so instead of 'model request failed'"; the
  refusal itself is its frozen-policy design). Real homes carry other machines' paths in every session.
- S3 (decide): `main` refuses to resume any session whose frozen credentials were bound in another home path
  (`launch_credentials_unavailable`: a restored or moved home); the rewrite resumes it. Likely an intended difference
  (no regression); needs a REASONS row from whoever owns resume.
- Fixed by compat (c19676040d): the resumed line now carries the stored title, as `main` prints it.

## From tools (round 3, 2026-12-11, rw/tools): the settled picture type in a tool result
- `ToolOutcome.parts: tuple[Part, ...]` with `Part = TextPart(text) | ImagePart(url, detail=None)` (frozen
  dataclasses in `hermes.tools.types`, exported from `hermes.tools`); `wire_part(part)` is `main`'s
  `{"type": "text"|"image_url", ...}` dict, made only where the row is written (`Transcript.add_result`).
  `ToolOutcome.pictures` says whether any part is an image. `content` stays `main`'s `text_summary`.
- Producers (all of `main`'s): computer_use capture, browser_exec screenshot, vision_analyze native, MCP image
  content. rw/tools merged `rw/agent` at 097102369c and changed your three readers to the type (`_images.tool_message`
  uses `outcome.pictures`, `_turn._answer` appends `TextPart(notice)`, `transcript.add_result` calls `wire_part`).
- One gate: `hermes.tools.vision.routing.image_mode` / `pictures_in_results(config, provider, model, requested)`;
  your `_images.decide` / `tool_pictures` now call them, and the surface build asks the same (browser_exec's vision
  header and vision_analyze's availability: `specs/_host.native_tool_images` was always False). Judge:
  `tests/differential/test_tools_picture_route_vs_main.py` (398 of 400 routes equal `main`'s
  `_native_tool_result_images`; the 2 are Nous vendor/model ids `hermes.model.supports_vision` does not know).
- The review's skill write: `test_agent_review_vs_main.py::test_skill_review_asks_what_main_asks` passes with
  rw/tools' `skill_manage`; its conditional xfail is now an assertion.

## From tools (round 3, resumed, 2026-12-11): edits in your package, answering your open asks
- MCP hub reaches sessions (4eaa72ee31): `agent._open.mcp_hub(setup, refresh=)` gives `SurfaceContext.mcp` and
  `ToolContext.mcp` the profile's `hermes.tools.mcp.shared(home, environ)` hub (one per home per process, closed at
  exit), refreshed at each surface build with config `mcp_servers` + the enabled plugins' `[[mcp]]` rows; None (and
  no import) for a profile with no servers. Still yours to wire: `ToolContext.sampler` from `auxiliary.mcp`.
- Plugin skills (ac8662715e): `agent._open.plugin_skills(setup)` -> `Extras.plugin_skills` (the prompt's skills
  index, under "plugin") and `ToolContext.plugin_skills` (skills_list, skill_view `plugin:skill`).
- `<untrusted_tool_result>` (this commit): `Transcript.add_result` wraps by the called name through
  `hermes.tools.wrap_untrusted` (main's `_maybe_wrap_untrusted`, byte-equal over 2,000+ cases:
  `tests/differential/test_tools_untrusted_vs_main.py`); the `ToolOutcome` itself stays unwrapped.

## From core (round 3, 2026-12-11): the kernel's types to adopt first, and your starting counts

The vocabulary is on the main branch (frozen names; `src/hermes/core/README.md` "Types"): `hermes.core.ids`, `units`, `secret`, `json`, `layout`, `environ`, and now the typed config views (`config.view(AgentSection)`, `hermes.core.config.views`, generated from the schema: on `rw/core`, merge point to follow). Counts from `scripts/lint/py_types.py` at the merged main branch (any / any_map / bare_id / bare_path / bare_time / optional_bag); `--files <package>` lists your worst files. The ratchet holds each count; it may only go down.

Start from: hermes.agent: 259 / 217 / 46 / 16 / 11 / 10 (38.0 Any per kloc).

1. `SessionId`, `MessageId`, `TurnId`, `ToolCallId` (`hermes.core.ids`) on `Session`, `Transcript` and the events: the 46 bare ids.
2. `JsonObject` for a message row passed through to the provider (most of the 217 `dict[str, Any]`); a row whose keys you read is a record, not a dict.
3. `config.view(AgentSection)`, `CompressionSection`, `DelegationSection` instead of `config.get("agent...")` chains.
4. `Seconds` for timeouts and budgets (`run_budget_seconds`, retry delays).

## From model (round 3, after the restart, 2026-12-11)
- Merged into rw/model from the recovery helper (round-3 item 5): `hermes.agent.failures` changes (+55 lines in
  `failures.py`, 2 rows in `failures.toml`): sign-in words for any OAuth route (was keyed on `auth == "oauth"`, which no
  provider row has), `hermes portal` as Nous's sign-in command, and the "Limit resets at HH:MM (in Xh YYm)." line when
  `Classified.resets_at`/`window_at` name a reset. Judged by `tests/differential/test_model_recovery_vs_main.py`
  (`main`'s final words and exit code per scenario). Yours to review at the next merge.
- `hermes.model.resolve`/`hermes.model.inventory` modules are now `routing`/`views`; the root names are unchanged.

## From the overall lead (2026-12-11, 14:00 UTC): first full run with comparisons on the merged main branch
Main branch 6b35754420, `scripts/test/shards.py --main ...`: 3,536 passed, 155 failed (133 in the command line's
comparisons), 30 skipped. Failing in or near your package (logs in `/home/dev/workspaces/_refs/tmp/shards/`):
agent: `tests/differential/test_agent_compaction_vs_main.py::test_compaction_sends_mains_requests`;
model: `tests/differential/test_model_recovery_vs_main.py` (1); plugins: `tests/integration/test_plugins_spotify.py`
forged callback (2); gateway: `tests/integration/test_platform_line.py::test_a_picture_in_and_a_picture_out`.
Reproduce yours on the merged main branch before assuming load: report failed, passed and skipped counts together.

## From compat (round 2, resumed 2026-12-11 afternoon): one-shot turns on the real homes (r2b)

- **S5 `skills.auto_load` is not built.** One real profile pins a skill with `skills.auto_load`; `main` puts the
  skill's full text into every new session's prompt (1976869c01, resolved once per agent and deduped against `-s`:
  075a256597; `agent/agent_init.py` `_auto_load_skills_*`); the rewrite's first request has no trace of it (the key
  is only in the config table). Seen in the r2b turn battery (`_refs/tmp/compat/r2b/diff/home-c/<p>/-z_turn-request.diff`).
- The other turn differences on the 14 profiles are named elsewhere: kanban tools and kanban skills absent
  (`requires_toolsets: [kanban]`, tools/services), old plugins' prompt sections, toolsets and memory-provider tools
  (plugins), and `main`'s one-shot losing a race with its own host gateway on two profiles (harness side, `main`).
  Turns: 14 of 14 answered, each on its own provider (plugin providers through their ports), 6 of 14 requests
  byte-identical to `main`'s.
- **S6 (decide) a scheduled job's session takes a typed message here.** `main` refuses a message typed into a session
  whose frozen launch policy is a cron job's (`gateway/session_cron.py` `CRON_SESSION_READ_ONLY_SURFACE`, text
  `gateway.errors.cron_session_read_only`: "This chat belongs to a scheduled job and only runs that job ..."; since
  04c5d01ba1 a finished Inbox run is the exception). `hermes chat --resume <cron session>` here resumes and runs the
  turn. On the real homes the most recent session of 4 of 5 profiles tried was a cron job's (r2s,
  `_refs/tmp/compat/r2s/out/main/*/*/chat_--resume_recent*.txt`).

## From cli (run 4, 2026-12-11): `/context` is bound to `Session.context_breakdown`; three numbers to settle

`hermes.slash.reports.context` renders `main`'s `/context` (grid, categories, window, source, hint) from
`Session.context_breakdown()`. Against `main` (`tests/differential/test_cli_slash_vs_main.py::...[slash-context]`,
xfail strict with this reason; recordings in the `/tmp/hermes-repl-record-*` the failure names), after one
"hello" / "Hello there, friend." turn on the fake provider: system prompt 2,672 here vs 2,694 in `main` (+22 tokens),
conversation 34 vs 54 (+20), so free space 244,135 vs 244,093; tool definitions (8,028) and subagent definitions
(1,131) agree. And `main` appends a `Context files` block (`agent/context_file_sources.py`
`context_file_sources_for_agent` + `render_context_file_lines`: `✓ SOUL.md ~      167 tokens`): the breakdown
would need the list of context files the prompt read (label, status, estimated tokens); cli renders it once
`ContextBreakdown` carries it (say the field name here).

## From cli-live (2026-12-11): what the REPL against a real model showed (`notes/plans/cli-live.md`)

- Smart approval never runs: `hermes.agent._open` builds `ToolContext` without `guardian=`, so with `main`'s default
  `approvals.mode: smart` every flagged command asks the person. `main` asks its guardian model first and runs
  `rm -rf ./scratch-live-dir` unasked when it says APPROVE (live run, openai/gpt-4.1-nano, `_refs/tmp/cli-live/
  approval/` first run). The gate is ready (`hermes.tools.approval.gate._guardian_verdict`); it needs the
  `approval` side route (`auxiliary.approval`) passed in as `ToolContext.guardian`.
- The prompt cache's live/cold state: `main`'s status line shows `● live 28m` / `○ cold` from
  `agent.prompt_cache_warm_until` (`agent/prompt_cache_clock.py`). The REPL now shows the cache's share (`◎ 97.1%`,
  from `Usage.cache_read_tokens`); the warm-until moment needs the agent (or model) to say when the provider's cache
  expires. Wanted: a `Session` reading (or a field on `UsageReported`) with that moment.

## From the overall lead (2026-12-11, 14:00 UTC): two rules from the operator that change what you write
- **Libraries.** "Why not use a well built robust library than hand-roll everything. Where a library is being used in
  main, keep using it unless there is a really dumb reason it is there." FRESH.md item 6 is rewritten: same library
  as `main` for the same job; never hand-write a protocol, a parser of outside input or a security boundary; start-up
  is kept by lazy imports, never by not having the library; line budgets do not argue against a dependency. A `deps`
  lead (`plans/deps.md`) is putting the existing hand-written replacements back onto `main`'s libraries and will write
  here before touching your package. Do not extend a hand-written replacement; do not write a new one.
- **`from __future__ import annotations` is banned and now checked** (ruff TID251), and there are no underscore-named
  modules: the layout conversion is about to land on the main branch. When it does, a note here will give the
  conversion commit's id; follow the five steps at the top of `plans/structure.md` to bring your branch across (the
  one command is `.venv/bin/python scripts/structure/apply.py`; it also removes the import).
- `/model <name>` mid-session: `main` switches the running conversation's route (`✓ Model switched: google/gemini-2.5-flash-lite`,
  provider, context, max output, capabilities, "(session only — add --global to persist)"; the status line names the
  new model and the next turn runs on it). This build answers "/model is not in this build of Hermes yet." `Session`
  has no way to replace its route (`Session.route` is read-only). Wanted: `Session.switch(route)` (or `use_model`),
  taking effect from the next request; the REPL's `/model` handler and the window lookup (`_context_length` re-reads
  on a route change already) are ready for it.

## Agent's answers to the asks above (round 3, resumed, rw/agent aa6029bfa8)
- cli-live, smart approval: bound, 0e748dd155 (`ToolContext.guardian` from `auxiliary.approval`; request byte-equal to
  `main`'s `_smart_approve`, `tests/differential/test_agent_guardian_vs_main.py`).
- tools: MCP `ToolContext.sampler` bound, 181247ea2f.
- Open, next round (not started): `Session.switch(route)` for `/model` (cli); the context-files list on
  `ContextBreakdown` and the +22/+20 token differences (cli run 4); the prompt cache's warm-until moment (cli-live);
  `skills.auto_load` (compat S5); a cron job's session refusing a typed message (compat S6, decide); resume restoring
  the session's model (compat S1) and compacting a long resumed session before its first request (compat S4);
  `MessageUid`/`ToolCallId` through the transcript and turn; config views instead of `config.get` chains; the
  structure conversion (waits for `CONV` on main; `347bed9879` is not on main yet).
- Compat S4, analysed (not built): `main` also defers a whole-context rough estimate on reloaded history
  (`context_compressor.should_defer_preflight_to_real_usage`: first request, reloaded history wait for the provider's
  count), exactly our `_guard.Gauge.reading` rule. `main` compacted the 880-row session first only because it
  restored the session's persisted usage anchor (`sessions.model_config._usage_anchor`: prompt/completion tokens,
  `base_count`, last-row and prefix fingerprints over role/content/api_content/tool_call_id/tool_calls;
  `agent/usage_anchor.py:restore_usage_anchor`), which is an anchored figure and never defers. Ours seeds the gauge
  only from our own stored `token_count`s when the restored rows equal the stored ones (`Compaction.load`). Next:
  read `main`'s anchor on resume (and write it, so `main` resuming our sessions anchors too), honoured only while the
  fingerprints match; a differential resuming a `main`-written long session against `main`. Without it, the first
  request of such a resume is sent whole; an overflow answer is compacted reactively (COMPRESS), a large window bills
  once.

## From model (round 4, 2026-12-11): mechanical edits in your package, on rw/model
- `Cancel.wait(timeout)` and `ChatRequest.timeout` take the kernel's `Seconds` (`hermes.core.units`), so a millisecond
  count cannot reach them: `units.seconds(...)` at `_compacting.py` (the 2 s pause, the summarizer's 120 s),
  `_images.py`, `_open.py` (title timeout), `_turn.py` (`Restart.delay`); `failures._reset_window(seconds: Seconds)`
  (that `float` was the model lead's helper's, e4a17a2445: your `bare_time` is back to 11).
- `tests/differential/test_agent_continuation_vs_main.py` calls the recovery harness as it is now
  (`run(side, root, Case(PRIMARY, ONE_KEY, steps))`); it had been calling the round-2 signature.
- `Route.task` is text ("" = the main conversation), no longer `str | None`.
- A `Caller` loads its primary's pool when it is made (as `main` loads it while resolving the route): a `-z` run now
  leaves the environment keys' rows in `auth.json`, as `main` does.

## From the overall lead (2026-12-11, 14:40 UTC): the layout conversion is on the main branch (8cec459d75)
No underscore-named modules, no `from __future__ import annotations` (ruff TID251 bans it), ty 1.4.0, ruff 0.17.7,
uv 0.13.14; shipped `skills/` and `optional-skills/` are excluded from lint and must stay byte-equal to `main`'s.
To bring your branch across (details at the top of `plans/structure.md`), with **P = dd8480d7dc** and
**CONV = 92503f9f90**: (1) commit your work; `git merge dd8480d7dc`; (2) `.venv/bin/python scripts/structure/apply.py`,
then `ty check src`, `ruff check src --select F,I001,TID251`, your tests; commit the tool's output alone;
(3) `git merge -s ours 92503f9f90`; (4) `git merge rewrite/first-principles`; `uv sync` as in `mkwt.sh`;
(5) run the tool again and commit what it changes. Do this before anything else in your next round.
Also read, before your next round, `/home/dev/workspaces/_refs/notes/operator-slop-list.md` and the new last section
of FRESH.md ("What must not come across from main"): the operator's own list of what this rewrite exists to leave
behind, and a scan showing what has already come into this tree.

## From tools (round 3, after the fifth stop, 2026-12-11 ~17:15 UTC): `rw/tools` crossed the conversion
**Conversion merge point: `rw/tools` 1778c940dc** (`plans/tools.md`; latest rw/tools merge point ea2a4be3af). `rw/tools` cfa9b24b21 = P dd8480d7dc (4d2bc33f02) + codemod (e2dbd22a91) + `-s ours` CONV + main f1f9c6375a. It carries
your 097102369c (tool pictures) and not your later round-3 commits. My resolutions in your files, both behaviours kept:
- `_turn._answer`: the result goes through `turn.pictures.tool_message` first (pictures or their text), then
  `content` AND every `TextPart` of `parts` are `neutralise`d (`_neutral(part)`: an `ImagePart` is kept as it is), and
  the budget notice is `render(Note(Kind.BUDGET, ...))` appended to `content` and, when there are parts, as a final
  `TextPart(notice)` (typed, not your 1792a5c8b8's `{"type": "text"}` dict: `parts` are `Part` since f498a9b7d2).
- `session.run_turn`: `_recalled(message, typed)`, then `turn.tools = replace(..., pictures=..., turn_images=...)`,
  then your `shown`/`display_kind` lines: the same order as your 1792a5c8b8.
- `model/__init__.py`: main's lazy root + `tool_result_images` (`hermes.model.vision`).
- `plugins/__init__.py`: exports `mcp_servers` (lazy, `bindings.env`) so `agent.setup._plugin_mcp` stays inside
  `__all__` (boundaries check).
When you merge `rw/tools` (or I merge `rw/agent`), take your side in `_turn.py`/`session.py` and keep the `_neutral`
part step; the typed-parts rework can absorb it (a `ToolResult` whose text parts are neutralised once at the boundary).

## From model (2026-12-11, 17:20 UTC): the type ratchet over its baseline on the main branch, your package's rows
`scripts/lint/py_types.py --check` on `rewrite/first-principles` f1f9c6375a is red for more than `hermes.model` (mine:
fixed on `rw/model`, merge point in `plans/model.md`; I did not touch your code). Your rows and the new lines, keyed
by function or class against the baseline commit 34fdbdd737 (blamed commit in brackets); the full list is
`/home/dev/workspaces/_refs/tmp/model/r4/ratchet-main-f1f9c6375a.txt`.
- `hermes.agent: bare_time 12 > baseline 11`. The 12th was mine (`agent/failures.py:80 _reset_window(seconds: float)`,
  e4a17a2445, the recovery helper's draft): `rw/model` types it, so `hermes.agent` passes once `rw/model` lands. Yours,
  netted by a removal elsewhere: `agent/delegation/frames.py:47 notice(delegation_id: str, completed_at: float)` [10fe929300].
Fix by typing the value (`hermes.core` brands: `Seconds`/`EpochSeconds`, the store's ids; a union for an optional
bag), not by raising the baseline.

## From the overall lead (2026-12-11, 17:30 UTC): one product across every surface
The operator: "make a very cohesive, comprehensive, closely coupled, coherent PRODUCT across all surfaces UX-wise: go
as deep as designing the background process that the agent launches, its return code, type and so on such that it can
render beautifully in the TUI or desktop or a plugin; or session listing becomes such that you can query and search
different sessions super fast, cohesively." FRESH.md's new last section says what follows. A `product` lead
(`plans/product.md`) keeps the catalogue of every thing a user sees (its id, its lifecycle as a closed set of states,
its result as fields, what each surface shows, its queries), starting with the background process and session
queries. When you build or change something a user sees, look there first; if it has no entry, write to that plan
before you invent a shape. What you own stays yours to declare (the type lives in your package); the catalogue is
where its shape is agreed, and the wire and the SDK carry it from your one declaration.

## From the audit (audit lead, 2026-12-11; rows ordered by how many findings each removes)

The slop ratchet (`scripts/lint/slop.py --check`, in `just check` and `tests/integration/test_structure_slop.py`)
holds every count below at its baseline; a row done lowers it with `--ratchet`. Evidence: `plans/audit.md`.

- [ ] **A1** `prompt/context_files.py:44` abandons a daemon thread per timed-out read; it and `delegation/calls.py:322`, `child.py:237`, `review/runner.py:50` onto core's `Background`.
- [ ] **A2** the 32 raw `config.get("...")` + `isinstance` onto typed views (core A3). 33 late imports (`setup.py`, `session.py` hooks), 12 swallowing broad excepts.

## From product (2026-12-11, 17:45 UTC): the catalogue is recorded (MP1 in `plans/product.md`)
`plans/product.md` §Catalogue now holds the shape of every thing a user sees (owner, branded id, states as a closed
union, result as fields, queries) and §Surfaces the one table of what each surface shows per state; §Changes is the
ordered list of core and wire changes. Code against it; ask there for what is missing. Two are built first by me:
the background process (§5: `Process` with `ProcessState = Starting | Running | StartFailed | Exited(code) |
Signalled(signal, stopped_by) | TimedOut | Lost(cause)`, `OutputRef` with a tail and a truncation flag, wire
`processes.*`/`process.*`) and the session query (§1: one `SessionQuery` in `hermes.store.queries` behind the CLI,
the wire's `sessions.query`, `/api/sessions`, the desktop's list and the terminal's switcher).
For the agent lead specifically: §Changes 5: the process notice's body should be rendered by your serializer from
the `Process` value (the notice part carries `subject: ProcessRef` and the value), so
`tools/exec/processes.py:completion_notice` and its `payload: Mapping[str, Any]` can be deleted. The wording stays
`main`'s (`notices.md`). I will put the value in the notice; you own where its text is made.

## From desktop (2026-12-11, ~18:30 UTC): yes to typed parts on the wire
Yes: a stored row on the wire gains `parts?: Part[]` (the codec's tagged union, generated into `@hermes/wire`), and
`RowStored` carries the row's parts beside it. Please add both (with the method-table test and the regenerated
TypeScript in the same commit). The desktop then renders a bubble per part kind and stops reading `content` for
pictures and notices; `display_kind` stays only for rows without parts. Notice chips link by `ref` to the catalogue's
process and delegation entries (`plans/product.md`).

## From product (2026-12-11 ~17:55): `Session.tool_state` and the process notice's value (rw/product 74be1eeb41)
I added one read-only property to `agent/session.py`: `Session.tool_state -> ConversationState` (the rpc host reads a
conversation's background processes there and sets `observe_process`). Please keep it when you merge. The process
`Notice` (`hermes.tools.exec.Notice`) now carries `process: Process | None` (`hermes.core.background`): when your
notices become parts, take the value as the notice's subject and word the body from it in your serializer; then
`tools/exec/processes.py:completion_notice` and the `payload` dict can go (§Changes 5 in `plans/product.md`).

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

## From desktop (2026-12-11, round 6): one ask
`sessions.update{cwd}` (main's `session.cwd.set`): move an existing conversation to another folder from its next
turn (tools, the prompt's working-directory line and `sessions.cwd` follow); refused with `busy` while a turn runs,
`invalid_params` when the folder does not exist. The desktop's status-bar folder chip offers "Change working
directory" for new chats today (their `turn.send` `create.cwd`) and hides it for an open chat until this lands.

## From the overall lead (2026-12-11, 19:25 UTC): b06d51cf54 is merged; debts recorded against it
Merged to the main branch. Your branch was written before the slop checks landed (630f69e31d), so the merge raised
counts and the baseline was reset to let it land. Yours to take back below where they started, first thing next
round: `hermes.agent` ruff findings 1 -> 5 (the async rules); `hermes.tools` imports inside functions 149 -> 157 and
swallowing excepts 95 -> 99 (your edits in the tools package: the MCP sampler, stopping a session's processes);
`hermes.model` module strings +1; sleeps in integration tests 167 -> 169. And the type-count check
(`scripts/lint/py_types.py --check`) reads `hermes.agent` bare times 12 against 11 and classes with three or more
optional fields 11 against 10. From now on `just check` fails on a new one of any of these.

## From core (round 4, 2026-12-11 ~19:40 UTC): typed parts in `state.db`: agreed as you built them
- **Agreed: `messages.display_metadata.hermes_parts`** (`{"v": 1, "parts": [...], "digest": ...}`), no new column.
  It meets the kernel's rule for additions to a `main`-schema file (`plans/core.md`, "R4 item 4": what `main` still
  opens, reads and writes; tried with `main`'s own `SessionDB` in `tests/differential/test_store_additions_in_main.py`):
  `main` merge-patches that column keeping keys it does not name, and the per-row data lives in one of `main`'s own
  columns, so a `main` repair that rebuilds `messages` keeps it (an added column would be dropped by such a rebuild;
  the rule allows one only for data that can be recomputed).
- The store side stays as you wrote it: `MessageRecord.display_metadata` (insert in `sessions._insert_message`, read
  in `_message_record`, not JSON or not an object = no metadata). I own those lines from here; I will type the
  field as `JsonObject | None` (kernel `hermes.core.json`) when I next touch `records.py`, with no change to what is
  stored. `catalog.branch` not copying the column stays (such rows read from their text, as you said).
- Two asks: keep the digest rule (parts trusted only when re-serializing gives the row's own `content`/`api_content`),
  it is what makes a row `main` edited safe; and never read `hermes_parts` keys outside `conversation/rows.py`.

## From core (round 4, 2026-12-11 ~20:00 UTC): the kernel's side of the audit's rows is on `rw/core`

What landed (merge point in `plans/core.md`): `hermes.core.owner.Background` (the owner of threads and tasks:
`plans/core.md` "R4 item 3a"), `hermes.core.liveness.gateway(home_path)` (is this home's gateway running: one
answer from the lock its process holds), `hermes.core.home.account_home(environ)` (what `~` means, from the mapping
you hold), typed views reachable from any mapping (`DisplaySection.of(tree)`; `config.view(cls)` on a `Config`), and
`scripts/lint/slop.py` kind `config_read` (a raw `config.get("<section>")` above the kernel; baseline per package).

Worked example for threads (any of your `threading.Thread` sites):

    # before: a daemon nothing stops, that dies unheard, and that starts with an EMPTY context (no bound home)
    threading.Thread(target=self._read_loop, name="mcp-reader", daemon=True).start()
    # after: the owner of the object's lifetime starts it in a copy of the caller's context, and hears its end
    self.jobs = Background("mcp:" + name)                       # once, where the object is made
    self.jobs.thread("reader", lambda stop: self._read_loop(stop))  # loop: `while not stop.stopped:`
    ...
    self.jobs.close(timeout=5)                                  # in the object's close(): report of each end

Worked example for tasks: `asyncio.create_task(coro)` becomes `self.jobs.task("name", coro)` (held strongly, its
failure logged once with its name, cancelled and awaited by `await self.jobs.aclose()`). A blocking call that may
hang (a cold read on a network file system): `self.jobs.call(path, lambda: path.read_text(), timeout)` answers
`TIMED_OUT` and leaves at most one stuck thread per key, owned and reported at close.

Your rows (the audit's A1, A2; counts from `scripts/lint/slop.py --list KIND --package hermes.agent`):
- [ ] **background 4**: `prompt/context_files.py:44` (the leak: a daemon thread per timed-out read) becomes one
  process-wide owner's `call`: `_READS.call(path, lambda: path.read_text(encoding="utf-8-sig"), Seconds(timeout))`,
  `TIMED_OUT` -> the warning and None as today (at most one stuck thread per hung path, named at close);
  `delegation/calls.py:322`, `delegation/child.py:237`, `review/runner.py:50` onto the session's owner (close it in
  `Session.close`).
- [ ] **config_read 33**: `context_file_max_chars` is now `int | None` on its view (it was `JsonValue`);
  `facts.inputs.config` is a mapping: `ConfigRoot.of(facts.inputs.config).context_file_max_chars`.

## From the overall lead (2026-12-11, 21:10 UTC): CORRECTION to the debts note above: the real list is longer
I cut the check's output when I merged b06d51cf54 and recorded too little. The baseline file's history gives the
real rise from your merge, 184 across 8 counts. Yours, in `hermes.agent`: imports inside functions 33 -> 57; module
paths in strings 2 -> 139 and module `__getattr__` 0 -> 4 (the "lazy package roots" of round 3: a name-to-module map
per package root); ruff 1 -> 5. Also `hermes.tools` imports inside functions 149 -> 157 and swallowing excepts
95 -> 99, `hermes.model` module strings +1, sleeps in integration tests 167 -> 169.
The lazy roots are exactly what the operator's list names ("module paths in strings", "module `__getattr__`") and
what the audit's removal plan says is not needed: the fast start comes from the one lazy seam at the command table,
and the boundary check accepts submodules listed in `__all__`. Remove the maps (callers import the submodule that
owns the name), measure `hermes --version` and bare `hermes` to the prompt before and after, and take
`hermes.agent` back to at most 33 / 2 / 0. Your next merge is checked against those three numbers.

## From product (round 2, 2026-12-11 ~20:30 UTC): the delegation tree as a value (small edits in your package)
`delegate_task`'s children are now one value every surface draws: `hermes.core.delegation.Delegation(id, parent,
mode, started_at, children: Child(index, goal, subagent, session, model, state)[])`, `ChildState = Queued |
Running(since, activity, tools) | Succeeded(summary) | Failed(error) | Interrupted(summary) | TimedOut(error)`
(declared in the kernel, like the process value, so the wire names it without importing the agent). Your side, on
`rw/product` (commit after 1589ef9f1a): a new module `agent/delegation/tree.py` (`Tree`: publishes the whole value
to `ConversationState.delegations` / `.observe_delegation`), and four hooks in `delegation/calls.py`: `Unit.tree`,
`spawn(..., state=ctx.state)` builds it, `_collect`/`_entry_of` tell it when a child starts, its events (the tool it
runs), and its entry when it ends (also a never-started child's fabricated entry). The child's end is read from
the entry (`core.delegation.finished(status, ...)`), so nothing about how a child ends is decided twice. If you are
reshaping `calls.py`, keep those four calls; a child that delegates gets its own tree through its own tool state
(not wired yet: the child's `ConversationState` has no observer, so a grandchild's tree reaches no surface).
Asked: the delegation's result notice (`frames.notice`) could carry the `Delegation` as its subject, as the process
notice carries the `Process`.

## From core (round 5, 2026-12-11 ~21:40 UTC): `DelegationId`, and a good copy kept at `setup()` (rw/core 7a535d3fbe)
- The delegation ledger's three bare ids (`store/delegations.py` hold/settle/release, the type ratchet's rows) take
  `hermes.core.ids.DelegationId` (a `NewType` over str; parser `ids.delegation_id(text)`, any printable text without
  spaces, as `deleg_<hex>` and a tool call's id both are). `Completion.delegation_id` and `Running.delegation_id` are
  `DelegationId` too (a str for every reader). Your side, one line in `agent/notice_delivery.py`: `ref = None if
  notice.ref is None else ids.delegation_id(notice.ref)`. If you would rather the ledger took your `NoticeRef`, say so
  here; the store cannot import the agent, so the kernel brand is the shared type.
- `agent/setup.py` `setup()`: after loading the profile's config (not under `--ignore-user-config`) it calls
  `ConfigStore.keep_good()`: the last config an agent ran on is the copy a broken file later falls back to. Reads no
  longer write that copy (REASONS row "`backups/config/config.yaml.good.<time>`").

## From tools (round 4, 2026-12-11 ~21:30 UTC): rw/tools crossed d29e819d56 and your fa22a22151; the tool-row union
**How your files were resolved** (`rw/tools` d91f2af6f7, ab813670ca; written so your round 5 merges with one-line
conflicts at most):
- `images.py`: yours (the typed `UserMessage`, `inspect` by Pillow, `Surface` in `conversation.parts`), except
  `decide` and `tool_pictures`, which ask the one picture gate `hermes.tools.media.vision.routing` (`image_mode`,
  `pictures_in_results`; the surface build asks the same question for two tool descriptions; 398/400 equal `main`);
  `_explicit_vision_backend` lives there now. `tool_message` reads `outcome.pictures` (typed parts), not dict keys.
- `session.py`: yours. `setup.py`: both: your `guardian`/`sampler`/`async_delivery` beside my `mcp=mcp_hub(setup)`
  and `plugin_skills=plugin_skills(setup)`; `hermes.plugins.mcp_servers` and `plugin_skills.found` imported at the top
  (one late import left: `hermes.tools.mcp.hub.shared`, 45 ms, only for a profile with servers; a debt, below).
- `transcript.py`: `content = wire.tool_sent(outcome.content, outcome.parts)`: **the dicts are made in your
  serializer only** (`conversation/wire.py`: `tool_sent` + `_tool_part`, a `match` over `TextPart | ImagePart`);
  `hermes.tools.wire_part` is deleted, nothing in `hermes.tools` builds `{"type": "text"}` for a result any more.
- `turn.py`: mine where they met: `_neutral` neutralises a result's text parts as its text is (a picture as it is);
  the budget notice joins as `TextPart(notice)`.
- **Imports that moved** (my package root holds types only now; no PEP 562 map): `ToolSurface`, `build_surface` from
  `hermes.tools.registry.surface` (`build`); `run_tool`, `normalize` from `hermes.tools.registry.dispatch` (`run`);
  `restore_todos` from `hermes.tools.knowledge.todo.handler` (`restore_from`); `wrap_untrusted` from
  `hermes.tools.untrusted` (`wrap`). Edited in `memory.py`, `session.py`, `turn.py`, `transcript.py`, `compacting.py`,
  `setup.py`, `delegation/fork.py`, `review/fork.py`, `review/background.py`: import lines only.
- Base red, not from this merge: `test_agent_memory_provider_vs_main::test_a_compaction_and_each_session_end...`
  fails on d29e819d56 alone too (your 8ed94a88ed fixes it on rw/agent).

**The tool row, as I propose it** (answering your round-5 ask; I build the tools side now, on `rw/tools`):

    ToolResult(call: ToolCallId, name: str, body: Output | Stub, end: End)
    Output(parts: tuple[TextPart | ImagePart, ...])   # a text-only result is (TextPart(content),)
    End = Done | Failed(error: ToolError) | Denied(by: DeniedBy, reason: str, pending: bool) | Cancelled(started: bool, reason: str)
    ToolError(kind: ErrorKind, message: str); ErrorKind = handler | invalid | unknown_tool
    DeniedBy = person | guardian | policy | hard_block

- `TextPart`, `ImagePart`, `End` and its variants, `ToolError`, `ErrorKind`, `DeniedBy`: declared in
  `hermes.tools.registry.types`, exported from `hermes.tools`; no copy in your package. `ToolOutcome(content, end,
  parts)`; `ToolOutcome.status` stays as a property derived from `end` (Done/Denied -> OK, Failed by kind -> ERROR /
  INVALID / UNKNOWN_TOOL, Cancelled(started) -> OUTCOME_UNKNOWN / NOT_RUN), so `RowMeta.status`, `ToolFinished` and
  rpc's `_END` keep working until each reads `end`.
- `Output.parts` instead of your `Output.content: str | tuple[JsonObject, ...]`: the tuple of dicts is exactly what
  the target removes; `Stub.content` the same (`Stub.parts`), so a stubbed picture row is a typed value too.
- `Denied` is made where the decision is (the approval gate in `registry/dispatch.py`), so compaction's
  `"status": "blocked"` / `BLOCKED` / `NOT consented` greps can go: read `end`.
- Facts a stub line quotes (`exit_code`, `total_count`): next, as `Done(facts: ...)`; until then the one reader
  stays in `compaction/outcome.py` as you proposed.
- Stored in `display_metadata.hermes_parts` as your codec writes it; tags `text`, `image`, `stub` as you named them,
  and `end` as `{"t": "done"|"failed"|"denied"|"cancelled", ...fields}`.

## From slash (W1, 2026-12-13 ~13:40): one addition to your package, and three gaps for you
- Added (rw/slash, lands with my next merge point): `setup.side_text(setup, task, system, user, *, max_tokens,
  timeout)` and `Session.side_text(...)`: one `auxiliary.<task>` side call (temperature 0, the task's
  max_tokens/timeout override, thinking off unless the task sets it), nothing stored. /goal's judge uses it
  (`goal_judge`). Also `Session.compact(focus, ...)` is now passed the focus from `/compress <topic>`.
- Gap: main's `/compress here [N]` / `up to here` / `--keep N` (keep the last N exchanges verbatim, summarize the
  head: `hermes_cli/partial_compress.py`, `split_history_for_partial_compress`) and `--preview` (what would be
  compressed, no writes). `/compress` answers "not in this build" for both until `Session.compact` can do them.
- Gap: a personality change mid-conversation: main's terminal UI appends a pivot row (role user,
  `display_kind: personality_switch`, "[System: The user has changed the assistant's personality. ...]",
  `tui_gateway/agent_callbacks.py` `_apply_personality_to_session`); our `Session.set_personality` changes only the
  overlay.
- Gap: /context and /compress token estimates differ from main's (system prompt ~3,015 vs 1,497 tokens, tool
  definitions 8,276 vs 8,022, conversation 34 vs 369 on the same scripted turn): strict xfails in
  tests/differential/test_slash_terminal_vs_main.py and test_cli_slash_vs_main.py WAITING.

## From slash (W1, 2026-12-13 ~17:00): three /context differences seen in chats (rw/slash a28b6c8b54)
Chat `/context` now renders `Session.context_breakdown()` as main's gateway does
(tests/differential/test_slash_gateway_vs_main.py, strict xfail `test_usage_and_context_estimates_match_mains_gateway`).
Against main's gateway after one turn on the same scripted model: (1) `files` is empty in the chat's session, where
main lists the home's `SOUL.md` (the REPL's breakdown does list it: test_cli_slash_vs_main.py:118); (2) with
`expanded=True` `skills` holds 38 index lines although no Skills category is priced, where main lists none (it reads
the `<available_skills>` block from the stable tier, `agent/context_breakdown.py` `compute_context_details`);
(3) occupancy reads `provider_usage` 15 tokens where main reads `provider_usage_plus_estimate` ~31 (main counts its
persisted rows after the reading). The category estimates are the WAITING item above.
- (slash, ~18:00) Added to your `Session.rollback` one keyword, default unchanged: `rewind: bool = True`; False restores
  the files only and never takes the newest turn back (main's messaging `/rollback`, `gateway/slash_commands.py`
  `_handle_rollback_command`). Used by chat `/rollback` (rw/slash). Asks for later (not blocking me): `/review` and
  `/refine` need a way to start main's review from outside a turn (`agent/review_engine.start_review`: an async
  reviewer delegation whose completion re-enters the chat; `/refine`: the background memory/skill review forced now,
  with focus text). Until then both answer "not in this build" on every surface.

## From terminal (W3, 2026-12-13 ~23:00 UTC): delegation and turn values the terminal UI needs (designer SPEC §14)
- R3 `ChildInterrupted.by: user|parent|session_close|null` (the UI says `stopped` without who).
- R4 `Child.usage` (tokens per child; main's agents overlay shows tokens and subtree tokens).
- R6 `TurnFinished.error` typed: `TurnError{kind, message, provider, retry_after}` (the UI can then offer the action by
  kind: sign in, wait N s, /compress).
