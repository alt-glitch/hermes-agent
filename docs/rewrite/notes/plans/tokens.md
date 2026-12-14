# tokens: audit of every token Hermes sends that the user did not type

Worker: tokens. Worktree `/home/dev/workspaces/_refs/wt2/tokens` (branch `rw/tokens`), wrapper `_refs/wt2/tokens.sh`.
Scratch: `/home/dev/workspaces/_refs/tmp/tokens/` (copied homes under `homes/`, delete when done).

## Merge points
- MP1 LANDED (12:1x): the lead merged candidate a427568d4c into rewrite/first-principles as 6f18c06f99 (batch 11,
  integration 271bfe5017). rw/tokens cd88e140b8 = that tree exactly (nothing unlanded). My queued full suite was
  cancelled: the integration worker runs the landed tree's suites; the 6f50bbffa5 checks/targeted below are the
  same code: turn.py, tools/registry, tools/__init__, notices, session, agent/prompt are byte-identical between
  6f50bbffa5 and cd88e140b8 (git diff empty). Rerun at cd88e140b8 (targeted-landed.txt): batch budget diff +
  property, agent_notices, notices_cache, core_prompt, agent/tools prompt surface, agent_session: 80 passed, 0 failed.
  FULL SUITE: none completed at any tokens head (the run queued 07:34 died in the power loss before a slot; re-queued 08:55, killed at
  09:35 at 12-74% when the base moved, 3 F marks in shards 3/5 never identified, results deleted; the 6f50bbffa5 run
  was cancelled in the queue). The integration's full run 12 at 271bfe5017 (which contains tokens MP1) is pending
  in the item-5 set (plans/integration.md top). Item 4 done; P1-P8 wait for the operator.
- MP1 candidate 6f50bbffa5 (= a427568d4c merged with rewrite/first-principles 16912e0521: core-v1 MP1, bots;
  conflicts were import lines and REASONS rows only). checks.sh at 6f50bbffa5 all clean (checks-mp1f.txt); targeted
  22 files at 6f50bbffa5 (the set below + test_agent_served_after_compaction): 210 passed, 0 failed, 7 skipped
  (targeted-mp1f.txt). Full suite: cancelled 12:15 in the queue (see MP1 LANDED).
- (the SHA the lead landed, as 6f18c06f99) MP1 candidate a427568d4c (= 5a4d9298ee's B1 + B2 + 14b, merged with rewrite/first-principles e0b0476329; the
  Ran x fit_batch merge resolved in 16b7349207). checks.sh at a427568d4c: ty/ruff clean, boundaries/patterns empty,
  slop 0 rose, types 0 over, just typecheck/lint/fmt 0 (`_refs/tmp/tokens/checks-mp1e.txt`). Targeted at a427568d4c
  (21 files: batch budget diff+property, notices + cache, session, live, code mode, tools surface, stream-json, rpc
  display, patch batch, edit counts, steer, questions, delegation tree, code program order, mcp, approval gate,
  core_prompt, agent/tools prompt surface; `targeted-mp1e.txt`): all pass but 1 flake = test_tools_mcp
  test_lazy_server_is_offered_from_the_schema_cache (schema cache file not yet written at load 50; passes alone x2
  here and on integration e0b0476329, whole file 22/22 here; MCP hub code, untouched by tokens). Full suite: queued
  on mpwt at a427568d4c: superseded in the queue by 6f50bbffa5, then cancelled.
- (superseded by a427568d4c above; its full suite was killed at 09:35 when the base moved) MP1 candidate 5a4d9298ee (= b422f1d606 + 14b): B1 per-batch budget + window-scaled cap, B2 SAID_ELSEWHERE dedup,
  14b voice guidance on the message; merged rewrite/first-principles ce4cc541d0. Suite tree: detached worktree
  `_refs/tmp/tokens/mpwt` (own .venv, wrapper `_refs/tmp/tokens/mp.sh`), moved to 5a4d9298ee while the full suite
  waited for a slot -> `_refs/tmp/tokens/full-mp1.txt`, results `full-mp1/`.
  checks.sh at 5a4d9298ee: ty/ruff clean, boundaries/patterns/slop/py_types rc 0 (0 rose), just typecheck/lint/fmt 0.
  Targeted at b422f1d606 (138 files agent_/tools_/core_prompt/differential tools_): 1 fail =
  test_ts02_detection_is_linear wall-clock 0.058 s < 0.05 at load 38 (approval code untouched by tokens).

