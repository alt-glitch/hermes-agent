# Plan: tools lead (`rw/tools`, worktree `_refs/wt/tools`)

Survey: `_refs/notes/arch/tools-backends.md` (+ `_refs/tmp/tools-backends/*.md`). Bug classes: TS04-TS11,
TS14-TS18 (`bugclasses/tools-skills-terminal.md`), PP-07 and PP-11 for file tools. Before-lines of my paths:
73,678 in 239 .py files (`_refs/tmp/tools-lead/scripts/mypaths.sh`), of which core 7,288, MCP+connectors 21,929,
skills 14,244 (`tools/skill*` 11,742 + `agent/skill*` 2,502), file stack 9,613, `utils/` 2,342.

## Boundary with `exec` (by file list)

Mine: everything under `tools/` and `utils/`, `toolsets.py`, `model_tools.py`, `agent/skill*.py`
(`skill_utils`, `skill_commands`, `skill_bundles`, `skill_preprocessing`, `skills_index_delta`) EXCEPT:

exec owns the files listed in `plans/exec.md` section 0 (accepted as written): `tools/terminal_tool*.py`,
`terminal_hints.py`, `tool_backend_helpers.py`, `process_*.py`, `code_execution*.py`, `code_kernel*.py`,
`close_terminal_tool.py`, `read_terminal_tool.py`, `focus_pane_tool.py`, `read_window_tool.py`, `browser_*.py`,
`vision_tools*.py`, `tts_*.py`, `computer_use_tool.py`, `tools/computer_use/`, plus `terminal_backends/`,
`approval/`, `browser/`, `speech/`. TS12 and TS14 are exec's (their plan claims them).

Shared seams:
- The 67 generated shims are mine to delete (kickoff), including the ones whose names match exec's globs
  (`tools/process_registry.py`, `tools/process_registry_awaiting.py`, `tools/terminal_tool_{backends,lifecycle,
  macos_open,sudo}.py`, `tools/terminal_scope.py`, `tools/environments/`, `tools/browser_session*.py`,
  `tools/browser_supervisor*.py`, `tools/approval*.py`). exec: please do not edit those files.
- Tool specs (landed e5c09493e3): every built-in tool is declared in `tools/specs/<family>.py` + `<family>.json`
  (schema text, wire key order). exec owns the content of `specs/{terminal,code_execution,browser,vision,
  computer_use}.*` and the exec entries in `specs/desktop.*` (close_terminal, focus_pane, read_terminal,
  read_window_below) and `specs/media.*` (text_to_speech). REQUESTS TO EXEC: (1) the registry ignores a
  `registry.register()` call from a `tools.*` module for a name that has a built-in spec, so delete the register
  blocks and schema literals in your tool modules and edit schema text in the JSON; (2) the `available`/`render`
  refs in your spec modules still import your heavy modules (`terminal_tool`, `code_execution_tool`,
  `browser_*`, `vision_tools`, `computer_use.tool`, `tts_tool`) when a surface is built: give them light
  functions (env/config/which only, no subprocess such as `docker version`); `specs/terminal.py:terminal_available`
  is the one seam the file tools share; (3) `terminal_tool.TERMINAL_FILE_TOOLS_HINT`/`_NAMES`/`EXECUTE_CODE_HINT`
  now live in `specs/terminal.py`; the copies in terminal_tool.py are dead.
