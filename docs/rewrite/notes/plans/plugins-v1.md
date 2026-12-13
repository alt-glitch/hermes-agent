# Plan: plugins-v1 (W6: tools, plugins and the plugin SDK at parity)

Worker `plugins`. Worktree `/home/dev/workspaces/_refs/wt2/plugins-v1`, branch `rw/plugins-v1`, wrapper
`/home/dev/workspaces/_refs/wt2/plugins-v1.sh`. Brief: `briefs/WORKER-v1.md` + the kickoff (W6). Scratch
`/home/dev/workspaces/_refs/tmp/plugins-v1/`. Not mine: `src/hermes/tools/mcp` (integration worker, MCP SDK).
Older plans (design still in force): `plans/plugins.md` (API 1 design, R2 decisions), `plans/tools.md`.
A fresh agent resumes from this file plus `git log rw/plugins-v1`.

## Merge points (newest first)

- **69c050dad8** (rw/plugins-v1; integration 000d923813 merged in 3d407e5e46). Contains: every session's tools see
  the install's optional packages (bdfa718623, the NoProvisioner fix, with tests/e2e/test_tools_packages.py);
  plugin Python dependencies in per-plugin side environments with main's consent (23fc6d08f5, 74c291c331);
  bundled disk-cleanup and security-guidance + API 1.4 Plugin.home (410d93ed4f); previous-API plugin diagnosis
  (1f3f717438); skills hub well-known, ClawHub, LobeHub, browse.sh and `skills publish` (0a14d17fa0, 81d13b159a);
  merge repairs 83ef616303, 63f50f0bac, 69c050dad8.
  Checks: checks.sh at 69c050dad8 and again at e56953e1f4: ty 14 (base 15), ruff/boundaries/patterns clean, just
  typecheck/lint/fmt-check 0; slop and type rows only the base's (kanban/slash module_string, plugins/tools
  module_state, rpc optional_bag 29>6) (tmp/plugins-v1/runs/checks-head.txt).
  Full Python suite at 69c050dad8: 7871 passed, 28 failed, all 28 base or load (tmp/plugins-v1/runs/mp3-classified.md).
  Area suites (plugins, pm, skills, migrate; 269 tests) pass at 63f50f0bac (runs/merged1.txt).
- After it, verified by area suites and 3 shuffled runs only (next full run pending): byterover port 7428443ff2,
  unbound backend families refused b2b2fa0366, disk-cleanup command tests e56953e1f4.

## Checklist

### 1. Package provisioner in every session (S, broad) -- done bdfa718623
- [x] One provisioner factory (`hermes.tools.packages.for_home`), the session default; voice/setup sites use it.
- [x] modal 1.6.2, daytona 0.225.0, vercel 0.7.2 declared opt-in at main's pins.
- [x] tts-premium / mistral extras: not needed, the rewrite reaches ElevenLabs and Mistral over REST
      (tools/media/stt/cloud.py:256, tts/voices.py:85). neutts: main pins it `python_version < '3.14'` and the
      runtime is 3.14, so it can never install here; not declared (would bloat uv.lock with torch for nothing).
- [x] `contract.sdk()`: typed Provisioner, import first, install only on ImportError.
- [x] tests/e2e/test_tools_packages.py: hermes -z and the RPC server see an installed extra (red on old default).

### 2. Plugins
- [ ] API 1 extensions the ports need (hooks, provider kinds image/video/web/TTS/STT, ...)
- [x] `[[backend]]` web_search, image, speech: refused with the reason (b2b2fa0366; tests/e2e/test_plugins_backends.py).
      Binding them (plugin image/web/TTS providers) is part of 'API 1 extensions the ports need'.
- [x] plugin Python dependency install: per-plugin pm side env, constraints = Hermes' versions, main's consent
      (23fc6d08f5, 74c291c331; tests/e2e/test_plugins_requirements.py)
- [x] catalog installs what it can: a catalog name with a shipped port installs the port offline (ops.resolve,
      existing); a catalog entry whose pinned tree has plugin.toml installs; previous-API trees are refused with
      the doctor hint (1f3f717438). Each new port (byterover) widens it.
- [x] old-API plugin diagnosis with migration message (1f3f717438; tests/e2e/test_plugins_previous_api.py)
- [x] disk-cleanup, security-guidance bundled, listed in every profile, opt-in (410d93ed4f;
      tests/differential/test_plugins_bundled_vs_main.py; replays 17d55a2032 3b6b0e24e4 33f3d96b99 b3946bb032
      0631710ae4 all red). API 1.4 `Plugin.home`.
- [ ] ports: 25 official, 4 default (google, mobile connector, qqbot, weixin), 8 memory providers
  - [x] byterover (7428443ff2; tests/differential/test_plugins_byterover_vs_main.py): a port in plugins/<id>
        serves homes main already moved onto the catalog plugin, so no migration code is needed for them.
  - [ ] retaindb, supermemory, mem0, hindsight, openviking, holographic, honcho (sizes below)

### 3. Missing tools and features
- [ ] LSP post-write diagnostics tier + 6 `hermes lsp` commands. The earlier helper left only a design and a
      behaviour list in `plans/plugins-v1-lsp.md` (pygls 3.0.0 + json5 0.17.3 added to pyproject in worktree
      `wt2/plugins-v1-lsp`, uncommitted); no code. Build it here from that list.
