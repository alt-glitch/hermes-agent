# Agent-harness invariants to audit and build (operator, 2026-12-13)

The operator collected these across their work with several agents. Each is a behaviour a production agent harness
must get right. The operator's own notes are in [brackets]. The rewrite must hold every one that applies to Hermes,
proven by a test (property, integration or E2E; formal model where it is a state machine), with main's behaviour and
git history read first for intent. Where main gets it wrong (the operator: "if you read the git log and PR
descriptions you would find the core intent of the product but implementation is really lacking mostly due to
spaghetti code"), the rewrite implements the intent, not main's bug.

## A. Tool calls
1. Batching tool calls [grill, spec and build; models, LLM timings and their interactions with other processes might
   benefit from batching the way tool calls do. Code mode: https://developers.cloudflare.com/agents/tools/codemode/ ,
   https://lucumr.pocoo.org/2026/10/6/codemode/ , https://code.claude.com/docs/en/code-mode ; read deeply, engineering
   blogs, the reference repos omp (oh-my-pi), pi, opencode etc. for code mode; "basically the REPL/execute_code tool in
   hermes agent being ++"]
2. Parallelizing independent reads
3. Keeping dependent writes in order
4. Resuming a session after multiple tool calls in one reply
5. Telling the model which argument failed validation
6. Telling it how far over the size limit it went
7. Validating rules that don't survive conversion to JSON Schema
8. Treating a missing tool as a tool error, not a dead session
9. Making sure tool discovery doesn't start an OAuth flow [MCP]
10. Paginating the tool catalog
11. Loading rarely used tools on demand [deferral: already in]
12. Budgeting tokens per tool and across all tools [Hermes already fights for each token; do the audit; frontier
    prompting guides: https://developers.openai.com/api/docs/guides/latest-model ,
    https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5-5 ,
    https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-fable-5-2 ]
13. Sending the full instructions only when a tool is first used

## B. Prompt and cache stability
14. Keeping the prompt prefix stable across turns [prompt caching exists; the point is never breaking it]
15. Keeping tool definitions stable when web search kicks in
16. Making sure a screenshot doesn't invalidate the whole session
17. Handling tool output that quotes your own attachment syntax

## C. Model calls and streams
18. Preserving context after a failed model call
19. Refusing to resume a session with its history missing
20. Retrying a model stream that dies mid-answer
21. Catching errors that arrive as chunks in a successful stream
22. Distinguishing a provider abort from the user hitting stop [important]
23. Making stop actually cancel the model call [main's stop takes 5-10 s; must be fast]
24. Making sure a late stop can't kill the next turn
25. Reconnecting a stream without replaying the answer twice
26. Telling "never sent" from "sent but no response"
27. Reusing the same idempotency key across retries
28. Checking whether a write landed before trying it again
29. Capping retry backoff before the math overflows [use a library such as tenacity if it fits]

## D. Turn control: steering and queueing
30. Steering a running turn vs queueing the next one [look into the reference repos]
31. Queueing a message if the agent can't accept a steer [steering must be better in general: main does not accept
    images in a steer]
32. Preserving the order of rapid-fire corrections
33. Keeping queued messages on hold after stop [in main they often never come back, or end in broken states]
34. Recovering a message the server accepted but never acknowledged [graceful degradation across model/API, agent
    turn and the user experience in the TUI, desktop and CLI: what can be shown well that main does not; it needs
    careful design]

## E. Subagents, approvals, sign-in
35. Stopping an old worker from overwriting its replacement's work
36. Keeping one stuck agent from blocking everyone else
37. Letting a parent finish when its subagents are idle
38. Not letting a finished subagent wake a parent waiting on a human
39. Batching approval requests
40. Showing the exact account and action being approved
41. Separating one-time approvals from standing permissions
42. Binding approvals to the right run
43. Rejecting approvals for an outdated version of the request
44. Recovering an answer interrupted by a page refresh
45. Remembering which questions were already answered
46. Resuming after sign-in without restarting the task
47. Verifying which account actually signed in
48. Keeping a cancelled login from taking over the next turn
49. Redacting verification codes without redacting PR numbers

## F. Execution environment, jobs, delivery, accounting
50. Making sure the model edits files on the user's machine, not the inference host
51. Making bash, file uploads and file reads agree on the working directory
52. Preserving concurrent edits to the same file
53. Turning timed-out commands into background jobs
54. Waiting on a job by id instead of polling in a loop
55. Limiting how many background jobs can run at once
56. Telling truncated output from complete output
57. Telling a lost exit code from exit code 1
58. Detecting a VM that says "running" but won't answer
59. Telling the model when its VM went to sleep and woke up [important for cloud backends]
60. Opening localhost in the browser that can actually reach it
61. Not clicking submit twice after a browser timeout [browser tool]
62. Skipping missed runs when someone unpauses an agent [cron]
63. Keeping yesterday's output out of today's final answer [cron]
64. Retrying delivery without rerunning the task
65. Verifying the file you sent is byte-for-byte the one you checked
66. Counting cached input tokens only once
67. Excluding time spent waiting on a human from agent runtime
68. Logging a run's completion exactly once

## Reference the operator pointed at (2026-12-13): pi durable
`/home/dev/workspaces/_refs/repos/pi-mono/packages/durable` (`@earendil-works/pi-durable`, pi-mono 9a71cb5): "a durable
agent harness. Conversations, model turns, tool calls, and your own state are committed to storage before anything is
shown. If the process dies mid-turn, reopening the storage picks the work up." Read its README sections Persist and
Resume, Busy Conversations, Abort and Subagents, Child Tasks, Task Graph, Errors, and its docs/ design documents and
tests, for themes C (streams), D (steering and queueing), E (subagents) and item 4 (resume after several tool calls).
pi also has `packages/codemode` (QuickJS sandbox; tools as the only capability) for item 1.