- Read-before-write on remote backends: fixed inside my file stack by asking the backend (the env's `execute`)
  for `stat` identity, so no new exec API is needed; exec need not change anything.
- TS11: I own `tools/results.py` caps; I provide `capped(text, limit)` that redacts first (hermes_core Redactor
  once merged). exec's `terminal_tool_result.finalize_foreground_result` should call it instead of
  cap-then-redact.
- TS12 (child env scrub) and TS14 (process completion) live in exec's files
  (`terminal_backends/local_env_policy.py`, `computer_use/permissions.py`, `terminal_backends/process_registry.py`).
  I fix the MCP stdio env (`tools/mcp/transport.py`, already an allowlist: add the property test). If exec's plan
  does not claim the terminal blocklist / computer_use fail-closed fix, I make the smallest change there and list
  it under "Outside my paths". TS14: encoded by exec if they claim it; otherwise listed as skipped (not my file).

## Core types (data first)

```python
# tools/spec.py  (stdlib only; imported by everything that builds tools[])
Ref = str | Callable            # "module:function", imported on first use; plugins/MCP pass callables

@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str; toolset: str
    schema: Mapping             # {"name","description","parameters"}; key order is the wire order
    handler: Ref
    available: Ref | None = None     # cheap, no I/O beyond env/config/which(); None = always
    render: Ref | None = None        # (schema, SurfaceCtx) -> schema | None (None drops the tool)
    is_async: bool = False; requires_env: tuple[str, ...] = (); emoji: str = ""
    max_result_chars: int | float | None = None; deadline_floor: Ref | None = None
    compat_args: frozenset[str] = frozenset(); self_checked_args: frozenset[str] = frozenset()
    default_platforms: frozenset[str] = frozenset(); owner: str | None = None   # plugin id / "mcp:<server>"

@dataclass(frozen=True, slots=True)
class SurfaceCtx: platform; model; enabled; disabled; available: frozenset[str]; config: Mapping; oneshot; ...

@dataclass(frozen=True, slots=True)
class Selection: enabled: frozenset[str] | ALL; disabled: frozenset[str]   # None / [] / absent are distinct (TS09)

class ToolSurface:              # one per conversation; pinned at build, rebuilt only on new session / compression
    tools: tuple[dict, ...]     # the wire tools[]; wire: bytes (json of tools, the cache-prefix identity)
    names: frozenset[str]; deferred: tuple[str, ...]; renames: Mapping[str, RenameMap]
    def lookup(name) -> ToolSpec | None     # pinned or deferred or late (MCP list_changed): reachable via tool_call
```

Registry: built-in specs come from a fixed tuple of light spec modules (`tools/specs/*.py`, pure literals);
plugin and MCP tools are registered at runtime as specs with callables, into a per-profile overlay (and a
session overlay). The handler ref is imported on first dispatch. Availability verdicts are computed when a
surface is built (no TTL/grace/probe-thread machinery: checks do no network or subprocess work).

## Modules (job, line budget)

| module | job | budget |
|---|---|---|
| `tools/spec.py` | ToolSpec, Ref resolution, SurfaceCtx, Selection | 150 |
| `tools/specs/*.py` | every built-in ToolSpec with its schema literal and light render/available fns | ~2,000 (schema text) |
| `tools/registry.py` | spec table + overlays, register/deregister (plugin API signature kept), dispatch, error envelope | 450 |
| `tools/toolsets.py` | one toolset table, resolve, platform resolution as tables, facade names | 650 |
| `tools/surface.py` | ToolSurface build: select -> available -> render -> sanitize -> defer -> pin | 350 |
| `tools/deferral.py` + `tool_search_catalog.py` | bridge schemas (byte-identical), BM25 catalog, listing tiers, tool_call | 900 |
| `tools/schemas.py` | facade: `get_tool_definitions` etc. over ToolSurface for callers not yet moved | 120 |
| `tools/calls.py`, `arg_coercion.py`, `schema_sanitizer.py` | call pipeline, coercion (TS06), sanitizer with rename map (TS07) | 900 |
| skills (`agent/skill_utils.py`, `tools/skills_*`) | one manifest parser, one catalog/index cached on disk, view/manage over the catalog | -30% |
| file stack | verbatim exact splice (TS05), identity keys (TS17), remote stat guard | -25% |

## Units (ordered; tick as they land)

- [x] U0 plan (this file)
- [x] U1 contract capture from the BASELINE: every surface's tools[] in wire key order + every registered
      tool's schema (closes survey gaps a, b) + `resolve_toolset(name)` for every toolset name. Stored under
      `tests/fixtures/prompt_surface/{wire,registry,toolsets}`; `scripts/ci/prompt_surface.py check-tools` compares.
- [x] U2 subtract: 67 shims, `model_tools.py`, dead compat (`create_custom_toolset`, `_LEGACY_TOOLSET_MAP` users,
      `TOOLSET_REQUIREMENTS` if only banner), comment archaeology in touched files; old tests importing deleted code.
- [x] U3 core. spec/specs/registry/surface/schemas facade (e5c09493e3); register blocks + schema literals
      deleted, dynamic builders as spec renders, one toolset table, check/render/handler isolation
      (a8362bd74b). U3c light availability/render for my families (child): kanban 493eb3f567, desktop
      3faa9d5f44, skills 8262670475, memory a405a3b08a, media d2a0ba9dea, discord 2811b50ea6, web 804e99f5d2;
      new light modules tools/{image,video}_generation_selection.py, tools/web_tools_selection.py. The stock
      CLI build imports none of my families' modules (who_imports empty), prompt_surface PASS. tool_modules
      77 -> 64. Still imported, all exec's: code_execution_tool (105-142 ms, pulls terminal_tool,
      terminal_backends, user_device, calls), vision/tts/browser_*/computer_use (few ms each). Behaviour:
      fal/ddgs presence asks pm.extras.available instead of importing (old import could install mid-build).
      Kept as-is: the image check may refresh a Nous token / fetch portal info when the managed fal gateway
      is configured (network in a check; flagged).