## Task (from the lead's kickoff, 2026-12-13)
1. [x] Read the frontier prompting guides (OpenAI latest-model, Claude Opus 5.5, Claude Fable 5.2, and the pages they defer
   to); extract what they say about tool definitions, system prompts, length and emphasis.
2. [x] Measure total and per-component tokens per request at turn 1 and turn 20, main providers; cached prefix vs per-turn
   change; where per-tool and total budgets are enforced (main and rewrite) and whether they hold. Configs shaped like the
   operator's homes; counts only from the real homes. Rewrite vs main side by side.
3. [x] Recommend: cut / compress / defer / move out of cached prefix, each with saving, risk, guide.
   Keep the prompt-cache prefix property and prompt-surface tests meaningful (golden updates only with the reason in
   the commit body).
4. [x] Build the low-risk changes (dedup, tightened descriptions, deferral of rarely used tool docs) with before/after
   counts and honest test updates; record a merge point. Larger behavioural changes stay as proposals below.
No helper agents.

## Guide extracts (read 2026-12-13; WebFetch returns a summarising model's extract, quotes below are its verbatim quotes)

Anthropic, Prompting best practices (claude-prompting-best-practices), which the Opus 5.5 and Fable 5.2 pages defer to:
- "Add context to improve performance": explain *why* ("NEVER use ellipses" < "read aloud by a TTS engine, so never use
  ellipses"); "Claude can generalize from the explanation."
- Tool use: "If your prompts were designed to reduce undertriggering on tools or skills, these models might now
  overtrigger. The fix is to soften any aggressive language. Where you might have said 'CRITICAL: You MUST use this tool
  when...,' you can use more normal prompting such as 'Use this tool when...'". Overthinking: "Remove over-prompting...
  Instructions such as 'If in doubt, use [tool]' cause overtriggering." Migration item 6: reduce anti-laziness /
  use-tools-aggressively guidance.
- Long context: put long documents at the top, above instructions.
- Migration item 7: keep history append-only; editing earlier messages or rebuilding system/tools invalidates later
  thinking blocks (cache and preserved thinking).
Anthropic, Prompting Claude Fable 5.2:
- Changes to system/tools only in new conversations (prefix check: a changed system/tools fails a resumed conversation).
- "Keep caution from piling up": remove outdated instructions; "The model treats an instruction that contains 'never'
  as absolute" -> write the scope ("ask before deleting files" not "never delete files").
- "Style rules for writing: ... follows them closely, so a hard limit ... can make its prose choppy. Remove the rules
  you no longer need."
- "A token budget shown to the model ... removing a large budget lowered cost, with equivalent performance."
- Standing instructions to delegate: review/remove if it over-delegates.
Anthropic, Prompting Claude Opus 5.5:
- Effort is the main control for thinking; remove "think carefully" instructions in chat system prompts.
- Changing top-level effort invalidates cached messages; tools for the session declared from the first request
  ("adding it to tools later edits the conversation's prefix").
- Reminders appended in place (turn-scoped system messages) keep the cache matching; never edit earlier turns.
Anthropic, Define tools (tool-use docs the guides link):
- "Provide extremely detailed descriptions. This is by far the most important factor in tool performance ... what it
  does, when to use (and not), each parameter, caveats ... Aim for at least 3-4 sentences for each tool description."
- "Consolidate related operations into fewer tools" (an `action` parameter); namespacing names (matters with tool search).
- "Design tool responses to return only high-signal information ... Bloated responses waste context."
- input_examples cost ~100-200 tokens each. Tool-use system prompt overhead: 286 tokens for Opus 5.5 / Sonnet 5.5 /
  Haiku 5.5 (auto).
Anthropic, Tool search tool:
- "Claude's ability to pick the right tool degrades once you exceed 30-50 available tools."; multi-server setups
  "~55k tokens in definitions"; tool search cuts >85%.
- Use it when: 10+ tools, definitions >10k tokens, MCP aggregation. "Keep your 3-5 most frequently used tools
  non-deferred." Deferred tools are excluded from the system-prompt prefix; discovery appends inline (cache kept).
- "Add a system prompt section describing available tool categories."
OpenAI, latest-model (GPT 6.3 Astra) prompting: "Try removing broad instructions about formatting, coding style, and
  frontend design one at a time." "Keep the conventions, design requirements, and output formats your application
  relies on." No guidance on tool definitions, caching or length on that page.
OpenAI, function calling guide: "Aim for fewer than 20 functions available at the start of a turn ... soft
  suggestion"; "callable function definitions count against the model's context limit and are billed as input
  tokens"; "Use tool search to defer large or infrequently used parts of your tool surface"; "For deferred tools, put
  detailed guidance in the function description and keep the namespace description concise"; keep the tool list
  unchanged to maximise prompt caching; "We recommend always enabling strict mode."
Consequence for this audit: the guides back (a) removing duplication and stale/emphatic instructions, (b) deferring
cold tools and large MCP surfaces behind search while keeping hot tools eager, (c) keeping system+tools byte-stable per
conversation; they do NOT back shortening tool descriptions below a few sentences.

## Measurements (2026-12-13; scripts and raw output in `_refs/tmp/tokens/{scripts,out}`)

Method. Copies of the three real homes (scratch). Fresh turn-1 prefix: main through its `prompt-size` inspection
agent (`scripts/dump_main.py`), the rewrite through `Session.open`'s own setup/surface/prompt path
(`scripts/dump_new.py`), same home, same cwd (`code` = a hermes checkout with AGENTS.md, `plain` = empty dir), MCP
servers not connected on either side. main's inspection agent is wrong for `desktop`/`tui` (it resolves no toolsets
there: 3 bridge tools, no skills index), so desktop rows compare against main's latest STORED real session
(`system_prompts` rows). Tokenizers: o200k_base exact (GPT approximation; gpt-6.3-astra 403s on OpenRouter);
Claude = o200k x 1.578 (prose) / x 1.478 (tool JSON) + 286 tool-use overhead; Gemini = x 1.065 / x 0.995. Ratios
measured with 6 OpenRouter calls on PUBLIC fixture text only (`scripts/calibration.json`); no home content left
the machine.