- [ ] Bot Mode `message_agent`
- [ ] user-device execution (`device="user"`)
- [ ] real-profile browsing; browser close-profile, export-signins
- [ ] 1Password/Bitwarden vault + secret sources, 13 `hermes secrets` commands
- [x] skills hub: well-known (0a14d17fa0), ClawHub, LobeHub, browse.sh fetch + index rows routed to them, and
      `skills publish --to github` (main's fork/branch/upload/PR; ClawHub = website). Differential tests:
      test_skills_well_known_vs_main (5), test_skills_registries_vs_main (7), test_skills_publish_vs_main (3);
      e2e test_skills_publish (6). Replay: ClawHub `?owner=` for an ambiguous slug (#104117) red when removed.
      Not done: live per-registry search fan-out (main queries ClawHub/LobeHub/browse.sh APIs when the index has
      no hit, `_INDEX_MISS_FALLBACK_IDS`); bare-slug install falling through to ClawHub.

### 4. Proof per area (replays x5, branch coverage vs 75%, 3 shuffled runs)
- Replays: disk-cleanup 5/5 red (17d55a2032 3b6b0e24e4 33f3d96b99 b3946bb032 0631710ae4); ClawHub #104117 red.
- Branch coverage of this branch's new modules under their tests (b2b2fa0366, before e56953e1f4's disk-cleanup
  tests): 75% total; requirements 85, previous 90, hub_registries 81, publish 75, security-guidance 91, disk-cleanup
  hooks 81 / library 58 (then covered by tests/integration/test_plugins_disk_cleanup.py), byterover 75.
  Report: tmp/plugins-v1/cov/branch-coverage-b2b2fa0366.txt; runner tmp/plugins-v1/cov/cov.sh.
- Shuffled single-process runs x3 at e56953e1f4 (13 files, 67 tests, audit shuffle plugin, seeds 11/22/33): all pass,
  0 threads alive at session end, no process left naming the run folder (tmp/plugins-v1/runs/shuffle/summary.txt).

## Needs the operator
- hermes-mobile-app-connector (a default plugin, present in 14 of 14 fixture homes): the phone pairs and polls
  through the dashboard's REST routes (`/api/plugins/hermes-mobile-app-connector/pair`, `/devices/...`,
  dashboard/*.py in the plugin). The rewrite serves no dashboard REST (the web dashboard is out of scope), so
  there is nothing for the mobile app to reach. Decide: serve the plugin REST routes (from `hermes serve` or the
  gateway listener) for the mobile app, or drop mobile pairing from v1.0. The port is blocked until then.

## Sizes found (to plan the rest)
- 8 memory providers at their catalog pins (fetched under tmp/plugins-v1/upstream/): honcho 6.9k lines, holographic
  25k, hindsight 4.4k, openviking 6.3k, mem0 1.5k (mem0ai SDK), supermemory 1.1k (supermemory SDK), retaindb 0.5k,
  byterover 0.3k (brv CLI); plus main's memory_provider_migration (556 lines: unattended install of the configured
  provider's plugin, backoff, locks). Fixture homes: 1 of 14 selects one (honcho).
- LSP tier: main 4.5k lines (agent/lsp); on by default; 5 of 14 fixture homes turn it off.
- Bot Mode message_agent: main tools/message_agent_tool.py 231 + bots/ 3.3k (dm_delivery, chain, outcome); the
  rewrite's gateway/bots is 600 lines with no DM delivery.
- secrets: main 3.3k (secrets_cli, onepassword_secrets_cli, agent/secret_sources); fixture homes only carry the
  disabled `secrets.bitwarden` defaults (0 of 14 use a vault source).
- skills hub: missing ClawHub, LobeHub, well-known, browse.sh adapters (main tools/skills_hub_*.py) and publish.

## Intent notes from main (behaviours and edge cases the fixes reveal)
- main's plugin `on_session_end` fires at the end of every turn (agent/turn_finalizer.py:928), not of the
  session: ports map it to `turn.end` (PORTING.md fixed).
- main's bundled plugins (disk-cleanup, security-guidance) are listed `not enabled bundled` in every profile and
  load only from `plugins.enabled`.

## Progress log (newest first)
- Next full run started at e56953e1f4 (+ d7ac761ff4 docs) in wt2/plugins-v1-mp: tmp/plugins-v1/runs/mp4.txt. When it
  is in, record a merge point for 7428443ff2..d7ac761ff4 (compare its FAILED list with runs/mp3-classified.md).
- Next items, in order of user reach: retaindb port (main's code: hermes-labs-plugins@49f0c0fa12/retaindb, fetched
  in tmp/plugins-v1/upstream/labs; base_url/project from RETAINDB_BASE_URL/RETAINDB_PROJECT or memory.retaindb;
  project hermes-<home dir name> unless the home is `.hermes`; its upload tool needs a read guard like main's
  raise_if_read_blocked, which API 1 does not offer yet); then supermemory/mem0 (SDK deps through the new
  `[plugin] python`); LSP tier from plans/plugins-v1-lsp.md; secrets (env loading in core: coordinate with W7).
- Merged integration 000d923813 (3d407e5e46); integration refactored plugin install/enable into install_plugin /
  enable_plugin for `hermes migrate`: kept both (63f50f0bac). Full run at 74c291c331 classified in
  tmp/plugins-v1/runs/mp1b-classified.md. Full run for merge point 2 running at 69c050dad8 (runs/mp3).
- Full suite for merge point 1 runs on a frozen worktree `wt2/plugins-v1-mp` at 74c291c331 (the shared host
  makes it take hours); my worktree stays free.
- 2026-12-13 resumed after the usage stop: WIP 1de6dc8957 verified (3/3 e2e pass; "not enabled" assertion was
  already in), reworded as 23fc6d08f5; pm side-env API folded into one `SideEnvironment` type (74c291c331, pm
  module_string back to baseline). Merged integration e4bbcb3002. No helper agents this round (usage window).

## From integration (W0, 2026-12-13 09:55)
- The slop ratchet is red on the integration branch (e4bbcb3002 and after) in your packages:
  `hermes.plugins: module_state 2 > 0` (plugins/bindings/memory.py:71 `_claims`) and `hermes.tools: module_state
  5 > 0` (tools/browser/persistent.py:142, tools/desktop/screen/__init__.py:35, WeakValueDictionary registries).
  Please bring both to baseline in a merge point (an owner object instead of module state).
- MCP on the `mcp` SDK: noted that your file says integration owns src/hermes/tools/mcp. Integration takes it after
  the integrated green revision (rw/tools ea2a4be3af onto HEAD's 19 MCP commits); touch nothing there meanwhile.

## From the overall lead (2026-12-13 10:50 UTC): add the agent-importers port
`hermes migrate <agent>` (landed, 128951797d) enables or installs main's catalog plugin `agent-importers`
(hermes-official-plugins@f814c83, about 6.6k lines: OpenClaw, Claude Code, Codex CLI, Cursor, Grok Bot, OpenBot
importers) and runs its `hermes import-agent <agent>`. The rewrite refuses it at install ("needs porting to
plugin.toml"), so migrate imports nothing yet. Decision (overall lead): port it to API 1 like the other official
plugins, shipped as a port under the repo's plugins/ until the catalog can point at it (we cannot push to
hermes-official-plugins). Its importers stay a plugin, as main moved them out of core. Prove each importer against
main's on generated source setups. Add it to your list after the provisioner and before the long tail of ports.
Also from the migrate slice: boot-time Bitwarden secret injection (`hermes secrets bitwarden`) is missing and
belongs with your 1Password/Bitwarden item.
- (11:40) These two module_state rows are now the only slop rows (with kanban's) between the integration branch
  and a green checks.sh: they block W0's integrated green revision. A merge point with just that fix lands fast.
- (11:50) Full run 4 at 000d923813 (and the slash worker's runs): test_tools_browser_exec (9), test_tools_browser_vault
  (4) fail with "Chromium is not installed", test_tools_computer_use (3) likely the same way. Cause: these tests
  point HERMES_RUNTIME_DIR at the shared main store _refs/baseline-runtime and a fresh home, so
  tools/runtime.py `_installed` finds nothing through pm (no selection in a fresh home) and falls back to main's
  `<store>/facts.json`. The rewrite's own pm migration (src/pm/environments/migrate.py:54, "record every entry,
  then drop facts.json") deletes that file whenever any rewrite process runs with that HERMES_RUNTIME_DIR (every
  worker wrapper sets it). I had main's pm rewrite facts.json at 11:40; it was gone within a minute. Please make
  these tests own their store (a tmp store with the entry they need, or installed into the test home) instead of
  depending on the shared one's migration state.

- (integration 13:05) your merge point landed: rewrite/first-principles is at bf52a6ce76.

## From the overall lead (2026-12-13 13:05 UTC): the operator's answer: mobile app pairing stays in v1.0
"i want mobile app pairing". Port hermes-mobile-app-connector and serve the REST routes the phone uses for pairing and
polling from the gateway's HTTP server (aiohttp.web, already there; not a revived dashboard). Recover from main exactly
which routes, auth, pairing codes and payloads the app uses, and prove pairing and polling against main with a scripted
client playing the phone. The gateway worker owns the HTTP server: agree the mount point in plans/gateway-v1.md.

## From the overall lead (2026-12-13 13:20 UTC): operator decisions
- **LSP diagnostics: out of v1.0.** Drop the LSP tier and the 6 hermes lsp commands from your list; write a REASONS row
  ("operator, 2026-12-13: LSP diagnostics left out of v1.0") and remove the uncommitted dependency change in
  wt2/plugins-v1-lsp (after saving it as a commit on its branch, in case it is wanted later).
- **Advanced bot features: in, definitely.** Bot Mode's message_agent tool (fan-out, wait-reply, chain gate, receipts;
  you sized it at about 3.3k lines of delivery code) moves up: build it right after the memory providers' first two
  ports, agreeing its delivery path with the gateway worker (plans/gateway-v1.md) and the desktop's group features with
  the desktop worker (plans/desktop-v1.md).

## From the overall lead (2026-12-13 13:30 UTC): your list is split three ways to go faster
- **You keep:** plugin API 1 extensions (provider kinds for image, video, web, TTS, STT; binding the backend families),
  the catalog, Bot Mode message_agent, the mobile app connector, agent-importers, and the remaining tools items
  (user-device execution, real-profile browsing, 1Password/Bitwarden secrets with W7).
- **A new worker `memory`** takes the 7 memory providers (honcho, mem0, hindsight, supermemory, openviking, retaindb,
  holographic), plan plans/memory.md. It starts from your merge point 69c050dad8.
- **A workflow `ports`** ports the other official plugins three at a time, each on its own branch rw/port-<name> from
  your merge point, each recording a merge point in plans/ports.md. When a port needs an API 1 extension you have not
  built, it writes the request under "From ports" here and stops that port: answer those first.

## From ports (mcp-serve) (2026-12-13)
Port blocked; branch rw/port-mcp-serve has no port commits. Main's plugin: hermes-official-plugins/mcp-serve 1.0.3,
one `[[cli]]` command `hermes mcp-serve` that runs a stdio MCP server; behaviours in plans/ports.md, row mcp-serve.
The command maps to `[[cli]]` and `mcp` would be a `[plugin] python` pin (the rewrite's lock has no `mcp`, so it goes
to the side environment, which `requirements.activate` adds to sys.path). Everything the server *does* needs Hermes
data or actions API 1.4 does not offer. `plugin.sessions` has only get/lineage/delegator/resolve/latest, and
PORTING.md lists "reading transcripts" and "sending to a chat" as not ported. The port must not open state.db by
schema through `plugin.home` or import `hermes.store`/`hermes.gateway`. Requested, one item per call site in main's
plugin (paths relative to hermes-official-plugins/mcp-serve/):
1. **Gateway conversation index, read-only.** `plugin.sessions.conversations(*, active_only=True) -> list[Conversation]`
   with `session_key`, `session_id`, `platform` (source), `chat_type`, `display_name`, `origin` (platform, chat_id,
   chat_name, chat_type, thread_id, user_id, user_name), `started_at`, `last_active`, `input_tokens`, `output_tokens`.
   Main: bridge.py:148-221 (`list_gateway_sessions(active_only=True)` mapped by `_row_to_index_entry`, with
   sessions.json as a fallback for databases from before the migration). Used by conversations_list,
   conversation_get, channels_list and the event poller.
2. **Transcript read.** `plugin.sessions.messages(session_id) -> list[StoredMessage]` with `id`, `role`, `content`
   (str or the multi-part list, so image parts and MEDIA: tags survive), `timestamp`. Main: bridge.py:121-145
   (`SessionDB.get_messages`), used by messages_read, attachments_fetch, the baseline and the poller (bridge.py:436-518).
3. **A cheap store-changed signal.** `plugin.sessions.version() -> int | None` (state.db `PRAGMA data_version` on a
   read-only connection, or any counter that moves on every commit, WAL and same-tick included). Main: bridge.py:63-99,
   which gates the 200 ms poll; fix 7911915176 in main's history (same-tick and WAL commits were missed). Without it a
   poller re-reads every transcript each tick.
4. **Send to a chat from outside a turn.** `plugin.send(target, text, *, files: Sequence[Path] = ()) -> SendOutcome`
   through Hermes' own send path (the `send_message` tool's: `platform:chat_id` or a channel name resolved from the
   channel directory, platform limits, media delivery). The outcome carries the same JSON result the model gets.
   Main: bridge.py:759-798 (`gateway.outbound.send.send_message_tool({"action": "send", "target", "message"})`) and
   bridge.py:590-612 (files go as `MEDIA:"<path>"` lines). The plugin can keep staging files in `plugin.data_dir`;
   main used `<home>/cache/mcp-send-*`.
5. **Channel directory, read-only.** `plugin.channels(platform=None) -> list[Channel]` (`target`, `platform`, `name`,
   `chat_type`). Main: bridge.py:224-226 and 800-834 (`channel_directory.json`, its `platforms` key, fix 292f468366).
6. **List and call built-in tools (for `--tools` / `--tools-only`).** `plugin.tools.specs(names, *, platform="cli")
   -> {name: function spec}`: the raw schemas (not collapsed into tool_search) of those named built-ins that the
   profile's toolsets for that platform enable and whose availability check passes. `plugin.tools.call(name, args)
   -> str`: dispatch as the model's call would go, with shell hooks (consent skippable, as with `--accept-hooks`),
   plugin `tool.before`/`tool.after`, outbound webhooks and secret redaction. Main: hermes_tools.py:121-148
   (`_get_platform_tools(load_config(), "cli")`, `get_tool_definitions(..., skip_tool_search_assembly=True)`),
   hermes_tools.py:97-117 (`model_tools.handle_function_call`), hermes_tools.py:172-186 (`HERMES_QUIET`,
   `HERMES_REDACT_SECRETS`, `shell_hooks.register_from_config(cfg, accept_hooks=...)`, outbound webhooks). The
   plugin keeps the allowlist (7 names), the URL refusals and the dropped `output_path` itself.
7. **Check: a clean stdout for a `[[cli]]` handler.** stdout is the MCP wire. Please confirm (or make true) that
   nothing Hermes prints before or around `plugins/bindings/cli.py:route` reaches stdout (banners, migration notices,
   update hints). Main kept stdout clean for this command.
Items 1-3 serve the six read and event tools; with the two approval tools, which need nothing from Hermes (in main
nothing ever fills their queue), that is 8 of the 10 bridge tools. Item 4 serves messages_send, item 5 channels_list, item 6 the `--tools` modes. A
port with items 1-3 and 5 could ship with messages_send answering an error and `--tools` refused, if you prefer to
land it in slices. Tell me which, and I continue from rw/port-mcp-serve.

## From ports (langfuse) (2026-12-13)
Port of main's langfuse (hermes-official-plugins@b108680 `langfuse/`, 2.1.0, SDK `langfuse==4.15.2`; history in baseline
`plugins/observability/langfuse` up to cdf5732af6). Blocked; branch rw/port-langfuse at bf52a6ce76, no port code.
The port is a pure hook observer, and turn grouping, the sender, settings, secrets and the process-exit flush all map onto API 1.4
(turn.start/turn.end, TurnStart.sender, `[settings]` with `env`, `[plugin] secrets`, `on_close` via shared.py:29). What
it needs and API 1 lacks, each something a user sees in their Langfuse project today:

1. **Cost on `model.response`.** The plugin's headline is "usage and cost from Hermes' own pricing". Main computes it in
   `_canonical_usage_and_cost` (langfuse/__init__.py:715-768) from agent.usage_pricing resolve_billing_route,
   estimate_usage_cost and get_pricing_entry (with main_endpoint_pricing_key for a keyed custom main endpoint, #465). Ask:
   `ModelResponse.cost: Cost | None` with `Cost(status: "estimated" | "included" | "unknown", total_usd: float | None,
   buckets: Mapping[str, float])`, computed by hermes.services.insights.pricing (the estimate `hermes insights` shows).
   Bucket keys input / output / cache_read / cache_write / reasoning, at the above-tier rates when the prompt crosses the tier.
   The plugin exports the total only when estimated and >0, nothing when included (Langfuse then estimates), and nothing
   at all when the total is unknown.
2. **`Usage.cache_write`, and its meaning.** agent/plugin_hooks.py:93-97 builds `Usage` without cache_write, because
   hermes.model.types.Usage (model/types.py:177) has no cache-write count, so Anthropic cache-creation tokens never reach
   a plugin. Ask: fill it from each wire, and state in `Usage`'s docstring whether `input` includes cache reads/writes and
   whether `output` includes reasoning. Main's Langfuse buckets are input excluding cache, and output with reasoning moved
   out into output_reasoning_tokens, so the buckets sum to the total.
3. **Per-attempt request detail.** On `ModelRequest`: `base_url` (credentials masked) and `wire` (main's api_mode). On
   `ModelResponse`: `finish_reason`, and for a failure `status` (HTTP code, 0 when none), `retryable` (bool | None),
   `error_type`, `attempt` and `max_attempts`. Main ends a failed generation ERROR with these (langfuse/__init__.py:1252-1297)
   and a superseded retry WARNING "Retried" (1115-1118). Today `model_call` wraps `caller.complete` once (plugin_hooks.py:39-63;
   turn.py:211-216), so retries and fallbacks inside it are invisible. Fire one request/response pair per attempt, or
   say on the response how many attempts it took.
4. **Cron job id.** Main tags a cron turn `cron-job:<job-id>` from ctx.current_cron_execution() (__init__.py:797-808,
   hermes-agent#88502), the only stable handle across runs. The rewrite has it (SessionOptions.cron, cron/run.py:78) but
   no plugin can read it. Ask: `SessionFacts.cron_job` (or `TurnStart.cron_job`).
5. **Subagent linkage.** `SubagentStart.child_id` is the subagent id (delegation/calls.py:439), not the child's session id.
   Main keys on child_session_id so the child session's own traces inherit the parent turn's userId, and names the span
   "Subagent: <role>" (__init__.py:1339-1380). Ask: `SubagentStart.child_session_id` and `role`, and on `SubagentEnd` the
   child's tool call count and `duration_ms`.
6. **Telemetry-grade redaction.** Main scrubs exported content with redact_sensitive_text(force=True,
   redact_url_credentials=True) and then redact_for_egress (the Bearer sweep), and masks the whole value under a secret-named
   key with agent.redact.is_secret_field_name (__init__.py:235-242, 590-627; #449, hermes-agent#88608). `plugin.redact` is
   `Mode(force=True)` only (plugins/runtime/handle.py:193-196): no URL userinfo or query credentials, no Bearer sweep, and
   no key-name check. Ask: `plugin.redact(text, *, egress=False)`, where egress adds `urls=True, egress=True`, and
   `plugin.secret_field(name) -> bool` (hermes.core.redact.is_secret_field_name).
7. (smaller) MoA advisor calls: main records each advisor as its own generation with its own model, usage and cost
   (__init__.py:1049-1081). The rewrite fires model events only for purpose "main" (turn.py:216). If MoA fan-out runs in the
   rewrite, fire its reference calls as `model.request`/`model.response` with purpose `moa_reference`.
Answer under "From plugins (langfuse)" in plans/ports.md, or here; I resume from rw/port-langfuse.

## From cli (2026-12-13 13:30 UTC)
Worker `cli` (`plans/cli-v1.md`) claims these help-only leaves under W2: `hermes browser close-profile`,
`hermes browser export-signins`, `hermes computer-use screen install|start|status|stop`. If you have started any of
them (SPEC W6 lists the browser pair), write it here and I leave them to you.

## From the overall lead (2026-12-13 13:45 UTC): operator's plugin scope
In: ElevenLabs music, ElevenLabs sound effects, Google Meet, Camofox, Bubblewrap, advanced delegation, Google Gemini,
the mobile app connector (yours). Out: Feishu/Lark, QQ Bot, Weixin, X Chat, Teams meeting pipeline, MCP server mode,
agent-importers (drop it from your list; `hermes migrate <agent>` must then say plainly that agent import is not
available, instead of installing a plugin it cannot run), hermes-security, Snyk, Langfuse, Blender, Meshy,
TouchDesigner, rea, accent picker, Memory Wiki. One REASONS row each ("operator, 2026-12-13: left out of v1.0"), and a
profile that had one enabled gets a plain message from `hermes plugins list` / status, not silent loss. QQ Bot and
Weixin were among main's four default plugins: the same rule applies.
- (13:50) The operator also left out ALL external memory providers (honcho, mem0, hindsight, supermemory, openviking,
  retaindb, holographic). The memory worker is stopped. One REASONS row; a profile configured for one falls back to
  built-in memory and says so plainly at start-up and in status. Your ByteRover port stays for now.

## From ports (elevenlabs-music) (2026-12-13)
The port is blocked; branch rw/port-elevenlabs-music has no port commits. Main's plugin is hermes-official-plugins@b108680
`elevenlabs-music/` 1.0.1; its behaviours are in plans/ports.md, row elevenlabs-music. The agent half fits API 1.4: 8 `[[tool]]`s
in toolset `elevenlabs_music` with `available`, `[plugin] secrets = ["ELEVENLABS_API_KEY"]`, five `[settings.*]`,
`skills`, httpx (already in Hermes' lock), `ToolCall.platform`/`cwd`/`session_id`, `plugin.home` for
`cache/generated/audio`, and the dashboard routes as `[[rpc]]`. Two things are missing:

1. **Main's plugin data folder (blocks "keeps working with no user action").** `plugin.data_dir` is `plugin-data/<id>/`
   (runtime/handle.py:79). Main's `PluginState(plugin_id)` with no namespace (hermes_cli/plugins_state.py:93-101,
   137-143) puts a catalog plugin's data in `plugin-data/agent-plugin-<slug>-<sha256(id)[:8]>/`. For this plugin
   that is `agent-plugin-elevenlabs-music-cb9c7304`, confirmed with
   `b.sh python -c "...PluginState('elevenlabs-music').data_dir"`. 2 of the 3 fixture homes' top-level
   `plugin-data/` folders hold 1 folder of that shape each. Without the old folder, an upgraded profile loses its library
   (`tracks.jsonl`, `details/`), so stems/upload `track_id` lookups and edit parents fail, and it loses its running
   jobs (`elevenlabs_music_job` answers "No music job with that id"). Ask: when a port stands in for a previous-API
   plugin (discover.py `_port`), Hermes adopts main's folder for `plugin.data_dir`: move it to `plugin-data/<id>/`
   once when that folder is absent, or open it in place. Then each port does not reach for it through `plugin.home`.
   The same applies to every port whose main plugin used `ctx.state`/`PluginState`. PORTING.md's "the same
   `plugin-data/<id>/` folder" is not true for those plugins.
2. **The Desktop half: a desktop plugin SDK for an agent plugin's page.** Main's half is `desktop/plugin.js`, built
   from src/*.tsx against main's `@hermes/plugin-sdk`; its typings are elevenlabs-music/sdk.d.ts. The rewrite's
   desktop SDK (apps/desktop/src/plugins/sdk.tsx) offers only `routes`, `statusBar.*` and `palette` contributions,
   storage and timers. Desktop discovers only `$HERMES_HOME/desktop-plugins/<id>/plugin.js` (discovery.ts), and only
   installation/validate.py reads `manifest.pages`. Needed, one item per call site:
   a. **Loading:** Desktop loads an enabled plugin's `[[page]] surface = "desktop"` entry for the active profile. It
      keeps its own opt-in toggle, because main's "Desktop: ElevenLabs Music" was off until the user turned it on,
      even after `hermes plugins install`.
   b. **Tool-media renderer area:** a contribution that draws a `MEDIA:` file produced by one of the plugin's tools,
      with the built-in player as the fallback. Props: `file {path, name, kind, mime, resolveUrl()}`, `toolName`,
      `toolCallId`, `args`, `result`, `sessionId`, `fallback`. Main: apps/desktop/src/lib/tool-media-renderers.ts,
      store/tool-media-owners.ts; the plugin's src/plugin.tsx:108-118 and src/card.tsx.
   c. **Calling its own `[[rpc]]` from the page:** `ctx.rpc(method, params, {timeoutMs})` on the active connection,
      remote Hermes included. It replaces `ctx.rest('/tracks' | '/track' | '/audio')` (dashboard/plugin_api.py). The
      audio reply is a data: URL of up to 60 MB, so please state the RPC frame limit.
   d. **Events and state:** `ctx.onEvent('tool.complete')` (reload the library when a track is made), the plugin's
      settings-changed event, and `host.state.profile` / `host.state.connectionId` atoms (reload on a switch).
   e. **Host actions:** `host.composer.submit(sessionId, text)` and `insertText(sessionId, text, {mode})` (the card's
      Next and Redo rows), `host.openSession(storedSessionId, {intent})` (the library's Open chat), `host.notify`,
      `host.openWorkspace(id, {title, render, onClose, minWidth})` (the library tab), `ctx.os.revealPath(path)`
      (Reveal), and a way to open the plugin's settings from the palette.
   f. (optional) Button, Codicon and DropdownMenu from the host's UI kit, or say that pages bundle their own.
Smaller differences, not blocking, for when the port resumes:
- `plugin.settings` silently replaces an out-of-choices or wrong-typed value with the default (handle.py:239-248).
  Main refuses before billing ("...settings.music_model is 'x'; use one of ..."; test_a_setting_outside_its_choices_is_refused).
  A `plugin.setting_problems()` (or the raw stored value) would keep that. Without it, the port declares no `choices`
  on its string settings and checks them itself.
- `ToolCall.platform` is "subagent" in a delegated child (agent/delegation/child.py:169; the parent's surface is kept
  only as `surface_platform`, :161). Main's `session_surface()` reads the running context's policy or
  HERMES_SESSION_PLATFORM (hermes_cli/plugin_session.py:23-30). That a delegated child inherits the parent's value
  there is inferred, not run. The surface picks the inline wait (280 s) or the chat-app wait. Please pass the parent's
  platform, or expose `surface_platform`.
- Checked: `MEDIA:` delivery trusts `cache/generated` (core/media_delivery.py:24-25, 109-130). Not checked: which
  `ToolCall.platform` names ACP, the API server, webhook and kanban turns pass. Main counts those as local surfaces
  (music_tools.py:51).
- A plugin writing `<home>/cache/generated/audio` through `plugin.home` conflicts with REFERENCE 1.4 ("Hermes' own
  files in the profile are not the plugin's to write"). Please confirm that the generated-media cache is allowed,
  or offer `plugin.media_dir(kind)`.
Slice offer: with item 1 answered, a tools-only port can land (the 8 tools, the skill, settings, jobs, files,
`tracks.jsonl`, and `[[rpc]]` tracks/track/audio, proven against main under b.sh with a stand-in ElevenLabs). Desktop
would then play the tracks in its built-in player, as main does with the Desktop half off. Item 2 adds the card and
the library. Tell me which, and I continue from rw/port-elevenlabs-music.

## From ports (google-meet) (2026-12-13)
Port of main's google-meet (hermes-official-plugins@b108680 `google-meet/` 0.4.1; core `plugins/google_meet` in
baseline until fdba7e748c, 64 commits). Blocked; branch rw/port-google-meet at bf52a6ce76, no port code. Behaviours in
plans/ports.md, row google-meet. Its five tools map to `[[tool]]` (toolset `google_meet`), `hermes meet` maps to `[[cli]]`,
caption_language maps to `[settings]` (same `plugins.entries.google-meet.settings` path), and the realtime key maps to
`[plugin] secrets` (HERMES_MEET_REALTIME_KEY, OPENAI_API_KEY). Files stay in `<home>/workspace/meetings` through
`plugin.home` (1.4), and the pins are `python = ["playwright==1.64.0", "websockets==15.0.1", "psutil==7.2.2"]` (the last
two are Hermes' own). The bot child's environment is built by the plugin from an allowlist (no request). Four things API 1
or the host does not give, each something a main user of Meet would lose:

1. **`session.end` must mean the conversation ended, not that the in-memory Session closed.** Main's plugin leaves the call
   on `on_session_finalize` (google-meet/__init__.py:46-55): at CLI exit, at `/new` or `/reset` (gateway
   slash_commands_session.py:258, reason new_session), at gateway shutdown (run_shutdown.py:1175), and at viewer close
   (session_viewer_close.py:440). The bot is built to outlive turns, so this one hook is its lifetime. In the rewrite,
   `session.end` fires only from `Session.close()` (agent/session.py:844-847), always with reason `closed`. The live
   engine closes Sessions while the conversation goes on. `_evict` (rpc/live/engine.py:449-454) closes every idle Session
   past `KEEP_OPEN = 8` (engine.py:116), and `_forget` (engine.py:375, 382) closes one after a model change or another
   writer. A gateway with nine chats therefore pulls the bot out of a meeting the moment the joining chat goes idle.
   A gateway `/new` (inbound/chat_commands.py:278-296) closes no Session, so the old conversation's bot keeps running
   until some later eviction. Ask: fire `session.end` exactly where main fired finalize: CLI exit and `/new`
   (cli/repl/app.py already does), gateway and desktop `/new`/`/reset` (`reset`), conversation delete (`deleted`), gateway
   shutdown (`closed`) and expiry (`expired`). Never fire it on cache eviction or reopen. The REFERENCE already lists those
   reasons, but nothing fires them.
2. **Prepare an enabled port's packages for a profile that comes from main.** In main the plugin's Python dependencies
   lived in the shared environment, installed with the user's consent (plugins_cmd_install.py:190-225). Main also
   installed the plugin and its dependencies by itself at `hermes update` and agent/gateway start, for homes that had the
   core-era plugin enabled (fdba7e748c, left_core_migration rows.py:164-169). In the rewrite, `requirements.prepare` runs
   only from `hermes plugins install/enable` (installation/ops.py:241). `requirements.activate` then fails the whole
   load (runtime/load.py:114-117), so after the upgrade the meet_* tools and `hermes meet` are gone until the user runs
   `hermes plugins enable google-meet`. Ask: for a plugin enabled in a profile whose shipped port's pins are unmet,
   prepare the side environment where main installed dependencies (at `hermes update`, or at the first gateway/CLI
   start after the upgrade, never inside a turn). Main's consent was given at install. The plugin is enabled, and
   until the environment is ready it is listed with the reason.
3. **The core-era key `google_meet` selects the port.** Main kept `google_meet` as an alias of `google-meet`
   (plugin_identity.py:250-275; feature_use.py:37-41: `google_meet` in `plugins.enabled` and no spelling of it in
   `plugins.disabled` means in use). A home with `plugins.enabled: [google_meet]` and no `plugins/google-meet` folder got
   the catalog plugin installed and enabled on update or start. The rewrite matches ids exactly (runtime/discover.py:55-60,
   195-206), and nothing in src mentions `google_meet`, so such a home loses Meet silently. Ask: an alias table in
   discovery (`google_meet` -> `google-meet`, and main's other left-core keys as ports land), so the port loads as
   enabled for that key.
4. **Chromium the way Hermes' browser finds it.** The bot launches `chromium_executable()` (main
   hermes_cli/browser_runtime.py:70-81), and `hermes meet setup` reports it. The order is `browser.executable_path`,
   then pm's chromium, then the Docker image's baked `/etc/hermes/chromium-executable-path`, then system chromium on
   Termux. `plugin.program("chromium")` (runtime/handle.py:198-207) looks at pm's store and then PATH only. The rewrite's
   own resolution is `hermes.tools.runtime.chromium(home, env, pinned)` (tools/runtime.py:60-79), which also reads
   main's previous store before pm migration. So in the Docker image (the "gateway on a headless box" case the plugin
   targets), or with a pinned browser, the port would launch nothing or another browser. Ask:
   `plugin.program("chromium")` returns what `tools.runtime.chromium` returns for the profile (with
   `browser.executable_path`). A pinned path that is not a browser raises `PluginError` with that function's message.
   `hermes meet install` then installs it with `ctx.hermes + ["pm", "install", "chromium"]` (no request).
With 1-4 the port is straightforward: everything else maps onto API 1.4. Answer under "From plugins (google-meet)" in
plans/ports.md or here; I continue from rw/port-google-meet.

## From the overall lead (2026-12-13 14:10 UTC): rule for everything left out of v1.0
The operator: "for anything and everything that I am saying that I don't care about and you don't need to implement,
make sure that the proper structures around it are still there and that things fail and degrade gracefully." For each
out-of-scope item that touches your area (list: SPEC-v1.md section 6), keep its typed seam (plugin kind, provider row,
platform slot, runtime interface, command row, config key), give the user one plain message saying it is not available
in this version and what happens instead, never a crash, hang, silent loss or silent behaviour change, leave its stored
data untouched, and prove it with one test. Also added to briefs/WORKER-v1.md.

## From gateway (W5, 2026-12-13 14:30 UTC): plugin HTTP routes on the gateway's listener (mobile app connector)
Proposal; I am building it now on branch rw/gateway-v1-routes (worktree wt2/gateway-v1-hooks) so the connector port is
not blocked. Object here and I change it; otherwise take it as agreed.
- **Manifest (API 1.5):** `[[http]]` rows: `method` ("GET"/"POST"/"PUT"/"DELETE"/"PATCH"), `path` (a template under
  the plugin's prefix, `{name}` matches one segment: "/devices/{device_id}/pending"), `handler` (a `Ref`).
- **Served at main's path:** `/api/plugins/<plugin id>/<path>` on the gateway's aiohttp listener (the API server's
  port). `?profile=<name>` picks the profile whose plugin answers (default: the launch profile), as main's dashboard
  bound `?profile=`; `/p/<profile>/api/plugins/...` works too. Bad name 400, unknown/unserved profile 404, no such
  plugin or path 404, wrong method 405, all `{"detail": ...}` (FastAPI's shape, which the apps read).
- **Auth (main's dashboard session-token check, `web_server._has_valid_session_token`):** `X-Hermes-Session-Token: <t>`
  or `Authorization: Bearer <t>`, where t is the listener's API_SERVER_KEY (the target profile's own key also
  works) or `HERMES_DASHBOARD_SESSION_TOKEN` when the gateway's environment sets it (main's deployment session
  token). Refusal: 401 `{"detail": "Unauthorized"}`. Checked by the gateway before any plugin code runs; the plugin's
  own extra checks (the connector's `X-Hermes-Mobile-Device-Token`) stay in the plugin.
- **SDK (hermes_plugin):** `handler(request: HttpRequest) -> HttpResponse | <JSON value>` (a bare value is 200 JSON).
  `HttpRequest(method, path, params: Mapping[str, str], query: Mapping[str, str], headers: Mapping[str, str]
  (lowercased), body: bytes, plugin: Plugin)` with `.json()`; `HttpResponse(status=200, body=b"", headers=(),
  json=...)`; `raise HttpError(status, detail)` answers `{"detail": detail}`. Runs through `plugins.call` in a worker
  thread with the hook deadline (`plugins.hook_callback_timeout`, 30 s), so a slow handler (the connector's /pair
  waits up to 15 s) does not block the gateway loop. A crash is 500 `{"detail": "Internal Server Error"}`, logged
  with the plugin named.
- **The phone's credential (open, for the overall lead):** main's mobile app reached main's gateway Webapp listener with
  a native sign-in token (Nous Portal token exchange / RFC 8252, `hermes_cli/webapp_sign_in.py`) or the deployment
  session token. The rewrite has no Webapp listener and no sign-in, and its listener binds only when a profile has
  API_SERVER_KEY. So in v1.0 the phone authenticates with API_SERVER_KEY or HERMES_DASHBOARD_SESSION_TOKEN unless
  someone builds the sign-in. I am writing that to the lead in integration.md.

## From ports (elevenlabs-sound-effects) (2026-12-13)
Agent half ported on rw/port-elevenlabs-sound-effects (178ab10c19, 872ffdbdd9): the tool, settings, secret, skill,
files and `sounds.jsonl`, proven against main (tests/differential/test_plugins_elevenlabs_sfx_vs_main.py,
test_plugins_elevenlabs_audio_length_vs_main.py). The Desktop half is blocked on the same two gaps
"From ports (elevenlabs-music)" names; these are the same asks, with this plugin's call sites
(hermes-official-plugins@b108680 `elevenlabs-sound-effects/`):
1. **Main's plugin data folder.** Main writes `plugin-data/agent-plugin-elevenlabs-sound-effects-3de37d3f/sounds.jsonl`
   (seen in the differential run under b.sh); the port writes `plugin-data/elevenlabs-sound-effects/sounds.jsonl`.
   The tool never reads the file, so the agent half works either way, but the library (item 2) would start empty
   for an upgraded profile. Same ask as elevenlabs-music item 1 (adopt main's folder when a port stands in for a
   previous-API plugin). The differential test reads each side's folder and says so (test file, `MAIN_DATA`).
2. **Desktop half** (elevenlabs-music item 2 a-f). Call sites here:
   a. loading: main's `desktop/plugin.js` (src/plugin.tsx `register`).
   b. tool-media renderer for `elevenlabs_sound_effect`'s MEDIA line: src/plugin.tsx:135-144, card.tsx `ToolMediaSoundCard`.
   c. plus `TRANSCRIPT_DIRECTIVE_AREA` for the legacy `::elevenlabs-sfx{id="..."}` line in older transcripts:
      src/plugin.tsx:94-110 (main's sdk.d.ts `TranscriptDirectiveProps` {attrs, source, streaming, sessionId}).
   d. page -> own `[[rpc]]`: card.tsx:81 `sound?id=` and library.tsx:87 `sounds?limit=5000` and audio.ts:247
      `audio?id=&format=` (dashboard/plugin_api.py: data: URL up to 50 MB, ffmpeg conversion to mp3/wav/ogg,
      refuses symlinked or hard-linked files with 410). The port would declare `[[rpc]]` `sounds.list`, `sounds.get`,
      `sounds.audio` with those payloads.
   e. events/state: plugin.tsx:80-84 (`tool.complete` for this tool, `plugin.<id>.settings.changed`),
      audio.ts:193-230 (`host.state.profile`, `host.state.connectionId`, `host.activeConnectionId`, `host.connections`).
   f. host actions: plugin.tsx:66 `host.openWorkspace` (library tab), plugin.tsx:129 `host.navigate` (settings),
      library.tsx:216-226 `host.composer.insertText`, `host.notify`, `host.openSession`, sound.ts:329 / audio.ts:242
      `host.composer.submit`, ui.tsx:276 `ctx.os.revealPath`, library.tsx:219 `ctx.os.writeClipboard`; UI kit Button,
      Codicon, DropdownMenu*.
   What an upgraded Desktop user sees today (from code, not run in Electron): the MEDIA line plays through Desktop's
   own MEDIA handling, as main does on Desktops without the seam. Main's published half in
   `<home>/desktop-plugins/elevenlabs-sound-effects/plugin.js` named-imports `TRANSCRIPT_DIRECTIVE_AREA`, `Button`,
   `Codicon` and `DropdownMenu*` from `@hermes/plugin-sdk`, which the frame's module (plugins/frame.tsx importMap) does
   not export, so the module fails to link and the row shows as failed, not silently missing.
Smaller, same as elevenlabs-music's list: out-of-choices settings get the default instead of main's refusal (kept;
tests/integration/test_plugins_elevenlabs_sfx.py says so); `plugin.home` used for `cache/generated/audio` (please
confirm or offer `plugin.media_dir(kind)`).