- [x] U4 args: TS06 21cd7efcdc, TS07 64a02c1759.
- [x] U5 file tools: TS05 1621aea1f5, TS17+PP-07+remote read-before-write 0d82d7a3dd, PP-11 a17fb85cfa,
      one staleness owner (file_state; read_timestamps tracker deleted) 82b8b3259a.
- [x] U6 skills: TS10 f8ccd1de2d; one catalog (`agent/skill_catalog.py`) + disk-cached index keyed by
      directory state (`agent/skills_index.py`), skill_view/index/manage/slash agree (disabled, same copy)
      b30246c581. Checks: 117 test files one process each (2 fail, both fail at base: test_skills_sync
      home-io-guard on resolve, tui_gateway file_attach), prompt_surface check PASS, contract check PASS.
- [x] U7 output and URLs: TS11 18f2655fe0, TS18 fccaa317b9, TS12 (MCP stdio env) bbeed694cb, TS04
      977c0eb4e0 + 111803a5e9.
- [x] U8 MCP (child): OAuth coordinator no longer loads the SDK/uvicorn/anyio on import (646dbcd000);
      one Lifecycle state machine per server (tools/mcp/lifecycle.py: State enum + transition table)
      replaces ~15 flags and _RetryBudget, claims owned by the attempt, write calls resent only when no
      earlier send could have reached the server (fa851fedbe); a waiter gives up once the server parks
      (e9e9cddf50); a requested /reload-mcp is never charged to the rapid-drop budget (be8162376b, found by
      the random walk, present in the old code). tests/property/test_tools_mcp.py (7 tests, 100x30 walk);
      7 broken variants fail (log `_refs/tmp/tools/mcp/logs/broken-summary4.txt`);
      tests/integration/test_tools_mcp_stdio.py over a real stdio server. tools/mcp 14,520 -> 14,742 lines.
      Not done: circuit breaker stays in policy.py; manager connect cooldown kept (gateway reconcile); the
      property test covers one profile. cron test moved to the Lifecycle (cfd3b93700).
- [x] M1 merged rw/kernel-config (4368393676) and rw/kernel (299d558c8c); `uv sync` refreshed the editable map.
- [x] M2 onto hermes_core: file tools use hermes_core.paths.is_within (bed75e3647); output cuts take
      hermes_core Redacted via cap() (ca57ee830b; TS11 broken variant = forged Redacted, fails).
      Outside my paths: shared-metrics v4 schema += browser-cdp, browser-use (toolset), kanban_schedule
      (tool name), because a8362bd74b made them built-in.