Turn-1 prefix (system + tools[]), o200k tokens, main -> rewrite (provider-family tokens in brackets):
| configuration | system | tools | total | in family tokens |
|---|---:|---:|---:|---:|
| home-b cli, gemini, code repo | 18,713 -> 18,576 | 9,118 -> 8,988 | 27,831 -> 27,564 | gemini 29,002 -> 28,726 |
| home-b desktop, opus 5.5 (main stored) | 18,351 -> 18,528 | 9,652 -> 9,240 | 28,003 -> 27,768 | claude 43,520 -> 43,190 |
| home-c desktop, opus 5.5 (main stored) | 10,650 -> 13,230 | 16,975 -> 16,613 | 27,625 -> 29,843 | claude 42,190 -> 45,727 (rewrite cwd has AGENTS.md, the stored one did not) |
| home-c cron, opus 5.5 | 8,978 -> 8,930 | 10,212 -> 10,145 | 19,190 -> 19,075 | claude 29,553 -> 29,378 |
| home-c discord bot, opus 4.8 | 8,148 -> 8,173 | 8,835 -> 8,904 | 16,983 -> 17,077 | claude 26,208 -> 26,349 |
| profile-44a0d6 cli, sonnet 5.5 | 5,533 -> 5,480 | 8,789 -> 8,839 | 14,322 -> 14,319 | claude 22,012 -> 22,002 |
| mac cron, gemini | 9,216 -> 9,180 | 9,087 -> 8,968 | 18,303 -> 18,148 | gemini 18,857 -> 18,700 |
| mac telegram, gemini | 9,517 -> 9,541 | 9,130 -> 9,011 | 18,647 -> 18,552 | gemini 19,220 -> 19,127 |
| mac directsdk desktop, sonnet (main stored) | 10,180 -> 8,490 | 18,077 -> 15,311 | 28,257 -> 23,801 | claude 43,077 -> 36,321 |
| home-b cli, gpt-6.3 | 19,354 -> 19,217 | 9,204 -> 9,074 | 28,558 -> 28,291 | gpt 28,558 -> 28,291 |
| home-c subagent child, opus (main stored) | 8,129 -> 6,982 | 7,930 -> 7,205 | 16,059 -> 14,187 | claude 24,840 -> 21,958 |
| home-b subagent child, gemini (main stored) | 10,346 -> 10,711 | 7,407 -> 6,005 | 17,753 -> 16,716 | gemini 18,388 -> 17,382 |
Where rewrite and main are built offline from the same inputs they agree within 1%; the residue is intended
(notices envelope +60, REASONS 140), environment (git status unavailable in the rewrite's probe: workspace -124),
plugin parity (main's tern `rendering` section and plugin-section marker comments; main's advanced-delegation
`option` enum on delegate_task +196; `advanced-delegation:model-routing` skill not listed by the rewrite), and
stored-vs-fresh drift (MCP servers in main's stored tool_search listing: +1.2-2.1K).

Composition (home-b cli, rewrite, o200k): SOUL.md 2,735 (user's file); AGENTS.md 3,055 (repo file); Hermes
guidance 1,793; surface/session facts 497; skills index 9,272 (471 skills; header 209); memory+user 988; plugin
sections 236; tools[] 8,988 (17 listed + bridge 846). Largest single tools: delegate_task 1,003, manage_connections
952, skill_manage 923, execute_code 740, browser_exec 754, terminal 626, memory 610. With kanban on (home-c): 14
kanban tools = 6,369.

Turn 1 vs turn 20 (scripted 20-turn session, home-b home copy, both trees, same script: terminal + read_file +
search_files per turn): request 1 main 22,965 / rewrite 23,771 (rewrite is a resumable cli session, main `chat -q`
oneshot: +notices section, +clarify); request 58 (first of turn 20) main 43,979 / rewrite 44,728. Growth per turn is
identical (typed 18/turn, tool calls ~124/turn, tool results ~895/turn of which JSON framing ~84). In 60 requests on
each side every request extends the previous byte for byte (same system, same tools[], earlier messages
unchanged): the whole system+tools prefix is cached; only appended messages change.
Real main transcripts at turn 20 (5 sessions with >= 20 user rows): prefix 17-31K; user-typed 1-4K; Hermes
notices 0-24K (process/delegation completions); one compaction summary 20.8K; tool results 31-290K.
Real cache-read share (main's own usage columns): 85-98% for long desktop/cli/subagent sessions; 59% discord bot,
26% a one-shot profile, 0% on single-call sessions: sporadic chat surfaces and short sessions pay the prefix uncached.

Tool-result framing over every stored real result (14,971 results, 18.66M o200k tokens): JSON structure 777K (4.2%)
+ string escaping 977K (5.2%) = 9.4%. terminal escape 507K, read_file escape 282K; structure-heavy: tool_call 31%,
delegate_task 46%, write_file 38%, link_pull_request 50% of their tokens. skill_view results 1.41M (7.5% of all
result tokens; main's own one-shot study measured skill text at 34% of tool-result bytes).

Real tool use (388 sessions with messages): terminal 254 sessions, read_file 178, skill_view 128, write_file 124,
patch 99 ... skill_manage 46/224 offered, delegate_task 18/142, memory 7/142, browser_exec 6/212, clarify 4/73,
skills_list 5/224; deferred process_manage is called through the bridge 284 times in 49 sessions (more than most
eager tools); kanban tools 0 calls despite being listed in home-c's cli/desktop sessions.

Budgets, where enforced:
- per result: main `tools/results.py` 100K chars (read_file uncapped), MCP 50K, scaled to 15% of the context window
  (#23767, floor 8K). Rewrite `registry/dispatch.py:405` 100K fixed, MCP 50K; NO context scaling.
- per turn (all results of one batch): main 200K chars, scaled to 30% of the window (floor 16K),
  `enforce_turn_budget` after every batch. Rewrite: NONE (grep: no aggregate anywhere). Does not hold.
- tool_search listing: both min(listing_max_tokens 4000, threshold_pct of context) (holds; real stored listings
  1.5-3.1K).
- memory 2,200 / user 1,375 chars (both; real homes at 99%). Context files: both truncate per file.
- compaction summary budget: main "Target ~7200 tokens", rewrite ~6000 (agent.md line 410, known).

## Recommendations / proposals for the operator
Figures are o200k tokens at MP1 5a4d9298ee on the homes copies (`_refs/tmp/tokens/out3/`); Claude ~x1.48 for tool
JSON, ~x1.58 for prose. Built (low risk): (B1) per-batch tool-result budget + window-scaled per-result cap (main's
#23767; the rewrite had no aggregate budget at all); (B2) a line the same prompt already says in another section is
sent once (`texts.SAID_ELSEWHERE`, 5 lines, 0-160 saved per request: discord bot 0, home-b cli 160); (14b) a spoken turn's guidance rides on its
message, so the cached system prefix survives voice turns. Not built, for the operator: each changes what the model
can reach or is told, or departs from main.
- P1 skills index: the largest controllable block (skills section incl. its guidance, o200k: home-b 9,292 = 50% of
  its system prompt; home-c desktop 5,900 = 45%; discord bot 5,092 = 62%; the <available_skills> listing alone is
  9,022 / 5,676 / 4,802). (a) Soften the header's "you MUST load ... Err on the side of loading ... load them even for
  tasks you already know". Saving: small directly; mainly fewer skill_view loads (skill_view results are 7.5% of all
  real result tokens, 1.41M). (b) Over N skills, list categories with counts and let skills_list page them. Saving:
  most of 5-9K per request. Risk: (a) and (b) both mean fewer skill loads, some of them wanted; (b) costs a
  skills_list call when a skill is needed. Guide: Anthropic best practices ("soften any aggressive language";
  "'If in doubt, use [tool]' cause overtriggering"), Fable 5.2 ("keep caution from piling up").
- P2 kanban: 14 tools, 6,368 eager on home-c and home-a-directsdk desktop (kanban toolset on), 0 calls in every stored
  session. Defer kanban_* behind tool_search except in a dispatcher-owned worker (HERMES_KANBAN_TASK). Saving 6.4K
  (~9.4K Claude) per request there. Risk: a person asking the desktop model to file or move a card costs one
  tool_search round trip first; a default change applies to every home (none sets tools.tool_search.defer); departs
  from main's curated deferred list. Guide: Anthropic tool search (defer when definitions >10k or 10+ tools; "keep
  your 3-5 most frequently used tools non-deferred"), OpenAI function calling ("use tool search to defer large or
  infrequently used parts of your tool surface").
- P3 defer manage_connections (955) and browser_exec (774-855) by default: called in 5 and 6 of 200+ offered
  sessions. Saving 1.7K (~2.6K Claude) per request on most surfaces. Risk: first use costs a tool_search round trip;
  tool_search's own text names manage_connections (must change with it); departs from main. Guide: as P2.
- P4 un-defer process_manage (420 eager): main's curated list defers it, yet it is called through the bridge 284
  times in 49 of 388 sessions, more than most eager tools. Token effect is a cost, not a saving: +420 (~620 Claude)
  per request everywhere, against one tool_describe round trip (~420 appended + one extra request) per session that
  uses it. Benefit is latency and one fewer step for the model, in 1 in 8 sessions. Risk: none functional; departs
  from main. Guide: Anthropic tool search ("keep your 3-5 most frequently used tools non-deferred").
- P5 tool-result framing: JSON structure 4.2% + string escaping 5.2% = 9.4% of 18.66M real result tokens (terminal
  escaping alone 507K, read_file 282K). Send terminal/read_file output as text with a one-line status header. Saving
  ~9% of the largest per-turn component (tool results are 31-290K of a 20-turn transcript). Risk: changes the result
  format main's models saw; every parser and differential test of those results moves. Guide: Anthropic define
  tools ("return only high-signal information ... Bloated responses waste context").
- P6 sporadic surfaces pay the prefix uncached (discord bot 59% cache-read, a one-shot profile 26%): a 1-hour cache TTL
  for messaging surfaces on Anthropic routes (write 2x, read 0.1x) where turns are more than 5 min apart. Saving: a
  discord-bot request that now misses pays ~26.3K Claude prefix at 1.25x (~32.9K input-equivalents); a 1-hour hit
  pays ~2.6K, ~30K saved per such request. Risk: a conversation with no second turn inside the hour pays 2x instead
  of 1.25x for its one write (+~20K equivalents); needs the gap distribution per surface to pick where it applies.
  Guide: Anthropic prompt caching (1h TTL pricing); Opus 5.5 page (keep the prefix byte-stable).
- P7 tool descriptions: the guides back detailed descriptions (3-4+ sentences); no shortening proposed.
- P8 the skills index prints a diagnostic to the model ("A copy of dogfood is not listed ...", ~60 tokens; rewrite
  `src/hermes/tools/knowledge/skills/index.py:95`). Parity today: main sends the same note
  (`agent/prompt_builder.py:1325`). Proposal: move it to `hermes skills` / doctor output. Risk: the model can no
  longer explain why a skill is missing. Guide: Fable 5.2 ("remove the rules you no longer need").

## Log
- 2026-12-14 resume after power cut. wip(power-checkpoint) 7a95d65215 = the per-batch budget (`fit_batch`, main's
  `enforce_turn_budget` #23767) + window-scaled per-result cap (`Budget.for_window`) + differential test
  `tests/differential/test_tools_batch_budget_vs_main.py` (5 cases). Verified: 5 pass; with the budget removed
  (room=1e12, Budget() unscaled) 4 go red. Kept. Merged rewrite/first-principles 36ca218aa8 (REASONS.md conflict:
  both rows kept) -> 8e5726d2f7.
- checks.sh at 8e5726d2f7: ty/ruff/boundaries/patterns/types clean; slop module_state +2 plugins (bindings/memory.py)
  +5 tools (browser/persistent.py, desktop/screen) not touched by tokens (base). Targeted suites (agent_*, tools_*,
  core_tools_surface, differential tools_*): 981 pass, 17 fail = browser_exec/browser_vault/computer_use (Chromium not
  installed / no display) + test_stock_cli_surface_equals_the_old_code (6 vs 7 deferred; fails identically on the
  integration checkout 36ca218aa8).
- Deleted run/{home-b,home-c,home-a}-{main,new} (rebuild from homes/ for re-dumps) and dyn/.
- 29697c42ce: fit_batch never grows a batch (a short result would become a longer notice; property test
  tests/property/test_tools_batch_budget.py, red without the guard: texts=['y'], settled=16000).
- 9d0cfc329c: SAID_ELSEWHERE dedup (B2). Before/after on homes copies (scripts/run_new.sh, out2/{before,after};
  5 of 12 rows no longer open: their homes route through `claude-subscription-directsdk-experimental`, a
  previous-plugin-API plugin the integration head now refuses — not tokens' change):
  | row | system before -> after (o200k) | saved |
  | home-b cli gemini (code) | 18,340 -> 18,180 | 160 |
  | home-b cli gpt-6.3 (code) | 18,981 -> 18,900 | 81 |
  | home-b desktop opus 5.5 (code) | 18,292 -> 18,235 | 57 (~90 Claude) |
  | home-a cron / telegram gemini, home-b subagent gemini | -48 each | 48 |
  | home-c discord opus 4.8 | 8,173 -> 8,173 | 0 |
- 2026-12-14 08:0x resume after reboot: merged ce4cc541d0 -> b422f1d606 (REASONS.md: both sides' rows kept).
  Made mpwt (detached at b422f1d606) for the merge-point suite so the main worktree stays free for 14b.
  Split with core (written in core-v1.md "From tokens"): tokens builds 14b's agent seam + REPL voice caller; core keeps
  rpc's desktop-voice/API split, 14c, 14d, 14e. Item 12 = rw/tokens B1.
- 5a4d9298ee 14b (B-cache): voice guidance rides on the message (`Kind.GUIDANCE`, model copy, stored in api_content)
  instead of the system message. Repro `_refs/tmp/tokens/scripts/probe_instructions.py` (req2/3 system_same=False)
  -> `probe_guidance.py` (True/True; stored row content = words, api_content = notice + words). Tests:
  integration test_a_spoken_turn_keeps_the_prompt_and_its_row_stays_the_persons + property
  test_agent_notices_cache (spoken turns generated); mutation `scripts/mutate_14b.py` (guidance back into
  instructions) -> both red. 13 related files green (notices, rows, legacy, cache prefix, cli repl, cron run, memory).
  ty/ruff/boundaries/patterns/slop/types clean at the worktree.
- Re-measured all 12 rows at b422f1d606 (`_refs/tmp/tokens/out3/table.md`): all open now (plugin API 1.6 landed;
  the directsdk refusal is gone). Tools rose ~+150-200 o200k on most rows vs 12-13: delegate_task 1,003 -> 1,202 =
  the advanced-delegation port's `option` enum (main parity, the +196 residue noted on 12-13).
- 2026-12-14 08:55 resume after power loss (08:21): full-mp1.txt was empty (suite died before a slot ran it). No wip
  checkpoint (worktree clean at 5a4d9298ee; integration still ce4cc541d0). Re-queued the full suite on mpwt at
  5a4d9298ee -> full-mp1.txt / full-mp1/.
- 09:2x integration moved to 57533b934e (docs/rewrite notes only). Merged -> ab1f1abe06 (diff vs 5a4d9298ee outside
  docs/: empty, so the full suite on mpwt at 5a4d9298ee covers its code). checks.sh at ab1f1abe06: all clean
  (`_refs/tmp/tokens/checks-mp1b.txt`). test_core_tools_surface.py 9/9 at the tokens head; the stock-cli surface
  test also passes on integration ce4cc541d0 now. Proposals P1-P8 refreshed with MP1 figures, saving/risk/guide each.
- 09:35 integration moved to 01cb94757f (batch 7: core's `Ran`, codemode's `ToolContext.tools`). Killed the MP1
  full suite on mpwt at 5a4d9298ee (base stale; shards at 12-74%, none failed bar 3 dots marked F not yet read).
  Merged -> 16b7349207: conflicts turn.py/dispatch.py/types.py resolved as planned in core-v1 "From tokens"
  (fit `ran.outcome`, keep the Ran via `turn._fitted`, batch-saved => Ran.capped=True; `_spill` no longer sets
  ToolOutcome.capped, which moved to Ran). ty + ruff(F,I001,TID251) clean. Targeted run -> targeted-mp1c.txt.
  Next: checks.sh, then full suite on mpwt moved to 16b7349207 (full-mp1.txt).
- 10:05 checks.sh at 16b7349207: all clean (checks-mp1c.txt). Targeted at 16b7349207 (18 files touching
  fit_batch/Budget/run_tool/Ran.capped/ToolFinished/GUIDANCE: batch budget diff+property, notices, notices cache,
  session, live, code mode, tools surface, stream-json, rpc display, patch batch, edit counts, steer, questions,
  delegation tree, code program order, mcp, approval gate): all pass, 1 teardown ERROR at load ~90 = main's own
  pm-runtime child still alive 5 s after main's oneshot exited (conftest `_reap` timeout 5); the file reran alone
  twice at load ~50: 5/5 pass, no leftovers. (The full 183-file targeted set ran ~3 dots/min under load 46-90; killed
  in favour of the queued full suite.) Full suite queued on mpwt at 16b7349207, waiting for a slot.
- 10:2x integration moved to 51fcf3f27c (slash MP3, shipping MP4). Merged clean -> 5cfe27a572 (turn.py, registry/,
  agent/prompt unchanged by it). checks.sh at 5cfe27a572 all clean (checks-mp1d.txt). mpwt moved to 5cfe27a572 before
  the queued suite got a slot, so the full suite runs at 5cfe27a572.

- 10:25 integration moved to e0b0476329 (terminal-v1 MP9). Merged clean -> a427568d4c; mpwt moved there (suite still
  queued; ~14 full suites waiting on 2 slots). checks.sh -> checks-mp1e.txt.
- 11:50 integration moved to 16912e0521 (core-v1 MP1, bots). Merged -> 6f50bbffa5 (REASONS rows both kept; import
  lines combined in turn.py and registry/types.py; ty + ruff clean). mpwt moved to 6f50bbffa5 (suite still queued).
  checks -> checks-mp1f.txt, targeted (22 files, + served_after_compaction) -> targeted-mp1f.txt.
- 12:15 integration 271bfe5017 contains tokens MP1 (6f18c06f99). Merged -> cd88e140b8 (REASONS: integration's
  order, same rows; tree equal to 271bfe5017). Cancelled the queued full suite (redundant with the integration's).
  Removed scratch: mpwt worktree (7.7G), homes/ copies (3G), full-mp1, tk, work. Kept scripts/, out*/ (21M).
  STATUS: checklist done. Open: P1-P8 (operator decisions). If one is approved: rebuild homes copies from
  _refs/hermes-homes into _refs/tmp/tokens/homes, re-measure with scripts/run_new.sh.
- 12:30 read "From core" (Stop/PictureLimit/epoch API) and "From integration" (batch 11): both handled by the
  merges above (turn.py and registry/types.py import Stop/PictureLimit; tokens uses no Cancel.set or dedup records).

## From core (2026-12-14 ~10:40 UTC): API changes on rw/core-v1 (land with core MP1)
- `hermes.model.cancel.Stop(reason, issuer: StopIssuer | None)`: `Cancel.set(stop: Stop = Stop())` takes a Stop, not
  words (`Cancel.reason` still reads the words; `Cancel.stop` the cause). `Session.interrupt(stop: Stop = Stop())`
  likewise. A person's stop is `Stop()` / `Stop("why")`; a system one `Stop.by(StopIssuer.X, "why")` (add a member
  if yours is new). A string passed to `set` fails when `.reason` is read. Exit reasons follow main
  (`interrupted_by_system(<issuer>)`, `interrupted_during_api_call[(<issuer>)]`). codemode's `ProgramRun._halt`
  already moved over in the merge (timeout = `StopIssuer.TIMED_OUT`).
- `hermes.model.pictures.PictureLimit` / `Fitter`; `Caller(pictures=fit)`; `wire.repair(..., fit=)`; the resizer
  stays in `hermes.tools.media.vision.pixels` (+ `fit`, `fitted_url`, `Shrunk`; `pixels` now in vision's `__all__`).
- `ConversationState.epoch`, `served(key, fresh)`, `results_left()`: keep read-dedup-like records via `served`.
## From integration (W0, 2026-12-14 ~12:15 UTC): landed in batch 11
rewrite/first-principles = 271bfe5017 (pushed) holds your merge point/candidate. Merge it before your next merge
point. Fixes at the merge: terminal's harness-33 TUI test entries carry core's per-input `held` (818d07597b);
tokens' imports/REASONS combined with core's; desktop's new @xterm/addon-serialize needs `pnpm install`. Full run
12 (queued) covers it. Integration is frozen until the item-5 set at 271bfe5017 ends (except item-5 fixes).

## From integration (W0, 2026-12-14 ~17:20 UTC): one semantic clash from MP1, fixed
test_cli_voice's stand-in Session read `instructions=`; MP1 sends the voice note as a GUIDANCE notice in `ahead=`.
Bisected to 6f18c06f99; fixed in the test on integration 0013a0bb4c (batch 13). Nothing for you to do.
