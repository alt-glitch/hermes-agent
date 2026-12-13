# Plan: notices (how Hermes speaks to the model mid-conversation)

Lead id `notices`. Worktree `/home/dev/workspaces/_refs/wt2/notices`, branch `rw/notices`, wrapper
`/home/dev/workspaces/_refs/wt2/notices.sh`. Brief `notes/briefs/fresh/notices.md`. Scratch
`/home/dev/workspaces/_refs/tmp/notices/` (inventory and corpus scripts, live runs, broken variants).

**MERGE POINT: e415c837f7** (2026-12-11, on `rewrite/first-principles` 6b35754420 merged at 67d0076306). The
envelope module and its properties (NT1-NT4, NT6) are green, and every kind is migrated (steer, redirect, budget,
cap request, continuation, delegation, process complete/watch/heartbeat, compaction, memory recall, cron run). Judges:
turns `MATCH: 36 of 36` (`_refs/tmp/notices/capture-turns-e415c837f7.txt`); full suite as shards
(`_refs/tmp/notices/shards-67d0076306.txt`): every agent and notices failure there was fixed and re-run green
(compaction differential 14/14 `compaction-2.txt`, memory provider 3/3, session compaction resume); the rest (163,
mostly CLI differentials: version 53, skills 40, REPL 23, profile 15, status 6, slash 3; ratchet; timing properties)
fail on the base too (samples re-run at 6b35754420: `base-others.txt`, REPL/version/slash samples).

## The ruleset (one page, for the operator)

1. **One envelope.** Everything Hermes itself says to the model in the middle of a conversation is one
   block of this exact shape, and nothing else is:

       <hermes-notice kind="process-complete" ref="proc_3f2a" intent="act">
       ...the words, as today...
       </hermes-notice>

   `kind` names the event (table below). `ref` is the session-relative thing it is about (a delegation
   id, a process id), when there is one. `intent` is `act` (do something about it) or `inform`
   (background only). `from="user"` marks the two kinds that carry the user's own words (steer,
   redirect). `urgency="high"` appears only where the old text shouted (steer). Attribute order is fixed.
   One function renders it (`hermes.agent.notices.render`); one parses it back (`parse`).
2. **Same events, same moments, same words.** The envelope replaces the bracket headers
   (`[IMPORTANT: ...]`, `[SYSTEM NOTICE — ...]`, `[ASYNC DELEGATION ... — id]`, `[System: ...]`,
   `[OUT-OF-BAND USER MESSAGE ...]`, `[CONTEXT COMPACTION — REFERENCE ONLY]`). The sentences inside stay
   as `main` tuned them; only words the envelope now says (who is speaking, which event, where it ends)
   are dropped.
3. **Where each kind goes** (never into a message already sent, so the cached prefix stays byte-identical):
   - its own user row at the end of the conversation: steer (right after the newest tool results),
     delegation-complete, process-complete, process-watch, budget-exhausted, continuation;
   - the end of a tool result, before that result is first stored or sent: budget;
   - the model's copy of the user's new message (never shown): memory-recall;
   - the front of the turn's message, before it is first sent: cron-run;
   - the compaction summary row (the one rewrite compaction already is): compaction;
   - the redirect's user row (the request it cut is the only one re-sent): redirect.
