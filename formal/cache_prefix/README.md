# cache_prefix: the prompt-cache prefix (tools[] + system prompt) within one conversation

Bug classes: AC3 (prefix forked mid-session), AC12 (failover and `/model` identity, as resets),
TS08 (tools[] bytes change outside `/new`, `/reload mcp` or compaction), TS15 (late MCP connect and
reconnect); arch survey SM8 and I2 (`agent-core.md` §4).

## Invariant

- `PrefixStable`: between two consecutive requests of one conversation with no reset between them,
  the `tools[]` bytes and the system-prompt bytes are identical. A reset is a context compression
  or one of the explicit resets the old code documents as costing the prompt cache (listed below).
- `LateToolReachable`: every tool the session may use right now (a check_fn-gated core tool that
  became available, the MCP server's tool, `message_agent` in a Bot Chat) can be called on the next
  request: it is in `tools[]`, or `tool_call` on the Tool Search bridge dispatches it. Checked on
  the new design; on the old design it is a case run that shows what the old freeze costs.

Excluded as documented resets (each is a reset event in both specs, so a change across it is not
a counterexample):

| reset | why it is allowed |
|---|---|
| context compression | named by the invariant; `agent/conversation_compression.py:_rebuild_system_prompt_at_boundary` (2977) |
| `/reload mcp` | `apps/docs/content/en/reference/slash-commands.md:120,293` "asks first ... because it invalidates the prompt cache"; `user-guide/features/mcp.md:699` |
| `/new`, `/reset` | a new session (new id), so not "one conversation" |
| `/model` | `reference/faq.md:706` "Each `/model` switch resets the prompt cache"; `guides/troubleshooting-agent-quality.md:23` |
| provider failover, and the return to the primary at turn start | `user-guide/features/fallback-providers.md:159-160` "Fallback resets the prompt cache" |
| `/skills install --now`, `/delegation --now`, `hermes sessions refresh-prompts` | opt-in rebuilds; `guides/work-with-skills.md:109` |
| Bot Chat capability-epoch rebuild | `agent/conversation_loop.py:_bot_chat_prompt_stale` (698), logged as a "one-time prefix-cache break" |
| cwd or device change on resume | `agent/conversation_loop.py:_stored_prompt_matches_runtime` (976) rebuilds on purpose |

## Harm

Providers render `tools[]` before the system prompt and the messages, so any changed byte in
`tools[]`, a tail append included, makes the provider re-read the whole history at full input
price. The old code's own commit 65b0f00002 measured this as a 2% cache hit (#100336). Commit
3713483874 says the late-binding refresh costs nothing ("no cache cost"), but it doesn't hold.
Each break below is one full re-prefill on a turn the user didn't choose. Some also change what
the model can call:

- **Late MCP connect:** a slow server (2-6 s cold connect, per 3713483874) appends the
  `tool_search`/`tool_describe`/`tool_call` bridge on the next turn.
- **Bot Chat rename:** `message_agent` disappears from a Bot Chat, so the bot can no longer
  message its teammates. Its docstring calls the gate "Session-stable".
- **check_fn flip, then an unrelated `tools/list_changed`:** the flipped core tool joins
  mid-session. The freeze for #101367 (`agent/tool_snapshot.py:104`) only holds while
  `registry._generation` is still, and `mcp.md:699` says the tool set is "otherwise frozen".
- **Restart while the MCP server is still connecting:** the resumed session loses the bridge, so
  the deferred MCP tools can't be reached. When the server connects, the bridge comes back:
  a second break.

## Old code ↔ actions

| action | `path:function` (`path:line`) | what it does |
|---|---|---|
| `RequestSent` (tools) | `agent/turn_context.py:_refresh_mcp_tools_between_turns` (`agent/turn_context.py:627`) → `agent/tool_snapshot.py:refresh_agent_mcp_tools` (`:129`), `_publish_tool_snapshot` (`:87`), `_merge_preserving_prefix` (`:409`), `_reinject_authorized_dynamic_tools` (`:441`) | Only runs if `has_registered_mcp_tools()` (`tools/mcp/manager.py:1021`). It rebuilds tools[] from the registry. A sent name keeps its slot while it is fresh, a bridge tool, or still registered. New names go to the tail, unless held. They are held only while the generation and the selection haven't moved. `message_agent` is scrubbed, then re-added only if the gate passes. |
| `RequestSent` (prompt) | `agent/turn_context.py:build_turn_context` (`agent/turn_context.py:1224`) → `agent/conversation_loop.py:_restore_or_build_system_prompt` (`:811`), `_restore_pinned_tools` (`:758`) → `agent/tool_snapshot.py:restore_agent_tool_prefix` (`:359`), `_persist_system_prompt` (`conversation_loop.py:740`) | Runs when no prompt is cached. The stored prompt is reused if the history is not empty and `_stored_prompt_matches_runtime` (`:976`) passes. The tool pin is merged onto the live list. Otherwise the prompt is built and then persisted along with the tool pin. |
| `RequestSent` (`message_agent`) | `tools/message_agent_tool.py:ensure_message_agent_tool` (`tools/message_agent_tool.py:106`) | Appends `message_agent` after the pin is written, if the gate passes. |
| `McpServerConnects` | `tools/mcp/manager.py:register_mcp_servers` (`tools/mcp/manager.py:546`), `tools/registry.py:register` (`tools/registry.py:778`, bump at `:853`) | Registers the server's tools, which always defer behind Tool Search. `assemble_tool_defs` (`tools/deferral.py:642`) then adds the bridge. |
| `McpSendsListChanged` | `tools/mcp/connection.py:_make_message_handler` (`tools/mcp/connection.py:255`) → `_refresh_tools` (`:284`) | Re-lists the tools and re-registers them. Each `register` bumps `_generation`, even when nothing changed. |
| `CheckFnFlips` | `tools/browser_cdp_tool.py:_browser_cdp_check` (`tools/browser_cdp_tool.py:499`), `hermes_cli/config.py:reload_env` (`hermes_cli/config.py:2591`), `_CHECK_FN_TTL_SECONDS` (`tools/registry.py:208`) | A CDP URL appears and bare `/reload` loads it. Once the 30 s verdict cache expires, `browser_cdp` becomes available. |
| `SessionTitleChanges` | `hermes_cli/sessions_cmd.py:_cmd_rename` (`hermes_cli/sessions_cmd.py:928`); gate `tools/message_agent_tool.py:message_agent_authorized` (`:89`), `_session_title` (`:218`) | The gate checks the title on every rebuild. It uses `_session_title_hint`, or else the live DB title. A failed read counts as `""`. |
| `MemoryWritten` | `tools/memory_tool_store.py` frozen `_system_prompt_snapshot` (`tools/memory_tool_store.py:178`), `format_for_system_prompt` (`:657`) | Writes to disk. The prompt keeps the snapshot from load time (`guides/tips.md:129`). |
| `SkillInstalled` | `agent/skills_index_delta.py:stage_skills_index_note` (`agent/skills_index_delta.py:102`) | The delta goes into the user message as a note. |
| `UserUndoes` | `hermes_cli/cli_session_mixin.py:undo_last` (`hermes_cli/cli_session_mixin.py:823`) → `_publish_truncated_history` (`:759`) → `agent/system_prompt.py:invalidate_system_prompt` (`agent/system_prompt.py:852`) | Drops the cached prompt and reloads memory. With earlier turns left, the next turn restores the stored bytes and re-pins the tools in this process. |
| `UserSwitchesModel` | `agent/agent_runtime_helpers.py:switch_model` (`agent/agent_runtime_helpers.py:1903`, `:1953`) | Documented reset: the prompt is rebuilt for the new model. |
| `ProviderFailsOver` | `agent/chat_completion_helpers.py:rewrite_prompt_model_identity` (`agent/chat_completion_helpers.py:1715`, called at `:2003`); `agent/agent_runtime_helpers.py:restore_primary_runtime` (`:947`) | Documented reset: the identity lines are rewritten for the fallback. The primary comes back at turn start. |
| `ProcessRestarts` | new process: `AIAgent(session_id=...)`, `run_conversation(history)` → `restore_agent_tool_prefix` (`agent/tool_snapshot.py:359`), `_pin_restore_held` (`:260`) | The pin is merged onto a fresh build. A bridge tool is carried only if this process pinned it. Otherwise it is kept only when something defers right now. |
| `ContextCompressed` | `agent/conversation_compression.py:_rebuild_system_prompt_at_boundary` (`agent/conversation_compression.py:2977`) | The reset the invariant names: tools and prompt are rebuilt and persisted. |
| `UserReloadsMcp` | `hermes_cli/cli_info_mixin.py:_reload_mcp` (`hermes_cli/cli_info_mixin.py:1055`) | Documented reset: a plain rebuild. |
| `Finished` | (none) | Labeled no-op once `MaxRequests` requests have been sent. |

## Bounds

- **Tool names:**
  - `c`: the always-on core tools.
  - `t`: one check_fn-gated core tool (`browser_cdp`).
  - `s`: the Tool Search bridge.
  - `msg`: `message_agent`.
  - The single MCP server's tool `m` always defers, so it never sits in tools[]. It only brings in `s`.
- **Requests:** up to `MaxRequests = 4`.
- **Events:**
  - Up to `MaxEvents = 3` per behavior, in any order.
  - Each event fires at most once. The check_fn flip and the title change may fire twice.
  - `Init` chooses the MCP server up or not, the check_fn verdict, and whether the session is a Bot Chat.
- **State counts (TLC):**
  - `CachePrefixOld.cfg`: 61,922 distinct states in total. TLC stops at the first violation.
  - `CachePrefixOld_Benign.cfg`: 11,136.
  - `CachePrefixNew.cfg`: 41,408.
  - `CachePrefixNewChart.cfg`: 278. It covers the four events that broke the old prefix plus compression, with 2 events and 3 requests.
  - Every run takes under 8 s.
- **Case cfgs:** each narrows `Events` to the events of one counterexample.
  - `CachePrefixOld_Benign.cfg` passes. Memory write, skill install, `/undo` with earlier turns
    left, and the documented resets keep the old prefix. This comes from the code reading in the
    table above; it is not replayed.

## Left out

- **The messages part of AC3's invariant** (`messages[:len_N]`, deterministic call ids): outside
  this kickoff's invariant.
- **`/undo` of every turn:** the history is empty, so `_restore_or_build_system_prompt` rebuilds
  from live state and picks up memory writes. The conversation restarts from nothing, so this is
  treated as a new start.
- **`tools.tool_search: false`** (direct tool list): a late MCP tool is appended at the tail
  itself, which is the same mechanism as the late connect. The old test
  `tests/tools/test_tool_defs_memo_availability.py:259` asserts that tail append as intended.
- **The gateway's fresh `AIAgent` per turn** (`_persist_system_prompt` docstring): an in-process
  variant of `ProcessRestarts`, with the same pin-restore merge.
- **Other title changers:**
  - `gateway/session_bot.py:_displace_bot_chat` (`retitle_canonical_bot_chat`).
  - Archiving a Bot Chat, which clears the canonical title.
  - A failed title read inside `_session_title`, which returns `""` and re-adds the tool on the next good read.

  All of them are the same `SessionTitleChanges` action. Only the CLI rename is replayed.
  - A hidden desktop Bot Chat can't be renamed by the user (`CanonicalTitleLocked`).
  - A new TUI Bot Chat sets `_session_title_hint`, which the gate reads first. The rename path
    needs an empty hint: the CLI (`hermes chat -c "Bot Chat" --create-if-missing` creates a
    visible row), or a resumed session.
- **A day rollover:** the date line is date-only, and a stored prompt is reused byte for byte.
- **Context files and plugin prompt sections:** the replay passes `skip_context_files=True`.
- **Side observation, root cause not verified:** with MCP SDK 2.3.0 and the default
  `protocol: auto`, a server's unsolicited `notifications/tools/list_changed` never reached
  `_make_message_handler` in this setup. With `protocol: legacy` it did, so the replay uses that.

## Old design counterexample

`CachePrefixOld.cfg`: TLC reports **Invariant PrefixStable is violated**. Shortest path, from
`chart-old/report.md`:

0. No message sent yet; MCP server not connected.
1. You send the first message: tools[] = core tools.
2. A slow MCP server connects: its tool registers and defers behind Tool Search.
3. You send a message: the between-turns refresh appends `tool_search`, `tool_describe` and
   `tool_call`. The last two requests differ, and the cache breaks.

The case runs (all `fail:PrefixStable`, each 3-4 steps):

- `CachePrefixOld_BotChat.cfg`: request → title changes → request (`message_agent` dropped).
- `CachePrefixOld_FlipRelist.cfg`: request → check_fn flips → `tools/list_changed` → request
  (`t` appended).
- `CachePrefixOld_Restart.cfg`: request → restart before the MCP server reconnects → request
  (bridge dropped).
- `CachePrefixOld_Reachable.cfg` (`fail:LateToolReachable`): request → check_fn flips. `t` is
  available but held out of tools[], and the old `tool_call` refuses a core tool.

## Replay on the real old code

```
V=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin
BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/cache_prefix/home-$RANDOM /home/dev/workspaces/_refs/b.sh $V/python /home/dev/workspaces/_refs/wt/formal/formal/cache_prefix/replay_old.py
```

Each case runs a real `AIAgent` through `run_conversation`, in its own child process, with a fresh
`HERMES_HOME` and `HERMES_RUNTIME_DIR` under `BENCH_HOME`. `restart` uses two processes on one home.

Patched (true externals only):
- The provider: a local OpenAI-compatible HTTP server that streams "ok" and records every chat
  request body.
- The MCP server: a local stdio server with one tool, on the installed MCP SDK. It sends
  `tools/list_changed` when a trigger file appears, and is configured with `protocol: legacy`.
- The check_fn cache clock: the `time` binding in `tools.registry` and `tools.schemas` is moved
  31 s forward, as `tests/module_clock.py` does.

The session row, the rename (a real `hermes sessions rename` subprocess), `.env` plus `reload_env`
and the resume from `state.db` are all real. Output (sha = first 10 hex of sha256; trimmed):

```
late_mcp (CachePrefixOld.cfg; the model says the prefix breaks on this path)
  1. RequestSent: ... tools[] = ['patch', 'read_file', 'search_files', 'write_file'] (tools sha adff8e5a1d, system sha c90e5e0358)
  2. McpServerConnects: tools.mcp.manager.register_mcp_servers: server 'srv' connected late, registered ['mcp__srv__lookup', ...] (MCP tools defer behind tool_search); registry._generation 68 -> 74
  3. RequestSent: ... tools[] = [..., 'write_file', 'tool_search', 'tool_describe', 'tool_call'] (tools sha 740a48aba6, system sha c90e5e0358)
     => tools[] bytes changed between the last two requests; no compression, no documented reset; added ['tool_search', 'tool_describe', 'tool_call']
bot_chat (CachePrefixOld_BotChat.cfg; ...)
  1. RequestSent: ... tools[] = [..., 'tool_call', 'message_agent'] (tools sha ef1fdacdbb, system sha 995df9a02e)
  2. SessionTitleChanges: `hermes sessions rename bot-chat-session Planning` (another process, hermes_cli/sessions_cmd.py:_cmd_rename): Session 'bot-chat-session' renamed to: Planning
  3. RequestSent: ... tools[] = [..., 'tool_call'] (tools sha 740a48aba6, system sha 995df9a02e)
     => tools[] bytes changed ...; dropped ['message_agent']
flip_relist (CachePrefixOld_FlipRelist.cfg; ...)
  1. RequestSent: ... (tools sha 740a48aba6, system sha 5f4c1150e7)
  2. CheckFnFlips: BROWSER_CDP_URL added to .env, bare `/reload` (hermes_cli/config.py:reload_env), 31 s later ...: browser_cdp check False -> True
  3. McpSendsListChanged: server sends notifications/tools/list_changed (same tool list); MCPServerTask._refresh_tools re-registers it: registry._generation 74 -> 84
  4. RequestSent: ... tools[] = [..., 'tool_call', 'browser_cdp', 'browser_dialog'] (tools sha 01302c5230, ...)
     => tools[] bytes changed ...; added ['browser_cdp', 'browser_dialog']
flip_alone (CachePrefixOld_FlipRelist.cfg + _Reachable.cfg; the model says the prefix holds on this path)
  3. RequestSent: ... (tools sha 740a48aba6, ...)   [same bytes as request 1]
     LateToolReachable check: browser_cdp available=True, in tools[]=False, tool_call(name='browser_cdp') -> refused: 'browser_cdp' is not available in this execution context. Don't retry it ...
     => prefix bytes identical ...
     => LateToolReachable breaks (CachePrefixOld_Reachable.cfg: the model says it breaks)
restart (CachePrefixOld_Restart.cfg; ...)
  1. RequestSent: ... tools[] = [..., 'tool_search', 'tool_describe', 'tool_call'] (tools sha 740a48aba6, system sha 5310aea26d)
  2. ProcessRestarts: new process resumes session ... (2 messages read back from state.db); the MCP server has not finished connecting
  3. RequestSent: ... tools[] = ['patch', 'read_file', 'search_files', 'write_file'] (tools sha adff8e5a1d, system sha 5310aea26d)
     => tools[] bytes changed ...; dropped ['tool_search', 'tool_describe', 'tool_call']
REPRODUCED: PrefixStable broken on the real baseline in late_mcp, bot_chat, flip_relist, restart: ...
```

Verdict: **reproduced** in all four `PrefixStable` cases, and `LateToolReachable` breaks in
`flip_alone`. The system-prompt bytes held in every case. Only `tools[]` moved. `flip_alone`
matches the model's negative prediction: with no generation bump, the old freeze holds the bytes.

## Design rule

Each rule maps to an element of `ARCHITECTURE.md`:

- **`ToolSurface` (layer 2).**
  - The first request pins tools[], the surface is persisted with the session, and every request
    sends the stored bytes.
  - Only compression, `/reload mcp` and a new session replace it.
  - The surface always holds the Tool Search bridge.
  - Live availability (MCP connect or `list_changed`, a check_fn flip) changes the catalog
    `tool_search` reads, never the surface.
- **`tool_search` reaches every available tool.** `tool_call` dispatches any available tool that
  the surface doesn't list, core tools included. The old `resolve_underlying_call`
  (`tools/deferral.py:875`) refuses a core tool missing from the session through
  `session_unavailable_error` (`:294`) or `not_deferrable_error` (`:306`). A tool that appears later joins the
  surface at the next reset (`LateToolReachable`).
- **Session kind is parsed once (the one rule).** Bot Chat is a frozen field of the session,
  set when the session is created. The `message_agent` gate reads that field, never the live
  title, so a rename or a failed read cannot move tools[].
- **`PromptSnapshot` (layer 3).**
  - It is persisted and restored byte for byte. A restart or resume reads `ToolSurface` and
    `PromptSnapshot` from the session row and never merges them with the live registry.
  - `/model`, failover and the return to the primary are documented resets. They rewrite only the
    snapshot's identity lines.
- **Per-turn context rides in the newest user message** (kickoff, matching `skills_index_delta.py`
  today): memory writes, the skills delta, and "new tools reachable through tool_search".

## New design chart

`CachePrefixNewChart.cfg`, 278 states (`CachePrefixNew.cfg` has 41,408). It draws 5 states and 5
arrows. Rules that hold: TypeOK, PrefixStable, LateToolReachable, NoDeadlock.

```mermaid
---
title: "Prompt-cache prefix (tools[] + system prompt) over one conversation"
---
stateDiagram-v2
  direction LR
  state "Legend" as legend {
    lg0: pinned
    lg1: rebuilt
  }
  class lg0 teal
  class lg1 blue
  state "At the same time" as all {
    state "Prefix" as r0 {
      s0: no message sent yet
      s1: pinned by the first message
      s2: rebuilt at compression or a documented reset
      [*] --> s0
      s0 --> s1: you send the first message [pins tools[] and the prompt]
      s1 --> s2: context is compressed
    }
    --
    state "MCP server" as r1 {
      s3: not connected
      s4: its tool is registered
      [*] --> s3
      s3 --> s4: a slow MCP server connects
      s3 --> s4: Hermes restarts and resumes the session [unless no message sent yet]
      s4 --> s3: Hermes restarts and resumes the session [when pinned by the first message]
    }
  }
  class s0 teal
  class s1 teal
  class s2 blue
```

Hidden steps: 388 steps stay in one chart state and are not drawn.
- You send a message after the first.
- A check_fn verdict flips.
- The session title changes.
- Hermes restarts with the MCP server in the same state.
- `Finished`.

None of them leaves "pinned by the first message". That is the design: the world moves, and the
prefix does not.

## Property test

AC3, TS08, TS15 and AC12: a Hypothesis `RuleBasedStateMachine` over the rewrite's real session API
(`ToolSurface`, `PromptSnapshot`, the store), with a fake provider that records request bodies and
a fake MCP transport.

Rules:
- a user turn;
- an MCP server connects late, or sends `tools/list_changed` with or without a change;
- a check_fn flips either way, with the clock moved past its cache;
- the session is renamed, or a title read fails;
- a memory write;
- a skill install;
- `/undo` with turns left;
- a restart: the store is reopened and a fresh agent resumes from the session row, with the MCP
  server up or not;
- `/model`;
- failover, and the return to the primary;
- `/reload mcp`;
- compression.

Invariants after every turn:
- The sha256 of the sent tools[] and system message equal the previous request's, unless a reset
  rule fired between them (`PrefixStable`).
- Every available tool is either in tools[] or dispatched by `tool_call`, and its handler runs
  (`LateToolReachable`).

Lives in `tests/property/test_cache_prefix.py`.

## Coverage

Baseline 770108ef16, files and functions read and modeled:

- `agent/tool_snapshot.py`: `refresh_agent_mcp_tools`, `_publish_tool_snapshot`,
  `_merge_preserving_prefix`, `_frozen_tool_names`, `_reinject_authorized_dynamic_tools`,
  `restore_agent_tool_prefix`, `_pin_restore_held`, `persist_agent_tool_names`.
- `agent/turn_context.py`: `build_turn_context`, `_refresh_mcp_tools_between_turns`.
- `agent/conversation_loop.py`: `_restore_or_build_system_prompt`, `_stored_prompt_matches_runtime`,
  `_restore_pinned_tools`, `_persist_system_prompt`, `_bot_chat_prompt_stale`.
- `agent/system_prompt.py`: `_bot_mode_parts`, `_timestamp_line`, `invalidate_system_prompt`.
- `agent/skills_index_delta.py`: `stage_skills_index_note`.
- `agent/conversation_compression.py`: `_rebuild_system_prompt_at_boundary`.
- `agent/agent_runtime_helpers.py`: `switch_model`, `restore_primary_runtime`.
- `agent/chat_completion_helpers.py`: `rewrite_prompt_model_identity`.
- `tools/message_agent_tool.py`: `message_agent_authorized`, `ensure_message_agent_tool`, `_session_title`.
- `bots/roster_probe.py`: `is_bot_mode_managed`, `BOT_CHAT_TITLE`.
- `tools/memory_tool_store.py`: the frozen snapshot, `format_for_system_prompt`.
- `tools/mcp/manager.py`: `register_mcp_servers`, `has_registered_mcp_tools`.
- `tools/mcp/connection.py`: `_make_message_handler`, `_refresh_tools`.
- `tools/registry.py`: `register` (the generation bump) and `_CHECK_FN_TTL_SECONDS`.
- `tools/deferral.py`: `assemble_tool_defs`, `is_deferrable_tool_name`, `resolve_underlying_call`.
- `tools/browser_cdp_tool.py`: `_browser_cdp_check`.
- `hermes_cli/config.py`: `reload_env`.
- `hermes_cli/sessions_cmd.py`: `_cmd_rename`.
- `hermes_cli/cli_session_mixin.py`: `undo_last`, `_publish_truncated_history`.
- `hermes_cli/cli_info_mixin.py`: `_reload_mcp`.
- `persistence/conversation/sessions.py`: `set_title`, `CanonicalTitleLocked`.
- `gateway/session_bot.py`: `_displace_bot_chat`.
- `tui_gateway/session_registry.py`: `_attach_built_agent`, which sets the title hint.

Regenerate (statechart needs the comment-stripped standard modules from `formal/_lib`):

```
formal/run.sh cache_prefix
S=$(mktemp -d); cp formal/cache_prefix/{*.tla,*.cfg,view.mjs} formal/_lib/*.tla $S/; cd $S
export JAVA=/home/dev/workspaces/_refs/_tools/java/bin/java TLA2TOOLS=/home/dev/workspaces/_refs/_tools/tla/tla2tools.jar
SC=/home/dev/.claude/skills/statechart/scripts/statechart
$SC CachePrefixNew.tla --config CachePrefixNewChart.cfg --view view.mjs --out chart
$SC CachePrefixOld.tla --config CachePrefixOld.cfg --view view.mjs --out chart-old
# then replace formal/cache_prefix/chart and chart-old with $S/chart and $S/chart-old
```