- [x] U9 property tests owned by core: TS08, TS09, TS16 in `tests/property/test_tools_surface.py`
      (a8362bd74b). Broken variants (all fail): lookup restricted to pinned names, memo handing out a
      shared list, disabled toolsets not subtracted, check catching only Exception, dispatch not catching
      SystemExit.
- [x] U11 ToolSurface per the formal cache_prefix new-design rule: bridge on every surface while Tool
      Search is on (empty selection: none), tool_search/describe/call + execute_code sandbox reach every live
      session tool the pinned names lack, core tools included (51af4ab543). LateTools property test; broken
      variants (no bridge when nothing defers; deferrable-only reach) both fail with the old messages.
      Stock surfaces and turn contracts unchanged (they already carried the bridge). AGENT LEAD must act:
      delete the between-turns tools[] refresh (agent/turn_context.py:_refresh_mcp_tools_between_turns,
      agent/tool_snapshot.py), persist the surface with the session, and pass pinned=agent.valid_tool_names
      in agent/tool_executor.py:_tool_search_scoped_names so the unwrap and by-name routing reach late core
      tools too (dispatch already works through tools.calls with enabled_tools).
- [x] U10 measurements (5 alternating runs, both trees, load ~5 on 24 threads; scripts
      `_refs/tmp/tools/scripts/bench_tools.sh`, `scripts/metrics/bench.py`; raw `_refs/tmp/tools/bench/`):
      stock CLI tools[] build in a fresh process (in-process ms after interpreter start): base median 1,234
      [1,160..1,244] -> new 747 [704..769]; build phase 799 -> 294; modules 1,949 -> 1,417; tool modules
      140 -> 64; mcp+fastapi loaded in base, not new. Limiter: select phase ~370-400 ms on both (plugin
      discovery imports plugins/platforms/a2a/tools.py -> gateway), then exec's code_execution_tool chain.
      Skills index over 185 skills (index_ms after plugin discovery): cold 93.3 [89..136] -> 73.1 [72..136];
      warm 18.0 [16.9..19.0] -> 15.9 [14.5..16.6]. New cold == new warm == base cold byte for byte; BASE warm
      differs from base cold (+2 skills the offer gates exclude: hermes-s6-container-supervision,
      sdlc-review), fixed by construction. `hermes prompt-size`: 2,695 [2,569..2,755] -> 2,040
      [1,891..2,204] ms; limiter agent/environment_probe.get_environment_probe_line (1.6 s cumulative,
      agent lead), openai import/client (~0.6 s), tools[] 0.58 s.
      Lines (mypaths.sh): 73,678 in 239 .py -> 71,214 in 205 .py (+2,810 lines of tools/specs/*.json).
      loc.py: tools source 87,054 -> 83,698, utils 2,342 -> 2,353. The -50% target is NOT met.
- Final checks at df29f91bf8: property+integration (tools_*, skills catalog, file remote/tilde, MCP stdio)
  56 passed 1 skipped; prompt_surface PASS; contract check: turns/outputs/cli PASS; db/home flaked once
  (kanban.db created by a racing command; reproduces at b30246c581 from a snapshot) and PASSed on re-run;
  ruff clean on my paths; ty residue: core_tool_names attr (toolsets.py:61, read only by tests incl. exec's),
  specs/discord.py:292,298 (**{"action": "", **args} typed as str).

## Contracts and how each is checked

- tools[] bytes per surface, every tool's schema, wire key order: U1 fixtures + `contracts/turns/*/tools.json`.
- Result shapes: `contracts/turns/*/final-messages.json` (capture.py check).
- Toolset names/composition: U1 `toolsets` fixture (every name -> resolved tool set).
- `hermes tools` / `hermes skills` commands: `contracts/cli/hermes__tools*.txt`, `hermes__skills*.txt`, `outputs/skills-list.txt`.
- Skill frontmatter, layout, four root tiers, progressive disclosure: `contracts/turns/skills`, integration tests
  in `tests/integration/test_skills_*.py` over a temp HERMES_HOME.
- MCP client config keys/behavior: integration test against a real stdio MCP server script.
- Bridge trio names/shapes/errors: U1 fixtures (schemas) + integration test of tool_search/describe/call.

## Bug classes encoded (tests/property/test_tools_*.py)

TS04 update_store, TS05 patch exact splice, TS06 coercion identity, TS07 sanitize round trip, TS08 surface
stability, TS09 selection algebra, TS10 one manifest parser, TS11 redact-then-cap, TS15 MCP lifecycle,
TS16 hook isolation, TS17 path identity/containment (+PP-07), TS18 address classification, PP-11 tilde.
TS12/TS14 per the exec boundary above. Each shown to fail on a deliberately broken variant.

## Decisions

- Keep module paths other subsystems import (`tools.toolsets`, `tools.registry`, `tools.schemas`, `tools.calls`,
  `tools.results`, `tools.skills_tool`, ...) and rewrite them in place: ~800 external import sites across 12
  leads; moving paths would force edits in every other worktree. No `tools/core/` package.
- Spec modules per family (not one specs.py) so exec owns its tools' spec text without editing my files.
- Availability is evaluated once per surface build; the check_fn TTL/grace/probe-thread cache is deleted.
  Reachability probes that did I/O (docker daemon, SDK import) move to call time.
- tools[] is frozen at conversation start (lead's decision); late tools are reachable via tool_search/tool_call.

## API for the agent lead (ToolSurface)

`tools.surface.build(enabled_toolsets, disabled_toolsets, *, quiet=True, defer=True) -> ToolSurface` with
`.tools` (the wire tuple), `.wire` (bytes, the prefix identity), `.reachable` (every tool before deferral),
`.names`, `.lookup(name)` (pinned, deferred or registered since: what `tool_call` dispatches). Build once per
session, persist `.tools`, rebuild only on new session or compression.

## Facade kept for other subsystems (until the merge)

- `tools.toolsets`: `_get_platform_tools`, `resolve_toolset`, `TOOLSETS`, `validate_toolset`,
  `get_all_toolsets`, `CONFIGURABLE_TOOLSETS`, `BUILTIN_TOOLSET_NAMES`, `BUILTIN_TOOL_NAMES`,
  `_select_tool_names`, `_is_delegated_child_context`, `_is_dispatcher_owned_worker`.
- `tools.registry`: `registry`, `tool_error`, `tool_result`, `discover_builtin_tools`,
  `invalidate_check_fn_cache`, `registry._generation`, `registry.core_tool_names` (tests only).
- `tools.schemas`: `get_tool_definitions`, `_clear_tool_defs_cache`, `_last_resolved_tool_names`.
- `tools.deferral`: `scoped_deferrable_names(defs, pinned=None)`, `resolve_underlying_call(args,
  session_tool_names=None, reachable=None)` (new optional args; old call shapes unchanged).
- `tools.results`: `capped` now returns hermes_core `Redacted` (takes `redactor=`, `mode=`), `truncate_head_tail`,
  `head_tail_split`, `truncation_notice`, `maybe_persist_tool_result`.
- `agent.prompt_builder`: `build_skills_system_prompt`, `clear_skills_system_prompt_cache` (re-exported).
- `tools.skills_tool._skills_dir` (hermes_cli.commands_platforms).
- `tools.mcp` (child U8): read-only `MCPServerTask._park_reason` / `_auth_park`, `_adopt_server(name, srv)`
  without a claim, `_run_discovery_pass(new_servers)`, `name in store.connecting`.

## Not done (resumed run)

- Halving my paths: 73,678 -> 71,214 .py lines. The families were fixed for their bug classes, not
  rewritten to the survey's shape (MCP 14.7k, skills 13.8k, connectors 7.4k, file stack 7.5k).
- exec's availability refs still import code_execution_tool/terminal_tool at surface build (request filed).
- ToolSurface persisted with the session and the between-turns refresh removed: agent lead.
- TS12 terminal blocklist and TS14: exec's (their plan). Old tests importing removed internals in other
  areas fail at base the same way (listed per unit above).

## Misaligned behavior fixed (filled as units land)

- TS05 patch spliced `new_string` through escape handling: a literal `\t` became a tab (1621aea1f5).
- TS06 coercion changed schema-valid values (`"007"` -> `7` under a union) (21cd7efcdc).
- TS07 sanitizer renamed keys dispatch could not map back (64a02c1759).
- TS10 five SKILL.md frontmatter parsers disagreed on 9 of 11 inputs (f8ccd1de2d).
- TS11 output cut before redaction (18f2655fe0; type-enforced via hermes_core Redacted ca57ee830b).
- TS12 MCP stdio children inherited credentials provider SDKs read (bbeed694cb).
- TS17/PP-07 containment and read-before-write followed the host path, not the file the backend
  opens; remote backends checked the host filesystem (0d82d7a3dd). PP-11 `~\` (a17fb85cfa).
- TS18 two IP classifiers disagreed (fccaa317b9). TS04 hub lock/taps/usage RMW lost entries (977c0eb4e0).
- One toolset table: `kanban_schedule` missing from core; browser-use/browser-cdp listed as plugin
  toolsets (a8362bd74b). TS16 hung/raising/SystemExit check, render or handler took down the build or
  host (a8362bd74b).
- skill_view and the index disagreed on disabled skills; skill_manage edited a different copy than
  skill_view showed (b30246c581).
- A second staleness tracker (read_timestamps) warned beside file_state, also under
  HERMES_DISABLE_FILE_STATE_GUARD=1 which is documented as turning the guard off (82b8b3259a).
- Formal cache_prefix LateToolReachable: no bridge when nothing deferred at pin time; tool_call refused
  core tools that became available mid-session (51af4ab543).

## Outside my paths (filled as units land)

- `agent/prompt_builder.py`: re-exports `build_skills_system_prompt`, `clear_skills_system_prompt_cache`
  from `agent/skills_index.py` (b30246c581). `agent/skill_*` are mine per the kickoff.
- `gateway/run.py`, `gateway/session_local_inventory.py`, `cron/scheduler.py`: callers moved to the
  catalog / renamed check (b30246c581, a8362bd74b).
- `hermes_cli/observability/schemas/hermes.shared_metrics.v4.schema.json`: += browser-cdp, browser-use,
  kanban_schedule (ca57ee830b).
- Child U3c: callers of moved image/video functions in `plugins/image_gen/fal/__init__.py`,
  `tui_gateway/methods_images.py` (see its commits).

## Requests to other leads

- agent: delete the between-turns tools[] refresh (`agent/turn_context.py:_refresh_mcp_tools_between_turns`,
  `agent/tool_snapshot.py`), persist the ToolSurface bytes with the session, pass
  `pinned=agent.valid_tool_names` in `agent/tool_executor.py:_tool_search_scoped_names`.
- exec: light `available=` refs in `tools/specs/{terminal,code_execution,browser,vision,computer_use}.py`
  (today they import terminal_tool -> terminal_backends -> user_device, calls, ...); delete the dead
  `registry.register` blocks and schema literals in their tool modules (terminal_tool.py still has
  TERMINAL_SCHEMA); call `tools.results.capped(text, limit, redactor=..., mode=Mode(Source.TERMINAL,
  force=True))` in `terminal_tool_result.finalize_foreground_result`.
- plugins/cli: plugin discovery in the select phase imports `plugins/platforms/a2a/tools.py` -> gateway
  (~370 ms of the stock tools[] build).