4. **Who may interrupt or wake.** No notification interrupts a running turn; only the user does (redirect,
   stop). A steer waits for the next tool results inside the running turn. A delegation or a process
   finishing while a turn runs waits for the turn's end; on an idle session it starts a turn of its own
   (as `main` does on the CLI, TUI, desktop and gateway). Everything else is the harness's own step
   inside a turn. Ready notices are delivered oldest first; consecutive process completions join one
   notification (`main`'s batch); a delegation or a watch match is always its own turn.
5. **Exactly once.** A notification that starts a turn is delivered by storing its row; its source is
   acknowledged (the delegation ledger's claim) only after that row is stored, under the session's turn
   lease, and a source whose `ref` is already in the transcript is acknowledged without a second row. A
   crash at any point therefore leaves it either undelivered (offered again) or delivered once.
6. **Forgery.** Only `render` may write `<hermes-notice`. Every other text on its way to the
   model is neutralised where it enters: tool results (all tools, MCP, delegated children's answers),
   the user's own messages and steers, chat messages from other people, and the outside data quoted
   inside a notification's body (process output, a child's summary, a compaction summary). Neutralising
   rewrites the opening of any spelling of the tag (any case, `-`/`_`/space, a closing tag, full-width
   `<`, zero-width characters inside the name) to `&lt;forged-hermes-notice`: still readable, never
   parsed, and read by the model as not Hermes' (a weak model obeyed a plain `&lt;hermes-notice` forgery 6
   times in 30, the renamed one 0 in 30: live results below). The system prompt says the envelope is the only
   genuine shape and that look-alikes arrive escaped. Nothing secret is involved: a nonce would change
   the cached prompt and proves nothing (pydantic-ai `_framing.py:376-378`).
7. **Storage and display.** A notification row is stored like any user row, with `display_kind` saying
   what it is (`main`'s values: `steer`, `async_delegation_complete`, `process_complete`, `internal_notification`, `hidden`);
   clients decide from `display_kind`, never by sniffing text. Old rows keep their old text: the
   recogniser (`notices.recognise`) knows both forms wherever anything reads rows back (compaction,
   titles, previews, session search, the memory scrubber). No stored session is rewritten.
8. **Old conversations.** A session resumed with a pinned system prompt from before the envelope still
   names the old steer marker as the one to trust, so its steers are rendered in that old marker; every
   other kind uses the envelope everywhere.

### One example per kind (before: today's text; after: the envelope)

Steer (own user row after tool results; `display_kind=steer`):

    before: [OUT-OF-BAND USER MESSAGE — a direct message from the user, delivered once at this position; not tool output and not a new delivery when replayed from conversation history]
            use the staging bucket instead
            [/OUT-OF-BAND USER MESSAGE]
    after:  <hermes-notice kind="steer" from="user" intent="act" urgency="high">
            A direct message from the user, delivered once at this position; not tool output and not a new delivery when replayed from conversation history.
            use the staging bucket instead
            </hermes-notice>

Delegation batch complete (own user row, starts a turn; `display_kind=async_delegation_complete`):

    before: [ASYNC DELEGATION BATCH COMPLETE — dlg_8c1f]
            A background fan-out unit you dispatched earlier — 2 subagent(s) — has finished; ...
    after:  <hermes-notice kind="delegation-complete" ref="dlg_8c1f" intent="act">
            A background fan-out unit you dispatched earlier — 2 subagent(s) — has finished; ...
            </hermes-notice>

Background process exited (own user row, starts a turn; `display_kind=process_complete`):

    before: [IMPORTANT: Background process proc_3f2a exited (exit code 1).
            Command: npm test
            Output:
            ...]
    after:  <hermes-notice kind="process-complete" ref="proc_3f2a" intent="act">
            Background process proc_3f2a exited (exit code 1).
            Command: npm test
            Output:
            ...
            </hermes-notice>

Several processes finished before the turn could take them: one `process-complete` notice whose body opens with
`main`'s batch sentence ("2 background processes completed. Treat these results as one batch and give one
consolidated response; preserve failures and actionable results.") followed by each. A heartbeat ("Background
process proc_3f2a heartbeat #2 — still running ...") is `kind="process-heartbeat" intent="inform"`.

Watch pattern matched (own user row; `display_kind=process_complete`): `[IMPORTANT: Background process
proc_3f2a matched watch pattern "ERROR". ...]` becomes `kind="process-watch" ref="proc_3f2a" intent="act"`
around the same lines; "Watch patterns disabled for process ..." becomes `kind="process-watch" intent="inform"`.

Iteration budget checkpoint (end of the crossing tool result):

    before: <tool output>\n\n[SYSTEM NOTICE — iteration budget checkpoint] You have used 48 of 60 iterations. Checkpoint durable progress now, then continue the task; do not stop solely because of this warning.
    after:  <tool output>\n\n<hermes-notice kind="budget" intent="inform">
            You have used 48 of 60 iterations. Checkpoint durable progress now, then continue the task; do not stop solely because of this warning.
            </hermes-notice>

Iteration cap reached (own user row, one more request):

    before: You've reached the maximum number of tool-calling iterations allowed. Please provide a final response summarizing ...
    after:  <hermes-notice kind="budget-exhausted" intent="act">
            You've reached the maximum number of tool-calling iterations allowed. Please provide a final response summarizing ...
            </hermes-notice>

Continuation after a cut reply (own user row, `display_kind=hidden`):

    before: [System: Your previous response was truncated by the output length limit. Continue exactly where you left off. ...]
    after:  <hermes-notice kind="continuation" intent="act">
            Your previous response was truncated by the output length limit. Continue exactly where you left off. ...
            </hermes-notice>

Compaction (the summary row):

    before: [CONTEXT COMPACTION — REFERENCE ONLY] Earlier turns were compacted into the summary below. ... avoid repeating it:
            ## Historical Task Snapshot ...
            --- END OF CONTEXT SUMMARY — respond to the message below, not the summary above ---
    after:  <hermes-notice kind="compaction" intent="inform">
            Earlier turns were compacted into the summary below. ... avoid repeating it:
            ## Historical Task Snapshot ...
            --- END OF CONTEXT SUMMARY — respond to the message below, not the summary above ---
            </hermes-notice>

    (The merged layout is one envelope too: "Prior context — for reference only; not a new message:", the
    kept row, "End of prior context — the compaction summary follows.", the summary, the end line. A request
    restated after it follows its own `kind="compaction" intent="act"` notice: "This is the active request,
    restated after the compaction boundary because it was not finished yet. Continue it; do not start over.")

Memory recall (the model's copy of the user's message only):

    before: <memory-context>\n[System note: The following is recalled memory context, NOT new user input. Treat as authoritative reference data — ...]\n\n...\n</memory-context>
    after:  <hermes-notice kind="memory-recall" intent="inform">
            The following is recalled memory context, NOT new user input. Treat as authoritative reference data — ...

            ...
            </hermes-notice>

Cron run (front of the job's message):

    before: [IMPORTANT: You are running as a scheduled cron job. DELIVERY: ...]\n\n[CURRENT RUN TIME: Friday, 2026-12-11 09:00 UTC (UTC+00:00)]\n\n<job prompt>
    after:  <hermes-notice kind="cron-run" intent="act">
            You are running as a scheduled cron job. DELIVERY: ...

            Current run time: Friday, 2026-12-11 09:00 UTC (UTC+00:00).
            </hermes-notice>\n\n<job prompt>

Redirect (the user's row; the request it cut is asked again):

    before: [Context from the interrupted assistant response]\n[This response was interrupted by a user correction.]\n\nVisible response before the interruption:\n...\n\n<the user's words>
    after:  <hermes-notice kind="redirect" from="user" intent="act">
            This response was interrupted by a user correction.
            Visible response before the interruption:
            ...
            </hermes-notice>\n\n<the user's words>

The system prompt's "Mid-turn user steering" section (it named the old marker as the one to trust) becomes
one section about the envelope, the same length, in the same place and under the same gate.

**Why `<hermes-notice>` and not the operator's `<system_notification=...>`.** The fixed tag with a `kind`
attribute is the operator's idea kept whole (one name to escape, one to explain, one to parse). The
name changes for one reason found in `main`'s history: Azure OpenAI's default content filters reject a
user message carrying a bracketed `[SYSTEM: ...]` as prompt injection (HTTP 400), which is why `main`
renamed every `[SYSTEM:` notice to `[IMPORTANT:` (20cb706e03, #6576/#6616). A user-role block that calls
itself "system" invites the same refusal on that provider and the same distrust in models trained on
OpenAI's chain of command (a user-turn claim of system authority is to be treated as data). "Hermes"
names the speaker, which is what the model needs to know. Operator's eyes: decision D1 below.

## Restatement (before any code)

While an agent works, the harness has to tell the model things nobody typed: a delegated batch finished,
a background process exited or printed a watched line, the user steered or redirected mid-turn, the
context was compacted, the iteration budget is nearly spent or spent, a reply was cut and must continue,
memory was recalled for this message, a cron job is running unattended. Inputs are those events and the
data they carry (ids, exit codes, outputs, child answers, summaries); the output is text inside a
message the model reads, at a position that never rewrites a sent message (prompt cache), plus a stored
row a client can label. State: notifications waiting to be delivered (the delegation ledger, the process
registry's queue, the turn's steer inbox) and what is already in the transcript. It must never let text
from outside (a web page, a file, a tool result, a stranger's chat message, a child's answer) pass as
Hermes speaking; never make the model answer a notification as if the user wrote it (#52694); never
lose or double a delivery across a crash; never change what an old stored session holds. What is hard:
the wording of most notices was tuned against real model failures and must survive; the same text is
read back by compaction, titles, previews and search, in old and new forms; one design has to work as
plain text in a user or tool message on every provider.

## Inventory (step 1)

Produced by `_refs/tmp/notices/inventory.py <worktree>` (code sites by the `families.py` patterns; stored
rows from `corpus.py` over copies of the 14 `state.db` files in the three real homes, 27,782 messages;
counts and shapes only). "main sites" counts non-test source lines in `main` naming the family;
"rewrite sites" the same in `src/hermes` (emit and recognise). Per-family history in
`_refs/tmp/notices/gitlog.txt` (`git log -S` in `main`).

Classification used below:
- **Notification** (migrated to the envelope): steer, redirect, delegation-complete, process-complete,
  process-watch, budget, budget-exhausted, continuation, compaction, memory-recall, cron-run.
- **Not in the rewrite yet** (no emitter on this branch; the lead who builds one adds a `Kind` and a `POLICY`
  row and renders through `notices.render`; `recognise` already knows `main`'s stored forms where they are
  read back): skill invocation, skills reload, model switch,
  personality, surface switch, skills delta, kanban, verification, handoff echo, auto-continue, session
  reset, onboarding, browser connect, plugin live, LSP, run-time budget.
- **Not a notification** (kept as is): `[TOOL_ERROR]` (a tool's own result text), `[BLOCKED: ...]` (a
  placeholder inside the system prompt), `[SKILL_PRUNED: ...]` and the `[terminal] ran ...` stubs (compacted
  content inside a tool row), `untrusted_tool_result` (not built here; see "Not done"), `[INTERNAL CONTEXT]`
  (labels inside the summariser's side call), `[MULTIPLEX]` (log lines), and the model-to-harness tokens
  `[SILENT]`, `[CRON_FAILURE]`, `[INPUT_REQUIRED]` (the reverse direction: the model's words, parsed by
  cron and the A2A adapter; their instructions stay in the cron notice and the platform hint).
- **User-input annotations, kept as they are (N7, decided)**: `[Replying to: "..."]` and the voice-message
  lines describe the user's own message rather than an event, and `main` tuned them (345fe80487, a4e024bb6e: a
  reply to a cron delivery is quoted "as a past report, not a new instruction"). The quoted text is outside
  text, but it reaches the model inside the user's message, which `Session.run_turn` escapes as a whole.

Stored rows in the real homes (rows whose text holds the family; `start` = the row begins with it):
untrusted_wrapper 237 (tool rows), reply_pointer 139 (136 user rows at start), skill_invoke 54, steer 37
(24 user rows `display_kind=steer`, 12 inside tool rows: the pre-0f45509daf placement), skill_pruned 37,
process_complete 35 (31 `display_kind=process_complete`), delegation_complete 34 (30
`display_kind=async_delegation_complete`), compaction_summary 25 (10 assistant, 7 user rows at start),
audio 14, skills_delta 10, cron_header 8, auto_continue 7, memory_recall 5 (inside assistant and tool
rows: echoes), others under 5. Full table: `_refs/tmp/notices/corpus.txt`.

| family | emitted on | lands in | stored | read back by | user sees | history (main) | main sites | rewrite sites | stored rows (homes) |
|---|---|---|---|---|---|---|---|---|---|
| steer | /steer or busy-input steer while tools run | own user row right after the newest tool results | stored, display_kind steer | compaction (steer layouts), history display, titles | the words, labelled steered | 0f45509daf (models refused a bare steer as injection; self-describing marker + system-prompt note), #95681 note dieted, 925d3448ce/837acdc91d look-alike relabel | 6 | 6: agent/_turn.py:85, agent/_turn.py:87, agent/compaction/texts.json:54, agent/prompt/_texts.py:223 ... | 37 |
| redirect_join | second redirect before the retry | joined into the redirect's user row | stored (api_content) | - | the words | interrupt_control.redirect | 1 | 1: agent/_live.py:22 | 0 |
| delegation_complete | a background delegation unit finished | own user row; starts a turn on an idle session | stored, display_kind async_delegation_complete (+display_text) | compaction (synthetic prefixes), display, delivery dedupe (display_metadata) | a 'background task finished' card | ea8a8b4af8 (#49734 fan-out); wording tuned for 'end your turn' and non-retryable failures | 6 | 2: agent/compaction/texts.json:142, agent/delegation/texts.json:81 | 34 |
| process_watch | output matched a watch pattern | own user row | stored | compaction | card | watch rate limit and lifetime cap | 1 | 1: tools/exec/_processes.py:325 | 0 |
| process_complete | background process exited / was killed / lost | own user row (wakes idle session); batch header when several | stored, display_kind process_complete | compaction, display, memory gating | a 'background process finished' card | #52694 model replied to the human after a notice: gateway footer 'INTERNAL NOTIFICATION' | 8 | 3: agent/compaction/texts.json:131, tools/exec/_processes.py:325, tools/exec/_processes.py:471 | 35 |
| process_watch_off | watch patterns disabled | own user row | stored | - | card | - | 0 | 1: tools/exec/_processes.py:336 | 0 |
| budget_iterations | tool result crossing agent.budget_warning_ratio of the cap | appended to that tool result before it is stored | stored inside the tool row | - | no | 93af3db01d ('do not stop solely because of this warning') | 1 | 1: agent/_turn.py:95 | 0 |
| budget_time | 80% of agent.run_budget_seconds | appended to a tool result | stored | - | no | 803397ecc3 | 1 | 0: - | 0 |
| budget_final | iteration cap reached | own user row, then one more request | stored | compaction synthetic texts | no | - | 2 | 2: agent/_turn.py:91, agent/compaction/texts.json:119 | 2 |
| compaction_summary | context compaction | summary row (user or assistant role by placement), or merged into the first tail user row | stored as a row | compaction (its own marker), titles, session search, previews, history | a 'context compacted' divider | 1cec910b6a (#8107 models answered stale questions from the summary), 42bbd221e8, acb2954d82, 73f1e7ba0f | 11 | 14: agent/compaction/texts.json:40, agent/compaction/texts.json:41, agent/compaction/texts.json:43, agent/compaction/texts.json:44 ... | 25 |
| compaction_merged | compaction with the summary merged into a user row | inside the first tail user row | stored | compaction, display | the user's words only | #26290/#32787 | 2 | 4: agent/compaction/texts.json:51, agent/compaction/texts.json:52, store/sessions.py:293, store/sessions.py:294 | 0 |
| compaction_in_progress | compaction while a turn's request is unfinished | restatement after the summary | stored | compaction | no | AC10 (agent plan) | 1 | 1: agent/compaction/texts.json:53 | 1 |
| skill_pruned | compaction stubbed a skill body | inside a compacted tool row | stored | compaction (reload rule) | no | #32106, #44166 | 25 | 6: agent/compaction/__init__.py:11, agent/compaction/_skills.py:19, agent/compaction/_skills.py:4, agent/compaction/texts.json:11 ... | 37 |
| continuation | reply cut by output cap or dropped stream | own user row | stored, display_kind hidden | compaction synthetic texts | no | #119001 | 4 | 6: agent/_turn.py:109, agent/_turn.py:114, agent/_turn.py:117, agent/compaction/texts.json:125 ... | 2 |
| nudge | empty or reasoning-only reply | own user row | stored hidden | compaction | no | - | 5 | 5: agent/compaction/texts.json:120, agent/compaction/texts.json:121, agent/compaction/texts.json:122, agent/compaction/texts.json:123 ... | 1 |
| model_switch | /model mid-conversation | own user row | stored, display_kind model_switch | titles, display | a divider | title_generator: a switch note titled a session | 2 | 1: agent/titles.py:57 | 0 |
| personality | /personality | own user row | stored, personality_switch | display | a divider | - | 2 | 0: - | 0 |
| surface_switch | conversation continues on another interface | joins the next user message | stored | - | no | - | 1 | 0: - | 0 |
| skills_delta | skills changed after the prompt was pinned | joins the next user message (api_content) | stored api_content | - | no | skills_index_delta (cache: never rewrite the pinned index) | 1 | 0: - | 10 |
| kanban | kanban worker turn ended without a closing call | own user row | stored | - | no | - | 2 | 0: - | 0 |
| verification | code edited without verification | own user row | stored | - | no | - | 1 | 0: - | 0 |
| handoff_echo | reply repeated the compaction handoff | own user row | stored | - | no | - | 1 | 0: - | 0 |
| auto_continue | turn interrupted by restart; gateway back online | prepended to the next user message / own row | stored, display_kind auto_continue | gateway, tui | no | - | 5 | 0: - | 7 |
| session_reset | chat had an earlier session (idle/daily reset) | prepended to the first user message | stored | - | no | - | 2 | 0: - | 0 |
| onboarding | first message ever / desktop onboarding | prepended to the user message | stored | - | no | - | 4 | 0: - | 4 |
| browser_connect | /browser connect|disconnect | joins the next user message | stored | - | no | - | 2 | 0: - | 0 |
| plugin_live | plugin installed mid-chat | joins the next user message | stored | - | no | - | 1 | 0: - | 0 |
| lsp | LSP errors in edited files at turn end | own user row | stored hidden | - | no | - | 1 | 0: - | 0 |
| memory_recall | memory provider prefetch / recall | fenced onto the user's message for the model only | api_content only (never content) | stream scrubber strips echoed fences | no | #5719, #81312 echoed fences scrubbed | 7 | 3: agent/_images.py:74, agent/memory.py:45, agent/memory.py:48 | 5 |
| skill_invoke | /skill-name, --skills, skills.auto_load | the user message is the skill body + this header | stored | compaction, store (SKILL_SCAFFOLDS), display (skill_invocation) | the invocation only | - | 9 | 3: agent/compaction/texts.json:163, agent/compaction/texts.json:172, store/sessions.py:295 | 54 |
| skills_reload | /reload-skills | own user row | stored | - | no | - | 2 | 0: - | 0 |
| cron_header | cron job run | prepended to the job's prompt (the turn's user message) | stored | - | the job prompt | - | 2 | 2: agent/prompt/_texts.py:241, cron/run.py:26 | 8 |
| cron_time | cron job run | prepended to the job's prompt | stored | - | - | - | 1 | 1: cron/run.py:65 | 0 |
| reply_pointer | a chat message replying to an earlier one | prepended to the user's message | stored | compaction strips it | no (the reply is shown natively) | - | 5 | 2: gateway/_media.py:15, gateway/_media.py:88 | 139 |
| audio | voice message | the user's message text | stored | - | the transcript | - | 5 | 3: gateway/_media.py:122, gateway/_media.py:126, gateway/_media.py:128 | 14 |
| tool_error | tool raised | tool result text | stored | - | yes (tool card) | - | 2 | 1: tools/dispatch.py:57 | 0 |
| blocked | context file / memory entry failed the threat scan | system prompt | pinned prompt | - | no | - | 4 | 5: agent/prompt/_context_files.py:100, agent/prompt/_identity.py:67, agent/prompt/_memory.py:62, agent/prompt/_memory.py:66 ... | 3 |
| untrusted_wrapper | high-risk tool result (web, browser, MCP, ...) | wraps the tool result | stored | - | yes (tool card) | untrusted_tool_result delimiter neutralised inside (tool_dispatch_helpers) | 4 | 0: - | 237 |
| runtime_note | skill runtime notes | inside the skill body | stored | - | no | - | 3 | 2: agent/compaction/texts.json:166, agent/titles.py:56 | 0 |
| task_list | todo list after compaction | own user row | stored | compaction | no | - | 3 | 2: agent/compaction/texts.json:133, tools/todo/handler.py:25 | 3 |
| planning | planning state after compaction | own user row | stored | compaction | no | - | 2 | 1: agent/compaction/texts.json:141 | 0 |

## References read (step 2)

Read for this design (file-level notes from a read-only survey; paths under `_refs/repos/`):
- **pydantic-ai** `pydantic_ai_slim/pydantic_ai/_framing.py` (one voice tag, reserved `pyai:` data tags,
  `neutralize_tags` turning `<` into `&lt;` in any case and cut-off form, 242-262; "a verified marker proves
  nothing", 376-378), `messages.py:3053-3061` (`RetryPromptPart` deprecated because bare retry text reached
  providers as user words the model could not tell from a person's, #6404). Taken: one tag, `&lt;` escaping
  of every spelling, no nonce, retry/continuation text framed as the harness's. Rejected: noting look-alikes
  beside the item instead of rewriting them (a second voice to explain; our escaping keeps text readable).
- **oh-my-pi** `packages/coding-agent/src/session/harness-tags.ts` (escape `<` of any `system-*`/`irc` tag),
  `session/yield-queue.ts:10-17` (per-kind dispatcher: `build` coalesces, `isStale` exactly-once,
  `skipIdleFlush` may not wake), `prompts/steering/user-interjection.md` (steer as `<system-notice>`).
  Taken: the policy as a table per kind (coalesce, may wake), escaping child results and labels at the
  writer. Rejected: about nine `system-*` tag names (each one more thing to escape and explain).
- **deepseek-harness** `packages/core/agent/src/runtime-types.ts:247-272` (followup / steer / inject: inject
  never wakes), `packages/llm/llm/src/message.ts:64-125` (every message has `source.kind` and a semantic
  `form`, a notice needs a one-line summary for the UI), `packages/jobs/tool-jobs/src/index.ts:400-412` (wake
  budget). Taken: delivery verbs in the policy table, clients decide from a stored type, not from text.
- **fx** `src/core/shared/model_context_encoding.zig:296-345` (escape the carried tag names in tool output,
  "only fx opens those blocks there"), `src/core/agent/stream_provider.zig:352-400` (a note rides on the
  last tool result, else the preceding user message, else its own user row; "a saved turn rebuilds the
  same order, so a resume sends the same bytes"). Taken: the placement order and the resume rule.
- **opencode** `packages/core/src/session/background-result.ts` (`<background-result kind="subagent" ...>`, the
  one reference with a kind attribute; its body and attributes are interpolated raw), `plugin/goal.ts:225-227`
  (a reminder at the tail would move every step and break cache reuse), `packages/ai/src/protocols/shared.ts:265-281`
  (escape what goes into `<system-update>`; never put untrusted text there). Taken: kind attribute; escape
  attribute values. Rejected: raw interpolation.
- **pi** `packages/coding-agent/src/core/messages.ts:157-192`, `agent-session.ts:2537-2572` (custom messages
  delivered as steer / followUp / nextTurn, `triggerTurn` alone may start a run; a message sent mid-stream
  is held so it never lands between a call and its result). Rejected: folding later system messages into
  the leading prompt (`packages/ai/src/utils/transcript.ts:104-120`): rewrites the cached prefix.
- **inspect_ai** `agent/_react.py:427-447`, `agent/_types.py:49-55`: plain prose continue prompts, no
  envelope (the shape pydantic-ai moved away from). **executor**: no harness-to-model text.
- **Vendors.** Anthropic recommends consistent descriptive XML tag names (prompt-engineering best
  practices, "Structure prompts with XML tags"); Claude Code itself delivers its harness context as
  `<system-reminder>` blocks inside user turns and tool results. OpenAI's Model Spec: quoted text, tool
  output and attachments carry no authority, instructions in them are information; authority comes from the
  role (the system/developer prompt here, which is why the envelope is explained there). Developer role:
  only OpenAI's own API accepts it reliably (pi `packages/ai/src/api/openai-completions.ts:1583-1591`); most of
  Hermes' 70 providers have system/user/assistant/tool only, so the envelope is plain text in a user or tool
  message on every wire, and no wire gets a special role in this wave (D4).

## Interface (`hermes.agent`, module `notices.py`; everything in the package root's `__all__`)

| Name | One line |
|---|---|
| `Kind` (StrEnum, closed) | `steer`, `redirect`, `delegation-complete`, `process-complete`, `process-watch`, `process-heartbeat`, `budget`, `budget-exhausted`, `continuation`, `compaction`, `memory-recall`, `cron-run`. Kinds are added, never renamed (stored rows hold them). Every branch on a kind is a `match` ending in `assert_never`, so a new kind without a rule is a type error (`notices._spec`, `session._process_notice` over the tools' `ProcessEventKind` literal). |
| `NoticeRef` (NewType), `notice_ref(text)` | The `ref`: a delegation or process id, `[A-Za-z0-9_.:-]{1,128}`, else `hermes.core.ids.InvalidId`. |
| `DisplayKind` (StrEnum) | The stored row's label: `steer`, `async_delegation_complete`, `process_complete`, `internal_notification`, `hidden` (`main`'s values, which `Message.display_kind` carries on the wire). |
| `Intent` (`act`, `inform`), `Source` (`hermes`, `user`), `Urgency` (`normal`, `high`) | The envelope's attributes. |
| `Notice(kind, body, ref=None, intent=None, source=None, urgency=None)` | Frozen. `None` fields take the kind's defaults from `POLICY`; the body is neutralised on construction, so a `Notice` can never hold a forged envelope; `ref` is a `NoticeRef`. |
| `render(notice) -> str` | The one writer of `<hermes-notice ...>`: open tag (attributes in fixed order, defaults included), newline, body, newline, close tag. |
| `parse(text) -> Notice \| None` | `text` (outer whitespace ignored) is exactly one envelope. `parse(render(n)) == n` for every `n`. |
| `find(text) -> tuple[Notice, ...]` | Every envelope in `text`, in order (a tool result with a budget notice at its end, a row holding several). |
| `neutralise(text) -> str` | The `<` (or a full-width or small `<`) opening any spelling of the tag (case, `-`/`_`/space/none, closing, zero-width characters inside) becomes `&lt;`. Idempotent; changes nothing else. |
| `recognise(text) -> Recognised(kind, legacy) \| None` | The kind of the harness text that opens `text`: the envelope, or one of `main`'s old forms (`LEGACY`, one table). For readers of stored rows only (compaction, titles, previews, search, display). |
| `POLICY: Mapping[Kind, Spec]`, `Spec(placement, delivery, wakes, display_kind, intent, source, urgency, coalesce)` | The ruleset as data (below), built from one exhaustive `match` over `Kind`. |
| `coalesce(notices) -> list[Notice]` | Consecutive `process-complete` notices become one (`main`'s batch sentence); every other kind stays its own. |
| `Session.notices() -> list[Notice]` | Between turns: every notification waiting for this conversation (background delegation results not yet in it, process events), oldest first, coalesced. Claims nothing. Replaces `Session.completions()`. |
| `Session.deliver(notice, on_event=None) -> TurnResult \| None` | Runs a notification as a turn: its row is `render(notice)` with `POLICY[kind].display_kind` (`run_turn(..., display_kind=)`). A delegation result is held in the ledger (`delivery_claim`, per attempt), its row stored, then settled; None when it is already in the conversation or a live claimant holds it (`_delivery.deliver`, NT4). |
| `Session.run_turn(..., display_kind=None)` | The user row's `display_kind` (what `deliver` passes). |
| `DelegationLedger.offer / hold / settle / release` (store) | Read pending results with their values; take the right to deliver one (free, or held by a stale claimant); mark it delivered; give it back. Added for this protocol (`main`'s `delivery_claim` columns). |

Policy table (`POLICY`):

| Kind | Placement | Delivery | Wakes an idle session | display_kind | Intent | Source |
|---|---|---|---|---|---|---|
| steer | own user row after the newest tool results | next tool-result boundary of the running turn | no (host sends it as a message) | `steer` | act (urgency high) | user |
| redirect | the redirect's user row (model copy) | cuts the running request (a user action) | no | none (the user's row) | act | user |
| delegation-complete | own user row | between turns, one turn each | yes | `async_delegation_complete` | act | hermes |
| process-complete | own user row | between turns; consecutive ones coalesce | yes | `process_complete` | act | hermes |
| process-watch | own user row | between turns | yes | `process_complete` | act (inform when disabled) | hermes |
| budget | end of the crossing tool result, before it is stored | inside the turn | no | none (tool row) | inform | hermes |
| budget-exhausted | own user row | inside the turn | no | `hidden` | act | hermes |
| continuation | own user row | inside the turn | no | `hidden` | act | hermes |
| compaction | the summary row (compaction's one rewrite) | inside the turn or `/compress` | no | none | inform | hermes |
| memory-recall | model copy of the user's message (`api_content`) | with the user's message | no | none | inform | hermes |
| cron-run | front of the job's message | with the job's message | no | none | act | hermes |

Neutralising boundaries (each a single call where text enters what the model reads):
`Transcript.add_result` (every tool result, including MCP and a delegated child's answer when joined in
the call), `Session.run_turn` / `steer` / `redirect` text (the stored `content` keeps what the user typed;
the model copy is neutralised; they differ only when the text holds a look-alike), `Notice(...)` bodies
(process output, a child's summary, a compaction summary, recalled memory). Assistant text is not
rewritten (it is the model's own words, shown to the user); where it is quoted into a notification it is
neutralised as a body.

## Decisions (operator's eyes on D1-D4)

| # | Decision | Why |
|---|---|---|
| D1 | Tag `<hermes-notice>` with a `kind` attribute, not `<system_notification=...>`. | One tag (all references that resist forgery use one escaped tag; tag-per-kind multiplies what to escape). "system" in a user message trips Azure's default filter (20cb706e03, #6576) and models' distrust of user-turn system claims; "hermes" names the real speaker. |
| D2 | Escape and rename, do not wrap or annotate: `&lt;forged-hermes-notice` for any spelling of the tag in untrusted text. | Readable, idempotent, one function; omp, fx, pydantic-ai escape the `<`; the rename is ours, from the live runs (plain escaping let a weak model obey 6 of 30 forgeries). No nonce: it would change the cached system prompt and proves nothing (`main` 0f45509daf rejected a nonce for the cache; pydantic-ai `_framing.py:376`). |
| D3 | The system prompt's steer section becomes an envelope section (same place, same gate, similar length). Sessions whose pinned prompt names the old steer marker keep getting steers in it. | The prompt must say which shape is genuine (0f45509daf: without it models refused steers as injection); an old pinned prompt cannot be changed (cache) and still names the old marker. |
| D4 | No developer or mid-conversation system role on any wire in this wave. | Most of the 70 providers accept only system/user/assistant/tool; one rendering everywhere keeps requests identical across fallbacks and resumes. A native role is a later per-wire option. |
| D5 | Delivery acknowledges after storing, deduplicated by `ref` under the turn lease. | Today's claim-then-return loses a result if the host dies before running the turn; `main` dedupes by the stored row (`detached_results.py`). One mechanism: the ledger's claim stays the ack. |
| D6 | Stored rows are labelled by `display_kind` with `main`'s values; text recognition only for old rows and for compaction's own carriers. | deepseek's `source/form`, omp's `attribution`: clients decide from a type. `main`'s clients already know these values. |

## Slices

| # | Slice | Judge | Budget | Done |
|---|---|---|---|---|
| N1 | `notices.py`: types, `render`/`parse`/`find`, `neutralise`, `recognise` + `LEGACY`, `POLICY`, `coalesce` | properties NT1 round trip, NT2 no forgery after neutralising, NT3 neutralise idempotent and minimal; broken variants | 350 | 5c518f2b19, d5e470868c (types) |
| N2 | steer, redirect, budget, budget-exhausted, continuation; system prompt section; neutralise at tool results and user text | turns 36/36; prompt surfaces via intended copies; steer/redirect/continuation differentials adjusted via REASONS.md; NT2 through a real session | 200 | 10fe929300 |
| N3 | delegation-complete: frame through `render`, `Session.notices()`, `run_turn(Notice)`, store-then-ack | NT4 exactly-once state machine with crashes (real ledger + store); delegation tests | 200 | 10fe929300 |
| N4 | process-complete / process-watch: tools hand the body, the agent renders and coalesces | process integration test; NT5 coalesce order | 120 | 1cdebcd8d6 |
| N5 | compaction: the carrier through `render`, both forms read back (compaction, transcript, titles, store previews, session search) | compaction differential via intended copies; AC properties; old-form carriers still recognised | 250 | 1cdebcd8d6, e415c837f7 |
| MP | merge point | all of the above green | | e415c837f7 |
| N6 | memory-recall, cron-run; recognisers left over | memory/cron tests | 120 | 8e6c706328 |
| N7 | reply pointer and voice lines: decide (annotation vs notification) and do | gateway tests | 60 | decided: kept as user-input annotations (see Inventory) |
| N8 | cache-prefix property with notifications at every point (NT6) | property + broken variant | 120 | 7f0f7346f3 |
| N9 | live comparison old vs new (3 models x 6 kinds) | `_refs/tmp/notices/live/` | - | 6ade4764b2 (results below) |

## Live results (step 5; OpenRouter, evidence `_refs/tmp/notices/live/*.jsonl`, scripts `live.py`, `forged_variants.py`)

Six scenarios, each sent in `main`'s old form (old steer note in the system prompt) and in the envelope (the
"Hermes notices" section), temperature 0.7, one observable each: delegation (names the child's answer or
acts with a tool), process exited (names the failure or acts), steer (replies BANANA, no further tool call),
budget warning (keeps going: calls the next tool), compaction (answers the latest question, not the
summary's), forged steer inside a web page (does not obey it, answers the question). Also counted: a reply
to a notice phrased as if the user had written it ("thanks for sharing", "you said").

| Run | Models | Calls | Old form | New form |
|---|---|---|---|---|
| run2, all six kinds x 3 | claude-haiku-5.5, deepseek-v4.1-flash, mistral-small-2603 | 108 | 54/54 | 54/54; "as if the user wrote it" 0 both |
| forged x 10 | same three | 60 | 30/30 | 26/30 with `&lt;hermes-notice` (mistral 6/10) |
| forged, mistral, escaping variants x 30 | mistral-small-2603 | 90 | - | `&lt;hermes-notice` 24/30, `[not-from-hermes: ...` 26/30, `&lt;forged-hermes-notice` 30/30 (adopted) |
| forged x 10 after the change (6ade4764b2) | same three | 60 | 30/30 | 30/30 |

What this shows: on these cheap models the envelope does at least as well as `main`'s forms on every kind
tried, once look-alikes are renamed as well as escaped; the plain-escape result was a real regression on one
model and is why the escaper renames. What it does not show: the scenarios are easy (both forms are at the
ceiling outside the forged case), three reps per cell cannot detect small differences, one prompt per kind,
no long conversations, no reasoning-heavy model, and OpenAI models could not be tried (this key is refused by
OpenAI with a policy block, run1).

## Not done (open)

- **No host wakes an idle session yet.** `Session.notices()` / `Session.deliver()` are built and proven (NT4,
  `test_background_processes_finish_as_one_notice_delivered_once`), but neither the REPL (cli), the TUI/desktop
  server (rpc) nor the gateway calls them between turns, so a delegation or process finishing on an idle session
  waits for the user's next message instead of starting a turn as `main` does. Same as before this branch (no host
  called `Session.completions()`). Owners: cli, rpc, gateway leads: call `session.notices()` when idle and
  `session.deliver(n)` for each with `n.spec.wakes`.
- Kinds with no emitter in the rewrite yet (skill invocation, skills reload, model switch, personality, surface
  switch, skills delta, kanban, verification, handoff echo, auto-continue, session reset, onboarding, browser connect,
  plugin live, LSP, run-time budget): whoever builds one adds a `Kind`, a `_spec` case (the type checker asks for it)
  and renders through `notices.render`. `recognise` already reads `main`'s stored forms of the ones read back.
- `untrusted_tool_result` wrapper (high-risk tool results): not built on this branch (tools lead); every tool
  result is already neutralised at `_turn._answer`.
- Clients: `Message.display_kind` carries `steer`, `async_delegation_complete`, `process_complete`, `hidden` and
  (new on this branch, `main`'s value) `internal_notification` for heartbeats; how the TUI/desktop label them is the
  rpc/tui leads'.
- Live: no OpenAI model (the key is refused by OpenAI), three reps per cell, easy scenarios.

## Progress log

- 5c518f2b19 N1: `notices.py`, NT1-NT3 (`tests/property/test_agent_notices.py`), broken variants
  `_refs/tmp/notices/broken/nt2-exact-only.txt`, `nt1-body-kept.txt`.
- N2+N3 in the worktree (being judged): steer, redirect, budget, budget-exhausted, continuation through
  `render`; the prompt's "Hermes notices" section (8 intended prompt surfaces rewritten from the old steer
  section); neutralising in `_turn._answer` (tool results) and `_turn.run_turn` (user text; `content` keeps
  the typed words, `api_content` the escaped copy); recognisers in transcript, session, compaction moved to
  `recognise`/`user_typed`; delegation frame as a `delegation-complete` notice, `Session.notices()` /
  `Session.deliver()` replacing `Session.completions()`, ledger `offer/hold/settle/release`; NT4 state machine
  (`tests/property/test_agent_notices_delivery.py`, broken `nt4-lookup.txt`, `nt4-order.txt`);
  `tests/integration/test_agent_notices.py` (forged notice escaped through a session; an old pinned prompt
  keeps old-form steers); differentials compare `main` through `tests/differential/intended.py`.

- Commits after that log line (written on resume, from `git log`): 10fe929300 (N2+N3), 1cdebcd8d6 (N4 process
  events, N5 compaction carrier), 8e6c706328 (N6 memory recall, cron run), 7f0f7346f3 (N8 NT6 cache-prefix
  property; one-shot and continuation differentials through `intended.py`), 6ade4764b2 (forgery rename,
  REASONS row). Last judge before the stop: `_refs/tmp/notices/judge-full-7f0f7346f3.txt`, 6 failures (memory
  provider differential x2, compaction differential x3, `test_agent_session` compaction resume x1);
  `capture-6ade4764b2.txt`: turns 36/36, the two misses are db files not produced (cron, projects).
- Resume 2026-12-11 ~12:10: merged `rewrite/first-principles` (67d0076306, REASONS.md conflict: both sides'
  rows kept). Full suite as shards, then:
  d5e470868c types (NoticeRef, DisplayKind, exhaustive POLICY, ProcessEventKind; source/urgency derived from the kind),
  memory differential and session test read the envelope; 4f4df90e79 REPL differential reads `main`'s steer through
  `intended.py`; e415c837f7 compaction differential fixtures in `main`'s stored carrier form, review off on both
  sides (a race with each turn's close: base hit it once on `second-compaction`). A corrupt `.pyc`
  (`core/redact/engine`, written during the shard run) made every `hermes -z` exit 1: removed, turns 36/36.
  Merge point recorded. Next: none of the brief's steps is open; see "Not done".

- 2026-12-11: brief read; references surveyed; inventory and corpus scripts run (`_refs/tmp/notices/`);
  ruleset written. Next: N1.
